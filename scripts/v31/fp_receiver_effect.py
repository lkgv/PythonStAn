"""One-mechanism receiver counterfactual on the historical M72 solver.

Copy this diagnostic into the M72 checkout for a full remeasurement. The
offline evidence verifier works against current source. No observed label
participates in choosing the calls, generating inputs or running the solver.
"""
from __future__ import annotations

import json
import sys
from unittest.mock import patch

from scripts.v31.fp_directory import MASK, WORK
from scripts.v31.fp_library import library
from scripts.v31.fp_matrix import calculate
from scripts.v31.fp_pairs import read
from scripts.v31.fp_policy import dev_config
from scripts.v31.native import ROOT, write

PUBLIC = ROOT / "artifacts/v31/public/receiver_provenance.json"
AGREEMENT = ("domain", "edges", "raw", "types", "parameters", "phase_counts")
TAGS = ("Exact", "HeuristicSeed")


def lines(row, stage, tag):
    return {tuple(r[:3]) for r in row[stage] if r[3] == tag}


def candidates(rows):
    active = rows["L"]
    return sorted(lines(active, "raw", "Exact") & lines(active, "raw", "HeuristicSeed")
                  - lines(rows["P0"], "raw", "Exact"))


def anchor(s, key):
    caller, callee, lineno = key
    scope = s._by_name[caller]
    ids = {
        i for i, edges in s._calls_by_stmt.items() for e in edges
        if (e.caller_scope, e.callee_qualname, e.callsite_line) == key
    }
    site, = ids
    slot = s._variable(scope, "self")
    v = s.get_slot_val(slot)
    assert not v.v_exact and len(v.v_heur) == 1 and v.omega_open
    return dict(caller=caller, callee=callee, line=lineno, scope=scope.scope_id,
                stmt=site, slot=slot, exact=len(v.v_exact), seeded=len(v.v_heur), ports=len(v.omega_open),
                native=sorted(e.provenance for e in s._calls_by_stmt[site] if e.callee_qualname == callee))


def rerun(uid, original, selected, disable):
    import pythonstan.tcb_core.backfill.demand_producer_worklist as demand

    before = demand.method_receiver_bits
    bridge = demand.DeterministicProtocolBridge
    derive = bridge._derive_attr
    names = {k[0] for k in selected}
    proof = {}

    def marked(by_id, subs, sym, intern, pt, scope, name):
        bits = before(by_id, subs, sym, intern, pt, scope, name)
        return demand._EMPTY if disable and scope.qualname in names else bits

    def inspect(self, sid, st, pt, depth):
        bits = derive(self, sid, st, pt, depth)
        if self.by_id[sid].qualname in names:
            for a in bits:
                method = self.intern.get_atom(a)
                key = self.by_id[sid].qualname, method.qualname, st.span.start_line
                if key in selected and method.receiver_atom is not None:
                    rec = self.intern.get_atom(method.receiver_atom)
                    value = dict(owner=rec.qualname, allocation=rec.alloc_stmt_id, read=st.stmt_id)
                    assert proof.setdefault(key, value) == value
        return bits

    def project(out, edges):
        return [anchor(out.pt_solver, k) for k in selected]

    root = library(uid, MASK / str(uid))
    plan = dev_config(uid, "L", root, "library")
    with patch.object(demand, "method_receiver_bits", marked), patch.object(bridge, "_derive_attr", inspect):
        row = calculate(root, uid, "L", plan, project=project)
    assert row["settled"] and not row["exhausted"]
    if not disable:
        for key in AGREEMENT:
            assert json.loads(json.dumps(row[key])) == original[key], (uid, key)
    result = []
    for k, r in zip(selected, row["projection"], strict=True):
        r["exported"] = [tag for tag in TAGS if k in lines(row, "edges", tag)]
        result.append(dict(**r, proof=proof.get(k)))
    return result


def remeasure():
    results = []
    for uid in (41, 28):
        rows = read(WORK / "matrix/library", uid, ("P0", "L"))
        sel = candidates(rows)
        old, new = (rerun(uid, rows["L"], sel, flag) for flag in (False, True))
        results.append(dict(uid=uid, original=old, disabled=new, matched=AGREEMENT))
    return results


def verify(records):
    assert {r["uid"] for r in records} == {41, 28} and len(records) == 2
    seen = set()
    for r in records:
        assert tuple(r["matched"]) == AGREEMENT
        for a, b in zip(r["original"], r["disabled"], strict=True):
            for k in ("caller", "callee", "line", "scope", "stmt", "slot", "exact", "seeded", "ports"):
                assert a[k] == b[k]
            key = r["uid"], a["stmt"]
            assert key not in seen
            seen.add(key)
            assert a["exact"] == 0 and a["seeded"] == 1 and a["ports"] > 0
            assert a["proof"]["allocation"] < -1 and a["proof"]["read"] < a["stmt"]
            assert a["caller"].rpartition(".")[0] == a["proof"]["owner"]
            assert b["proof"] is None
            assert tuple(a["native"]) == tuple(a["exported"]) == TAGS
            assert b["native"] == b["exported"] == ["HeuristicSeed"]
    assert len(seen) == 4


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--historical"]):
        raise SystemExit("Use --historical only in a populated M72 source tree")
    data = remeasure() if sys.argv[1:] else json.loads(PUBLIC.read_text())
    verify(data)
    if sys.argv[1:]:
        write(WORK / "receiver_provenance.json", data)
    print("4 / 4 have no exact self. Removing the fallback preserves each seeded call.")
