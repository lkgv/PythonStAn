"""Inspect pre-local routing from an independently run global projection.

Every reported menu is computed by the unmodified scheduler at its stated limit.
Larger menus are diagnostic only. Calling the scheduler does not execute a query.
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

from scripts.v31.matched import LIMIT, adapters, design, prepare
from scripts.v31.native import DEV, canonical, solve, write
from scripts.v31.native_report import DATA, fingerprint
from scripts.v31.receiver_trials import evidence

from pythonstan.tcb_core import ir_nodes as ir, orchestrator as core

DIRECTORY = DATA / "prelocal"
BUDGETS = (LIMIT, 400, 800)


def trace(query, symbols, at):
    name = canonical(symbols.get_scope_unit(query.scope_id).qualname)
    instr = at.get(query.stmt_id)
    line = instr.span.start_line if instr is not None else -1
    return (name, query.stmt_id, line, query.target_kind.value, query.obs_kind.value)


def snapshot(out):
    assert not out.syntax_residuals
    solver = out.pt_solver
    stamp = solver.settled_publication()
    assert stamp is not None
    sy = out.sym_index
    at = {st.stmt_id: st for i in sy.scope_ids_in_project() for st in sy.get_scope_unit(i).stmts}
    calls = [
        (canonical(sy.get_scope_unit(i).qualname), st.stmt_id, st.span.start_line)
        for i in sy.scope_ids_in_project()
        for st in sy.get_scope_unit(i).stmts
        if isinstance(st, ir.IRCallStmt)
    ]
    by_limit = {}
    for n in BUDGETS:
        q = core.backfill.prioritize_sealable_queries(
            sy, solver, out.intern, n, core.routing.collect_session_queries
        )
        assert len(q) <= n
        by_limit[str(n)] = [trace(x, sy, at) for x in q]
    assert stamp is solver.settled_publication()
    return calls, by_limit


def capture(uid, arm, folder):
    root = folder / str(uid)
    plan = prepare(uid, root)
    cfg, advisor, injector, rule = adapters(uid, root, arm, plan)
    cfg = replace(
        cfg,
        enable_local_refine=False,
        enable_backfill=False,
        enable_smt=False,
        max_refinement_queries=0,
    )
    raw, out, _, _ = solve(root, arm, (injector, None, advisor), cfg)
    assert raw["settled"] and not raw["exhausted"]
    raw.update(
        uid=uid,
        arm=arm,
        design=fingerprint(design()),
        accepted=injector.decisions,
        receiver=evidence(out, injector, rule),
    )
    raw["calls"], raw["menu"] = snapshot(out)
    return raw


def run(uid, arm, folder, dest):
    if uid not in DEV or arm not in ("H", "S2", "AO2"):
        raise ValueError("unsupported control")
    target = dest / arm / f"{uid}.json"
    if not target.is_file():
        raw = capture(uid, arm, folder)
        write(target, raw)
    row = json.loads(target.read_text())
    print(
        "prelocal",
        uid,
        arm,
        len(row["raw"]),
        len(row["edges"]),
        [len(row["menu"][str(k)]) for k in BUDGETS],
        flush=True,
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    for key in map(int, sys.argv[3:]):
        for label in ("H", "AO2", "S2"):
            run(key, label, Path(sys.argv[1]), Path(sys.argv[2]))
