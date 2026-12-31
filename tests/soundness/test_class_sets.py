"""Mutually dependent envelopes close only over authenticated constructor atoms."""
import pytest

from pythonstan.tcb_core.options import ContractKind as Kind, ContractQuery, FixpointPlan
from tests.soundness.test_verified_writeback import observed, owned, read, run


CODE = """class Base:
    pass
class A(Base):
    def act(self): return 17
class B(Base):
    def act(self): return 23
def make(flag):
    if flag: return A()
    return B()
def relay(flag):
    return make(flag)
x=make(opaque)
y=relay(opaque)
z=y.act()
"""
NAMES = ("example.A", "example.B")


def query(scope, members=NAMES):
    return ContractQuery("example." + scope, Kind.ENVELOPE, "return", members)


def checked(path, code=CODE, proposals=(query("make"), query("relay")), *, local=False):
    return run(path, code, FixpointPlan(queries=proposals), refine=local).pt_solver


@pytest.mark.parametrize("local", [True, False])
def test_joint_support_and_downstream_retraction(tmp_path, local):
    s = checked(tmp_path, local=local)
    assert s.contracts.counters["envelopes_checked"] >= 2
    assert len(owned(s, Kind.ENVELOPE.value)) == 2
    for name in ("x", "y"):
        assert read(s, name).is_closed_exact() and observed(s, read(s, name)) == set(NAMES)
    assert observed(s, read(s, "z")) == {"17", "23"}
    assert read(s, "z").is_closed_exact()
    for proof in tuple(owned(s, Kind.ENVELOPE.value)):
        s.invalidate_certificate(proof.ident)
    assert read(s, "x").omega_open and read(s, "y").omega_open


@pytest.mark.parametrize("arm", [
    (query("relay"),), (query("make", NAMES[:1]), query("relay")),
    (query("make", ("example.C",)), query("relay")),
    (query("make", NAMES + ("example.C",)), query("relay", NAMES + ("example.C",))),
    (query("make"), query("make", NAMES[:1]), query("relay")),
])
def test_mutually_assumed_sets_are_not_evidence(tmp_path, arm):
    s = checked(tmp_path, proposals=arm)
    assert not owned(s, Kind.ENVELOPE.value)


@pytest.mark.parametrize("before,after", [
    ("return B()", "return unknown()"),
    ("return B()", "pass"),
    ("return B()", "return A()"),
    ("return B()", "return make(flag)"),
    ("def make(flag):", "@opaque\ndef make(flag):"),
    ("class A(Base):", "class A(Base, metaclass=M):"),
    ("class B(Base):", "class B(Base):\n    def __new__(cls): return unknown"),
    ("x=make(opaque)", "A.__new__=other\nx=make(opaque)"),
    ("class Base:", "class Base(unknown):"),
    ("x=make(opaque)", "setattr(A, key, other)\nx=make(opaque)"),
])
def test_broken_entry_eliminates_dependents(tmp_path, before, after):
    s = checked(tmp_path, CODE.replace(before, after))
    assert not owned(s, Kind.ENVELOPE.value)


def test_malformed_invocation_is_not_given_a_normal_return(tmp_path):
    s = checked(tmp_path, CODE.split("x=make(")[0] + "x=make()\n")
    assert not owned(s, Kind.ENVELOPE.value)
