"""End-to-end V_E use checks on both sides of the publication boundary."""

from __future__ import annotations

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.options import ContractKind as K, ContractQuery as Q, FixpointPlan
from pythonstan.tcb_core.options import PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from tests.soundness import test_class_sets as cs
from tests.soundness import test_normal_return as nr
from tests.soundness import test_prefix_dispatch as pd
from tests.soundness import test_recent_objects as ro
from tests.soundness import test_verified_writeback as vw


def cases():
    normal = Q("example.check", K.NORMAL, "x", ("example.One",))
    plan = FixpointPlan(queries=(nr.ENVELOPE, normal))
    yield "normal", nr.CODE + "z=check(make(unknown)).act()\n", plan, {"One.act"}
    factory = FixpointPlan(queries=(cs.query("make"), cs.query("relay")))
    yield "polymorphic", cs.CODE, factory, {"A.act", "B.act"}
    inherited = cs.CODE.replace("    pass", "    def act(self): return 17").replace(
        "class A(Base):\n    def act(self): return 17", "class A(Base): pass",
    ).replace("class B(Base):\n    def act(self): return 23", "class B(Base): pass")
    yield "common", inherited, factory, {"Base.act"}
    yield "registry", ro.REGISTRY, ro.MAP, {"Two.act"}
    field = ro.REGISTRY.replace('self.data = {"a": One()}', "self.data = One()")
    field = field.replace("self.add()", "pass").replace("return self.data[name]", "return self.data")
    query = Q("example.Store.pick", K.FIELD, "data", ("example.One",))
    yield "fresh", field, FixpointPlan(queries=(query,)), {"One.act"}
    yield "structural", vw.PRODUCERS + vw.CALLS, FixpointPlan(), {"First.act", "Second.act"}


def programs():
    for label, src, plan, targets in cases():
        yield label, src, plan, targets
        yield (
            label + "_instance", src.replace(".act()", "()").replace("def act(", "def __call__("),
            plan, {t.replace(".act", ".__call__") for t in targets},
        )
    query = pd.query("C.run_one", subject="run_one")
    yield "literal", pd.BODY + "z=getattr(C(),'run_one')()\n", FixpointPlan(queries=(query,)), {"C.run_one"}
    query = pd.query("C.run_one", "C.run_two", scope="example.C.send")
    yield "bounded", pd.BODY + "z=C().send(unknown)\n", FixpointPlan(queries=(query,)), {
        "C.run_one", "C.run_two",
    }


def solve(path, src, plan, local):
    (path / "example.py").write_text(src)
    return DemandDrivenOrchestrator().run_project(
        str(path), enable_local_refine=local, enable_backfill=local, enable_smt=local,
        pointer_opts=PointerAnalysisOptions(fixpoint=plan), max_refinement_queries=200,
    )


def coordinates(edge):
    return (*canonical_call_pair(edge.caller_scope, edge.callee_qualname), edge.callsite_line)


def exact(rows):
    return {coordinates(e) for e in rows if e.provenance == "Exact"}


def report(out):
    s = out.pt_solver
    assert s.settled_publication() and not s._budget_exhausted
    indexed = set(s.call_edges_by_statement())
    raw = exact(s.call_edges())
    exported = exact(CallGraphClient().extract_call_graph(out, current=True))
    links = list(s.contracts.supported_edges(s))
    for cert, stmt, edge in links:
        assert cert in s.contracts.owned and (stmt, edge) in indexed
        assert edge.provenance == "Exact" and coordinates(edge) in raw & exported
    return raw, exported, links


ALL = tuple(programs())


