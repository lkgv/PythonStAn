"""Offline end-to-end check of self-rebinding dispatch in the native global analysis."""

import tempfile
from pathlib import Path

from pythonstan.tcb_core.ir_nodes import IRCallStmt
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

EXAMPLE = "def route(callback, value):\n    callback = callback.run\n    return callback(value)\n"


def verify(work):
    (work / "example.py").write_text(EXAMPLE)
    out = DemandDrivenOrchestrator().run_project(str(work), enable_local_refine=False)
    scopes = out.sym_index
    (call,) = [
        st
        for sid in scopes.scope_ids_in_project()
        for scope in [scopes.get_scope_unit(sid)]
        if scope.qualname == "example.route"
        for st in scope.stmts
        if isinstance(st, IRCallStmt)
    ]
    for build in (ids.make_call_target_slot_desc, ids.make_anchor_slot_desc):
        expected = build(call.stmt_id)
        (slot,) = [
            ids.SlotId(i)
            for i in range(out.intern.slot_count())
            if out.intern.get_slot(ids.SlotId(i)) == expected
        ]
        value = out.pt_solver.get_slot_val(slot)
        assert value.omega_open and not value.v_exact and not value.v_heur
    print("Self-rebinding dispatch terminated with the call target and result open")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    with tempfile.TemporaryDirectory() as directory:
        verify(Path(directory))
