"""Verify synchronous replay, SCC deletion, and open dynamic effects."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from textwrap import dedent

import pytest
from tests.fixtures.contract_mocks import StubSymbolIndexView, StubTamperIndexView

from pythonstan.graph.cfg_model import ScopeId, SourceSpan, StmtId
from pythonstan.tcb_core.errors import TCBInvariantViolationError
from pythonstan.tcb_core.global_base.call_bind_processor import CallBindProcessor, OpenCallBinding
from pythonstan.tcb_core.global_base.constraint_builder import (
    ConservativeConstraintBuilder,
    ConstraintKind,
    InclusionConstraint,
)
from pythonstan.tcb_core.global_base.container_iter_processor import (
    SuspensionChannel,
    suspension_slot,
)
from pythonstan.tcb_core.global_base.incremental_solver import (
    ActiveEdge,
    CallSiteEvidence,
    DependencyFingerprint,
    EdgeKind,
    IncrementalPointsToSolver,
    compute_forward_cone_nodes,
)
from pythonstan.tcb_core.ir_nodes import (
    IRAssignConst,
    IRCallStmt,
    IRClassDef,
    IRCopyVar,
    IRImportStmt,
    IRLoadAttr,
    IRLoadSubscr,
    IRReturnStmt,
    IRScopeUnit,
    IRStmt,
    IRStoreAttr,
    IRStoreSubscr,
    LiteralKind,
    ParamSigSpec,
    ScopeKind,
)
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    AtomKind,
    CertId,
    OpenBoundaryPort,
    OpenPortKind,
    PortId,
    SessionInternTable,
    SlotDescriptor,
    SlotId,
    SlotKind,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, SessionOutput

FP = DependencyFingerprint((), frozenset(), 0)
SPAN = SourceSpan("app.py", 3, 0)
BOTTOM = ProductLatticeVal.bottom()


def _solver(
    intern: SessionInternTable,
    index: StubSymbolIndexView | None = None,
    tamper: StubTamperIndexView | None = None,
) -> IncrementalPointsToSolver:
    return IncrementalPointsToSolver(
        intern,
        ConstantQuotientNormalizer(intern),
        index or StubSymbolIndexView(),
        tamper or StubTamperIndexView(),
    )


def _atom(
    intern: SessionInternTable, name: str, kind: AtomKind = AtomKind.FUNCTION
) -> ProductLatticeVal:
    return ProductLatticeVal.from_exact_atom(intern.intern_atom(AtomDescriptor(kind, name)))


def test_late_edges_replay_all_components_synchronously() -> None:
    intern = SessionInternTable()
    solver = _solver(intern)
    src, dst, downstream = map(SlotId, range(3))
    exact = _atom(intern, "app.exact")
    heuristic = _atom(intern, "app.heuristic")
    port = intern.intern_port(OpenBoundaryPort(OpenPortKind.DYNAMIC_EVAL, StmtId(0)))
    value = ProductLatticeVal(
        exact.v_exact, heuristic.v_exact, ProductLatticeVal.from_open_port(port).omega_open
    )
    solver.add_base_fact(src, value)
    assert solver.solve_to_fixpoint() == 1
    solver.add_edge(src, dst, EdgeKind.BASE_INCLUSION)
    solver.add_edge(dst, downstream, EdgeKind.BASE_INCLUSION)
    solver.add_edge(src, dst, EdgeKind.BASE_INCLUSION)
    assert solver.get_slot_val(dst) == solver.get_slot_val(downstream) == value
    assert solver.incoming_producers(dst) == (src,)
    assert solver.solve_to_fixpoint() == 2


def test_certificate_removal_rederives_an_scc_equivalent_to_cold_solve() -> None:
    intern = SessionInternTable()
    old, ghost = _atom(intern, "app.old"), _atom(intern, "app.ghost")
    upstream, first, second, downstream = map(SlotId, range(4))
    atom_cert, edge_cert = CertId(1), CertId(2)
    solver = _solver(intern)
    cold = _solver(intern)
    for engine in (solver, cold):
        engine.add_base_fact(upstream, old)
        for origin, target in (
            (upstream, first),
            (first, second),
            (second, first),
            (second, downstream),
        ):
            engine.add_edge(origin, target, EdgeKind.BASE_INCLUSION)
    solver.add_base_fact(second, ghost, atom_cert)
    solver.add_edge(first, downstream, EdgeKind.VERIFIED_ADDITIVE, edge_cert)
    solver.solve_to_fixpoint()
    assert solver.get_slot_val(downstream).v_exact == old.v_exact.union(ghost.v_exact)

    solver.invalidate_certificate(atom_cert)
    solver.invalidate_certificate(edge_cert)
    solver.invalidate_certificate(CertId(99))
    cold.solve_to_fixpoint()
    assert all(
        solver.get_slot_val(slot) == cold.get_slot_val(slot) == old
        for slot in (first, second, downstream)
    )
    assert solver.incoming_producers(downstream) == (second,)
    out = {
        first: [ActiveEdge(first, second, EdgeKind.BASE_INCLUSION)],
        second: [
            ActiveEdge(second, first, EdgeKind.BASE_INCLUSION),
            ActiveEdge(second, downstream, EdgeKind.BASE_INCLUSION),
        ],
    }
    assert compute_forward_cone_nodes((second,), out) == (first, second, downstream)


def test_redirect_rejects_unproved_coverage_and_restores_late_coarse_edges() -> None:
    intern = SessionInternTable()
    solver = _solver(intern)
    coarse, verified, anchor, late, client = map(SlotId, range(5))
    broad, exact = _atom(intern, "broad"), _atom(intern, "exact")
    solver.add_base_fact(coarse, broad)
    solver.add_base_fact(verified, exact)
    solver.add_edge(coarse, anchor, EdgeKind.DEFAULT_COARSE_SUB)
    solver.add_edge(anchor, client, EdgeKind.BASE_INCLUSION)
    with pytest.raises(TCBInvariantViolationError, match="UNSAFE_ANCHOR_REDIRECT"):
        solver.redirect_producer_anchor(anchor, ScopeId(1), (), exact, CertId(1), FP, True, False)
    assert solver.redirect_producer_anchor(
        anchor, ScopeId(1), (verified,), exact, CertId(1), FP, True, True
    )
    assert solver.get_slot_val(client) == exact
    solver.add_base_fact(late, _atom(intern, "late"))
    solver.add_edge(late, anchor, EdgeKind.DEFAULT_COARSE_SUB)
    assert solver.get_slot_val(anchor) == exact
    solver.invalidate_certificate(CertId(1))
    assert solver.get_slot_val(client) == solver.get_slot_val(coarse).join(
        solver.get_slot_val(late), ConstantQuotientNormalizer(intern)
    )
    assert solver.incoming_producers(anchor) == (coarse, late)
    assert not solver.redirect_producer_anchor(
        anchor, ScopeId(1), (), exact, CertId(2), FP, True, True
    )


def _scope(sid: int, name: str, *stmts: IRStmt) -> IRScopeUnit:
    kind = ScopeKind.MODULE if sid == 0 else ScopeKind.FUNCTION
    sig = None if sid == 0 else ParamSigSpec(("arg",), (), None, ("extra",), None, ())
    return IRScopeUnit(
        ScopeId(sid),
        None,
        kind,
        name,
        "app",
        "app.py",
        sig,
        stmts,
        frozenset(),
        frozenset(),
        (),
        (),
    )


def test_loads_calls_and_environment_defaults_replay_conditional_values() -> None:
    intern = SessionInternTable()
    function = _scope(1, "app.C.method", IRReturnStmt(StmtId(30), SPAN, "arg"))
    module = _scope(
        0,
        "app",
        IRLoadAttr(StmtId(1), SPAN, "method", "obj", "method"),
        IRCallStmt(StmtId(2), SPAN, "result", "method", (), (("extra", "new"),)),
        IRAssignConst(StmtId(3), SPAN, "new", LiteralKind.STR, "data"),
        IRStoreAttr(StmtId(4), SPAN, "obj", "field", "new"),
        IRStoreSubscr(StmtId(5), SPAN, "obj", "dyn", "new"),
        IRLoadSubscr(StmtId(6), SPAN, "read", "obj", "dyn"),
        IRImportStmt(StmtId(7), SPAN, "getenv", "os", "getenv", 0),
        IRCallStmt(StmtId(8), SPAN, "config", "getenv", (("key", False), ("new", False)), ()),
        IRCallStmt(StmtId(9), SPAN, "missing", "unknown_callable", (), ()),
        IRCopyVar(StmtId(10), SPAN, "unknown_copy", "not_bound"),
    )
    method = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "app.C.method"))
    idx = StubSymbolIndexView(
        qualnames={"app.C.method": method},
        scope_units={unit.scope_id: unit for unit in (module, function)},
    )
    solver = _solver(intern, idx)
    norm = ConstantQuotientNormalizer(intern)
    outgoing = ConservativeConstraintBuilder().build_project_constraints(
        (module, function), idx, intern, norm
    )
    solver.load_constraints(outgoing)
    obj = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "object", class_qualname="app.C"))
    solver.add_base_fact(
        intern.intern_slot(SlotDescriptor(SlotKind.VAR, 0, "obj")),
        ProductLatticeVal.from_exact_atom(obj),
    )
    solver.solve_to_fixpoint()

    def query(name: str) -> ProductLatticeVal:
        return solver.get_slot_val(intern.intern_slot(SlotDescriptor(SlotKind.VAR, 0, name)))

    assert query("result").v_exact.contains(obj)
    assert query("read") == query("new")
    assert query("config").v_exact == query("new").v_exact
    assert {intern.get_port(PortId(port)).kind for port in query("config").omega_open} == {
        OpenPortKind.UNRESOLVED_CONFIG
    }
    assert not query("missing").omega_open.is_empty()
    assert solver.callers_of_scope(function.scope_id) == ((module.scope_id, StmtId(2)),)
    assert solver.is_all_callers_closed(module.scope_id)
    assert not solver.is_all_callers_closed(ScopeId(9))
    assert not solver.is_all_callers_closed(function.scope_id)
    assert {edge.callee_qualname for edge in solver.call_edges()} == {"app.C.method", "os.getenv"}


def test_late_tamper_invalidates_and_latches_dependent_certificate() -> None:
    intern = SessionInternTable()
    tamper = StubTamperIndexView(affected_modules=("app",))
    solver = _solver(intern, tamper=tamper)
    coarse, anchor, callback, mod, result = (
        intern.intern_slot(SlotDescriptor(SlotKind.VAR, 0, name))
        for name in ("coarse", "anchor", "callback", "mod", "result")
    )
    alternate, sealed = _atom(intern, "before"), _atom(intern, "after")
    solver.add_base_fact(coarse, alternate)
    solver.add_edge(coarse, anchor, EdgeKind.DEFAULT_COARSE_SUB)
    fp = DependencyFingerprint((), frozenset({"app"}), 0)
    assert solver.redirect_producer_anchor(
        anchor, ScopeId(0), (), sealed, CertId(1), fp, True, True
    )
    solver.add_base_fact(callback, _atom(intern, "builtins.setattr", AtomKind.BUILTIN_FUNC))
    solver.add_base_fact(mod, _atom(intern, "app", AtomKind.MODULE))
    solver.load_constraints(
        (
            InclusionConstraint(
                ConstraintKind.CALL,
                StmtId(90),
                ScopeId(0),
                callback,
                result,
                pos_arg_slots=((mod, False),),
            ),
            InclusionConstraint(ConstraintKind.COPY, StmtId(91), ScopeId(0), None, result),
            InclusionConstraint(ConstraintKind.BASE_FACT, StmtId(92), ScopeId(0), None, result),
        )
    )
    solver.solve_to_fixpoint()
    assert tamper.current_epoch() == 1
    assert solver.get_slot_val(anchor) == alternate
    assert not solver.redirect_producer_anchor(
        anchor, ScopeId(0), (), sealed, CertId(2), fp, True, True
    )


def test_local_construction_keeps_iterator_receiver_and_unknown_hook_result() -> None:
    intern = SessionInternTable()
    unit = _scope(
        0,
        "app",
        IRClassDef(StmtId(1), SPAN, "C", ScopeId(1), (), None),
        IRCallStmt(StmtId(2), SPAN, "created", "C", (), ()),
        IRCallStmt(StmtId(3), SPAN, "other", "C", (), ()),
        IRLoadAttr(StmtId(4), SPAN, "iter_method", "created", "__iter__"),
        IRCallStmt(StmtId(5), SPAN, "iterator", "iter_method", (), ()),
        IRLoadAttr(StmtId(6), SPAN, "next_method", "iterator", "__next__"),
        IRCallStmt(StmtId(7), SPAN, "item", "next_method", (), ()),
    )
    klass = replace(_scope(1, "app.C"), kind=ScopeKind.CLASS, param_sig=None)
    iterator = _scope(2, "app.C.__iter__", IRReturnStmt(StmtId(8), SPAN, "arg"))
    advance = _scope(
        3,
        "app.C.__next__",
        IRAssignConst(StmtId(9), SPAN, "one", LiteralKind.INT, 1),
        IRReturnStmt(StmtId(10), SPAN, "one"),
    )
    scopes = (unit, klass, iterator, advance)
    names = {
        scope.qualname: intern.intern_atom(AtomDescriptor(kind, scope.qualname))
        for scope, kind in (
            (klass, AtomKind.CLASS),
            (iterator, AtomKind.FUNCTION),
            (advance, AtomKind.FUNCTION),
        )
    }
    index = StubSymbolIndexView(qualnames=names, scope_units={s.scope_id: s for s in scopes})
    solver = _solver(intern, index)
    norm = ConstantQuotientNormalizer(intern)
    solver.load_constraints(
        ConservativeConstraintBuilder().build_project_constraints(scopes, index, intern, norm)
    )
    solver.solve_to_fixpoint()

    def value(name: str) -> ProductLatticeVal:
        slot = intern.intern_slot(SlotDescriptor(SlotKind.VAR, unit.scope_id, name))
        return solver.get_slot_val(slot)

    created, other = value("created"), value("other")
    for result, site in ((created, StmtId(2)), (other, StmtId(3))):
        assert len(result.v_exact) == 1
        descriptor = intern.get_atom(AtomId(next(iter(result.v_exact))))
        assert descriptor == AtomDescriptor(AtomKind.INSTANCE, "app.C", site, "app.C")
        assert result.omega_open and all(
            intern.get_port(PortId(port)).kind is OpenPortKind.EXT_OPEN_TOP
            for port in result.omega_open
        )
    assert created.v_exact != other.v_exact
    assert value("iterator").v_exact == created.v_exact
    assert {edge.callee_qualname for edge in solver.call_edges()} == {
        "app.C",
        "app.C.__iter__",
        "app.C.__next__",
    }
    assert {intern.get_atom(AtomId(atom)).const_val for atom in value("item").v_exact} == {1}


def _analyze_source(tmp_path: Path, source: str) -> SessionOutput:
    (tmp_path / "app.py").write_text(dedent(source), encoding="utf-8")
    return DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)


def _source_scope(output: SessionOutput, qualname: str) -> IRScopeUnit:
    index = output.sym_index
    return next(
        scope
        for scope_id in index.scope_ids_in_project()
        if (scope := index.get_scope_unit(scope_id)).qualname == qualname
    )


def _module_value(output: SessionOutput, name: str) -> ProductLatticeVal:
    module = _source_scope(output, "app")
    slot = output.intern.intern_slot(SlotDescriptor(SlotKind.VAR, module.scope_id, name))
    return output.pt_solver.get_slot_val(slot)


def test_partial_dispatch_uses_resolved_argument_chain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = """
        from functools import partial
        def _target(first, second, *, selected):
            return selected
        wrapped = partial(_target, 1, selected=2)
        answer = wrapped(3, selected=4)
    """
    output = _analyze_source(tmp_path, source)
    answer = _module_value(output, "answer")
    assert {output.intern.get_atom(AtomId(atom)).const_val for atom in answer.v_exact} == {4}
    monkeypatch.setattr(
        CallBindProcessor,
        "resolve_callable_target",
        lambda *args, **kwargs: OpenCallBinding("unproved_partial"),
    )
    failed = _analyze_source(tmp_path, source)
    answer = _module_value(failed, "answer")
    assert answer.omega_open and not answer.v_exact
    assert all(edge.callee_qualname != "app._target" for edge in failed.pt_solver.call_edges())


@pytest.mark.parametrize("expression, closed", [("(_returned,)", False), ("(1,)", True)])
def test_external_return_traverses_reachable_callback(
    tmp_path: Path, expression: str, closed: bool
) -> None:
    output = _analyze_source(
        tmp_path,
        f"""
        def _returned(): return None
        def expose(): return {expression}
        _returned()
        """,
    )
    scope = _source_scope(output, "app._returned")
    assert output.pt_solver.callers_of_scope(scope.scope_id)
    assert output.pt_solver.is_all_callers_closed(scope.scope_id) is closed


def test_generator_yield_is_read_from_its_suspension_channel(tmp_path: Path) -> None:
    output = _analyze_source(
        tmp_path, "def _emit(): yield 17\nstream = _emit()\nitem = next(stream)"
    )
    owner = AtomId(next(iter(_module_value(output, "stream").v_exact)))
    slot = output.intern.intern_slot(suspension_slot(owner, SuspensionChannel.YIELD))
    yielded = output.pt_solver.get_slot_val(slot)
    assert {output.intern.get_atom(AtomId(atom)).const_val for atom in yielded.v_exact} == {17}
    assert output.pt_solver.incoming_producers(slot)
    assert _module_value(output, "item").v_exact == yielded.v_exact
    assert _module_value(output, "item").omega_open


def test_caller_closure_uses_the_settled_site_accessor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = _analyze_source(tmp_path, "def _target(): return None\n_target()")
    scope = _source_scope(output, "app._target")
    assert output.pt_solver.is_all_callers_closed(scope.scope_id)
    monkeypatch.setattr(
        IncrementalPointsToSolver,
        "call_site_evidence",
        lambda self, scope, site: CallSiteEvidence(False, True),
    )
    assert not output.pt_solver.is_all_callers_closed(scope.scope_id)


@pytest.mark.parametrize(
    ("hazard", "defining", "resolved"),
    [("", "Parent", True), ("Child.__bases__ = (object,)", "Parent", False), ("", "Other", False)],
)
def test_static_super_carries_only_validated_c3_proxy(
    tmp_path: Path, hazard: str, defining: str, resolved: bool
) -> None:
    output = _analyze_source(
        tmp_path,
        f"""
        class Parent: pass
        class Child(Parent): pass
        class Other: pass
        {hazard}
        proxy = super({defining}, Child)
        """,
    )
    value = _module_value(output, "proxy")
    assert value.omega_open
    assert not value.v_exact
    kinds = {output.intern.get_atom(AtomId(atom)).kind for atom in value.v_heur}
    assert kinds == ({AtomKind.SUPER_PROXY} if resolved else set())
    assert {edge.callee_qualname for edge in output.pt_solver.call_edges()} == {"builtins.super"}
