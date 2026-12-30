"""Freeze source-only contract prompts before verified joint and individual ablations."""

import hashlib
import json
import sys
from collections import Counter
from dataclasses import asdict

from scripts.v31.native import ART, DEV, NAMES, ROOT, canonical, pairs, truth_for, write
from scripts.v31.profile import csv_rows
from scripts.v31.provider import PRIVATE, canonical as encoded
from scripts.v31.score_open import responses

from pythonstan.clients_and_eval.normal_contracts_v31 import evaluate, identity
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.houdini_v31 import joint
from pythonstan.untrusted_llm.contracts_v31 import (
    decode_result,
    enumerate_claims,
    request,
    select,
)

LOCK = ART / "stage3/contracts_lock.json"
PUB = ART / "public"


def freeze():
    jobs, rows = [], []
    for uid in DEV:
        lens = Lens(ROOT / f"runs/v31/masked/{uid}")
        for fn in select(lens):
            item = request(lens, fn)
            size = len(encoded(item["messages"]).encode())
            if size > 32000:
                raise ValueError("oversize prompt " + fn.name)
            rows.append(
                dict(uid=uid, digest=lens.digest, scope=fn.name, label=item["label"], bytes=size)
            )
            jobs.append(item)
    if len({item["label"] for item in jobs}) != len(jobs):
        raise ValueError("duplicate work")
    for p, data in ((PRIVATE / "contracts.json", jobs), (LOCK, rows)):
        if p.exists() and json.loads(p.read_text()) != data:
            raise ValueError("lock drift")
        write(p, data)
    print(
        len(jobs),
        "subjects",
        Counter(row["uid"] for row in rows),
        max(x["bytes"] for x in rows),
        "bytes",
    )


def candidates(uid, lens, answers, receipts):
    proposed = set()
    structural = set()
    for fn in select(lens):
        structural.update(enumerate_claims(fn))
        if answers is None:
            continue
        item = request(lens, fn)
        original, response = answers.pop(item["label"])
        if original != item:
            raise ValueError("source drift")
        claims, invalid = decode_result(
            fn.name, response["content"] if response["status"] == "ok" else ""
        )
        proposed.update(claims)
        receipts.append(
            dict(
                uid=uid,
                scope=fn.name,
                label=item["label"],
                request=response["request_sha256"],
                status=response["status"],
                malformed=invalid,
                proposed=[asdict(c) for c in claims],
            )
        )
    return structural, proposed


def _native(uid):
    path = ART / f"stage3/native/H/{uid}.json"
    raw = json.loads(path.read_text())
    by_scope = {
        canonical(m + "." + s): (tags, op) for m, s, v, tags, op in raw["types"] if v == "<return>"
    }
    obs, truth = truth_for(uid)
    actual = {
        canonical(m + "." + s): sorted(ts) for (m, s, v), ts in truth.items() if v == "<return>"
    }
    return by_scope, actual, pairs(raw["edges"]), obs


def _key_effect(c, index, client):
    caller = identity(index, c.scope)
    provider = identity(index, c.fact[1])
    line = index.defs[c.scope].node.body[-1].lineno
    args = (caller, line, c.fact[2], (provider,))
    return dict(
        guarded_missing_key=client.missing_key_possible(*args, dispatch_open=False),
        open_dispatch_missing_key=client.missing_key_possible(*args),
        line=line,
    )


def effect(c, evidence, index, client):
    ret, actual, edges, obs = evidence
    tags, op = ret.get(c.scope, ([], None))
    if c.is_use:
        edge = (c.scope, c.fact[1])
        return dict(
            **_key_effect(c, index, client),
            edge_exported=edge in edges,
            edge_observed=edge in obs,
            dispatch_required=True,
        )
    if c.is_return and c.fact[0] == "outer":
        target = client.outer_type(identity(index, c.scope))
        assert target == "builtins." + c.fact[1]
        seen = actual.get(c.scope, [])
        return dict(
            tags=tags,
            native_open=op,
            observed=seen,
            newly_typed=op is True and not tags,
            mismatch=bool(set(seen) - {target}),
        )
    return {}


def _proof_counts(held, single):
    return dict(
        joint_only_consumers=sum(not c.is_head for c in held - single),
        loops=sum(c.is_head for c in held),
        returned_arg=sum(c.is_return and c.fact[0] == "arg" for c in held),
        keys=sum(c.fact[0] == "keys" for c in held),
        lookup=sum(c.is_use for c in held),
    )


def _effects(reports):
    return dict(
        outer=len(reports),
        open_returns=sum(r["native_open"] is True for r in reports),
        new_types=sum(r["newly_typed"] for r in reports),
        checked=sum(bool(r["observed"]) for r in reports),
        disagreements=sum(r["mismatch"] for r in reports),
    )


def compare(uid, lens, name, candidates, evidence, checks):
    proof, client = evaluate(lens, candidates)
    held = set(proof.survivors)
    single = {c for c in held if joint(lens, [c]).survivors}
    why = Counter(reason for _, _, reason in proof.dropped)
    props = [
        dict(claim=asdict(c), joint_only=c not in single, effect=effect(c, evidence, lens, client))
        for c in sorted(held)
    ]
    checks.append(
        dict(
            uid=uid,
            snapshot=proof.snapshot,
            arm=name,
            proved=props,
            failures=why,
            elimination_by_round=Counter(i for i, _, _ in proof.dropped),
            candidate_sha256=hashlib.sha256(
                encoded([asdict(c) for c in sorted(candidates)]).encode()
            ).hexdigest(),
        )
    )
    reports = [p["effect"] for p in props if "native_open" in p["effect"]]
    row = dict(
        project=NAMES[uid],
        arm=name,
        candidates=len(candidates),
        rounds=proof.rounds,
        surviving=len(held),
        individual=len(single),
        joint_only=len(held - single),
        **_proof_counts(held, single),
        **_effects(reports),
    )
    print(*row.values(), flush=True)
    return row, held


def score(live):
    answers = responses("contracts") if live else None
    rows, proofs, receipts = [], [], []
    for uid in DEV:
        lens = Lens(ROOT / f"runs/v31/masked/{uid}")
        static, proposed = candidates(uid, lens, answers, receipts)
        evidence = _native(uid)
        baseline, h = compare(uid, lens, "structural", static, evidence, proofs)
        rows.append(baseline)
        if live:
            model, m = compare(uid, lens, "deepseek", proposed, evidence, proofs)
            rows.append(model)
            print("additional beyond structural", len(m - h), "structural only", len(h - m))
    if answers:
        raise ValueError("unexpected receipts")
    if live:
        write(PUB / "contracts.json", dict(receipts=receipts, proofs=proofs))
        csv_rows(PUB / "contracts.csv", rows)
    else:
        write(ART / "stage3/structural_contracts.json", dict(rows=rows, proofs=proofs))


if __name__ == "__main__":
    (action,) = sys.argv[1:]
    if action == "prepare":
        freeze()
    elif action in ("static", "score"):
        score(action == "score")
    else:
        raise SystemExit("prepare, static or score")
