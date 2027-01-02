"""Existing native certificates must also withdraw when an interfering writer opens."""
from __future__ import annotations

import pytest
from tests.soundness.test_initialized_member import CACHED, ask, observed
from tests.soundness.test_property_call import run

INDEPENDENT = """class Unrelated:
    def __init__(self):
        self._part = 0

Unrelated()
"""


def test_library_only_placeholder_does_not_mask_a_new_project_source(tmp_path):
    src = CACHED + INDEPENDENT
    out = run(tmp_path, src, False, ask(src))
    solver = out.pt_solver
    (ident, _), = observed(out)
    unit = solver._by_name["example.Unrelated.__init__"]
    slot = solver._variable(unit, "self")
    assert slot in dict(solver.contracts.owned[ident].write.inputs)
    assert solver.get_slot_val(slot).omega_open
    solver.add_base_fact(slot, solver._open(501))
    solver.solve_to_fixpoint()
    assert solver.settled_publication() and ident not in solver.contracts.owned
    assert not observed(out)


@pytest.mark.parametrize("suffix", [
    "class Joint(Cabinet, Unrelated): pass",
    "Alias = Unrelated\nclass Joint(Cabinet, Alias): pass",
    "Unrelated.__init__(unknown)",
    "f = Unrelated.__init__\nf(Cabinet())",
    "Unrelated = replacement",
    "class Bad:\n    def write(self): self._part = 0\nBad.write(unknown)",
    "class Bad:\n    def write(self): self._part = 0\nBad.write(Cabinet())",
    "class Bad:\n    def write(self): setattr(self, '__class__', Cabinet)",
])
def test_synthetic_receiver_never_silences_real_competition(tmp_path, suffix):
    src = CACHED + INDEPENDENT + suffix + "\n"
    assert not observed(run(tmp_path, src, False, ask(src)))


def test_remote_interfering_store_vetoes_the_native_path(tmp_path):
    (tmp_path / "alter.py").write_text("def reset(o): setattr(o, '_part', 0)\n")
    assert not observed(run(tmp_path, CACHED, False, ask(CACHED)))