@pytest.mark.parametrize("local", (True, False))
@pytest.mark.parametrize("label,src,plan,targets", ALL, ids=[x[0] for x in ALL])
def test_live_certificate_reaches_native_and_client(tmp_path, label, src, plan, targets, local):
    out = solve(tmp_path, src, plan, local)
    s = out.pt_solver
    _, _, links = report(out)
    assert {edge.callee_qualname for _, _, edge in links} == {"example." + t for t in targets}
    if label.endswith("_instance"):
        for _, _, edge in links:
            receiver = vw.read(s, "self", edge.callee_qualname)
            assert receiver.v_exact and not receiver.v_heur
        if label == "normal_instance":
            assert vw.observed(s, vw.read(s, "z")) == {"41"}
    if label == "bounded":
        assert vw.read(s, "z").omega_open
    for ident in {cert for cert, _, _ in links}:
        if ident in s.contracts.owned:
            s.invalidate_certificate(ident)
    assert s.settled_publication() and not list(s.contracts.supported_edges(s))
    if label.endswith("_instance"):
        assert not any(e.callee_qualname.endswith(".__call__") for e in s.call_edges())
    if label in {"bounded", "literal"}:
        assert not pd.labels(s)


CALLABLE = """class A:
    def act(self, n):
        return n
    __call__ = act
def create():
    return A()
holder = create()
alias = holder
z = alias(3)
"""
PLAN = FixpointPlan(queries=(cs.query("create", ("example.A",)),))


def test_verified_namespace_copy_binds_a_callable_alias(tmp_path):
    out = solve(tmp_path, CALLABLE, PLAN, False)
    s = out.pt_solver
    _, _, links = report(out)
    assert {edge.callee_qualname for _, _, edge in links} == {"example.A.act"}
    assert vw.observed(s, vw.read(s, "z")) == {"3"}
    assert vw.observed(s, vw.read(s, "self", "example.A.act")) == {"example.A"}


@pytest.mark.parametrize("before,after", [
    ("alias = holder", "alias = holder\nalias=opaque"),
    ("alias = holder", "alias = holder\nA.__call__ = opaque"),
    ("alias = holder", "alias = holder\nsetattr(A, '__call__', opaque)"),
    ("alias = holder", "expose(holder)\nalias = holder"),
    ("alias(3)", "alias()"),
    ("alias(3)", "alias(*unknown)"),
    ("def act", "@decorator\n    def act"),
    ("__call__ = act", "if condition: __call__ = act"),
    ("__call__ = act", "__call__ = act\n    __call__ = 3"),
    ("return A()", "return opaque()"),
])
def test_refuse_ambiguous_or_incompatible_implicit_dispatch(tmp_path, before, after):
    out = solve(tmp_path, CALLABLE.replace(before, after), PLAN, False)
    assert not list(out.pt_solver.contracts.supported_edges(out.pt_solver))
    assert not any(e.callee_qualname == "example.A.act" for e in out.pt_solver.call_edges())


CHAIN = """class Next:
    def consume(self): return 34
class A:
    def __call__(self, value):
        return Next()
def create():
    return A()
z = create()(7).consume()
"""


@pytest.mark.parametrize("local", (False, True))
def test_new_downstream_exact_pair_and_return_withdraw_together(tmp_path, local):
    downstream = ("example", "example.Next.consume", 8)
    native = ("example", "example.A.__call__", 8)
    before = solve(tmp_path, CHAIN, FixpointPlan(), local)
    baseline, exported, _ = report(before)
    assert native not in baseline and downstream not in baseline | exported
    out = solve(tmp_path, CHAIN, PLAN, local)
    s = out.pt_solver
    raw, client, links = report(out)
    assert {native, downstream} <= raw & client
    assert vw.observed(s, vw.read(s, "z")) == {"34"}
    ident, _, _ = links[0]
    s.invalidate_certificate(ident)
    assert s.settled_publication() and not s.contracts.by_call
    assert not {native, downstream} & exact(s.call_edges())
    assert not vw.observed(s, vw.read(s, "z"))


def test_late_input_invalidates_live_dispatch(tmp_path):
    from pythonstan.graph.cfg_model import StmtId

    out = solve(tmp_path, CHAIN, PLAN, False)
    s = out.pt_solver
    _, _, links = report(out)
    ident, _, _ = links[0]
    owner = s.contracts.owned[ident]
    source = owner.write.inputs[0][0]
    s.add_base_fact(source, s._open(StmtId(100)))
    assert not list(s.contracts.supported_edges(s))
    s.solve_to_fixpoint()
    assert s.settled_publication()
    assert ident not in s.contracts.owned and not s.contracts.by_call
    assert not any(e.callee_qualname.endswith(".consume") for e in s.call_edges())
