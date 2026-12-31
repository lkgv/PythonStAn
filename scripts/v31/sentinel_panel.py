"""Static search, proposition-by-proposition checks and caller dependency ablations."""

from __future__ import annotations

import ast
import json
import sys
from collections import defaultdict
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from scripts.v31.isolated_source import MANIFEST, include
from scripts.v31.native import DEV, write
from scripts.v31.native_report import fingerprint
from scripts.v31.replay_micro import read
from scripts.v31.replay_tuple import PLAN, STEM, prepare
from scripts.v31.tuple_inventory import identifier, inputs

from pythonstan.clients_and_eval.fallback_paths_v31 import chain, joint
from pythonstan.clients_and_eval.tuple_origins_v31 import _spelling
from pythonstan.frontend.semantic_index_v31 import members
from pythonstan.tcb_core.gates.fallback_v31 import Proposal, _verify, verify
from pythonstan.tcb_core.gates.sentinel_v31 import Transfer, trace
from pythonstan.tcb_core.gates.tuple_results_v31 import Refused, _span, definitions
from pythonstan.untrusted_llm.fallback_proposals_v31 import options


def calls(folder, uid):
    by_name = defaultdict(list)
    inventory = json.loads(MANIFEST.read_text())[str(uid)]["files"]
    for rel, digest in sorted(inventory.items()):
        data = (folder / str(uid) / rel).read_bytes()
        assert sha256(data).hexdigest() == digest
        source = data.decode()
        mod = (
            ".".join(Path(rel).with_suffix("").parts).removesuffix(".__init__").removeprefix("src.")
        )
        for body, fn in definitions(mod, source):
            for item in members(fn):
                if not isinstance(item, ast.Assign) or not isinstance(item.value, ast.Call):
                    continue
                call = item.value
                label = _spelling(call.func)
                if label is not None:
                    for arg in call.keywords:
                        if arg.arg is not None:
                            by_name[label, arg.arg].append((rel, body, source, _span(call)))
    return by_name


def proof_record(text, client, claims):
    result = joint(text, client, claims)
    assert result is not None
    return dict(
        kept=[q.step.value for q, _ in result.survivors],
        rejected=[[i, c.step.value, why] for i, c, why in result.eliminated],
        rounds=result.rounds,
    )


def check_position(text, client, caller, q, i, span):
    t = Transfer(caller, q, i)
    claims = chain(t)
    full = proof_record(text, client, claims)
    path = trace(text, client, t)
    assert bool(path) == ("origin" in full["kept"])
    ablations = []
    evidence = None
    if path:
        e = path.excluded
        u = e.unpack
        assert u.call == span
        evidence = dict(
            omitted=u.omitted,
            argument=u.argument,
            selected=u.selected,
            sentinel=e.sentinel,
            created=e.creation,
            test=e.comparison,
            guard=e.guard,
            result=e.result,
            calls=path.calls,
        )
        for index in range(3):
            part = claims[:index] + claims[index + 1 :]
            ablations.append(proof_record(text, client, part))
    return dict(index=i, proof=full, origin=evidence, ablate=ablations)


def consumers(text, sites, q):
    rows = []
    for path, body, source, span in sites:
        entries = [check_position(text, source, body, q, i, span) for i in range(q.width)]
        rows.append(
            dict(
                path=path, production=include(path), body=asdict(body), call=span, positions=entries
            )
        )
    return rows


def check_option(entry, sites, when, name, width):
    body, fn, _, source = entry
    q = Proposal(body, when, name, width)
    try:
        result = _verify(fn, q)
    except Refused:
        return None
    assert result == verify(source, q)
    return dict(
        input_exits=result.passthrough,
        displays=[r.exit for r in result.displays],
        proof=fingerprint(asdict(result)),
        uses=consumers(source, sites[fn.name, name], q),
    )


def experiment(entry, sites, table):
    choices = options(entry[1])
    results = []
    for k, r in table.items():
        if r["refusal"]:
            passed = []
            for n, (name, width) in enumerate(choices):
                result = check_option(entry, sites, k, name, width)
                if result is not None:
                    passed.append(dict(choice=n, **result))
            results.append(dict(when=k, passed=passed))
    return dict(choices=choices, refusals=results)


def collect(folder):
    schedule = read(PLAN)
    fixed = read(STEM)
    expected = {r["label"]: (r, t) for r, t, _ in prepare(schedule, fixed)}
    results = {}
    for uid in DEV:
        entries = list(inputs(folder, uid))
        by_name = calls(folder, uid)
        for entry in entries:
            label = identifier(uid, entry[0])
            meta, table = expected[label]
            assert label not in results and meta["body"] == asdict(entry[0])
            assert entry[2] == meta["production"]
            results[label] = experiment(entry, by_name, table)
        print(uid, len(entries), "bodies", flush=True)
    assert results.keys() == expected.keys()
    return dict(inventory=fingerprint(schedule), fixed=fingerprint(fixed), records=results)


if __name__ == "__main__":
    if len(sys.argv) != 3 or not __debug__:
        raise SystemExit("Pass masked directory and new output path")
    target = Path(sys.argv[2])
    if target.exists():
        raise FileExistsError(target)
    write(target, collect(Path(sys.argv[1])))
