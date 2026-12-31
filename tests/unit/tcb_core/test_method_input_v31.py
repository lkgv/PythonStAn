"""Incomplete method signatures must be refused before binding or injection."""

from __future__ import annotations

from dataclasses import replace

import pytest
from scripts.v31.replay_binding import analyze

from pythonstan.tcb_core.gates.bound_v31 import MethodAdmission, _first, request_method
from pythonstan.tcb_core.protocols import VerifiedSeedReceipt


@pytest.mark.parametrize(
    "reason", ["no-sig", "no-parent", "unqualified", "ambiguous", "unknown-owner"]
)
def test_method_requires_unambiguous_signed_body(tmp_path, reason):
    injector, out, _, _ = analyze(tmp_path, "seen")
    slot = injector.decisions[0][3]
    atom = out.sym_index.resolve_qualname("example.Writer.send")
    hint = request_method(VerifiedSeedReceipt(True, slot, atom, None), coarse=True)
    gate = MethodAdmission(out, (hint,))
    (fn,) = gate.functions["example.Writer.send"]
    assert gate._method(out.intern.get_slot(slot), atom) is not None
    if reason == "no-sig":
        gate.functions[fn.qualname] = [replace(fn, param_sig=None)]
        with pytest.raises(ValueError, match="signature"):
            _first(gate.functions[fn.qualname][0])
    elif reason == "no-parent":
        gate.functions[fn.qualname] = [replace(fn, parent_scope_id=None)]
    elif reason == "unqualified":
        gate.functions[fn.qualname] = [replace(fn, qualname="send")]
    elif reason == "ambiguous":
        gate.functions[fn.qualname].append(fn)
    elif reason == "unknown-owner":
        del gate.by_id[fn.parent_scope_id]
    before = out.pt_solver.settled_publication()
    assert gate.install(hint, atom) == 0
    assert [kind for kind, _ in gate.records] == ["IR or signature refused"]
    assert out.pt_solver.settled_publication() is before
