"""Coverage and rollback of verified, open constructor argument transfers."""
import pytest

from tests.soundness.test_initialized_member import ask, observed
from tests.soundness.test_property_call import run
from tests.soundness.test_s6c_positive import INJECT, only
from tests.soundness.test_s6c_routes import INHERIT

CHILD = INHERIT.replace("class Cabinet(Base):", """class Cabinet(Base):
    def __init__(self, given):
        Base.__init__(self, given)
""")
LAZY = INJECT.replace("self._part = part", "self._part = part or default")


@pytest.mark.parametrize("source", [
    CHILD, CHILD.replace("(self, given)\n\n", "(self, part=given)\n\n"),
    LAZY, LAZY.replace("part or default", "part if part is not None else fallback()"),
    LAZY.replace("part or default", "fallback() if part is None else part"),
    LAZY.replace("Cabinet(Speaker())", "Cabinet(part=Speaker())"),
])
def test_bound_value_can_be_the_source_of_a_normal_read(tmp_path, source):
    out, cid = only(source, tmp_path)
    s = out.pt_solver
    assert s.contracts.owned[cid].write.open_dispatch
    s.invalidate_certificate(cid)
    assert not observed(out)


@pytest.mark.parametrize("source", [
    CHILD.replace("(self, given)\n\n", "(self, other)\n\n"),
    CHILD.replace("Base.__init__(self, given)", "Base.__init__(other, given)"),
    CHILD.replace("Base.__init__(self, given)", "given = fake\n        Base.__init__(self, given)"),
    CHILD.replace("Base.__init__(self, given)", "Base.__init__(self, given, other)"),
    CHILD.replace("Base.__init__(self, given)", "Base.__init__(self, transform(given))"),
    LAZY.replace("class Speaker:", "class Speaker:\n    def __len__(self): return 0"),
    LAZY.replace("class Speaker:", "class Speaker:\n    def __bool__(self): return False"),
    LAZY.replace("part or default", "part if other else default"),
    LAZY.replace("part or default", "part if part is None else default"),
    LAZY.replace("part or default", "default or part"),
])
def test_impossible_or_unknown_argument_paths_do_not_verify(tmp_path, source):
    assert not observed(run(tmp_path, source, False, ask(source)))
