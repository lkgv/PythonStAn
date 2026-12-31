"""Check the applicability of the intermediate decorator correction before solving."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import sys
from unittest.mock import patch

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver
from pythonstan.tcb_core.options import PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from scripts.v31.s3_panel import inputs
from scripts.v31.fp_domain import digest


class Ready(Exception):
    """Analysis deliberately stops at the completed constraint builder."""


def slots(solver):
    stages = solver._return_stages.stages
    for unit in solver._scopes.values():
        if unit.kind is not ir.ScopeKind.MODULE:
            continue
        for i, stmt in enumerate(unit.stmts):
            if not isinstance(stmt, ir.IRFuncDef) or len(stmt.decorator_vars) < 2:
                continue
            if i + 1 < len(unit.stmts):
                call = unit.stmts[i+1]
                yield call.stmt_id, unit.qualname, stmt.target_var, stages.get(call.stmt_id)


def paths(solver, constraints):
    calls = {c.stmt_id: c for c in constraints if c.pos_arg_slots}
    for stmt, unit, name, stage in slots(solver):
        reason = "shape"
        if stage:
            reason = "binding"
            item = calls.get(stmt)
            if item is not None and len(item.pos_arg_slots) == 1:
                slot, star = item.pos_arg_slots[0]
                if not star and solver._intern.get_slot(slot) == stage[0]:
                    reason = "candidate"
        yield (stmt, unit, name, reason)


def audit(root):
    data = []

    def capture(solver, constraints):
        data.extend(paths(solver, constraints))
        raise Ready

    opts = PointerAnalysisOptions(separate_decorator_returns=True)
    with patch.object(IncrementalPointsToSolver, "load_constraints", capture):
        try:
            DemandDrivenOrchestrator().run_project(str(root), enable_local_refine=False, pointer_opts=opts)
        except Ready:
            return data
    raise ValueError("Missing IR")


if __name__ == "__main__":
    base = Path(sys.argv[1])
    for project in map(int, sys.argv[2:]):
        for mode in ("full", "library"):
            rows = audit(inputs(base, project, mode))
            print(project, mode, digest(rows), dict(Counter(r[-1] for r in rows)),
                  [r[:3] for r in rows if r[-1] == "candidate"], flush=True)
