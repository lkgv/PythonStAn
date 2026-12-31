"""Replay call-result propagation with production solver and client, independent of models."""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from pythonstan.clients_and_eval.call_graph_client import canonical_call_pair
from pythonstan.tcb_core.options import FixpointPlan
from scripts.v31.fp_directory import WORK
from scripts.v31.native import DEV, write
from scripts.v31.native_report import PUB, fingerprint

FILE = PUB / "certified_dispatch.json"


def key(e):
    return (*canonical_call_pair(e.caller_scope, e.callee_qualname), e.callsite_line)


def receipts(s, edges):
    published = {key(e) for e in edges if e.provenance == "Exact"}
    indexed = set(s.call_edges_by_statement())
    supported = set()
    for cert, site, e in s.contracts.supported_edges(s):
        assert (site, e) in indexed and e.provenance == "Exact"
        family = s.contracts.owned[cert].write.family
        supported.add((family, site, *key(e), key(e) in published))
    return dict(
        candidates=sum(len(r.write.uses) for r in s.contracts.owned.values()),
        owned=dict(Counter(r.write.family for r in s.contracts.owned.values())),
        counters=s.contracts.counters.copy(), supported=sorted(supported),
        omitted=sum(not r[-1] for r in supported),
    )


def pilot():
    rows = []
    for uid in DEV:
        raw = json.loads((WORK / "p57/O2" / f"{uid}.json").read_text())
        kept = sorted(n for n, r in raw["formals"].items() if r == "receiver only")
        native = {tuple(e[:3]) for e in raw["raw"] if e[-1] == "Exact" and e[1] in kept}
        extra = {tuple(e[:3]) for e in raw["edges"] if e[-1] == "Exact" and e[1] in kept}
        assert {e[1] for e in native} == set(kept) and native == extra
        rows.append(dict(
            uid=uid, native=fingerprint(raw["raw"]), export=fingerprint(raw["edges"]),
            formal_receipts=kept, exact_both=sorted(native), stage_one=raw["verified"],
        ))
    return rows


def check_case(path, local, label, src, plan, targets):
    from tests.soundness.test_verified_dispatch import report, solve

    before = solve(path, src, FixpointPlan(stage_one=not label.startswith("structural")), local)
    prior, earlier, _ = report(before)
    current = solve(path, src, plan, local)
    native, exported, owners = report(current)
    s = current.pt_solver
    evidence = sorted({
        (s.contracts.owned[c].write.family, st, *key(edge)) for c, st, edge in owners
    })
    assert {r[3] for r in evidence} == {"example." + q for q in targets}
    for cert in sorted({c for c, _, _ in owners}):
        if cert in s.contracts.owned:
            s.invalidate_certificate(cert)
    assert not list(s.contracts.supported_edges(s)) and s.settled_publication()
    rollback = {key(e) for e in s.call_edges() if e.provenance == "Exact"}
    return dict(
        program=label, local=local, source=fingerprint(src), supported=evidence,
        new_native=sorted(native - prior), removed_native=sorted(prior - native),
        new_client=sorted(exported - earlier), removed_client=sorted(earlier - exported),
        new_both=sorted((native - prior) & (exported - earlier)),
        remaining_new_native=sorted((native - prior) & rollback),
    )


def probes():
    from tests.soundness.test_verified_dispatch import ALL, CHAIN, PLAN

    programs = (*ALL, ("pipeline", CHAIN, PLAN, {"A.__call__"}))
    with TemporaryDirectory() as folder:
        return [check_case(Path(folder), local, *args) for local in (False, True) for args in programs]


def inspect(obj):
    history = obj["pilot"]
    assert sum(len(r["formal_receipts"]) for r in history) == 14
    assert sum(len(r["exact_both"]) for r in history) == 27
    assert sum(r["stage_one"]["houdini_kept"] for r in history) == 44
    assert not any(k.startswith("admitted_") for r in history for k in r["stage_one"])
    inspect_cases(obj)


def inspect_cases(obj):
    for local in (False, True):
        bucket = [r for r in obj["cases"] if r["local"] is local]
        assert len(bucket) == 15
        assert all(r["supported"] and not r["remaining_new_native"] for r in bucket)
        print(
            "local", local, {k: sum(len(r[k]) for r in bucket) for k in (
                "supported", "new_native", "removed_native", "new_client", "removed_client", "new_both",
            )},
        )
        assert any(r["program"] == "pipeline" and r["new_both"] for r in bucket)


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    if sys.argv[1:] == ["--record"]:
        result = dict(pilot=pilot(), cases=probes())
        inspect(result)
        write(FILE, result)
    else:
        result = json.loads(FILE.read_text())
        inspect(result)
        if sys.argv[1:] == ["--replay"]:
            assert result["cases"] == json.loads(json.dumps(probes()))
            print("Verified 30 treatment/control comparisons")


if __name__ == "__main__":
    main()
