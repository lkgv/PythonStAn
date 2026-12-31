"""Ordinary callable-instance transfers must be grounded, additive and revocable."""
from dataclasses import replace

import pytest

from pythonstan.tcb_core.options import ContractKind, ContractQuery, FixpointPlan
from tests.soundness.test_verified_dispatch import exact, report, solve

CASE = """class Checker:
    def __init__(self, flag=True):
        self.flag=flag
    def __call__(self, field):
        return self.flag

class Base:
    def __init__(self,msg):
        self.msg=msg
    def __call__(self, arg):
        return arg

class Validator(Base):
    def __init__(self, flag=True):
        super().__init__('msg')
        self.check=Checker(flag=flag)
    def __call__(self, arg):
        msg=self.msg
        if msg is None:
            msg=arg.gettext('failed')
        m=super().__call__(arg)
        if not self.check(m.group('word')):
            raise ValueError(msg)
        return m

def entry():
    v=Validator()
    return v('x')

entry()
"""
FIELD = ContractQuery("example.Validator.__call__", ContractKind.FIELD, "check", ("example.Checker",))
REQUEST = FixpointPlan(callable_support=True, queries=(FIELD,))
BASIC = FixpointPlan(callable_support=True)
ENUMERATE = FixpointPlan(callable_support=True, enumerate_callable_fields=True)
OUTER = ("example.entry", "example.Validator.__call__")
INNER = ("example.Validator.__call__", "example.Checker.__call__")


def calls(out):
    a, b, links = report(out)
    return {x[:2] for x in a}, {x[:2] for x in b}, links


@pytest.mark.parametrize("local", (False, True))
def test_two_independent_derivations(tmp_path, local):
    base, _, base_links = calls(solve(tmp_path, CASE, FixpointPlan(queries=(FIELD,)), local))
    static, _, static_links = calls(solve(tmp_path, CASE, BASIC, local))
    requested = calls(solve(tmp_path, CASE, REQUEST, local))
    enumerated = calls(solve(tmp_path, CASE, ENUMERATE, local))
    assert not base_links and OUTER not in base
    assert OUTER in static and INNER not in static
    assert len(static_links) == 1
    assert requested[:2] == enumerated[:2]
    for native, exported, links in (requested, enumerated):
        assert {OUTER, INNER} <= native & exported
        assert len(links) == 2


@pytest.mark.parametrize("local", (False, True))
@pytest.mark.parametrize("remove", ("InstanceInvocation", "RequestedFieldInvocation"))
def test_no_fact_and_real_invalidation(tmp_path, local, remove):
    out = solve(tmp_path, CASE, REQUEST, local)
    s = out.pt_solver
    owned = s.contracts.owned
    certs = {w.write.family: cert for cert, w in owned.items()}
    assert set(certs) == {"InstanceInvocation", "RequestedFieldInvocation"}
    for cert, owner in owned.items():
        w = owner.write
        assert w.use_only and not w.narrow
        assert not s._cert_index[cert].facts and not owner.removed
        assert not any(other == cert for _, other in s._base_facts.get(w.slot, ()))
        assert s._slot(w.slot).omega_open
        for use in w.uses:
            original = s._slot(use.anchor)
            bound = s.contracts.dispatch(s, use.anchor, original)
            assert original.v_exact.issubset(bound.v_exact)
            assert original.v_heur == bound.v_heur and original.omega_open == bound.omega_open
    s.invalidate_certificate(certs[remove])
    assert s.settled_publication()
    now = {e[:2] for e in exact(s.call_edges())}
    assert INNER not in now
    assert (OUTER in now) == (remove == "RequestedFieldInvocation")
    assert len(owned) == int(remove == "RequestedFieldInvocation")


def test_equal_strength_controls_and_wrong_hypotheses(tmp_path):
    bad = replace(FIELD, members=("example.Other",))
    for query in (bad, replace(FIELD, subject="other")):
        raw, _, links = calls(solve(tmp_path, CASE, replace(REQUEST, queries=(query,)), False))
        assert OUTER in raw and INNER not in raw
        assert len(links) == 1
    with pytest.raises(ValueError):
        FixpointPlan(enumerate_callable_fields=True)
    with pytest.raises(ValueError):
        FixpointPlan(callable_support="yes")


@pytest.mark.parametrize("a,b", [
    ("class Checker:", "class Checker:\n    def __getattribute__(self, key): return object()"),
    ("class Checker:", "class Checker:\n    def __new__(cls): return None"),
    ("(self, field):", "(self, field, missing):"),
    ("    def __call__(self, field):", "    @staticmethod\n    def __call__(self, field):"),
    ("    def __call__(self, field):", "    @decorator\n    def __call__(self, field):"),
    ("        self.check=Checker(flag=flag)", "        self.check=Checker()\n        self.check=Checker()"),
    ("entry()\n", "Checker.__call__ = replacement\nentry()\n"),
    ("entry()\n", "setattr(Checker, '__call__', replacement)\nentry()\n"),
    ("    return v('x')", "    v = unknown\n    return v('x')"),
    ("self.check(m.group('word'))", "self.check(*unknown)"),
])
def test_refuses_ambiguous_transfers(tmp_path, a, b):
    assert a in CASE
    out = solve(tmp_path, CASE.replace(a, b), REQUEST, False)
    assert all(w.write.family != "RequestedFieldInvocation" for w in out.pt_solver.contracts.owned.values())


def test_mixed_frame_is_not_glued_together(tmp_path):
    src = CASE.replace("def entry():", "def entry(x):").replace("entry()\n", "entry(1)\n")
    s = solve(tmp_path, src, REQUEST, False).pt_solver
    assert s._frames.stats()["mixed_frames"] >= 1
    assert not s.contracts.owned


@pytest.mark.parametrize("family", ("InstanceInvocation", "RequestedFieldInvocation"))
@pytest.mark.parametrize("where", ("anchor", "operand", "input"))
def test_late_evidence_withdraws_the_transfer(tmp_path, family, where):
    from pythonstan.graph.cfg_model import StmtId
    from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal

    s = solve(tmp_path, CASE, REQUEST, False).pt_solver
    cert, w = next((i, r.write) for i, r in s.contracts.owned.items() if r.write.family == family)
    use, = w.uses
    if where == "input":
        changed = w.inputs[0][0]
        added = s._open(StmtId(111))
    else:
        changed = getattr(use, where)
        added = ProductLatticeVal(v_heur=w.exact.v_exact)
    assert changed in dict(w.inputs)
    s.add_base_fact(changed, added)
    assert not list(s.contracts.supported_edges(s))
    s.solve_to_fixpoint()
    assert s.settled_publication() is not None and cert not in s.contracts.owned
    assert use.anchor not in s.contracts.by_call
    assert not s._slot(changed).is_closed_exact()
    now = {e[:2] for e in exact(s.call_edges())}
    assert INNER not in now
    assert (OUTER in now) == (family == "RequestedFieldInvocation")
