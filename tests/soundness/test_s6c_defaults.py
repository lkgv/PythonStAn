"""Real omitted and explicit None inputs, plus field deletion locality."""
import pytest

from tests.soundness.test_initialized_member import CACHED, ask, observed
from tests.soundness.test_property_call import run
from tests.soundness.test_s6c_positive import only

BASE = CACHED.replace("def __init__(self):", "def __init__(self, part=None):")
IF = BASE.replace("self._part = Speaker()", """if part is None:
            part = Speaker()
        self._part = part""")
OR = BASE.replace("self._part = Speaker()", "self._part = part or Speaker()")
TERNARY = OR.replace("part or", "part if part is not None else")


@pytest.mark.parametrize("src", [IF, OR, TERNARY])
@pytest.mark.parametrize("invocation", ["Cabinet()", "Cabinet(part=None)", "Cabinet(None)"])
def test_initialize_default_when_binding_proves_none(tmp_path, src, invocation):
    code = src.replace("Cabinet()", invocation)
    out, claim = only(code, tmp_path)
    assert out.pt_solver.contracts.owned[claim].write.open_dispatch


@pytest.mark.parametrize("code", [
    IF.replace("part=None", "part"),
    IF.replace("part=None", "part=object()"),
    IF.replace("part is None", "unknown"),
    IF.replace("part is None", "part is not None"),
    IF.replace("if part is None", "part = something\n        if part is None"),
    IF.replace("Speaker()", "Speaker(42)"),
    IF.replace("Cabinet()", "Cabinet(other)"),
    IF.replace("Cabinet()", "Cabinet(*args)"),
    IF.replace("Cabinet()", "Cabinet(part=other)"),
    OR.replace("part=None", "part={1: 2}"),
    TERNARY.replace("part if", "other if"),
    TERNARY.replace("part=None", "part=False"),
])
def test_conditional_store_needs_the_actual_argument(tmp_path, code):
    assert not observed(run(tmp_path, code, False, ask(code)))


DELETE = """
class Earlier: pass
class Later(Earlier):
    def remove(self):
        del self._part
"""


def test_independent_field_deletion(tmp_path):
    only(CACHED + DELETE, tmp_path)


@pytest.mark.parametrize("extra", [
    DELETE.replace("Later(Earlier)", "Later(Cabinet)"),
    DELETE + "Later.remove(Cabinet())\n",
    DELETE.replace("self._part", "other._part"),
    DELETE.replace("del self._part", "def escape(self): del self._part"),
    DELETE + "class Mixed(Later, Cabinet): pass\n",
])
def test_unproven_deletion_still_vetoes_the_field(tmp_path, extra):
    src = CACHED + extra
    assert not observed(run(tmp_path, src, False, ask(src)))
