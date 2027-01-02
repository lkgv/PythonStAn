"""Bound mutation hazards and positive-only local MRO prefixes."""
import pytest

from tests.soundness.test_initialized_member import CACHED, ask, observed
from tests.soundness.test_property_call import run
from tests.soundness.test_s6c_positive import only


@pytest.mark.parametrize("change", [
    "instance.__setattr__('tune', 'x')",
    "instance.__delattr__('tune')",
    "object.__setattr__(instance, 'tune', 'x')",
    "object.__delattr__(instance, 'tune')",
    "setattr(instance, 'tune', replacement)",
    "delattr(instance, 'tune')",
    "setattr(*hidden, 'wrong', 'x')",
    "instance.__setattr__(*hidden)",
    "other.__setattr__(instance, 'tune', 'x')",
])
def test_potential_interference_with_dispatch(tmp_path, change):
    code = CACHED + "\ndef mutate(instance, hidden):\n    " + change + "\n"
    assert not observed(run(tmp_path, code, False, ask(code)))


@pytest.mark.parametrize("change", [
    "instance.__setattr__('other', 'tune')",
    "object.__delattr__(instance, 'other')",
    "setattr(instance, 'other', 'tune')",
])
def test_ignore_only_an_unrelated_attribute(tmp_path, change):
    code = CACHED + "\ndef mutate(instance):\n    " + change + "\n"
    only(code, tmp_path)


@pytest.mark.parametrize("parents", ["Root, Missing", "Missing, Root", "Missing"])
def test_known_roots_and_external_mixin_leave_local_edge_open(tmp_path, parents):
    (tmp_path / "roots.py").write_text("from upstream import Component as Missing\n")
    src = "from roots import Missing\nclass Root: pass\n" + CACHED.replace(
        "class Speaker:", f"class Speaker({parents}):")
    out, cid = only(src, tmp_path)
    assert out.pt_solver.contracts.owned[cid].write.open_dispatch


@pytest.mark.parametrize("source", [
    "from upstream import Component as Missing\nMissing = mystery",
    "class Missing: pass\nMissing = fake",
    "from somewhere import *",
    "from roots import Missing",
    "from upstream import Component as Missing\ndef __getattr__(k): return opaque",
])
def test_do_not_treat_unresolved_local_definitions_as_external(tmp_path, source):
    (tmp_path / "roots.py").write_text(source + "\n")
    src = "from roots import Missing\n" + CACHED.replace("class Speaker:", "class Speaker(Missing):")
    assert not observed(run(tmp_path, src, False, ask(src)))
