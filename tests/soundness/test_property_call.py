"""A live receiver on a C3 property path can support one native target."""
from __future__ import annotations

import ast

import pytest

from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import ContractKind as K, ContractQuery as Q, FixpointPlan
from tests.soundness.test_verified_dispatch import report, solve


SOURCE = """import abc
import six
class Speaker(object):
    def tune(self, channel):
        return channel

@six.add_metaclass(abc.ABCMeta)
class Radio(object):
    def __init__(self):
        self._part = Speaker()
    @property
    def part(self):
        return self._part

class Blank(object):
    pass

class Cabinet(Blank, Radio):
    def __init__(self):
        self.power = True
        Radio.__init__(self)
    def listen(self):
        self.power = True
        return self.part.tune(5)

Cabinet().listen()
"""
RELAY = """    def __setattr__(self, key, val):
        if key == 'part' or key == 'height':
            return True
        return False
"""
FORWARD = """    def __setattr__(self, key, val):
        if not Radio.__setattr__(self, key, val):
            object.__setattr__(self, key, val)
"""
HOST = "example.Cabinet.listen"
TARGET = "example.Speaker.tune"


def relay():
    return SOURCE.replace("    @property", RELAY + "    @property").replace(
        "    def listen", FORWARD + "    def listen"
    )


def position(src):
    call, = [n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute) and n.func.attr == "tune"]
    return (call.lineno, call.col_offset, call.end_lineno, call.end_col_offset)


def run(root, src=SOURCE, local=False, plan=None):
    (root / "unrelated.py").write_text("from another_package import *\n")
    if plan is None:
        plan = FixpointPlan(enumerate_property_calls=True)
    out = solve(root, src, plan, local)
    assert out.pt_solver.settled_publication()
    return out


def live(s):
    return [(c, o.write) for c, o in s.contracts.owned.items()
            if o.write.family.endswith("PropertyInvocation")]


@pytest.mark.parametrize("local", (False, True))
@pytest.mark.parametrize("mode", ("request", "search"))
@pytest.mark.parametrize("src", (SOURCE, relay()))
def test_dependent_dispatch_and_withdrawal(tmp_path, local, mode, src):
    line, *rest = position(src)
    expected = (HOST, TARGET, line)
    before = run(tmp_path, src, local, FixpointPlan())
    raw, client, _ = report(before)
    assert expected not in raw | client
    subject = ".".join(map(str, (line, *rest)))
    policy = None
    if mode == "request":
        policy = FixpointPlan(queries=(Q(HOST, K.PROPERTY, subject, (TARGET,)),))
    out = run(tmp_path, src, local, policy)
    raw, client, links = report(out)
    assert expected in raw & client
    s = out.pt_solver
    (cert, w), = live(s)
    assert w.family == ("Requested" if policy else "Enumerated") + "PropertyInvocation"
    assert len(links) == 1 and links[0][0] == cert
    assert not w.narrow and w.inputs_current(s)
    use, = w.uses
    assert not use.implicit and use.site == links[0][1]
    assert s._slot(w.slot).omega_open and s._slot(use.operand).v_exact.contains(use.source)
    assert s._intern.get_atom(use.target).receiver_atom == use.source
    assert all(not v.v_heur for _, v in w.inputs)
    s.invalidate_certificate(cert)
    assert s.settled_publication() and not live(s)
    raw, client, _ = report(out)
    assert expected not in raw | client


@pytest.mark.parametrize("kind", (
    ids.SlotKind.FIELD_CONST, ids.SlotKind.PARAM, ids.SlotKind.CALL_TARGET_ANCHOR,
    ids.SlotKind.PRODUCER_ANCHOR, ids.SlotKind.TUPLE_IDX,
))
def test_dependency_change(tmp_path, kind):
    out = run(tmp_path)
    s = out.pt_solver
    (_, w), = live(s)
    slot = next(k for k, v in w.inputs if s._intern.get_slot(k).kind is kind)
    foreign = s._intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, "other.Source"))
    s.add_base_fact(slot, Value(v_heur=Value.from_exact_atom(foreign).v_exact))
    s.solve_to_fixpoint()
    assert s.settled_publication() and not live(s)
    assert not list(s.contracts.supported_edges(s))


