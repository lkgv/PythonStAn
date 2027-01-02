"""A proof may depend on another method only through a real, immutable route."""
import pytest

from tests.soundness.test_initialized_member import CACHED, ask, observed
from tests.soundness.test_property_call import run
from tests.soundness.test_s6c_positive import INJECT, only

DISPATCH = CACHED.replace("        self.power = True\n", "").replace(
    "Cabinet().listen()", """
class Remote:
    def request(self):
        return Cabinet().listen()
Remote().request()""")
FACTORY = INJECT.replace("    def tune(self, channel):", """    def create(self):
        return Cabinet(self)
    def tune(self, channel):""").replace("Cabinet(Speaker()).listen()", "Speaker().create().listen()")
INHERIT = INJECT.replace("class Cabinet:", "class Base:").replace(
    "    @cached_property", "class Cabinet(Base):\n    @cached_property")


@pytest.mark.parametrize("src", [DISPATCH, FACTORY])
def test_two_grounded_methods_keep_both_routes(tmp_path, src):
    out, ident = only(src, tmp_path)
    s = out.pt_solver
    claim = s.contracts.owned[ident].write
    assert claim.open_dispatch and claim.prerequisites and claim.frame_current(s)
    uid, bit, site = claim.prerequisites[0]
    route = uid, site, bit
    assert route in s._frames.routes
    s._frames.routes.remove(route)
    assert not claim.frame_current(s)
    assert ident in s.contracts.expired(s)
    assert all(not s.contracts._live(s, ident, use) for use in claim.uses)
    # A live exact caller can re-create its route during the next worklist pass.
    s.solve_to_fixpoint()
    if ident in s.contracts.owned:
        assert route in s._frames.routes and claim.inputs_current(s)
        s.invalidate_certificate(ident)
    assert not observed(out)


@pytest.mark.parametrize("code", [
    DISPATCH.replace("Remote().request()", ""),
    FACTORY.replace("Speaker().create().listen()", ""),
    FACTORY.replace("return Cabinet(self)", "return Cabinet(unknown)"),
    FACTORY.replace("def create(self):", "def create(self):\n        self = unknown"),
    FACTORY.replace("Speaker().create()", "Speaker().create(1)"),
    INHERIT.replace("class Cabinet(Base):", "class Cabinet(Base):\n    def __init__(self, obj): pass"),
])
def test_no_support_from_missing_or_incompatible_intermediate_calls(tmp_path, code):
    assert not observed(run(tmp_path, code, False, ask(code)))


@pytest.mark.parametrize("src", [DISPATCH, FACTORY])
@pytest.mark.parametrize("mutation", ["external", "mixed", "unsupported", "caller"])
def test_any_ungrounded_prerequisite_withdraws_the_transfer(tmp_path, src, mutation):
    out, ident = only(src, tmp_path)
    s = out.pt_solver
    claim = s.contracts.owned[ident].write
    uid, bit, site = claim.prerequisites[0]
    assert bit == 1 and claim.frame_current(s)
    if mutation == "external":
        s._frames.external = frozenset((uid,))
    elif mutation == "mixed":
        s._frames.clean.add(uid)
    elif mutation == "unsupported":
        s._frames.supported.discard(uid)
    else:
        s._calls_by_stmt.pop(site)
    assert not claim.frame_current(s)
    assert ident in s.contracts.expired(s)
    assert all(not s.contracts._live(s, ident, u) for u in claim.uses)
    if mutation in {"mixed", "external"}:
        s.solve_to_fixpoint()
        assert not observed(out)


def test_an_inherited_constructor_can_transfer_a_real_argument(tmp_path):
    only(INHERIT, tmp_path)
