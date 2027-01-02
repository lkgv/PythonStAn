"""Independent entry and argument flow for positive-only member dispatch."""
from dataclasses import replace

import pytest

from pythonstan.tcb_core.options import ContractKind as K, ContractQuery as Q
from tests.soundness.test_initialized_member import CACHED, ONE, observed
from tests.soundness.test_s2r_property import solve
from tests.soundness.test_s6c_positive import only, INJECT
from tests.soundness.test_property_call import TARGET, position, report

WRAP = INJECT.replace("Cabinet(Speaker()).listen()", """def wrap(item):
    return Cabinet(item)
wrap(Speaker()).listen()""")
MEMBER = """class Shelf:
    def wrap(self, item):
        return Cabinet(part=item)
Shelf().wrap(item=Speaker()).listen()"""
PRODUCER = INJECT.replace("Cabinet(Speaker()).listen()", MEMBER)
LOCAL = CACHED.split("    def listen")[0] + """
def play():
    receiver = Cabinet()
    return receiver.part.tune(3)
play()
"""
FORMAL = LOCAL.replace("play():\n    receiver = Cabinet()", "play(receiver):").replace(
    "\nplay()\n", "\nplay(Cabinet())\n")


@pytest.mark.parametrize("src", [WRAP, PRODUCER])
def test_constructor_argument_follows_a_grounded_call(tmp_path, src):
    out, cid = only(src, tmp_path)
    assert out.pt_solver.contracts.owned[cid].write.prerequisites


def trial(tmp_path, src):
    q = Q("example.play", K.PROPERTY, ".".join(map(str, position(src))), (TARGET,))
    out, _ = solve(tmp_path, src, plan=replace(ONE, queries=(q,)))
    return out


@pytest.mark.parametrize("source", [LOCAL, FORMAL])
def test_local_or_argument_instead_of_implicit_self(tmp_path, source):
    out = trial(tmp_path, source)
    raw, export, _ = report(out)
    assert ("example.play", TARGET, position(source)[0]) in raw & export
    (cid, _), = observed(out)
    assert out.pt_solver.contracts.owned[cid].write.open_dispatch
    out.pt_solver.invalidate_certificate(cid)
    assert not observed(out)


@pytest.mark.parametrize("source", [
    FORMAL.replace("play(Cabinet())", ""),
    FORMAL.replace("play(Cabinet())", "play(None)"),
    FORMAL.replace("play(Cabinet())", "play(alias=Cabinet())"),
    FORMAL.replace("play(Cabinet())", "play(*[Cabinet()])"),
    FORMAL.replace("play(Cabinet())", "play(Cabinet(), Cabinet())"),
    FORMAL.replace("receiver):", "receiver):\n    receiver = other"),
    LOCAL.replace("    return receiver", "    receiver = other\n    return receiver"),
])
def test_question_cannot_supply_missing_actuals(tmp_path, source):
    assert not observed(trial(tmp_path, source))


@pytest.mark.parametrize("src", [
    WRAP.replace("wrap(Speaker())", "wrap(unresolved)"),
    WRAP.replace("wrap(Speaker())", "wrap(Speaker(3))"),
    WRAP.replace("wrap(Speaker())", "wrap(**{'item': Speaker()})"),
    WRAP.replace("wrap(Speaker())", "wrap(alias=Speaker())"),
    WRAP.replace("def wrap(item):", "def wrap(item):\n    item = Speaker()\n    item = unknown"),
    PRODUCER.replace("item=Speaker()", "item=Speaker(3)"),
])
def test_opaque_or_invalid_wrappers_fail(tmp_path, src):
    out, _ = solve(tmp_path, src)
    assert not observed(out)
