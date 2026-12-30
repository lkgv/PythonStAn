"""Re-run the static baseline with per-anchor protection and matched state audits."""

import json
import sys
from dataclasses import asdict

from scripts.v31.native import ART, ROOT, audit, canonical, dyn, pairs, solve, write
from scripts.v31.native_arms import setup
from scripts.v31.reach import audited

from pythonstan.tcb_core.ir_nodes import IRCallStmt
from pythonstan.tcb_core.lattice.intern_table import SlotId, SlotKind


def anchors(out):
    pt = out.pt_solver
    it = pt._intern
    sym = out.sym_index
    stmts = {
        s.stmt_id: (sc, s)
        for i in sym.scope_ids_in_project()
        for sc in (sym.get_scope_unit(i),)
        for s in sc.stmts
        if isinstance(s, IRCallStmt)
    }
    result = []
    for i in range(it.slot_count()):
        slot = SlotId(i)
        d = it.get_slot(slot)
        if d.kind != SlotKind.CALL_TARGET_ANCHOR or d.version_tag or d.owner_id not in stmts:
            continue
        scope, stmt = stmts[d.owner_id]
        span = stmt.span
        v = pt.get_slot_val(slot)
        result.append(
            dict(
                scope=canonical(scope.qualname),
                line=span.start_line,
                col=span.start_col,
                endline=span.end_line,
                endcol=span.end_col,
                exact=not v.v_exact.is_empty(),
                open=not v.omega_open.is_empty(),
                protected=v.is_closed_exact() and not v.v_exact.is_empty(),
                heuristic=v.relies_on_heuristic(),
            )
        )
    return result


def run(case):
    with dyn.isolated_case_workspace(case) as root:
        cfg, advisor, injector, unary = setup(None, "H", root, 200)
        raw, out, edges, types = solve(root, "H", (injector, None, advisor), cfg)
        raw["anchors"] = anchors(out)
        raw["partition"] = dict(advisor.counts)
        raw["seeds"] = dict(injector.stats)
        raw["unary"] = unary
        raw["score"] = asdict(dyn.score_callgraph_predictions(case, pairs(raw["edges"])))
        audit(raw, out, edges, types, case.sidecar_ground_truth, case.case_id, None, None, None)
        executed = {v for _, v in pairs(case.exact_call_edges)}
        inactive = {v for _, v in pairs(case.decoy_edges)} - executed
        roots = frozenset((case.entry_module, case.entry_module + "." + case.entry_func))
        raw["safety"] = audited(out, edges, roots, executed, frozenset(executed | inactive))
        write(ART / f"stage3/micro/H/{case.case_id}.json", raw)
    return raw


def main():
    original = json.loads((ROOT / "artifacts/v3/static_controls.json").read_text())["details"]["H"]
    changed = []
    for c in dyn.discover_pydysem_cases():
        if sys.argv[1:] and not any(c.case_id.startswith(k) for k in sys.argv[1:]):
            continue
        r = run(c)
        if pairs(r["edges"]) != pairs(original[c.case_id]["edges"]):
            changed.append(c.case_id)
        print(
            c.case_id,
            len(r["anchors"]),
            r["safety"]["after"]["false_silences"],
            r["inclusion"]["normal_exit_dead_violations"],
            flush=True,
        )
    print("Different graphs", changed)


if __name__ == "__main__":
    main()
