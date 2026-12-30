"""Validate public contract evidence. With --sources, also re-run every gate and request hash."""

import csv
import json
import sys
from dataclasses import asdict
from hashlib import sha256

from scripts.v31.check_public import ART, ROOT, ledger
from scripts.v31.contract_repair import feedback, job
from scripts.v31.native import DEV, NAMES, mask
from scripts.v31.provider import MODEL, canonical

from pythonstan.clients_and_eval.normal_contracts_v31 import evaluate, identity
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.claims_v31 import decode
from pythonstan.tcb_core.gates.houdini_v31 import joint
from pythonstan.untrusted_llm.contracts_v31 import enumerate_claims, request, select


def digest(values):
    return sha256(canonical([asdict(c) for c in sorted(values)]).encode()).hexdigest()


def clause(obj):
    c = decode(obj["scope"], obj)
    assert c is not None
    return c


def _check_row(p, rows):
    row = rows[NAMES[p["uid"]], p["arm"]]
    props = p["proved"]
    held = {clause(item["claim"]) for item in props}
    assert len(held) == len(props) == int(row["surviving"])
    assert len(held) + sum(p["failures"].values()) == int(row["candidates"])
    assert sum(p["elimination_by_round"].values()) == sum(p["failures"].values())
    assert sum(v["joint_only"] for v in props) == int(row["joint_only"])
    effects = [v["effect"] for v in props]
    assert sum(e.get("newly_typed", False) for e in effects) == int(row["new_types"])
    assert sum(e.get("mismatch", False) for e in effects) == int(row["disagreements"])
    return held


def _read(name, ledger_map, count):
    data = json.loads((ART / (name + ".json")).read_text())
    with (ART / (name + ".csv")).open() as f:
        rows = {(r["project"], r["arm"]): r for r in csv.DictReader(f)}
    receipts = {(r["uid"], r["scope"]): r for r in data["receipts"]}
    assert len(receipts) == len(data["receipts"]) == count
    for r in receipts.values():
        assert ledger_map[r["request"]] == (r["label"], r["status"])
        assert all(c["scope"] == r["scope"] for c in r["proposed"])
    proofs = {(p["uid"], p["arm"]): p for p in data["proofs"]}
    assert len(proofs) == len(rows) == len(data["proofs"])
    verified = {k: _check_row(p, rows) for k, p in proofs.items()}
    return receipts, proofs, verified


def matching(req, receipt):
    assert req["label"] == receipt["label"]
    assert sha256((MODEL + canonical(req)).encode()).hexdigest() == receipt["request"]


def validate_branch(index, graph, stored, wanted):
    proof, results = evaluate(index, graph)
    assert proof.snapshot == stored["snapshot"]
    assert digest(graph) == stored["candidate_sha256"]
    assert set(proof.survivors) == wanted
    for entry in stored["proved"]:
        c = clause(entry["claim"])
        assert (not joint(index, [c]).survivors) == entry["joint_only"]
        if c.is_use:
            args = (
                identity(index, c.scope),
                entry["effect"]["line"],
                c.fact[2],
                [identity(index, c.fact[1])],
            )
            assert not results.missing_key_possible(*args, dispatch_open=False)
            assert results.missing_key_possible(*args)
        if c.is_return and c.fact[0] == "outer":
            assert results.outer_type(identity(index, c.scope)) == "builtins." + c.fact[1]


def reconstruct(uid, index, first, second, proposed):
    base = set()
    for fn in select(index):
        matching(request(index, fn), first[fn.name])
        base.update(enumerate_claims(fn))
    assert set(first) == {fn.name for fn in select(index)}
    _, issues = feedback(index, proposed, list(first.values()))
    assert set(issues) == set(second)
    for scope, why in issues.items():
        matching(job(index, scope, why), second[scope])
    print("Rechecked", NAMES[uid], len(first), "requests and", len(second), "repairs")
    return base


def check(uid, sets, proofs, first, second, source):
    proposed = {clause(c) for r in first.values() for c in r["proposed"]}
    repaired = sets[uid, "deepseek"] | {clause(c) for r in second.values() for c in r["proposed"]}
    graphs = {"deepseek": proposed, "repair": repaired}
    assert sets[uid, "deepseek"] <= sets[uid, "repair"] <= sets[uid, "structural"]
    for arm, graph in graphs.items():
        assert sets[uid, arm] <= graph and digest(graph) == proofs[uid, arm]["candidate_sha256"]
    if not source:
        return
    assert (ROOT / f"inputs/projects/{uid}").is_dir(), "run bash scripts/v31/get_sources.sh --all"
    lens = Lens(mask(uid))
    graphs["structural"] = reconstruct(uid, lens, first, second, proposed)
    for arm, graph in graphs.items():
        validate_branch(lens, graph, proofs[uid, arm], sets[uid, arm])


def replay(source):
    ledger()
    with (ROOT / "artifacts/api_cost_ledger.csv").open() as f:
        entries = {x["request_sha256"]: (x["experiment"], x["status"]) for x in csv.DictReader(f)}
    first, a, x = _read("contracts", entries, 114)
    second, b, y = _read("contract_repair", entries, 7)
    for uid in DEV:
        left = {k: r for (n, k), r in first.items() if n == uid}
        right = {k: r for (n, k), r in second.items() if n == uid}
        check(uid, x | y, a | b, left, right, source)
    for arm, expected in [("structural", 102), ("deepseek", 65), ("repair", 68)]:
        total = sum(len((x | y)[uid, arm]) for uid in DEV)
        assert total == expected
        print(arm, total, "accepted clauses")


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--sources"]):
        raise SystemExit("use python -m scripts.v31.replay_contracts [--sources]")
    replay(bool(sys.argv[1:]))
