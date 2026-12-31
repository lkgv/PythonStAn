"""An assertion cannot narrow a caller unless the normal branch dominates the return."""
import pytest

from pythonstan.tcb_core.options import ContractKind as K, ContractQuery as Q, FixpointPlan
from tests.soundness.test_verified_writeback import native, observed, owned, read, run


CODE = """class One:
    def act(self): return 41
class Two:
    def act(self): return 42
def make(c):
    if c: return One()
    return Two()
def check(x):
    if not isinstance(x,One): raise TypeError
    return x
def predicate(x):
    return isinstance(x,One)
def via(x):
    if predicate(x): return x
    raise TypeError
def require(x, sentinel):
    if x is sentinel: raise LookupError
    return x
def present(x):
    if x is None: raise LookupError
    return x
"""
ENVELOPE = Q("example.make", K.ENVELOPE, "return", ("example.One", "example.Two"))


def prove(path, call, helper, selection=("example.One",), *, body=CODE, local=False):
    q = Q("example." + helper, K.NORMAL, "x", selection)
    plan = FixpointPlan(queries=(q, ENVELOPE))
    return run(path, body + call + "\n", plan, refine=local).pt_solver


@pytest.mark.parametrize("helper", ["check", "via"])
@pytest.mark.parametrize("local", [False, True])
def test_two_rounds_from_a_closed_envelope_to_a_checked_guard(tmp_path, helper, local):
    s = prove(tmp_path, f"z={helper}(make(unknown)).act()", helper, local=local)
    assert owned(s, K.ENVELOPE.value) and owned(s, K.NORMAL.value)
    assert s.contracts.counters["batches"] >= 2
    assert {name for _, name, _ in native(s)} == {"example.One.act"}
    assert read(s, "z").is_closed_exact() and observed(s, read(s, "z")) == {"41"}
    s.invalidate_certificate(owned(s, K.ENVELOPE.value)[0].ident)
    assert not owned(s, K.NORMAL.value)
    assert read(s, "z").omega_open


@pytest.mark.parametrize("helper,args,member", [
    ("require", "Two(), None", "sentinel"), ("present", "Two()", "None"),
])
def test_identity_sentinel_needs_the_proved_actual(tmp_path, helper, args, member):
    s = prove(tmp_path, f"z={helper}({args}).act()", helper, (member,))
    assert owned(s, K.NORMAL.value)
    assert read(s, "z").is_closed_exact() and observed(s, read(s, "z")) == {"42"}


@pytest.mark.parametrize("helper,args,member", [
    ("require", "Two(), opaque", "sentinel"),
    ("require", "Two(), 'not_identity'", "sentinel"),
    ("require", "None, None", "sentinel"),
    ("check", "unknown", "example.One"),
    ("check", "Two()", "example.One"),
    ("check", "One()", "example.Two"),
    ("via", "One()", "example.Two"),
])
def test_cannot_synthesize_positive_support_or_false_silence(tmp_path, helper, args, member):
    s = prove(tmp_path, f"z={helper}({args})", helper, (member,))
    assert not owned(s, K.NORMAL.value)


@pytest.mark.parametrize("before,after", [
    ("if not isinstance(x,One)", "if isinstance(x,One)"),
    ("raise TypeError", "return Two()"),
    ("return x\ndef predicate", "return Two()\ndef predicate"),
    ("def check(x):", "isinstance=other\ndef check(x):"),
    ("def check(x):", "@decorator\ndef check(x):"),
    ("def check(x):", "def check(x):\n    leak(x)"),
    ("def check(x):", "def check(x):\n    x = Two()"),
])
def test_reject_mutated_validator(tmp_path, before, after):
    s = prove(tmp_path, "z=check(One())", "check", body=CODE.replace(before, after))
    assert not owned(s, K.NORMAL.value)