@pytest.mark.parametrize("host,key,targets", [
    (HOST, "24.15.24.32", ("unrelated.Speaker.tune",)),
    (HOST, "25.15.25.32", (TARGET,)),
    (HOST, "24.15.24.32", (TARGET, "unrelated.Speaker.tune")),
    (HOST, "24.15.24.32", ()),
    ("example.Speaker.tune", "24.15.24.32", (TARGET,)),
])
def test_reject_misrouted(tmp_path, host, key, targets):
    policy = FixpointPlan(queries=(Q(host, K.PROPERTY, key, targets),))
    assert not live(run(tmp_path, plan=policy).pt_solver)


@pytest.mark.parametrize("src", [
    SOURCE.replace("Cabinet().listen()", ""),
    SOURCE.replace("object):", "object):\n    __slots__ = ()", 1),
    SOURCE.replace("Blank(object)", "Blank(External)"),
    SOURCE.replace("class Blank", "object = Something\nclass Blank"),
    SOURCE.replace("def listen(self):\n        self.power = True", "def listen(self):"),
    SOURCE.replace("@property", "@custom"),
    SOURCE.replace("return self._part", "return self._other"),
    SOURCE.replace("return self._part", "return transform(self._part)"),
    SOURCE.replace("return self._part", "self.check()\n        return self._part"),
    SOURCE.replace("def tune(self, channel)", "def tune(self, channel, more)"),
    SOURCE.replace("Radio.__init__(self)", "Radio.__init__(other)"),
    SOURCE.replace("Radio.__init__(self)", "pass"),
    SOURCE.replace("abc.ABCMeta", "abc.Other"),
    SOURCE.replace("self._part = Speaker()", "if ok:\n            self._part = Speaker()"),
    SOURCE.replace("self._part = Speaker()", "self._part = Speaker()\n        self._part = Speaker()"),
    SOURCE.replace("self.part.tune(5)", "self.part.tune(*args)"),
    SOURCE + "Speaker.tune = lambda s, x: 1\n",
    SOURCE + "setattr(Speaker, 'tune', something)\n",
    SOURCE + "save = Speaker\nsetattr(save, 'tune', another)\n",
    SOURCE + "Radio.part = something\n",
    SOURCE + "spare._part = alternate\n",
    SOURCE + "import builtins\nbuiltins.object = blank\n",
    SOURCE + "def alter():\n    global object\n    object = another\n",
    SOURCE + "def alter(arg):\n    arg.__dict__['tune'] = something\n",
    SOURCE + "def alter(arg):\n    object.__setattr__(arg, 'tune', something)\n",
    SOURCE + "vars(Speaker)['tune'] = replacement\n",
    SOURCE + "Radio = other\n",
    SOURCE + "class F(Speaker):\n    pass\nSpeaker.tune = F\n",
    SOURCE + "six.add_metaclass = fake\n",
    SOURCE + "abc.ABCMeta = type\n",
    SOURCE + "Cabinet.__bases__ = (Radio,)\n",
    SOURCE + "Cabinet.__getattribute__ = custom\n",
    relay().replace("key == 'part'", "key == '_part'"),
    relay().replace("return False", "return True"),
    relay().replace("object.__setattr__", "other.__setattr__"),
    relay().replace("object.__setattr__(self, key, val)", "object.__setattr__(self, key, 5)"),
])
def test_decline_other_shapes(tmp_path, src):
    assert not live(run(tmp_path, src).pt_solver)


def test_plan_is_boolean():
    with pytest.raises(ValueError):
        FixpointPlan(enumerate_property_calls=1)
