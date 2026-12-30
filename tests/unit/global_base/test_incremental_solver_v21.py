"""Verify solved call-target anchors, conservative caller evidence and typed query routing."""

from __future__ import annotations

import ast
import sys
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from itertools import pairwise
from pathlib import Path
from textwrap import dedent
from types import BuiltinMethodType, FrameType
from unittest.mock import patch

import pytest
from tests.fixtures.contract_mocks import StubSymbolIndexView, StubTamperIndexView

from pythonstan.frontend.entry_discovery import discover_entry_roots
from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder, build_three_channel_cfg
from pythonstan.frontend.symbol_index import ProjectSymbolIndex
from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.global_base.constraint_builder import (
    ConservativeConstraintBuilder,
    ConstraintKind,
    InclusionConstraint,
    emit_entry_root_constraints,
)
from pythonstan.tcb_core.global_base.context_selector import ContextSelector
from pythonstan.tcb_core.global_base.fast_path import (
    FastPathRouter,
    QueryObsKind,
    QuerySpec,
    QueryTargetKind,
    collect_prioritized_queries,
    collect_prioritized_seed_sites,
    collect_session_queries,
)
from pythonstan.tcb_core.global_base.incremental_solver import (
    CallSiteEvidence,
    DependencyFingerprint,
    EdgeKind,
    IncrementalPointsToSolver,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal as Value,
)
from pythonstan.tcb_core.options import (
    ContainerSensitivityMode,
    EntryPointDiscoveryMode,
    KeywordContextMode,
    PointerAnalysisOptions,
    WorklistSchedulePolicy,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, SessionOutput
from pythonstan.tcb_core.protocols import RawCallEdgeDTO


@dataclass(frozen=True)
class _Run:
    solver: IncrementalPointsToSolver
    index: ProjectSymbolIndex
    intern: ids.SessionInternTable
    module: ir.IRScopeUnit

    def site(self, name: str) -> ir.IRCallStmt:
        return next(
            stmt
            for stmt in self.module.stmts
            if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == name
        )

    def anchor(self, stmt: ir.IRCallStmt) -> ids.SlotId:
        return self.intern.intern_slot(ids.make_call_target_slot_desc(stmt.stmt_id))

    def atom_names(self, value: Value) -> set[str]:
        return {self.intern.get_atom(ids.AtomId(atom)).qualname for atom in value.all_known_atoms()}


def _project_container_source(
    tmp_path: Path,
    source: str,
    options: PointerAnalysisOptions | None = None,
) -> SessionOutput:
    (tmp_path / "sample.py").write_text(dedent(source), encoding="utf-8")
    return DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, pointer_opts=options or PointerAnalysisOptions()
    )


def test_settled_publication_retires_even_for_equal_owned_evidence(tmp_path: Path) -> None:
    output = _project_container_source(tmp_path, "def identity(x): return x\nresult = identity(17)")
    solver, intern = output.pt_solver, output.intern
    (factory,) = (
        unit
        for sid in output.sym_index.scope_ids_in_project()
        if (unit := output.sym_index.get_scope_unit(sid)).qualname == "sample.identity"
    )
    target = intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.RET, factory.scope_id, "return"))
    (source,) = solver.incoming_producers(target)
    value = solver.get_slot_val(target)
    assert value.v_exact and solver.get_slot_val(source) == value
    old = solver.settled_publication()
    assert old is not None and solver.settled_publication() is old
    cert = intern.alloc_cert_id()
    solver.add_edge(source, target, EdgeKind.BASE_INCLUSION, cert)
    assert solver.incoming_producers(target) == (source,)
    assert solver.settled_publication() is None
    assert solver.solve_to_fixpoint() == 0
    owned = solver.settled_publication()
    assert owned is not None and owned is not old
    solver.add_edge(source, target, EdgeKind.BASE_INCLUSION, cert)
    assert solver.settled_publication() is owned
    solver.invalidate_certificate(cert)
    restored = solver.settled_publication()
    assert restored is not None and restored is not owned and restored is not old
    assert solver.get_slot_val(target) == value
    solver.add_base_fact(target, value, intern.alloc_cert_id())
    assert solver.get_slot_val(target) == value and solver.settled_publication() is None
    assert solver.solve_to_fixpoint() == 0
    assert solver.settled_publication() is not None


def test_tamper_invalidates_the_publication_until_stale_redirects_are_withdrawn(
    tmp_path: Path,
) -> None:
    path = tmp_path / "example.py"
    path.write_text("data={0:'other',1:17}\nkey=0\nif True:\n    key=1\nprobe=data[key]\n")
    output = DemandDrivenOrchestrator().run_project(str(tmp_path))
    solver, intern, tamper = output.pt_solver, output.intern, output.tamper_indexer
    (record,) = output.backfill_records
    stamp = solver.settled_publication()
    assert stamp is not None
    (redirect,) = solver.active_anchor_redirects()
    assert (redirect.cert_id, redirect.anchor) == (record.cert_id, record.target_slot)
    value = solver.get_slot_val(record.target_slot)
    assert value.is_closed_exact() and value.v_exact
    site = StmtId(intern.get_slot(record.target_slot).owner_id)
    host = output.sym_index.scope_ids_in_project()[0]
    future = replace(record.dep_fingerprint, tamper_epoch=tamper.current_epoch() + 1)
    assert not solver.redirect_producer_anchor(
        record.target_slot, host, (), value, intern.alloc_cert_id(), future, True, True
    )
    assert solver.settled_publication() is stamp
    module = ids.AtomDescriptor(ids.AtomKind.MODULE, "example")
    assert tamper.notify_points_to_delta(site, True, False, (module,)) == ("example",)
    assert solver.settled_publication() is None
    assert solver.active_anchor_redirects() == (redirect,)
    solver.solve_to_fixpoint()
    assert solver.settled_publication() is None
    solver.invalidate_certificate(record.cert_id)
    assert not solver.active_anchor_redirects()
    restored = solver.settled_publication()
    assert restored is not None and restored is not stamp
    assert solver.get_slot_val(record.target_slot).omega_open


def test_routing_attaches_a_live_settlement_without_changing_query_equality(tmp_path: Path) -> None:
    output = _project_container_source(tmp_path, "data={0:'other',1:17}\nprobe=data[missing]\n")
    solver = output.pt_solver
    inputs = output.sym_index, solver, output.intern
    queries = collect_session_queries(*inputs, 20)
    stamp = solver.settled_publication()
    assert (
        queries and stamp is not None and all(query.routing_revision is stamp for query in queries)
    )
    solver.load_constraints(())
    pending = collect_session_queries(*inputs, 20)
    assert pending == queries and all(query.routing_revision is None for query in pending)


def _slot_value(run: SessionOutput, scope: str, kind: ids.SlotKind, name: str) -> Value:
    symbols = run.sym_index
    owner = next(
        sid
        for sid in symbols.scope_ids_in_project()
        if symbols.get_scope_unit(sid).qualname == scope
    )
    return run.pt_solver.get_slot_val(run.intern.intern_slot(ids.SlotDescriptor(kind, owner, name)))


def _tuple_literals(run: SessionOutput, value: Value) -> set[object]:
    return {run.intern.get_atom(ids.AtomId(atom)).const_val for atom in value.v_exact}


_POST_SUITE_PROPERTY = """class Service:
    def get(self):
        return 17

Service.view = property(Service.get)
first = Service()
second = Service()
one = first.view
two = second.view
"""


@pytest.mark.parametrize("same_line", (False, True))
def test_post_suite_property_binds_both_actual_instances_and_keeps_residual_open(
    tmp_path: Path,
    same_line: bool,
) -> None:
    source = _POST_SUITE_PROPERTY
    if same_line:
        source = source.replace(
            "one = first.view\ntwo = second.view", "one = first.view; two = second.view"
        )
    native: dict[str, object] = {}
    exec(compile(source, "<authored property>", "exec"), native)
    assert native["one"] == native["two"] == 17 and native["first"] is not native["second"]
    analyzed = _project_container_source(tmp_path, source)
    owners = [
        _slot_value(analyzed, "sample", ids.SlotKind.VAR, name) for name in ("first", "second")
    ]
    (first,), (second,) = (tuple(owner.v_exact) for owner in owners)
    assert first != second
    self_value = _slot_value(analyzed, "sample.Service.get", ids.SlotKind.PARAM, "self")
    assert self_value.v_exact.contains(first) and self_value.v_exact.contains(second)
    (module,) = (
        scope
        for sid in analyzed.sym_index.scope_ids_in_project()
        if (scope := analyzed.sym_index.get_scope_unit(sid)).qualname == "sample"
    )
    reads = {
        stmt.stmt_id: stmt.span.start_line
        for stmt in module.stmts
        if isinstance(stmt, ir.IRLoadAttr) and stmt.attr_name == "view"
    }
    solver = analyzed.pt_solver
    assert isinstance(solver, IncrementalPointsToSolver)
    getter_edges = {
        site: edge
        for site, edge in solver.call_edges_by_statement()
        if edge.callee_qualname == "sample.Service.get"
    }
    assert len(getter_edges) == 2 and getter_edges.keys() == reads.keys()
    for site, edge in getter_edges.items():
        assert (edge.caller_module, edge.caller_scope, edge.callsite_line, edge.provenance) == (
            "sample",
            "sample",
            reads[site],
            "Exact",
        )
        assert solver.call_site_evidence(module.scope_id, site) == CallSiteEvidence(False, True)
    assert len({edge for edge in solver.call_edges() if edge in getter_edges.values()}) == (
        1 if same_line else 2
    )
    for name in ("one", "two"):
        value = _slot_value(analyzed, "sample", ids.SlotKind.VAR, name)
        assert _tuple_literals(analyzed, value) == {17} and value.omega_open


def test_post_suite_property_rejects_return_fact_from_throwing_getter(tmp_path: Path) -> None:
    source = _POST_SUITE_PROPERTY.replace(
        "        return 17",
        "        if self is self:\n            raise ValueError('getter')\n        return 17",
    )
    with pytest.raises(ValueError, match="getter"):
        exec(compile(source, "<authored throwing property>", "exec"), {})
    analyzed = _project_container_source(tmp_path, source)
    assert not any(
        e.callee_qualname == "sample.Service.get" for e in analyzed.pt_solver.call_edges()
    )
    raw = _slot_value(analyzed, "sample.Service.get", ids.SlotKind.RET, "return")
    assert _tuple_literals(analyzed, raw) == {17}
    for name in ("one", "two"):
        value = _slot_value(analyzed, "sample", ids.SlotKind.VAR, name)
        assert not value.v_exact and value.omega_open
    owners = [
        _slot_value(analyzed, "sample", ids.SlotKind.VAR, name).v_exact
        for name in ("first", "second")
    ]
    bound = _slot_value(analyzed, "sample.Service.get", ids.SlotKind.PARAM, "self")
    assert all(bound.v_exact.intersection(owner).is_empty() for owner in owners)


@pytest.mark.parametrize(
    ("source", "native_result"),
    [
        (
            _POST_SUITE_PROPERTY.replace(
                "first = Service()",
                "Service.view = 23\nfirst = Service()",
            ),
            23,
        ),
        ("def property(function):\n    return 31\n" + _POST_SUITE_PROPERTY, 31),
    ],
)
def test_post_suite_property_respects_other_write_or_builtin_shadow(
    tmp_path: Path,
    source: str,
    native_result: int,
) -> None:
    native: dict[str, object] = {}
    exec(compile(source, "<authored shadowed property>", "exec"), native)
    assert native["one"] == native["two"] == native_result
    analyzed = _project_container_source(tmp_path, source)
    assert not any(
        e.callee_qualname == "sample.Service.get" for e in analyzed.pt_solver.call_edges()
    )
    for name in ("one", "two"):
        value = _slot_value(analyzed, "sample", ids.SlotKind.VAR, name)
        assert 17 not in _tuple_literals(analyzed, value) and value.omega_open


def test_post_suite_property_respects_getter_binding_error(tmp_path: Path) -> None:
    source = _POST_SUITE_PROPERTY.replace("def get(self)", "def get(self, required)")
    with pytest.raises(TypeError, match="required"):
        exec(compile(source, "<authored unbound getter argument>", "exec"), {})
    analyzed = _project_container_source(tmp_path, source)
    assert not any(
        e.callee_qualname == "sample.Service.get" for e in analyzed.pt_solver.call_edges()
    )
    raw = _slot_value(analyzed, "sample.Service.get", ids.SlotKind.RET, "return")
    assert _tuple_literals(analyzed, raw) == {17}
    for name in ("one", "two"):
        value = _slot_value(analyzed, "sample", ids.SlotKind.VAR, name)
        assert not value.v_exact and value.omega_open


def test_post_suite_property_edge_rederives_after_factory_redirect(tmp_path: Path) -> None:
    source = _POST_SUITE_PROPERTY.replace("property(Service.get)", "Service(Service.get)")
    with pytest.raises(TypeError, match="takes no arguments"):
        exec(compile(source, "<authored incompatible factory>", "exec"), {})
    output = _project_container_source(tmp_path, _POST_SUITE_PROPERTY)
    solver, intern, symbols = output.pt_solver, output.intern, output.sym_index
    (module,) = (
        scope
        for sid in symbols.scope_ids_in_project()
        if (scope := symbols.get_scope_unit(sid)).qualname == "sample"
    )
    (factory,) = (
        stmt
        for stmt in module.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "property"
    )
    anchor = intern.intern_slot(ids.make_call_target_slot_desc(factory.stmt_id))
    replacement = symbols.resolve_qualname("sample.Service")
    assert replacement is not None

    def getters() -> tuple[tuple[StmtId, RawCallEdgeDTO], ...]:
        return tuple(
            (site, edge)
            for site, edge in solver.call_edges_by_statement()
            if edge.callee_qualname == "sample.Service.get"
        )

    expected = getters()
    before_reads = [
        _slot_value(output, "sample", ids.SlotKind.VAR, name) for name in ("one", "two")
    ]
    assert len(expected) == 2 and all(value.omega_open for value in before_reads)
    assert solver.settled_publication() is not None
    # Owner-only graph invalidation must hide the publication until it is recomputed.
    solver.load_constraints(())
    assert solver.settled_publication() is None and not getters()
    solver.solve_to_fixpoint()
    assert getters() == expected

    cert = intern.alloc_cert_id()
    epoch = output.tamper_indexer.current_epoch()
    assert solver.redirect_producer_anchor(
        anchor,
        module.scope_id,
        (),
        Value.from_exact_atom(replacement),
        cert,
        DependencyFingerprint((), frozenset(), epoch),
        True,
        True,
    )
    assert not getters()
    assert not any(edge.callee_qualname == "sample.Service.get" for edge in solver.call_edges())
    assert all(
        not (value := _slot_value(output, "sample", ids.SlotKind.VAR, name)).v_exact
        and value.omega_open
        for name in ("one", "two")
    )
    assert (
        len({edge for edge in solver.call_edges() if edge.callee_qualname == "sample.Service"}) == 2
    )
    solver.invalidate_certificate(cert)
    assert getters() == expected and solver.settled_publication() is not None
    assert [
        _slot_value(output, "sample", ids.SlotKind.VAR, name) for name in ("one", "two")
    ] == before_reads


@pytest.mark.parametrize("local", (False, True))
@pytest.mark.parametrize("binding", ("First()", "Second()", "First()\nexported = Second()", "41"))
def test_module_lexical_global_is_not_a_closed_runtime_value(
    tmp_path: Path, local: bool, binding: str
) -> None:
    (tmp_path / "provider.py").write_text(
        f"class First: pass\nclass Second: pass\nexported = {binding}\n", encoding="utf-8"
    )
    (tmp_path / "consumer.py").write_text(
        "import provider\nseen = provider.exported\n", encoding="utf-8"
    )
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=local)
    seen = _slot_value(output, "consumer", ids.SlotKind.VAR, "seen")
    atom = output.sym_index.resolve_qualname("provider.exported")
    assert atom is not None
    assert output.intern.get_atom(atom) == ids.AtomDescriptor(
        ids.AtomKind.INSTANCE, "provider.exported"
    )
    assert seen.v_exact.contains(atom)
    assert seen.omega_open and not seen.is_closed_exact()


def test_module_attributes_keep_known_definitions_and_reexports(tmp_path: Path) -> None:
    (tmp_path / "origin.py").write_text("def target(): return 23\n", encoding="utf-8")
    (tmp_path / "provider.py").write_text(
        "import origin as nested\nfrom origin import target as forwarded\n"
        "class Known: pass\ndef direct(): return 17\n",
        encoding="utf-8",
    )
    output = _project_container_source(
        tmp_path,
        """
        import provider
        a = provider.Known
        b = provider.direct
        c = provider.forwarded
        d = provider.nested
        first = b()
        second = c()
        """,
    )
    for name, target in (
        ("a", "provider.Known"),
        ("b", "provider.direct"),
        ("c", "origin.target"),
        ("d", "origin"),
    ):
        atom = output.sym_index.resolve_qualname(target)
        assert atom is not None
        assert _slot_value(output, "sample", ids.SlotKind.VAR, name) == Value.from_exact_atom(atom)
    assert {"provider.direct", "origin.target"} <= {
        edge.callee_qualname for edge in output.pt_solver.call_edges()
    }


@pytest.mark.parametrize(
    ("publication", "may_intercept"),
    (
        ("import sys\nsys.modules[__name__].__class__ = Redirecting", True),
        ("from sys import modules as registry\nregistry['provider'].__class__ = Redirecting", True),
        ("import provider as owner\nother = owner\nother.__class__ = Redirecting", True),
        ("import provider as owner\nowner.__class__ = Redirecting\nowner = None", True),
        ("import sys\nsys.modules[__name__].__name__ = 'provider'", False),
        ("class Ordinary: pass\nobj = Ordinary()\nobj.__class__ = Ordinary", False),
    ),
)
def test_source_module_class_assignment_keeps_later_writes_open(
    tmp_path: Path, publication: str, may_intercept: bool
) -> None:
    (tmp_path / "provider.py").write_text(
        "from types import ModuleType\n"
        "def initial(): return 'initial'\n"
        "def redirected(): return 'redirected'\n"
        "def marker(): return 'marker'\n"
        "member = initial\n"
        "class Redirecting(ModuleType):\n"
        "    def __setattr__(self, name, value):\n"
        "        if name == 'member': super().__setattr__('marker', redirected)\n"
        "        super().__setattr__(name, redirected if name == 'member' else value)\n"
        f"{publication}\n",
        encoding="utf-8",
    )
    (tmp_path / "untouched.py").write_text("member = None\n", encoding="utf-8")
    output = _project_container_source(
        tmp_path,
        """
        import provider as owner
        import untouched
        def replacement(): return 'replacement'
        owner.member = replacement
        untouched.member = replacement
        seen = owner.member
        marker = owner.marker
        unaffected = untouched.member
        observed = seen()
        """,
    )
    named_replacement = output.sym_index.resolve_qualname("sample.replacement")
    owner = output.sym_index.resolve_qualname("provider")
    assert named_replacement is not None and owner is not None
    assert _slot_value(output, "sample", ids.SlotKind.VAR, "owner") == Value.from_exact_atom(owner)
    assert _slot_value(output, "sample", ids.SlotKind.VAR, "unaffected").v_exact.contains(
        named_replacement
    )
    seen = _slot_value(output, "sample", ids.SlotKind.VAR, "seen")
    side_effect = _slot_value(output, "sample", ids.SlotKind.VAR, "marker")
    initial_marker = output.sym_index.resolve_qualname("provider.marker")
    assert initial_marker is not None and side_effect.v_exact.contains(initial_marker)
    call_provenance = {
        edge.provenance
        for edge in output.pt_solver.call_edges()
        if edge.caller_scope == "sample" and edge.callee_qualname == "sample.replacement"
    }
    assert not output.tamper_indexer.get_dyn_attr_write_sites("untouched")
    if may_intercept:
        assert output.tamper_indexer.get_dyn_attr_write_sites("provider")
        assert call_provenance == {"HeuristicSeed"}
        assert not seen.v_exact.contains(named_replacement)
        assert seen.v_heur.contains(named_replacement)
        assert ids.OpenPortKind.EXTERNAL_MUT in {
            output.intern.get_port(ids.PortId(port)).kind for port in seen.omega_open
        }
        assert ids.OpenPortKind.EXTERNAL_MUT in {
            output.intern.get_port(ids.PortId(port)).kind for port in side_effect.omega_open
        }
    else:
        assert not output.tamper_indexer.get_dyn_attr_write_sites("provider")
        assert call_provenance == {"Exact"}
        assert seen.v_exact.contains(named_replacement)
        assert side_effect.is_closed_exact()


def test_live_module_setter_effect_withdraws_the_certificate_and_its_witness(
    tmp_path: Path,
) -> None:
    (tmp_path / "provider.py").write_text(
        "import sys\nfrom types import ModuleType\n"
        "class Redirecting(ModuleType):\n"
        "    def __setattr__(self, name, value):\n"
        "        super().__setattr__(name, value)\n"
        "sys.modules[__name__].__class__ = Redirecting\n",
        encoding="utf-8",
    )
    output = _project_container_source(
        tmp_path,
        """
        def initial(): return 1
        def replacement(): return 2
        owner = missing
        owner.member = 17
        observed = initial()
        """,
    )
    solver, symbols, intern = output.pt_solver, output.sym_index, output.intern
    (module,) = (
        unit
        for key in symbols.scope_ids_in_project()
        if (unit := symbols.get_scope_unit(key)).qualname == "sample"
    )
    (call,) = (stmt for stmt in module.stmts if isinstance(stmt, ir.IRCallStmt))
    anchor = intern.intern_slot(ids.make_call_target_slot_desc(call.stmt_id))
    owner = intern.intern_slot(ids.make_var_slot_desc(module.scope_id, "owner"))
    original = symbols.resolve_qualname("sample.initial")
    replacement = symbols.resolve_qualname("sample.replacement")
    provider = symbols.resolve_qualname("provider")
    assert original is not None and replacement is not None and provider is not None
    assert not output.tamper_indexer.get_dyn_attr_write_sites("provider")
    cert = intern.alloc_cert_id()
    fp = DependencyFingerprint((), frozenset({"provider"}), output.tamper_indexer.current_epoch())
    assert solver.redirect_producer_anchor(
        anchor,
        module.scope_id,
        (),
        Value.from_exact_atom(replacement),
        cert,
        fp,
        True,
        True,
    )
    (accepted,) = solver.active_anchor_redirects()
    assert accepted.cert_id == cert
    assert solver.get_slot_val(anchor) == Value.from_exact_atom(replacement)

    solver.add_base_fact(owner, Value.from_exact_atom(provider))
    solver.solve_to_fixpoint()
    assert output.tamper_indexer.get_dyn_attr_write_sites("provider")
    assert not solver.active_anchor_redirects()
    assert solver.get_slot_val(anchor) == Value.from_exact_atom(original)


@pytest.mark.parametrize("consumer", ["sorted", "next", "empty", "dormant", "shadowed"])
def test_deferred_generator_edges_belong_to_the_actual_consumer(
    tmp_path: Path, consumer: str
) -> None:
    source = """\
events = []
class Item:
    @property
    def ready(self):
        events.append('predicate')
        return True
class Input:
    def __iter__(self):
        events.append('iterate')
        return iter(ITEMS)
def _make(items):
    return (item for item in items if item.ready)
def _resume(stream):
    return CONSUMER(stream)
stream = _make(Input())
"""
    source = source.replace("ITEMS", "()" if consumer == "empty" else "(Item(),)")
    source = source.replace("CONSUMER", "next" if consumer == "next" else "sorted")
    if consumer == "shadowed":
        source += "def sorted(stream): return []\n"
    if consumer != "dormant":
        source += "answer = _resume(stream)\n"
    edges: set[tuple[str, str]] = set()

    def trace(frame: FrameType, event: str, _arg: object) -> None:
        if (
            event == "call"
            and frame.f_code.co_name == "<genexpr>"
            and frame.f_code.co_filename == "genexpr_probe.py"
            and frame.f_back
        ):
            edges.add((frame.f_back.f_code.co_qualname, frame.f_code.co_qualname))

    native: dict[str, object] = {}
    previous = sys.getprofile()
    try:
        sys.setprofile(trace)
        exec(compile(source, "genexpr_probe.py", "exec"), native)
    finally:
        sys.setprofile(previous)
    resumed = consumer in ("sorted", "next", "empty")
    native_body = "_make.<locals>.<genexpr>"
    assert edges == ({("_resume", native_body)} if resumed else set())
    assert native["events"] == ["iterate"] + (
        ["predicate"] if resumed and consumer != "empty" else []
    )
    output = _project_container_source(tmp_path, source)
    body = f"sample.{native_body}"
    callers = {
        edge.caller_scope for edge in output.pt_solver.call_edges() if edge.callee_qualname == body
    }
    assert callers == ({"sample._resume"} if resumed else set())
    value = _slot_value(output, body, ids.SlotKind.PARAM, ".0")
    assert bool(value.omega_open or value.v_exact) is resumed


@pytest.mark.parametrize("consumer", ["sorted(stream)", "next(stream, None)"])
@pytest.mark.parametrize("items", ["()", "(37,)"])
def test_empty_tuple_generator_enters_the_frame_without_invoking_callback(
    tmp_path: Path, consumer: str, items: str,
) -> None:
    source = f"""\
observations = []
def check(item):
    observations.append(item)
    return item
items = {items}
stream = (check(item) for item in items)
answer = {consumer}
"""
    frames: set[tuple[str, str]] = set()

    def trace(frame: FrameType, event: str, _arg: object) -> None:
        parent = frame.f_back
        if event == "call" and parent is not None and frame.f_code.co_filename == "authored.py":
            frames.add((parent.f_code.co_name, frame.f_code.co_name))

    native: dict[str, object] = {}
    previous = sys.getprofile()
    try:
        sys.setprofile(trace)
        exec(compile(source, "authored.py", "exec"), native)
    finally:
        sys.setprofile(previous)
    empty = items == "()"
    assert ("<module>", "<genexpr>") in frames
    assert (("<genexpr>", "check") in frames) is (not empty)
    assert native["observations"] == ([] if empty else [37])
    output = _project_container_source(tmp_path, source)
    edges = {
        (edge.caller_scope, edge.callee_qualname)
        for _, edge in output.pt_solver.call_edges_by_statement()
    }
    assert ("sample", "sample.<genexpr>") in edges
    assert (("sample.<genexpr>", "sample.check") in edges) is (not empty)
    iterator = _slot_value(output, "sample.<genexpr>", ids.SlotKind.PARAM, ".0")
    assert iterator.omega_open


@pytest.mark.parametrize("argument", ["item", ""])
def test_generator_empty_resume_rechecks_widened_and_withdrawn_source(
    tmp_path: Path, argument: str,
) -> None:
    output = _project_container_source(
        tmp_path,
        f"""\
def check({argument}): return 37
empty = ()
other = (8,)
stream = (check({argument}) for item in empty)
answer = next(stream, None)
""",
    )
    solver = output.pt_solver
    module = output.sym_index.get_scope_unit(ScopeId(0))
    iterable = output.intern.intern_slot(ids.make_var_slot_desc(module.scope_id, "empty"))
    alternative = _slot_value(output, "sample", ids.SlotKind.VAR, "other")
    proof = ids.CertId(71)

    def body_calls() -> set[str]:
        return {
            edge.callee_qualname for _, edge in solver.call_edges_by_statement()
            if edge.caller_scope == "sample.<genexpr>"
        }

    assert body_calls() == set()
    assert _tuple_literals(
        output, _slot_value(output, "sample", ids.SlotKind.VAR, "answer"),
    ) == {None}
    solver.add_base_fact(iterable, alternative, proof)
    solver.solve_to_fixpoint()
    assert any(
        edge.callee_qualname == "sample.<genexpr>" for _, edge in solver.call_edges_by_statement()
    )
    widened_answer = _slot_value(output, "sample", ids.SlotKind.VAR, "answer")
    assert widened_answer.omega_open and _tuple_literals(output, widened_answer) == {None}
    solver.invalidate_certificate(proof)
    assert body_calls() == set()
    assert _tuple_literals(
        output, _slot_value(output, "sample", ids.SlotKind.VAR, "answer"),
    ) == {None}
    assert any(
        edge.callee_qualname == "sample.<genexpr>" for _, edge in solver.call_edges_by_statement()
    )


def test_generator_keeps_mutable_or_mixed_iterables_possible(tmp_path: Path) -> None:
    source = """\
observations = []
def check(item):
    observations.append(item)
    return item
items = []
stream = (check(item) for item in items)
items.append(5)
answer = sorted(stream)
def make(values):
    return (check(item) for item in values)
empty = make(())
nonempty = make((37,))
other = sorted(empty), sorted(nonempty)
"""
    native: dict[str, object] = {}
    exec(compile(source, "authored.py", "exec"), native)
    assert native["answer"] == [5] and native["other"] == ([], [37])
    assert native["observations"] == [5, 37]
    output = _project_container_source(tmp_path, source)
    actual = {
        edge.caller_scope for _, edge in output.pt_solver.call_edges_by_statement()
        if edge.callee_qualname == "sample.check"
    }
    assert actual == {"sample.<genexpr>", "sample.make.<locals>.<genexpr>"}


def test_native_dict_views_keep_live_owner_and_call_producers(tmp_path: Path) -> None:
    source = dedent(
        """
        mapping = {"a": "first"}
        alias = mapping
        keys = alias.keys()
        values_method = alias.values
        values_alias = values_method
        values = values_alias()
        items = alias.items()
        alias["a"] = "replacement"
        alias["b"] = "added"
        """
    )
    native: dict[str, object] = {}
    exec(compile(source, "sample.py", "exec", dont_inherit=True), native)
    assert tuple(native["keys"]) == ("a", "b")
    assert tuple(native["values"]) == ("replacement", "added")
    assert tuple(native["items"]) == (("a", "replacement"), ("b", "added"))
    run = _project_container_source(tmp_path, source)
    receiver = _slot_value(run, "sample", ids.SlotKind.VAR, "mapping")
    (owner,) = receiver.v_exact
    (scope,) = run.sym_index.scope_ids_in_project()
    alias = run.intern.intern_slot(ids.make_var_slot_desc(scope, "alias"))
    for name in ("keys", "values", "items"):
        result = _slot_value(run, "sample", ids.SlotKind.VAR, name)
        assert result.is_closed_exact()
        (view,) = result.v_exact
        descriptor = run.intern.get_atom(ids.AtomId(view))
        assert descriptor.kind is ids.AtomKind.DICT_VIEW and descriptor.receiver_atom == owner
        assert descriptor.class_qualname == f"builtins.dict_{name}"
        assert descriptor.alloc_stmt_id is not None
        anchor = run.intern.intern_slot(ids.make_anchor_slot_desc(descriptor.alloc_stmt_id))
        assert alias in run.pt_solver.incoming_producers(anchor)
    field = run.intern.intern_slot(ids.make_field_slot_desc(ids.AtomId(owner), None))
    current = run.pt_solver.get_slot_val(field)
    assert _tuple_literals(run, current) == {"first", "replacement", "added"}
    edges = {edge.callee_qualname for edge in run.pt_solver.call_edges()}
    assert {f"builtins.dict.{name}" for name in ("keys", "values", "items")} <= edges


@pytest.mark.parametrize(
    ("member", "parameters"),
    [("setdefault", "'stored', None"), ("update", "{}"), ("get", "'stored', None")],
)
def test_native_dict_member_does_not_read_wildcard_entries_from_mixed_receivers(
    tmp_path: Path, member: str, parameters: str
) -> None:
    source = dedent(f"""
        class Entry: pass
        class Alternative:
            def {member}(self, *args): return 23

        def _read(native, key, alternate):
            items = {{}}
            items[key] = Entry
            receiver = items if native else alternate
            result = receiver.{member}({parameters})
            return result, items[key]

        result_native = _read(True, 'stored', Alternative())
        result_alternate = _read(False, 'stored', Alternative())
        """)
    native: dict[str, object] = {}
    exec(compile(source, "sample.py", "exec", dont_inherit=True), native)
    assert native["result_native"] == (
        native["Entry"] if member in {"get", "setdefault"} else None,
        native["Entry"],
    )
    assert native["result_alternate"] == (23, native["Entry"])

    output = _project_container_source(tmp_path, source)
    solver, intern, index = output.pt_solver, output.intern, output.sym_index
    scope = next(
        index.get_scope_unit(sid)
        for sid in index.scope_ids_in_project()
        if index.get_scope_unit(sid).qualname == "sample._read"
    )
    (call,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt))
    anchor = intern.intern_slot(ids.make_call_target_slot_desc(call.stmt_id))
    targets = {f"builtins.dict.{member}", f"sample.Alternative.{member}"}

    def known(slot: ids.SlotId) -> set[str]:
        return {
            intern.get_atom(ids.AtomId(atom)).qualname for atom in solver.get_slot_val(slot).v_exact
        }

    assert known(anchor) == targets
    (owner,) = _slot_value(output, scope.qualname, ids.SlotKind.VAR, "items").v_exact
    wildcard = intern.intern_slot(ids.make_field_slot_desc(ids.AtomId(owner), None))
    assert known(wildcard) == {"sample.Entry"}
    (load,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadSubscr))
    assert known(intern.intern_slot(ids.make_anchor_slot_desc(load.stmt_id))) == {"sample.Entry"}

    incoming = intern.intern_slot(
        ids.SlotDescriptor(ids.SlotKind.PARAM, scope.scope_id, "alternate")
    )
    port = intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXTERNAL_MUT, call.stmt_id))
    solver.add_base_fact(incoming, Value.from_open_port(port))
    solver.solve_to_fixpoint()
    assert known(anchor) == targets and solver.get_slot_val(anchor).omega_open.contains(port)


def test_native_dict_get_acquisition_ignores_elements_and_failed_attribute_write(
    tmp_path: Path,
) -> None:
    source = dedent("""
        def payload(): return 'stored'
        def replacement(key): return 'replacement'

        mapping = {'get': payload}
        alias = mapping
        try:
            alias.get = replacement
        except AttributeError:
            pass
        lookup = alias.get
        result = lookup('get')
        indexed = alias['get']
        """)
    native: dict[str, object] = {}
    exec(compile(source, "sample.py", "exec", dont_inherit=True), native)
    assert native["result"] is native["indexed"] is native["payload"]
    lookup = native["lookup"]
    assert isinstance(lookup, BuiltinMethodType) and lookup.__self__ is native["mapping"]

    output = _project_container_source(tmp_path, source)
    (module,) = (
        output.sym_index.get_scope_unit(sid)
        for sid in output.sym_index.scope_ids_in_project()
        if output.sym_index.get_scope_unit(sid).kind is ir.ScopeKind.MODULE
    )
    (call,) = (
        stmt
        for stmt in module.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "lookup"
    )
    anchor = output.intern.intern_slot(ids.make_call_target_slot_desc(call.stmt_id))
    (method,) = output.pt_solver.get_slot_val(anchor).v_exact
    descriptor = output.intern.get_atom(ids.AtomId(method))
    assert descriptor.kind is ids.AtomKind.BUILTIN_FUNC
    assert descriptor.qualname == "builtins.dict.get" and descriptor.receiver_atom is not None
    assert _slot_value(output, "sample", ids.SlotKind.VAR, "result").omega_open
    indexed = _slot_value(output, "sample", ids.SlotKind.VAR, "indexed")
    payload = output.sym_index.resolve_qualname("sample.payload")
    assert payload is not None and indexed.v_exact.contains(payload)


def test_dict_subclass_get_keeps_its_override_boundary(tmp_path: Path) -> None:
    source = dedent("""
        class Custom(dict):
            def get(self, key, default=None):
                return 'override'

        mapping = Custom()
        mapping['get'] = 'entry'
        result = mapping.get('get', 'default')
        """)
    native: dict[str, object] = {}
    exec(compile(source, "sample.py", "exec", dont_inherit=True), native)
    assert native["result"] == "override"
    output = _project_container_source(tmp_path, source)
    assert all(
        edge.callee_qualname != "builtins.dict.get" for edge in output.pt_solver.call_edges()
    )
    assert _slot_value(output, "sample", ids.SlotKind.VAR, "result").omega_open


def test_native_dict_view_carries_original_receiver_boundary_after_widening(tmp_path: Path) -> None:
    run = _project_container_source(tmp_path, 'mapping = {"a": 1}\nview = mapping.keys()\n')
    original = _slot_value(run, "sample", ids.SlotKind.VAR, "view")
    assert len(original.v_exact) == 1 and original.is_closed_exact()
    (scope,) = run.sym_index.scope_ids_in_project()
    receiver = run.intern.intern_slot(ids.make_var_slot_desc(scope, "mapping"))
    port = run.intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXTERNAL_MUT, StmtId(0)))
    run.pt_solver.add_base_fact(receiver, Value.from_open_port(port))
    run.pt_solver.solve_to_fixpoint()
    widened = _slot_value(run, "sample", ids.SlotKind.VAR, "view")
    assert original.v_exact == widened.v_exact and widened.omega_open.contains(port)


def test_unproved_dict_view_binding_does_not_accept_injected_callee(tmp_path: Path) -> None:
    run = _project_container_source(tmp_path, 'd = {"a": 1}\ncall = unresolved\nview = call()\n')
    (scope,) = run.sym_index.scope_ids_in_project()
    dictionary = _slot_value(run, "sample", ids.SlotKind.VAR, "d")
    (owner,) = dictionary.v_exact
    fake = run.intern.intern_atom(
        ids.AtomDescriptor(ids.AtomKind.BUILTIN_FUNC, "builtins.dict.keys", receiver_atom=owner)
    )
    target = run.intern.intern_slot(ids.make_var_slot_desc(scope, "call"))
    run.pt_solver.add_base_fact(target, Value.from_exact_atom(fake))
    run.pt_solver.solve_to_fixpoint()
    result = _slot_value(run, "sample", ids.SlotKind.VAR, "view")
    assert not result.all_known_atoms() and result.omega_open


@pytest.mark.parametrize(
    "source",
    (
        'def mark(): return int\ndef declared(value: mark()): pass\nview = {"a": 1}.keys()\n',
        'view = {"a": 1}.keys("invalid")\n',
        'class Custom(dict):\n    def keys(self): return "override"\nview = Custom().keys()\n',
    ),
)
def test_unproved_dict_view_shapes_keep_generic_behavior(tmp_path: Path, source: str) -> None:
    run = _project_container_source(tmp_path, source)
    value = _slot_value(run, "sample", ids.SlotKind.VAR, "view")
    assert all(
        run.intern.get_atom(ids.AtomId(atom)).kind is not ids.AtomKind.DICT_VIEW
        for atom in value.all_known_atoms()
    )


def test_builtin_list_literal_append_through_bound_alias_preserves_callee(tmp_path: Path) -> None:
    source = dedent(
        """
        def handler():
            return "fresh"
        items = []
        alias = items
        push = alias.append
        written = push(handler)
        selected = items[0]
        result = selected()
        """
    )
    native: dict[str, object] = {}
    exec(source, native)
    assert native["written"] is None and native["result"] == "fresh"
    run = _project_container_source(tmp_path, source)
    written = _slot_value(run, "sample", ids.SlotKind.VAR, "written")
    assert written == Value.from_exact_atom(ids.NONE_ATOM_ID)
    result = _slot_value(run, "sample", ids.SlotKind.VAR, "result")
    assert _tuple_literals(run, result) == {"fresh"} and result.is_closed_exact()
    push = _slot_value(run, "sample", ids.SlotKind.VAR, "push")
    (method,) = push.v_exact
    assert run.intern.get_atom(ids.AtomId(method)).qualname == "builtins.list.append"
    assert push.is_closed_exact()
    assert {edge.callee_qualname for edge in run.pt_solver.call_edges()} >= {
        "builtins.list.append",
        "sample.handler",
    }


def test_list_literal_append_retains_boundaries_and_rejects_other_call_shapes(
    tmp_path: Path,
) -> None:
    run = _project_container_source(
        tmp_path,
        """
        class Custom:
            def append(self, arg): return "custom"
        custom = Custom().append("unrelated")
        invalid = []
        invalid.append("bad", "arity")
        items = []
        sorted(items)
        items.append("ok")
        result = items[0]
        """,
    )
    custom = _slot_value(run, "sample", ids.SlotKind.VAR, "custom")
    assert _tuple_literals(run, custom) == {"custom"}
    invalid = _slot_value(run, "sample", ids.SlotKind.VAR, "invalid")
    (owner,) = invalid.v_exact
    wildcard = run.intern.intern_slot(ids.make_field_slot_desc(ids.AtomId(owner), None))
    assert run.pt_solver.get_slot_val(wildcard) == Value.bottom()
    result = _slot_value(run, "sample", ids.SlotKind.VAR, "result")
    assert _tuple_literals(run, result) == {"ok"}
    assert ids.OpenPortKind.EXTERNAL_MUT in {
        run.intern.get_port(ids.PortId(port)).kind for port in result.omega_open
    }


def test_list_append_heap_write_requires_exact_receiver_provenance(tmp_path: Path) -> None:
    run = _project_container_source(
        tmp_path,
        """
        items = []
        guessed = unresolved
        guessed.append("unproved")
        """,
    )
    (scope,) = run.sym_index.scope_ids_in_project()
    known = _slot_value(run, "sample", ids.SlotKind.VAR, "items")
    (owner,) = known.v_exact
    guessed = run.intern.intern_slot(ids.make_var_slot_desc(scope, "guessed"))
    run.pt_solver.add_base_fact(guessed, Value(v_heur=known.v_exact))
    run.pt_solver.solve_to_fixpoint()
    wildcard = run.intern.intern_slot(ids.make_field_slot_desc(ids.AtomId(owner), None))
    assert run.pt_solver.get_slot_val(wildcard) == Value.bottom()
    run.pt_solver.add_base_fact(guessed, known)
    run.pt_solver.solve_to_fixpoint()
    written = run.pt_solver.get_slot_val(wildcard)
    assert _tuple_literals(run, written) == {"unproved"}


def test_native_zip_lazily_projects_aligned_rows_through_alias(tmp_path: Path) -> None:
    source = dedent(
        """
        left = (1, 2, 3)
        right = ("a", "b")
        unconsumed = zip((91,), (92,))
        lazy = zip(left, right)
        alias = lazy
        same = iter(alias)
        pair = next(same)
        exhausted = next(zip((), ("unused",)), "done")
        """
    )
    native: dict[str, object] = {}
    exec(source, native)
    assert native["same"] is native["lazy"] and native["pair"] == (1, "a")
    assert native["exhausted"] == "done"
    run = _project_container_source(tmp_path, source)
    lazy = _slot_value(run, "sample", ids.SlotKind.VAR, "lazy")
    assert lazy == _slot_value(run, "sample", ids.SlotKind.VAR, "same")
    (iterator,) = lazy.v_exact
    assert run.intern.get_atom(ids.AtomId(iterator)).class_qualname == "builtins.zip"
    assert lazy.is_closed_exact()
    pair = _slot_value(run, "sample", ids.SlotKind.VAR, "pair")
    assert pair.is_closed_exact()
    rows = set()
    for owner in pair.v_exact:
        values = []
        for index in range(2):
            descriptor = ids.SlotDescriptor(ids.SlotKind.TUPLE_IDX, owner, f"tuple#{index}")
            value = run.pt_solver.get_slot_val(run.intern.intern_slot(descriptor))
            assert value.is_closed_exact()
            (literal,) = _tuple_literals(run, value)
            values.append(literal)
        rows.add(tuple(values))
    assert rows == set(zip((1, 2, 3), ("a", "b"), strict=False))
    exhausted = _slot_value(run, "sample", ids.SlotKind.VAR, "exhausted")
    assert exhausted.is_closed_exact() and _tuple_literals(run, exhausted) == {"done"}
    unused = _slot_value(run, "sample", ids.SlotKind.VAR, "unconsumed")
    (unused_iterator,) = unused.v_exact
    factory = run.intern.get_atom(ids.AtomId(unused_iterator)).alloc_stmt_id
    atoms = (run.intern.get_atom(ids.AtomId(atom)) for atom in range(run.intern.atom_count()))
    assert not any(
        atom.class_qualname == "builtins.tuple" and atom.alloc_stmt_id == factory for atom in atoms
    )


@pytest.mark.parametrize(
    ("mode", "limit", "position"),
    (
        (ContainerSensitivityMode.FULL_INDEX_AND_IDENTITY_KEY, 2, {1}),
        (ContainerSensitivityMode.FULL_INDEX_AND_IDENTITY_KEY, 1, {1, "right"}),
        (ContainerSensitivityMode.COARSE_ELEM, 2, {1, "right"}),
    ),
)
def test_native_zip_row_uses_configured_tuple_partition(
    tmp_path: Path, mode: ContainerSensitivityMode, limit: int, position: set[object]
) -> None:
    run = _project_container_source(
        tmp_path,
        'pair = next(zip((1,), ("right",)))\nresult = pair[0]\n',
        PointerAnalysisOptions(container_sensitivity=mode, max_tuple_exact_slots=limit),
    )
    result = _slot_value(run, "sample", ids.SlotKind.VAR, "result")
    assert result.is_closed_exact() and _tuple_literals(run, result) == position


@pytest.mark.parametrize(
    ("rebound", "body"),
    (
        ("zip", "return iter(((9, 'replacement'),))"),
        ("next", "return (9, 'replacement')"),
    ),
)
def test_native_zip_retains_open_lookup_after_eager_builtin_rebinding(
    tmp_path: Path, rebound: str, body: str
) -> None:
    source = (
        f"def replacement(*args): {body}\n"
        f"def before(annotation: globals().__setitem__({rebound!r}, replacement)): pass\n"
        "pair = next(zip((1,), ('right',)))\nresult = pair[0]\n"
    )
    native: dict[str, object] = {}
    exec(compile(source, "sample.py", "exec", dont_inherit=True), native)
    assert native["result"] == 9
    analyzed = _project_container_source(tmp_path, source)
    result = _slot_value(analyzed, "sample", ids.SlotKind.VAR, "result")
    assert result.omega_open
    assert 1 not in _tuple_literals(analyzed, result)


def test_native_zip_keeps_boundary_while_other_shapes_and_shadowing_stay_conservative(
    tmp_path: Path,
) -> None:
    run = _project_container_source(
        tmp_path,
        """
        left = (1,)
        sorted(left)
        pair = next(zip(left, (2,)))
        unsupported = next(zip([1], (2,)))
        strict = next(zip((1,), (2,), strict=True))
        def shadow():
            def zip(left, right):
                return "custom"
            return zip((1,), (2,))
        """,
    )
    pair = _slot_value(run, "sample", ids.SlotKind.VAR, "pair")
    assert len(pair.v_exact) == 1
    assert ids.OpenPortKind.EXTERNAL_MUT in {
        run.intern.get_port(ids.PortId(port)).kind for port in pair.omega_open
    }
    for name in ("unsupported", "strict"):
        opened = _slot_value(run, "sample", ids.SlotKind.VAR, name)
        assert not opened.all_known_atoms() and opened.omega_open
    shadowed = _slot_value(run, "sample.shadow", ids.SlotKind.RET, "return")
    assert shadowed.is_closed_exact() and _tuple_literals(run, shadowed) == {"custom"}


def test_native_zip_lowered_loop_uses_the_actual_iterator_hooks(tmp_path: Path) -> None:
    run = _project_container_source(
        tmp_path,
        'pairs = zip((1, 2), ("a", "b"))\nfor row in pairs:\n    observed = row\n',
    )
    observed = _slot_value(run, "sample", ids.SlotKind.VAR, "observed")
    assert len(observed.v_exact) == 2 and observed.omega_open
    edges = {edge.callee_qualname for edge in run.pt_solver.call_edges()}
    assert {"builtins.zip", "builtins.zip.__iter__", "builtins.zip.__next__"} <= edges


@pytest.mark.parametrize(
    ("mode", "limit", "expected"),
    (
        (ContainerSensitivityMode.COARSE_ELEM, 2, {"first", "second"}),
        (ContainerSensitivityMode.TUPLE_EXACT_DICT_CONST, 2, {"second"}),
        (ContainerSensitivityMode.FULL_INDEX_AND_IDENTITY_KEY, 2, {"second"}),
        (ContainerSensitivityMode.FULL_INDEX_AND_IDENTITY_KEY, 1, {"first", "second"}),
    ),
)
def test_public_tuple_partition_uses_literal_index_through_aliases(
    tmp_path: Path, mode: ContainerSensitivityMode, limit: int, expected: set[str]
) -> None:
    run = _project_container_source(
        tmp_path,
        """
        pair = ("first", "second")
        alias = pair
        offset = 1
        index = offset
        result = alias[index]
        """,
        PointerAnalysisOptions(container_sensitivity=mode, max_tuple_exact_slots=limit),
    )
    value = _slot_value(run, "sample", ids.SlotKind.VAR, "result")
    assert _tuple_literals(run, value) == expected
    assert value.is_closed_exact()


def test_tuple_partition_uses_slots_above_the_previous_sixteen_element_limit(
    tmp_path: Path,
) -> None:
    items = ("other",) * 16 + ("tail",)
    source = f"pair = {items!r}\nresult = pair[16]\n"
    low = _project_container_source(
        tmp_path, source, PointerAnalysisOptions(max_tuple_exact_slots=16)
    )
    high = _project_container_source(
        tmp_path, source, PointerAnalysisOptions(max_tuple_exact_slots=17)
    )
    assert _tuple_literals(low, _slot_value(low, "sample", ids.SlotKind.VAR, "result")) == {
        "other",
        "tail",
    }
    assert _tuple_literals(high, _slot_value(high, "sample", ids.SlotKind.VAR, "result")) == {
        "tail",
    }


def test_unknown_tuple_index_and_star_expansion_keep_coarse_candidates_and_open_ports(
    tmp_path: Path,
) -> None:
    run = _project_container_source(
        tmp_path,
        """
        def pick(index):
            pair = ("first", "second")
            return pair[index]
        def expanded(values):
            pair = ("head", *values, "tail")
            return pair[2]
        """,
    )
    unknown = _slot_value(run, "sample.pick", ids.SlotKind.RET, "return")
    variadic = _slot_value(run, "sample.expanded", ids.SlotKind.RET, "return")
    assert _tuple_literals(run, unknown) == {"first", "second"}
    assert _tuple_literals(run, variadic) == {"head", "tail"}
    assert {run.intern.get_port(ids.PortId(port)).kind for port in unknown.omega_open} == {
        ids.OpenPortKind.UNRESOLVED_PARAM,
    }
    assert ids.OpenPortKind.EXT_OPEN_TOP in {
        run.intern.get_port(ids.PortId(port)).kind for port in variadic.omega_open
    }


def test_multiple_or_open_tuple_receivers_keep_coarse_values(tmp_path: Path) -> None:
    run = _project_container_source(
        tmp_path,
        """
        def pick(condition):
            if condition:
                pair = ("first", "second")
            else:
                pair = ("third", "fourth")
            return pair[1]
        pair = ("first", "second")
        pair = open("unused")
        result = pair[1]
        """,
    )
    mixed = _slot_value(run, "sample.pick", ids.SlotKind.RET, "return")
    assert _tuple_literals(run, mixed) == {"first", "second", "third", "fourth"}
    opened = _slot_value(run, "sample", ids.SlotKind.VAR, "result")
    assert _tuple_literals(run, opened) == {"second"}
    assert ids.OpenPortKind.EXT_OPEN_TOP in {
        run.intern.get_port(ids.PortId(port)).kind for port in opened.omega_open
    }


def test_more_tuple_index_evidence_keeps_existing_candidate_and_wildcard_ports(
    tmp_path: Path,
) -> None:
    run = _project_container_source(
        tmp_path,
        """
        pair = ("first", "second")
        sorted(pair)
        index = 1
        result = pair[index]
        """,
    )
    original = _slot_value(run, "sample", ids.SlotKind.VAR, "result")
    assert _tuple_literals(run, original) == {"second"}
    assert ids.OpenPortKind.EXTERNAL_MUT in {
        run.intern.get_port(ids.PortId(port)).kind for port in original.omega_open
    }
    (scope,) = run.sym_index.scope_ids_in_project()
    index = run.intern.intern_slot(ids.make_var_slot_desc(scope, "index"))
    zero = run.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_INT, "0", const_val=0))
    run.pt_solver.add_base_fact(index, Value.from_exact_atom(zero))
    run.pt_solver.solve_to_fixpoint()
    widened = _slot_value(run, "sample", ids.SlotKind.VAR, "result")
    assert _tuple_literals(run, widened) == {"first", "second"}
    assert widened.omega_open == original.omega_open


@pytest.mark.parametrize("limit,expected", ((1, {"first", "second"}), (2, {"first"})))
def test_dictionary_budget_partitions_a_private_literal_through_aliases(
    tmp_path: Path, limit: int, expected: set[str]
) -> None:
    run = _project_container_source(
        tmp_path,
        """
        def choose():
            mapping = {"a": "first", "b": "second"}
            alias = mapping
            literal = "a"
            key = literal
            return alias[key]
        """,
        PointerAnalysisOptions(max_dict_exact_keys=limit),
    )
    value = _slot_value(run, "sample.choose", ids.SlotKind.RET, "return")
    assert _tuple_literals(run, value) == expected
    assert value.is_closed_exact()


@pytest.mark.parametrize("read_key,expected", (("True", "fresh"), ('"tail"', "last")))
def test_equal_literal_keys_share_one_partition_and_keep_the_last_initial_value(
    tmp_path: Path, read_key: str, expected: str
) -> None:
    source = (
        "def choose():\n"
        '    mapping = {1: "old", True: "fresh", "tail": "last"}\n'
        f"    return mapping[{read_key}]\n"
        "result = choose()\n"
    )
    native: dict[str, object] = {}
    exec(source, native)
    assert native["result"] == expected
    run = _project_container_source(tmp_path, source, PointerAnalysisOptions(max_dict_exact_keys=2))
    value = _slot_value(run, "sample.choose", ids.SlotKind.RET, "return")
    assert _tuple_literals(run, value) == {expected}
    assert value.is_closed_exact()


def test_mutating_a_dictionary_alias_retains_native_replacement_in_coarse_result(
    tmp_path: Path,
) -> None:
    source = dedent(
        """
        def choose():
            mapping = {"a": "old", "b": "other"}
            alias = mapping
            alias["a"] = "new"
            return mapping["a"]
        result = choose()
        """
    )
    native: dict[str, object] = {}
    exec(source, native)
    assert native["result"] == "new"
    for limit in (1, 2):
        run = _project_container_source(
            tmp_path, source, PointerAnalysisOptions(max_dict_exact_keys=limit)
        )
        value = _slot_value(run, "sample.choose", ids.SlotKind.RET, "return")
        assert _tuple_literals(run, value) == {"old", "other", "new"}


def test_custom_dictionary_key_collision_and_unknown_index_keep_boundaries(
    tmp_path: Path,
) -> None:
    source = dedent(
        """
        class Collision:
            def __hash__(self): return 1
            def __eq__(self, other): return other == 1
        def collide(key):
            mapping = {1: "old", key: "replacement"}
            return mapping[1]
        def unknown(index):
            mapping = {"a": "first", "b": "second"}
            return mapping[index]
        result = collide(Collision())
        """
    )
    native: dict[str, object] = {}
    exec(source, native)
    assert native["result"] == "replacement"
    run = _project_container_source(tmp_path, source)
    collided = _slot_value(run, "sample.collide", ids.SlotKind.RET, "return")
    assert _tuple_literals(run, collided) == {"old", "replacement"}
    assert ids.OpenPortKind.EXT_OPEN_TOP in {
        run.intern.get_port(ids.PortId(port)).kind for port in collided.omega_open
    }
    unknown = _slot_value(run, "sample.unknown", ids.SlotKind.RET, "return")
    assert _tuple_literals(run, unknown) == {"first", "second"}
    assert ids.OpenPortKind.UNRESOLVED_PARAM in {
        run.intern.get_port(ids.PortId(port)).kind for port in unknown.omega_open
    }


@pytest.mark.parametrize(
    ("enabled", "mode", "expected"),
    (
        (True, ContainerSensitivityMode.FULL_INDEX_AND_IDENTITY_KEY, {"selected"}),
        (False, ContainerSensitivityMode.FULL_INDEX_AND_IDENTITY_KEY, {"old", "selected", "other"}),
        (True, ContainerSensitivityMode.TUPLE_EXACT_DICT_CONST, {"old", "selected", "other"}),
    ),
)
def test_native_dictionary_identity_slots_select_class_alias_and_replace_duplicate(
    tmp_path: Path, enabled: bool, mode: ContainerSensitivityMode, expected: set[str]
) -> None:
    source = dedent(
        """
        class First: pass
        def second(): return "second"
        same = First
        def choose():
            mapping = {First: "old", second: "other", same: "selected"}
            lookup = First
            return mapping[lookup]
        result = choose()
        """
    )
    native: dict[str, object] = {}
    exec(source, native)
    assert native["result"] == "selected"
    run = _project_container_source(
        tmp_path,
        source,
        PointerAnalysisOptions(enable_dict_identity_keys=enabled, container_sensitivity=mode),
    )
    output = _slot_value(run, "sample", ids.SlotKind.VAR, "result")
    assert _tuple_literals(run, output) == expected
    assert output.is_closed_exact()
    pick = next(
        unit
        for sid in run.sym_index.scope_ids_in_project()
        if (unit := run.sym_index.get_scope_unit(sid)).qualname == "sample.choose"
    )
    (allocation,) = (stmt for stmt in pick.stmts if isinstance(stmt, ir.IRAllocObj))
    owner_slot = ids.make_var_slot_desc(pick.scope_id, allocation.target)
    owners = run.pt_solver.get_slot_val(run.intern.intern_slot(owner_slot)).v_exact
    (owner,) = owners
    wildcard = run.intern.intern_slot(ids.make_field_slot_desc(ids.AtomId(owner), None))
    coarse = run.pt_solver.get_slot_val(wildcard)
    assert _tuple_literals(run, coarse) == (set() if expected == {"selected"} else expected)
    for kind, name, expected_value in (
        (ids.AtomKind.CLASS, "sample.First", "selected"),
        (ids.AtomKind.FUNCTION, "sample.second", "other"),
    ):
        key = run.intern.intern_atom(ids.AtomDescriptor(kind, name))
        descriptor = ids.SlotDescriptor(ids.SlotKind.DICT_IDENTITY_KEY, owner, str(key))
        slot = run.intern.intern_slot(descriptor)
        contents = run.pt_solver.get_slot_val(slot)
        expected_contents = {expected_value} if expected == {"selected"} else set()
        assert _tuple_literals(run, contents) == expected_contents


def test_open_identity_lookup_keeps_known_values_and_original_boundary(tmp_path: Path) -> None:
    run = _project_container_source(
        tmp_path,
        """
        class First: pass
        class Other: pass
        def choose():
            mapping = {First: "selected", Other: "other"}
            lookup = First
            return mapping[lookup]
        """,
    )
    pick = next(
        unit
        for sid in run.sym_index.scope_ids_in_project()
        if (unit := run.sym_index.get_scope_unit(sid)).qualname == "sample.choose"
    )
    initial = _slot_value(run, "sample.choose", ids.SlotKind.RET, "return")
    assert _tuple_literals(run, initial) == {"selected"}
    key = run.intern.intern_slot(ids.make_var_slot_desc(pick.scope_id, "lookup"))
    (read,) = (stmt for stmt in pick.stmts if isinstance(stmt, ir.IRLoadSubscr))
    original = run.intern.intern_port(
        ids.OpenBoundaryPort(ids.OpenPortKind.EXTERNAL_MUT, read.stmt_id)
    )
    run.pt_solver.add_base_fact(key, Value.from_open_port(original))
    run.pt_solver.solve_to_fixpoint()
    widened = _slot_value(run, "sample.choose", ids.SlotKind.RET, "return")
    assert _tuple_literals(run, widened) == {"selected", "other"}
    assert widened.omega_open.contains(original)
    (allocation,) = (stmt for stmt in pick.stmts if isinstance(stmt, ir.IRAllocObj))
    heap = _slot_value(run, "sample.choose", ids.SlotKind.VAR, allocation.target)
    (owner,) = heap.v_exact
    wildcard = run.intern.intern_slot(ids.make_field_slot_desc(ids.AtomId(owner), None))
    assert not run.pt_solver.get_slot_val(wildcard).all_known_atoms()


@pytest.mark.parametrize("enabled", (True, False))
def test_unproved_class_keys_keep_native_collisions_and_open_boundaries(
    tmp_path: Path, enabled: bool
) -> None:
    source = dedent(
        """
        class Meta(type):
            def __hash__(cls): return 1
            def __eq__(cls, other): return other == 1
        class Custom(metaclass=Meta): pass
        def choose():
            mapping = {1: "original", Custom: "replacement"}
            return mapping[1]
        result = choose()
        """
    )
    native: dict[str, object] = {}
    exec(source, native)
    assert native["result"] == "replacement"
    run = _project_container_source(
        tmp_path, source, PointerAnalysisOptions(enable_dict_identity_keys=enabled)
    )
    value = _slot_value(run, "sample", ids.SlotKind.VAR, "result")
    assert _tuple_literals(run, value) == {"original", "replacement"}
    assert ids.OpenPortKind.EXT_OPEN_TOP in {
        run.intern.get_port(ids.PortId(port)).kind for port in value.omega_open
    }


def _solve(
    source: str,
    *,
    settle: bool = True,
    authenticate_source: bool = False,
    typed_context_protocol: bool = False,
    rewrite_initializer: Callable[[InclusionConstraint], InclusionConstraint] | None = None,
) -> _Run:
    text = dedent(source)
    tree = ast.parse(text)
    builder = IRAndCFGBuilder(typed_context_protocol=typed_context_protocol)
    units, graphs = builder.build_module("fixture.py", "fixture", text, tree)
    index, intern = ProjectSymbolIndex(), ids.SessionInternTable()
    index.register_module_units(units, graphs, intern, module_trees={units[0].scope_id: tree})
    index.finalize_reexports()
    norm = ConstantQuotientNormalizer(intern)
    solver = IncrementalPointsToSolver(intern, norm, index, StubTamperIndexView())
    constraints = ConservativeConstraintBuilder().build_project_constraints(
        units,
        index,
        intern,
        norm,
        module_trees={units[0].scope_id: tree} if authenticate_source else None,
    )
    if rewrite_initializer is not None:
        constraints = tuple(
            rewrite_initializer(item) if item.literal_typeerror_initializer else item
            for item in constraints
        )
    solver.load_constraints(constraints)
    if settle:
        solver.solve_to_fixpoint()
    return _Run(solver, index, intern, units[0])


def test_discarded_polymorphic_call_becomes_typed_query_and_higher_fanout_wins() -> None:
    run = _solve("""
        def first(): return "first"
        def second(): return "second"
        if condition:
            selected = first
        else:
            selected = second
        selected()
        value = selected()
        copy1 = value
        copy2 = value
    """)
    queries = collect_prioritized_queries(run.index, run.solver, run.intern, 4)
    calls = [stmt for stmt in run.module.stmts if isinstance(stmt, ir.IRCallStmt)]
    assert len(queries) == len(calls) == 2 and calls[0].target is None
    assert [query.stmt_id for query in queries] == [calls[1].stmt_id, calls[0].stmt_id]
    for stmt, query in zip(reversed(calls), queries, strict=True):
        assert query.target_kind is QueryTargetKind.CALL_CALLEE and query.target_slot == run.anchor(
            stmt
        )
        assert run.atom_names(run.solver.get_slot_val(query.target_slot)) == {
            "fixture.first",
            "fixture.second",
        }
        assert run.solver.call_site_evidence(run.module.scope_id, stmt.stmt_id) == (
            CallSiteEvidence(True, False)
        )
    assert collect_prioritized_queries(run.index, run.solver, run.intern, 1) == queries[:1]
    assert collect_prioritized_queries(run.index, run.solver, run.intern, 0) == ()


def test_anchor_redirection_controls_solver_dispatch_and_is_reversible() -> None:
    run = _solve("""
        def first(): return "first"
        def second(): return "second"
        result = first()
    """)
    stmt = run.site("first")
    anchor = run.anchor(stmt)
    assert run.atom_names(run.solver.get_slot_val(anchor)) == {"fixture.first"}
    second = run.index.resolve_qualname("fixture.second")
    assert second is not None
    certificate = ids.CertId(18)
    assert run.solver.redirect_producer_anchor(
        anchor,
        run.module.scope_id,
        (),
        Value.from_exact_atom(second),
        certificate,
        DependencyFingerprint((), frozenset(), 0),
        True,
        True,
    )
    result = run.intern.intern_slot(ids.make_var_slot_desc(run.module.scope_id, "result"))
    assert run.atom_names(run.solver.get_slot_val(result)) == {"'second'"}
    assert {edge.callee_qualname for edge in run.solver.call_edges()} == {"fixture.second"}
    run.solver.invalidate_certificate(certificate)
    assert run.atom_names(run.solver.get_slot_val(result)) == {"'first'"}
    assert {edge.callee_qualname for edge in run.solver.call_edges()} == {"fixture.first"}


def test_active_redirect_ownership_outlives_settlement_with_no_verified_edges() -> None:
    run = _solve("""
        def first(): return 1
        def second(): return 2
        def late(): return 'late'
        result = first()
    """)
    solver = run.solver
    anchor = run.anchor(run.site("first"))
    second = run.index.resolve_qualname("fixture.second")
    late = run.index.resolve_qualname("fixture.late")
    assert second is not None and late is not None
    cert, late_cert = run.intern.alloc_cert_id(), run.intern.alloc_cert_id()
    assert not solver.active_anchor_redirects()
    assert solver.redirect_producer_anchor(
        anchor,
        run.module.scope_id,
        (),
        Value.from_exact_atom(second),
        cert,
        DependencyFingerprint((), frozenset(), 0),
        True,
        True,
    )
    (accepted,) = solver.active_anchor_redirects()
    assert (accepted.cert_id, accepted.anchor) == (cert, anchor)
    assert solver.incoming_producers(anchor) == ()
    stamp = solver.settled_publication()
    assert stamp is not None

    source = run.intern.intern_slot(ids.make_var_slot_desc(run.module.scope_id, "later_source"))
    solver.add_base_fact(source, Value.from_exact_atom(late), late_cert)
    solver.add_edge(source, anchor, EdgeKind.DEFAULT_COARSE_SUB, late_cert)
    assert solver.settled_publication() is None
    assert solver.active_anchor_redirects()[0] is accepted
    solver.solve_to_fixpoint()
    refreshed = solver.settled_publication()
    assert refreshed is not None and refreshed is not stamp
    assert solver.active_anchor_redirects()[0] is accepted
    assert run.atom_names(solver.get_slot_val(anchor)) == {"fixture.second"}

    solver.invalidate_certificate(cert)
    assert not solver.active_anchor_redirects()
    assert run.atom_names(solver.get_slot_val(anchor)) == {"fixture.first", "fixture.late"}
    assert accepted.acceptance_id is not None


def test_active_redirect_reinstallation_keeps_anchor_specific_identity() -> None:
    run = _solve("""
        def first(): return 1
        def second(): return 2
        result = first()
        other = second()
    """)
    solver = run.solver
    first = run.anchor(run.site("first"))
    second = run.anchor(run.site("second"))
    cert = run.intern.alloc_cert_id()
    fp = DependencyFingerprint((), frozenset(), 0)

    def install(anchor: ids.SlotId, fingerprint: DependencyFingerprint = fp) -> bool:
        return solver.redirect_producer_anchor(
            anchor,
            run.module.scope_id,
            (),
            Value.from_exact_atom(ids.TRUE_ATOM_ID),
            cert,
            fingerprint,
            True,
            True,
        )

    assert install(first)
    (initial,) = solver.active_anchor_redirects()
    assert install(second)
    first_record, second_record = solver.active_anchor_redirects()
    assert first_record is initial and second_record.anchor == second
    assert install(first)
    repeated, unchanged = solver.active_anchor_redirects()
    assert (repeated.cert_id, repeated.anchor) == (cert, first)
    assert repeated.acceptance_id is not initial.acceptance_id
    assert unchanged is second_record

    stamp = solver.settled_publication()
    assert stamp is not None
    assert not install(first, replace(fp, config_hash="different-proof"))
    assert not install(second, replace(fp, tamper_epoch=1))

    class IncompleteSources(tuple[ids.SlotId, ...]):
        def __iter__(self) -> Iterator[ids.SlotId]:
            yield second
            raise RuntimeError("incomplete verified sources")

    with pytest.raises(RuntimeError, match="incomplete verified sources"):
        solver.redirect_producer_anchor(
            first,
            run.module.scope_id,
            IncompleteSources(),
            Value.from_exact_atom(ids.FALSE_ATOM_ID),
            cert,
            fp,
            True,
            True,
        )
    assert solver.settled_publication() is stamp
    assert solver.active_anchor_redirects() == (repeated, unchanged)
    solver.invalidate_certificate(cert)
    assert not solver.active_anchor_redirects()
    assert not install(first) and not install(second)
    assert not solver.active_anchor_redirects()


def test_active_redirect_witness_reports_budget_truncated_installation() -> None:
    solver, intern = _scheduled(WorklistSchedulePolicy.FIFO, max_steps=1_000)
    slots = [
        intern.intern_slot(ids.make_var_slot_desc(ScopeId(0), f"chain{position}"))
        for position in range(1_003)
    ]
    for previous, following in pairwise(slots):
        solver.add_edge(previous, following, EdgeKind.BASE_INCLUSION)
    cert = intern.alloc_cert_id()
    expected = Value.from_exact_atom(ids.TRUE_ATOM_ID)
    assert solver.redirect_producer_anchor(
        slots[0],
        ScopeId(0),
        (),
        expected,
        cert,
        DependencyFingerprint((), frozenset(), 0),
        True,
        True,
    )
    (capture,) = solver.active_anchor_redirects()
    assert capture.anchor == slots[0] and capture.cert_id == cert
    assert solver.settled_publication() is None and solver.get_slot_val(slots[-1]).omega_open
    assert solver.solve_to_fixpoint() == 3
    assert solver.settled_publication() is not None
    assert solver.active_anchor_redirects()[0] is capture
    assert solver.get_slot_val(slots[-1]) == expected


def test_producer_index_matches_active_and_conditional_incidence_during_revocation() -> None:
    run = _solve("pass")
    solver = run.solver
    labels = (
        "direct",
        "coarse",
        "overlap",
        "conditional",
        "owned",
        "first",
        "second",
        "late_coarse",
        "late_conditional",
        "anchor",
    )
    slots = {
        name: run.intern.intern_slot(ids.make_var_slot_desc(run.module.scope_id, name))
        for name in labels
    }
    anchor = slots["anchor"]

    def check(*names: str) -> None:
        scanned = {
            edge.src for edges in solver._out_edges.values() for edge in edges if edge.dst == anchor
        }
        scanned.update(
            src for src, destinations in solver._dependencies.items() if anchor in destinations
        )
        expected = tuple(sorted(slots[name] for name in names))
        assert solver.incoming_producers(anchor) == tuple(sorted(scanned)) == expected
        assert solver.incoming_producers(slots["coarse"]) == ()

    direct, coarse = EdgeKind.BASE_INCLUSION, EdgeKind.DEFAULT_COARSE_SUB
    certified = EdgeKind.CERTIFIED_REDIRECT
    coarse_owner, primary, sibling = map(ids.CertId, (10, 11, 12))
    solver.add_edge(slots["direct"], anchor, direct)
    solver.add_edge(slots["direct"], anchor, direct)
    solver.add_edge(slots["coarse"], anchor, coarse)
    solver.add_edge(slots["overlap"], anchor, coarse)
    solver.add_edge(slots["owned"], anchor, coarse, coarse_owner)
    solver._derive(anchor, Value.bottom(), slots["conditional"], slots["overlap"])
    solver._derive(anchor, Value.bottom(), slots["conditional"])
    check("direct", "coarse", "overlap", "conditional", "owned")

    assert solver.redirect_producer_anchor(
        anchor,
        run.module.scope_id,
        (slots["first"], slots["second"]),
        Value.from_exact_atom(ids.TRUE_ATOM_ID),
        primary,
        DependencyFingerprint((), frozenset(), 0),
        True,
        True,
    )
    (redirect,) = solver.active_anchor_redirects()
    assert redirect.cert_id == primary
    solver.add_edge(slots["second"], anchor, certified, sibling)
    solver.add_edge(slots["late_coarse"], anchor, coarse)
    solver._derive(anchor, Value.bottom(), slots["late_conditional"], slots["late_conditional"])
    check("direct", "overlap", "conditional", "first", "second", "late_conditional")

    solver.invalidate_certificate(coarse_owner)
    assert solver.active_anchor_redirects() == (redirect,)
    restored = ("direct", "coarse", "overlap", "conditional", "late_coarse", "late_conditional")
    check(*restored, "first", "second")
    solver.invalidate_certificate(primary)
    assert not solver.active_anchor_redirects()
    check(*restored, "second")
    solver.invalidate_certificate(sibling)
    check(*restored)


def test_class_init_bindings_count_settled_constructor_calls_and_exclude_explicit_calls() -> None:
    run = _solve(
        """
        class Box:
            def __init__(self, payload="default"):
                self.payload = payload
        first = Box()
        second = Box("second")
        first.__init__("manual")
        """,
        settle=False,
        authenticate_source=True,
    )
    solver = run.solver
    assert solver.class_init_binding_count() == 0
    solver.solve_to_fixpoint()
    assert solver.class_init_binding_count() == 2
    (initializer,) = (
        unit
        for sid in run.index.scope_ids_in_project()
        if (unit := run.index.get_scope_unit(sid)).qualname == "fixture.Box.__init__"
    )
    payload = run.intern.intern_slot(
        ids.SlotDescriptor(ids.SlotKind.PARAM, initializer.scope_id, "payload")
    )
    assert run.atom_names(solver.get_slot_val(payload)) == {"'default'", "'second'", "'manual'"}
    solver.solve_to_fixpoint()
    assert solver.class_init_binding_count() == 2


def test_class_init_bindings_distinguish_exact_receivers_at_one_inherited_hook() -> None:
    run = _solve(
        """
        class Parent:
            def __init__(self): pass
        class Left(Parent): pass
        class Right(Parent): pass
        if unknown:
            constructor = Left
        else:
            constructor = Right
        result = constructor()
        """,
        authenticate_source=True,
    )
    assert run.solver.class_init_binding_count() == 2
    hook_edges = {
        (site, edge.callee_qualname)
        for site, edge in run.solver.call_edges_by_statement()
        if edge.callee_qualname == "fixture.Parent.__init__"
    }
    assert hook_edges == {(run.site("constructor").stmt_id, "fixture.Parent.__init__")}


@pytest.mark.parametrize(
    ("declaration", "call"),
    (
        ("class Box: pass", "Box()"),
        ("class Box:\n    def __init__(self, payload): pass", "Box()"),
        ("class Box:\n    def __init__(self, payload): pass", "Box(*unknown)"),
        ("class Box:\n    def __init__(self, payload): pass", 'Box(open("input"))'),
        ("class Box:\n    def __init__(self, *payload): pass", "Box(1)"),
        ("class Box(metaclass=unknown):\n    def __init__(self): pass", "Box()"),
    ),
)
def test_class_init_bindings_exclude_default_rejected_and_unresolved_calls(
    declaration: str, call: str
) -> None:
    run = _solve(f"{declaration}\nresult = {call}\n", authenticate_source=True)
    assert run.solver.class_init_binding_count() == 0


def test_class_init_bindings_exclude_executed_initializer_with_non_none_return() -> None:
    source = dedent(
        """
        events = []
        class Box:
            def __init__(self):
                events.append("entered")
                return 1
        result = Box()
        """
    )
    native: dict[str, object] = {}
    with pytest.raises(TypeError, match="should return None"):
        exec(compile(source, "fixture.py", "exec", dont_inherit=True), native)
    assert native["events"] == ["entered"]
    run = _solve(source, authenticate_source=True)
    edges = {edge.callee_qualname for edge in run.solver.call_edges()}
    assert "fixture.Box.__init__" in edges
    assert run.solver.class_init_binding_count() == 0


def test_class_init_bindings_exclude_synthetic_entry_parameters() -> None:
    run = _solve(
        "class Box:\n    def __init__(self): pass\n", settle=False, authenticate_source=True
    )
    box = run.index.resolve_qualname("fixture.Box")
    assert box is not None
    site, caller = StmtId(-30), ScopeId(-30)
    callee = run.intern.intern_slot(ids.make_call_target_slot_desc(site))
    run.solver.load_constraints(
        (
            InclusionConstraint(
                ConstraintKind.BASE_FACT, site, caller, None, callee, Value.from_exact_atom(box)
            ),
            InclusionConstraint(
                ConstraintKind.CALL, site, caller, callee, None, synthetic_entry=True
            ),
        )
    )
    run.solver.solve_to_fixpoint()
    (initializer,) = (
        unit
        for sid in run.index.scope_ids_in_project()
        if (unit := run.index.get_scope_unit(sid)).qualname == "fixture.Box.__init__"
    )
    receiver = run.intern.intern_slot(
        ids.SlotDescriptor(ids.SlotKind.PARAM, initializer.scope_id, "self")
    )
    assert run.atom_names(run.solver.get_slot_val(receiver)) == {"fixture.Box"}
    assert run.solver.class_init_binding_count() == 0


def test_class_init_bindings_follow_widened_callee_and_rederive_after_revocation() -> None:
    run = _solve(
        "class Box:\n    def __init__(self): pass\nresult = Box()\n", authenticate_source=True
    )
    solver = run.solver
    assert solver.class_init_binding_count() == 1
    call = run.site("Box")
    port = run.intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, call.stmt_id))
    certificate = run.intern.alloc_cert_id()
    solver.add_base_fact(run.anchor(call), Value.from_open_port(port), certificate)
    assert solver.class_init_binding_count() == 0
    solver.solve_to_fixpoint()
    assert solver.class_init_binding_count() == 0
    solver.invalidate_certificate(certificate)
    assert solver.class_init_binding_count() == 1


def test_class_init_bindings_exclude_unproved_eager_annotation_replacement(tmp_path: Path) -> None:
    source = dedent(
        """
        events = []
        class Box:
            def __init__(self): events.append("original")
        def replacement(self): events.append("replacement")
        def declared(p: setattr(Box, "__init__", replacement)): pass
        result = Box()
        """
    )
    native: dict[str, object] = {}
    exec(compile(source, "sample.py", "exec", dont_inherit=True), native)
    assert native["events"] == ["replacement"]
    run = _project_container_source(tmp_path, source)
    assert "sample.Box.__init__" in {edge.callee_qualname for edge in run.pt_solver.call_edges()}
    assert run.pt_solver.class_init_binding_count() == 0


def test_class_init_bindings_hide_prior_counts_during_budget_exhaustion(tmp_path: Path) -> None:
    output = _project_container_source(
        tmp_path,
        "class Box:\n    def __init__(self): pass\nresult = Box()\n",
        PointerAnalysisOptions(max_solver_steps=1_000),
    )
    solver, intern = output.pt_solver, output.intern
    assert solver.class_init_binding_count() == 1
    initial = solver.settled_publication()
    assert initial is not None
    (module,) = (
        scope
        for scope in output.sym_index.scope_ids_in_project()
        if output.sym_index.get_scope_unit(scope).kind is ir.ScopeKind.MODULE
    )
    slots = [
        intern.intern_slot(ids.make_var_slot_desc(module, f"$budget:{index}"))
        for index in range(1_003)
    ]
    for left, right in pairwise(slots):
        solver.add_edge(left, right, EdgeKind.BASE_INCLUSION)
    solver.add_base_fact(slots[0], Value.from_exact_atom(ids.NONE_ATOM_ID))
    assert solver.settled_publication() is None
    assert solver.solve_to_fixpoint() == 1_000
    assert solver.class_init_binding_count() == 0
    before = intern.atom_count(), intern.slot_count()
    with patch.object(solver, "_settled", True):
        assert solver.settled_publication() is None
    assert (intern.atom_count(), intern.slot_count()) == before
    assert 0 < solver.solve_to_fixpoint() < 1_000
    assert solver.class_init_binding_count() == 1
    final = solver.settled_publication()
    assert final is not None and final is not initial


def test_constructor_rederives_when_property_dispatch_changes(tmp_path: Path) -> None:
    source = """
        def substitute(getter): return getter
        class Resource:
            @property
            def label(self): return 11
        result = Resource()
    """
    (tmp_path / "fixture.py").write_text(dedent(source), encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    index = output.sym_index
    units = tuple(map(index.get_scope_unit, index.scope_ids_in_project()))
    module = next(unit for unit in units if unit.qualname == "fixture")
    run = _Run(output.pt_solver, index, output.intern, module)
    cls = next(
        unit
        for unit in map(run.index.get_scope_unit, run.index.scope_ids_in_project())
        if unit.qualname == "fixture.Resource"
    )
    decorate = next(stmt for stmt in cls.stmts if isinstance(stmt, ir.IRCallStmt))
    anchor = run.anchor(decorate)
    result = run.intern.intern_slot(ids.make_var_slot_desc(run.module.scope_id, "result"))
    assert run.atom_names(run.solver.get_slot_val(anchor)) == {"builtins.property"}
    assert run.atom_names(run.solver.get_slot_val(result)) == {"fixture.Resource"}

    substitute = run.index.resolve_qualname("fixture.substitute")
    assert substitute is not None
    cert = ids.CertId(19)
    assert run.solver.redirect_producer_anchor(
        anchor,
        cls.scope_id,
        (),
        Value.from_exact_atom(substitute),
        cert,
        DependencyFingerprint((), frozenset(), 0),
        True,
        True,
    )
    value = run.solver.get_slot_val(result)
    assert value.omega_open and not value.all_known_atoms()
    run.solver.invalidate_certificate(cert)
    assert run.atom_names(run.solver.get_slot_val(result)) == {"fixture.Resource"}


def test_per_site_state_waits_for_fixpoint_and_unmatched_callers_stay_open() -> None:
    run = _solve("""
        def handler(): return None
        handler()
        unresolved()
    """)
    known, unknown = run.site("handler"), run.site("unresolved")
    sid = run.module.scope_id
    assert run.solver.call_site_evidence(sid, known.stmt_id) == CallSiteEvidence(True, False)
    assert run.solver.call_site_evidence(sid, unknown.stmt_id) == CallSiteEvidence(False, True)
    handler = next(
        scope_id
        for scope_id in run.index.scope_ids_in_project()
        if run.index.get_scope_unit(scope_id).qualname == "fixture.handler"
    )
    assert not run.solver.is_all_callers_closed(handler)
    port = run.intern.intern_port(
        ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, known.stmt_id)
    )
    run.solver.add_base_fact(run.anchor(known), Value.from_open_port(port))
    assert run.solver.call_site_evidence(sid, known.stmt_id) == CallSiteEvidence(False, True)
    run.solver.solve_to_fixpoint()
    assert run.solver.call_site_evidence(sid, known.stmt_id) == CallSiteEvidence(False, True)
    assert run.solver.get_slot_val(run.anchor(known)).omega_open.contains(port)


def test_reflection_queries_use_resolved_symbol_and_relevant_argument_slot() -> None:
    run = _solve("""
        from importlib import import_module as load
        if condition:
            name = "first"
        else:
            name = "second"
        load(name=name)
        getattr(receiver, name)
        value = receiver.field
        item = receiver[name]
        def shadow(obj, name): return None
        shadow(receiver, name)
    """)
    queries = collect_prioritized_queries(run.index, run.solver, run.intern, 20)
    reflected = [
        query for query in queries if query.target_kind is QueryTargetKind.REFLECT_ARGUMENT
    ]
    assert {query.stmt_id for query in reflected} == {
        run.site("load").stmt_id,
        run.site("getattr").stmt_id,
    }
    name_slot = run.intern.intern_slot(ids.make_var_slot_desc(run.module.scope_id, "name"))
    assert {query.target_slot for query in reflected} == {name_slot}
    loads = [query for query in queries if query.target_kind is QueryTargetKind.LOAD_RESULT]
    assert len(loads) == 2


def test_typed_call_demand_uses_function_identity_despite_runtime_type_projection() -> None:
    run = _solve("""
        def first(): return None
        def second(): return None
        if condition:
            target = first
        else:
            target = second
        target()
    """)
    stmt = run.site("target")
    query = QuerySpec(
        stmt.stmt_id,
        run.module.scope_id,
        run.anchor(stmt),
        QueryObsKind.RUNTIME_TYPE,
        target_kind=QueryTargetKind.CALL_CALLEE,
    )
    decision = FastPathRouter().evaluate_query(query, run.solver, run.intern, consumer_count=1)
    assert not decision.is_fast_path and decision.projected_cardinality == 2


def test_bottom_callee_opens_result_even_with_an_existing_return_fact() -> None:
    run = _solve("result = unresolved()", settle=False)
    call = run.site("unresolved")
    slot = run.intern.intern_slot(ids.make_anchor_slot_desc(call.stmt_id))
    run.solver.add_base_fact(slot, Value.from_exact_atom(ids.NONE_ATOM_ID))
    run.solver.solve_to_fixpoint()
    result = run.solver.get_slot_val(slot)
    assert result.v_exact.contains(ids.NONE_ATOM_ID) and result.omega_open


def test_heuristic_callee_keeps_target_query_and_scope_open() -> None:
    run = _solve("def known(): return None\nunresolved()", settle=False)
    name = run.index.resolve_qualname("fixture.known")
    assert name is not None
    call = run.site("unresolved")
    value = Value(v_heur=Value.from_exact_atom(name).v_exact)
    run.solver.add_base_fact(run.anchor(call), value)
    run.solver.solve_to_fixpoint()
    assert run.solver.call_site_evidence(run.module.scope_id, call.stmt_id) == (
        CallSiteEvidence(False, True)
    )
    (query,) = collect_prioritized_queries(run.index, run.solver, run.intern, 1)
    assert query.target_kind is QueryTargetKind.CALL_CALLEE
    decision = FastPathRouter().evaluate_query(query, run.solver, run.intern, consumer_count=1)
    assert decision.reason == "heuristic_witness"


def _scheduled(
    policy: WorklistSchedulePolicy, max_steps: int = 200_000
) -> tuple[IncrementalPointsToSolver, ids.SessionInternTable]:
    intern = ids.SessionInternTable()
    solver = IncrementalPointsToSolver(
        intern,
        ConstantQuotientNormalizer(intern),
        StubSymbolIndexView(),
        StubTamperIndexView(),
        options=PointerAnalysisOptions(worklist_schedule_policy=policy, max_solver_steps=max_steps),
    )
    return solver, intern


def _drain_order(solver: IncrementalPointsToSolver) -> list[ids.SlotId]:
    visited = []
    take = solver._ordering.take

    def record(
        queue: deque[ids.SlotId],
        pending: set[ids.SlotId],
        consumer: Callable[[ids.SlotId], ScopeId],
    ) -> ids.SlotId:
        source = take(queue, pending, consumer)
        visited.append(source)
        return source

    with patch.object(solver._ordering, "take", side_effect=record):
        solver.solve_to_fixpoint()
    return visited


@pytest.mark.parametrize(
    ("policy", "indices"),
    (
        (WorklistSchedulePolicy.FIFO, [0, 1, 2, 3]),
        (WorklistSchedulePolicy.LIFO_SCC_PRIORITY, [3, 2, 1, 0]),
        (WorklistSchedulePolicy.CONSUMER_FAIR, [2, 0, 3, 1]),
    ),
)
def test_real_worklist_policies_produce_distinct_orders_and_same_facts(
    policy: WorklistSchedulePolicy, indices: list[int]
) -> None:
    solver, intern = _scheduled(policy)
    slots = [
        intern.intern_slot(ids.make_var_slot_desc(ScopeId(owner), f"value{index}"))
        for index, owner in enumerate((2, 2, 1, 3))
    ]
    fact = Value.from_exact_atom(ids.NONE_ATOM_ID)
    for slot in slots:
        solver.add_base_fact(slot, fact)
    assert _drain_order(solver) == [slots[index] for index in indices]
    assert all(solver.get_slot_val(slot) == fact for slot in slots)


def test_scc_affinity_keeps_active_cycle_ahead_of_other_pending_sources() -> None:
    solver, intern = _scheduled(WorklistSchedulePolicy.LIFO_SCC_PRIORITY)
    left, unrelated, right = [
        intern.intern_slot(ids.make_var_slot_desc(ScopeId(0), name))
        for name in ("left", "unrelated", "right")
    ]
    solver.add_edge(left, right, EdgeKind.BASE_INCLUSION)
    solver.add_edge(right, left, EdgeKind.BASE_INCLUSION)
    for slot in (left, unrelated, right):
        solver.add_base_fact(slot, Value.from_exact_atom(ids.NONE_ATOM_ID))
    assert _drain_order(solver) == [right, left, unrelated]


def test_scc_priority_preserves_cycles_with_inclusion_and_dependency_edges() -> None:
    solver, intern = _scheduled(WorklistSchedulePolicy.LIFO_SCC_PRIORITY)
    root, left, right, sink = (
        intern.intern_slot(ids.make_var_slot_desc(ScopeId(0), name))
        for name in ("root", "left", "right", "sink")
    )
    for source, destination in pairwise((root, left, right, sink)):
        solver.add_edge(source, destination, EdgeKind.BASE_INCLUSION)
    solver._add_dependency(right, left)
    value = Value.from_exact_atom(ids.NONE_ATOM_ID)
    for slot in (sink, root, left, right):
        solver.add_base_fact(slot, value)

    assert _drain_order(solver) == [right, left, root, sink]
    assert solver._ordering.components == {
        left: frozenset((left, right)),
        right: frozenset((left, right)),
    }
    assert all(solver.get_slot_val(slot) == value for slot in (root, left, right, sink))


def test_scc_priority_reuses_components_until_active_incidence_changes() -> None:
    solver, intern = _scheduled(WorklistSchedulePolicy.LIFO_SCC_PRIORITY)
    left, right = (
        intern.intern_slot(ids.make_var_slot_desc(ScopeId(0), name)) for name in ("left", "right")
    )
    first, last = ids.CertId(1), ids.CertId(2)
    edge = EdgeKind.BASE_INCLUSION
    solver.add_edge(left, right, edge)
    solver.add_edge(right, left, edge, first)
    solver.add_edge(right, left, edge, last)
    cycle = frozenset((left, right))
    with patch.object(solver._ordering, "refresh", wraps=solver._ordering.refresh) as refresh:
        solver.add_base_fact(left, Value.from_exact_atom(ids.NONE_ATOM_ID))
        assert _drain_order(solver) == [left, right]
        assert refresh.call_count == 1 and solver._ordering.components == {
            left: cycle,
            right: cycle,
        }
        assert refresh.call_args.args[2] is solver._incoming_sources

        solver.add_base_fact(right, Value.from_exact_atom(ids.TRUE_ATOM_ID))
        assert _drain_order(solver) == [right, left]
        solver.invalidate_certificate(first)
        assert refresh.call_count == 1 and solver._ordering.components == {
            left: cycle,
            right: cycle,
        }

        solver.invalidate_certificate(last)
        assert refresh.call_count == 2 and not solver._ordering.components
        solver._add_dependency(right, left)
        solver.add_base_fact(left, Value.from_exact_atom(ids.FALSE_ATOM_ID))
        assert _drain_order(solver) == [left, right]
        assert refresh.call_count == 3 and solver._ordering.components == {
            left: cycle,
            right: cycle,
        }


@pytest.mark.parametrize("conditional", (False, True))
def test_scc_refresh_retains_forward_index_for_foreign_slot_ids(conditional: bool) -> None:
    observed: list[int] = []

    class ObservedSlot(int):
        def __hash__(self) -> int:
            observed.append(int(self))
            return super().__hash__()

    solver, intern = _scheduled(WorklistSchedulePolicy.LIFO_SCC_PRIORITY)
    left, right = (
        intern.intern_slot(ids.make_var_slot_desc(ScopeId(0), name)) for name in ("left", "right")
    )
    foreign = ids.SlotId(ObservedSlot(right))
    solver.add_edge(left, right, EdgeKind.BASE_INCLUSION)
    if conditional:
        solver._add_dependency(foreign, left)
    else:
        solver.add_edge(foreign, left, EdgeKind.BASE_INCLUSION)

    fact = Value.from_exact_atom(ids.NONE_ATOM_ID)
    with patch.object(solver._ordering, "refresh", wraps=solver._ordering.refresh) as refresh:
        solver.add_base_fact(left, fact)
        observed.clear()
        assert _drain_order(solver) == [left, right]
        assert refresh.call_args.args[2] is None
        assert observed
    cycle = frozenset((left, right))
    assert solver._ordering.components == {left: cycle, right: cycle}
    assert solver.get_slot_val(left) == solver.get_slot_val(right) == fact


def test_consumer_fair_rotates_across_outgoing_scope_ownership() -> None:
    solver, intern = _scheduled(WorklistSchedulePolicy.CONSUMER_FAIR)
    first, second = (
        intern.intern_slot(ids.make_var_slot_desc(ScopeId(scope), variable))
        for scope, variable in ((1, "first"), (2, "second"))
    )
    last, early = (
        intern.intern_slot(ids.make_var_slot_desc(ScopeId(scope), "destination"))
        for scope in (20, 10)
    )
    solver.add_edge(first, last, EdgeKind.BASE_INCLUSION)
    solver.add_edge(second, early, EdgeKind.BASE_INCLUSION)
    for slot in (first, second):
        solver.add_base_fact(slot, Value.from_exact_atom(ids.NONE_ATOM_ID))
    assert _drain_order(solver)[:2] == [second, first]


def test_open_seed_site_rank_keeps_ties_and_promotes_duplicate_sites() -> None:
    solver, intern = _scheduled(WorklistSchedulePolicy.FIFO)
    first = intern.intern_slot(ids.make_var_slot_desc(ScopeId(0), "first"))
    second = intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.RET, ScopeId(0), "second"))
    third = intern.intern_slot(ids.make_var_slot_desc(ScopeId(0), "third"))
    reflection, dynamic, external, config, later = map(StmtId, (10, 20, 30, 40, 25))
    anchor = intern.intern_slot(ids.make_call_target_slot_desc(reflection))
    builtin = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.BUILTIN_FUNC, "builtins.getattr"))
    solver.add_base_fact(anchor, Value.from_exact_atom(builtin))

    ports = tuple(
        intern.intern_port(ids.OpenBoundaryPort(kind, site))
        for kind, site in (
            (ids.OpenPortKind.EXT_OPEN_TOP, external),
            (ids.OpenPortKind.DYNAMIC_EVAL, dynamic),
            (ids.OpenPortKind.EXTERNAL_MUT, reflection),
            (ids.OpenPortKind.DYNAMIC_EVAL, reflection),
            (ids.OpenPortKind.UNRESOLVED_CONFIG, config),
            (ids.OpenPortKind.UNRESOLVED_PARAM, later),
        )
    )
    for slot, indices in ((first, (0, 1, 2, 3, 4, 5)), (second, (0, 3)), (third, (0, 3, 4))):
        solver.add_base_fact(slot, Value(omega_open=bitset_from_ints(ports[n] for n in indices)))

    assert collect_prioritized_seed_sites(solver, intern) == (
        (first, reflection, "first"),
        (third, reflection, "third"),
        (second, reflection, "second"),
        (first, dynamic, "first"),
        (first, config, "first"),
        (third, config, "third"),
        (first, external, "first"),
        (first, later, "first"),
        (second, external, "second"),
        (third, external, "third"),
    )


def test_worklist_budget_marks_published_values_open_and_resumes_without_taint() -> None:
    solver, intern = _scheduled(WorklistSchedulePolicy.FIFO, max_steps=1_000)
    slots = [
        intern.intern_slot(ids.make_var_slot_desc(ScopeId(0), f"value{position}"))
        for position in range(1_003)
    ]
    for src, dst in pairwise(slots):
        solver.add_edge(src, dst, EdgeKind.BASE_INCLUSION)
    expected = Value.from_exact_atom(ids.NONE_ATOM_ID)
    solver.add_base_fact(slots[0], expected)
    assert solver.solve_to_fixpoint() == 1_000
    partial = solver.get_slot_val(slots[0])
    assert partial.v_exact == expected.v_exact
    assert solver.get_slot_val(slots[-1]).omega_open
    assert {intern.get_port(ids.PortId(port)).kind for port in partial.omega_open} == {
        ids.OpenPortKind.TRUNCATED_SLICE,
    }
    copied = intern.intern_slot(ids.make_var_slot_desc(ScopeId(0), "copied"))
    solver.add_edge(slots[0], copied, EdgeKind.BASE_INCLUSION)
    assert 0 < solver.solve_to_fixpoint() < 1_000
    assert solver.get_slot_val(slots[-1]) == solver.get_slot_val(copied) == expected


@pytest.mark.parametrize(
    "unsafe",
    (
        "class Child(Left): pass\nChild.__bases__ = (Right,)\n",
        "if condition:\n    base = Left\nelse:\n    base = Right\nclass Child(base): pass\n",
        "class Child(Left, metaclass=unknown): pass\n",
        "class Child(Left): pass\nopaque_call()\n",
        "class Hooked(Left):\n    def __init_subclass__(cls): pass\nclass Child(Hooked): pass\n",
    ),
)
def test_mro_refuses_unproved_base_order(unsafe: str) -> None:
    run = _solve("class Left: pass\nclass Right: pass\n" + unsafe)
    cls = run.index.resolve_qualname("fixture.Child")
    assert cls is not None and run.solver.resolve_class_mro(cls) == ()


def test_late_attribute_write_updates_only_the_relevant_mro_veto() -> None:
    source = "class Left: pass\nclass Right: pass\nclass Child(Left): pass\n"
    native: dict[str, object] = {}
    exec(source + "observed = [cls.__name__ for cls in Child.__mro__]\n", native)
    run = _solve(source)
    child = run.index.resolve_qualname("fixture.Child")
    assert child is not None
    order = run.solver.resolve_class_mro(child)
    assert [run.intern.get_atom(atom).qualname.rpartition(".")[2] for atom in order] == native[
        "observed"
    ]

    write = InclusionConstraint(
        ConstraintKind.STORE_ATTR,
        StmtId(9_999),
        run.module.scope_id,
        None,
        None,
        member_name="ordinary_member",
    )
    run.solver.load_constraints((write,))
    run.solver.solve_to_fixpoint()
    assert run.solver.resolve_class_mro(child) == order
    run.solver.load_constraints((replace(write, stmt_id=StmtId(10_000), member_name="__bases__"),))
    run.solver.solve_to_fixpoint()
    exec("Child.__bases__ = (Right,)\nobserved = [cls.__name__ for cls in Child.__mro__]", native)
    assert native["observed"] == ["Child", "Right", "object"]
    assert run.solver.resolve_class_mro(child) == ()


def test_default_binding_uses_an_outer_cell_and_replays_its_producer() -> None:
    run = _solve(
        """
        def factory(outer):
            def observe(): return outer
            def use(item=outer): return item
            return use()
        result = factory("defining")
    """,
        settle=False,
    )
    units = [run.index.get_scope_unit(sid) for sid in run.index.scope_ids_in_project()]
    outer = next(unit for unit in units if unit.qualname == "fixture.factory")
    inner = next(unit for unit in units if unit.qualname.endswith(".use"))
    site = next(stmt for stmt in outer.stmts if isinstance(stmt, ir.IRCallStmt))
    target = run.index.resolve_qualname(inner.qualname)
    assert target is not None
    # The existing producer spells nested atoms without the lexical <locals> marker.
    assert run.solver.redirect_producer_anchor(
        run.anchor(site),
        outer.scope_id,
        (),
        Value.from_exact_atom(target),
        ids.CertId(30),
        DependencyFingerprint((), frozenset(), 0),
        True,
        True,
    )
    result = run.intern.intern_slot(ids.make_var_slot_desc(run.module.scope_id, "result"))
    assert run.atom_names(run.solver.get_slot_val(result)) == {"'defining'"}
    cell = dict(outer.cell_bindings)["outer"]
    default_slot = run.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.CELL, cell, ""))
    parameter = run.intern.intern_slot(
        ids.SlotDescriptor(ids.SlotKind.PARAM, inner.scope_id, "item")
    )
    assert default_slot in run.solver.incoming_producers(parameter)
    atom = run.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_STR, "'additional'"))
    cert = ids.CertId(31)
    run.solver.add_base_fact(default_slot, Value.from_exact_atom(atom), cert)
    run.solver.solve_to_fixpoint()
    assert run.atom_names(run.solver.get_slot_val(result)) == {"'defining'", "'additional'"}
    run.solver.invalidate_certificate(cert)
    assert run.atom_names(run.solver.get_slot_val(result)) == {"'defining'"}


def test_unproved_starred_shape_keeps_parameter_and_site_open() -> None:
    run = _solve("def f(value): return value\nargs = (True,)\nresult = f(*args)\n")
    call = run.site("f")
    evidence = run.solver.call_site_evidence(run.module.scope_id, call.stmt_id)
    assert evidence.callee_closed and evidence.opaque_effect and not evidence.binding_errors
    result = run.intern.intern_slot(ids.make_var_slot_desc(run.module.scope_id, "result"))
    value = run.solver.get_slot_val(result)
    assert value.omega_open and not value.v_exact


def test_heuristic_callee_does_not_promote_argument_flow_to_exact() -> None:
    run = _solve("def target(value): return value\nresult = unresolved('argument')", settle=False)
    atom = run.index.resolve_qualname("fixture.target")
    assert atom is not None
    call = run.site("unresolved")
    run.solver.add_base_fact(run.anchor(call), Value(v_heur=Value.from_exact_atom(atom).v_exact))
    run.solver.solve_to_fixpoint()
    scope = next(
        sid
        for sid in run.index.scope_ids_in_project()
        if run.index.get_scope_unit(sid).qualname == "fixture.target"
    )
    parameter = run.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.PARAM, scope, "value"))
    bound = run.solver.get_slot_val(parameter)
    assert not bound.v_exact and run.atom_names(bound) == {"'argument'"}
    result = run.intern.intern_slot(ids.make_var_slot_desc(run.module.scope_id, "result"))
    output = run.solver.get_slot_val(result)
    assert output.omega_open and not output.v_exact and run.atom_names(output) == {"'argument'"}


def test_heuristic_receiver_does_not_certify_heap_reads_or_writes() -> None:
    run = _solve(
        "known.field = 'exact'\n"
        "hint.field = 'heuristic'\n"
        "exact_read = known.field\n"
        "heuristic_read = hint.field\n",
        settle=False,
    )
    receiver = run.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, "fixture.Carrier"))
    exact = Value.from_exact_atom(receiver)
    opened = run.intern.intern_port(
        ids.OpenBoundaryPort(ids.OpenPortKind.UNRESOLVED_PARAM, StmtId(0))
    )

    def variable(name: str) -> ids.SlotId:
        return run.intern.intern_slot(ids.make_var_slot_desc(run.module.scope_id, name))

    run.solver.add_base_fact(variable("known"), exact)
    run.solver.add_base_fact(
        variable("hint"), replace(Value.from_open_port(opened), v_heur=exact.v_exact)
    )
    run.solver.solve_to_fixpoint()
    known = run.solver.get_slot_val(variable("exact_read"))
    assert run.atom_names(Value(v_exact=known.v_exact)) == {"'exact'"}
    assert run.atom_names(Value(v_heur=known.v_heur)) == {"'heuristic'"}
    hinted = run.solver.get_slot_val(variable("heuristic_read"))
    assert not hinted.v_exact and hinted.omega_open.contains(opened)
    assert run.atom_names(hinted) == {"'exact'", "'heuristic'"}


def test_deferred_dictionary_retains_exact_initializers_on_heuristic_read(tmp_path: Path) -> None:
    source = dedent("""
        class First: pass
        class Other: pass
        def choose():
            mapping = {First: 'selected', Other: 'other'}
            lookup = First
            return mapping[lookup]
        def candidate():
            return hint[First]
        """)
    native: dict[str, object] = {}
    exec(compile(source + "selected = choose()\n", "sample.py", "exec", dont_inherit=True), native)
    assert native["selected"] == "selected"
    output = _project_container_source(tmp_path, source)
    solver, intern, index = output.pt_solver, output.intern, output.sym_index
    scopes = {
        unit.qualname: unit for unit in map(index.get_scope_unit, index.scope_ids_in_project())
    }
    pick = scopes["sample.choose"]
    (allocation,) = (stmt for stmt in pick.stmts if isinstance(stmt, ir.IRAllocObj))
    receiver = _slot_value(output, pick.qualname, ids.SlotKind.VAR, allocation.target)
    (owner,) = receiver.v_exact
    layout = solver._dictionary_layouts[ids.AtomId(owner)]
    assert layout is not None and layout.defer_initial_fields
    hint = intern.intern_slot(ids.make_var_slot_desc(scopes["sample"].scope_id, "hint"))
    solver.add_base_fact(hint, Value(v_heur=receiver.v_exact))
    solver.solve_to_fixpoint()
    selected = _slot_value(output, pick.qualname, ids.SlotKind.RET, "return")
    assert selected.is_closed_exact() and _tuple_literals(output, selected) == {"selected"}
    hinted = _slot_value(output, "sample.candidate", ids.SlotKind.RET, "return")
    assert not hinted.v_exact
    assert {intern.get_atom(ids.AtomId(atom)).const_val for atom in hinted.v_heur} == {
        "selected",
        "other",
    }


def test_heuristic_context_manager_keeps_special_hook_anchor_open() -> None:
    run = _solve(
        """
        class Context:
            def __enter__(self): return self
            def __exit__(self, typ, value, trace): return False
        with hint:
            pass
        """,
        settle=False,
        typed_context_protocol=True,
    )
    receiver = run.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, "fixture.Context"))
    run.solver.add_base_fact(
        run.intern.intern_slot(ids.make_var_slot_desc(run.module.scope_id, "hint")),
        Value(v_heur=Value.from_exact_atom(receiver).v_exact),
    )
    run.solver.solve_to_fixpoint()
    hooks = [
        stmt for stmt in run.module.stmts if isinstance(stmt, ops.IRWithEnter | ops.IRWithExit)
    ]
    assert len(hooks) >= 2
    for stmt in hooks:
        anchor = run.intern.intern_slot(ids.make_call_target_slot_desc(stmt.stmt_id))
        value = run.solver.get_slot_val(anchor)
        assert not value.v_exact and value.v_heur and value.omega_open


_CLASS_FIELD_SOURCE = """
class Store(object):
    def read(self): return "class value"

class Other(object):
    def read(self): return "other value"

def load():
    return Store()

shared = load()
"""


def test_plain_namespace_copy_reaches_bound_calls_and_keeps_the_open_port(tmp_path: Path) -> None:
    source = (
        _CLASS_FIELD_SOURCE
        + """
class TestClass(object):
    db = shared
    def test_read(self): return self.db.read()

obj = TestClass()
result = obj.test_read()
class_value = TestClass.db
"""
    )
    native: dict[str, object] = {}
    exec(source, native)
    assert native["result"] == "class value"
    (tmp_path / "fixture.py").write_text(source, encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    solver, intern = output.pt_solver, output.intern
    cls = output.sym_index.resolve_qualname("fixture.TestClass")
    assert cls is not None
    field = intern.intern_slot(ids.make_field_slot_desc(cls, "db"))
    value = solver.get_slot_val(field)
    assert value.omega_open and {
        (intern.get_atom(ids.AtomId(atom)).kind, intern.get_atom(ids.AtomId(atom)).qualname)
        for atom in value.v_exact
    } == {(ids.AtomKind.INSTANCE, "fixture.Store")}
    assert {
        edge.callee_qualname
        for edge in solver.call_edges()
        if edge.caller_scope == "fixture.TestClass.test_read"
    } == {"fixture.Store.read"}


@pytest.mark.parametrize(
    ("declarations", "replacement"),
    [
        ("    db = shared\n", "TestClass.db = Other()\n"),
        ("    db = shared\n", "setattr(TestClass, 'db', Other())\n"),
        (
            "    db = shared\n",
            "def get(owner, instance, cls): return Other()\n"
            "change = setattr\nchange(Store, '__get__', get)\n",
        ),
        ("    db = shared\n    db = OtherShared\n", ""),
        ("    db = shared\n", "obj.db = Other()\n"),
        (
            "    db = shared\n    def __getattribute__(self, name):\n"
            "        if name == 'db': return Other()\n"
            "        return object.__getattribute__(self, name)\n",
            "",
        ),
        ("    db = descriptor\n", ""),
    ],
)
def test_namespace_lookup_leaves_shadowing_and_descriptors_open(
    declarations: str, replacement: str
) -> None:
    source = (
        _CLASS_FIELD_SOURCE
        + """
class Descriptor(object):
    def read(self): raise AssertionError("descriptor value was used directly")
    def __get__(self, instance, owner): return Other()
    def __set__(self, instance, value): pass

descriptor = Descriptor()
OtherShared = Other()
class TestClass(object):
"""
        + declarations
        + "    def test_read(self): return self.db.read()\n"
        + ("obj = TestClass()\n" + replacement + "result = obj.test_read()\n")
    )
    native: dict[str, object] = {}
    exec(source, native)
    assert native["result"] == "other value"
    run = _solve(source)
    assert not {
        edge.callee_qualname
        for edge in run.solver.call_edges()
        if edge.caller_scope == "fixture.TestClass.test_read"
    } & {"fixture.Store.read", "fixture.Descriptor.read"}


def test_class_field_provenance_rederives_from_the_new_factory() -> None:
    run = _solve(
        _CLASS_FIELD_SOURCE
        + """
def alternate():
    return Other()

class TestClass(object):
    db = shared
    def test_read(self): return self.db.read()

result = TestClass().test_read()
"""
    )
    solver, intern = run.solver, run.intern
    cls = run.index.resolve_qualname("fixture.TestClass")
    alternate = run.index.resolve_qualname("fixture.alternate")
    assert cls is not None and alternate is not None
    field = intern.intern_slot(ids.make_field_slot_desc(cls, "db"))

    def check(value: str) -> None:
        assert run.atom_names(solver.get_slot_val(field)) == {value}
        assert {
            edge.callee_qualname
            for edge in solver.call_edges()
            if edge.caller_scope == "fixture.TestClass.test_read"
        } == {f"{value}.read"}

    check("fixture.Store")
    cert_id = ids.CertId(31)
    factory = run.site("load")
    assert solver.redirect_producer_anchor(
        run.anchor(factory),
        run.module.scope_id,
        (),
        Value.from_exact_atom(alternate),
        cert_id,
        DependencyFingerprint((), frozenset(), 0),
        True,
        True,
    )
    check("fixture.Other")
    solver.invalidate_certificate(cert_id)
    check("fixture.Store")


def test_executable_class_namespace_is_not_treated_as_a_plain_copy() -> None:
    source = (
        _CLASS_FIELD_SOURCE
        + """
class TestClass(object):
    db = shared
    error_type = TypeError("a namespace call still executes")
    def test_read(self): return self.db.read()

result = TestClass().test_read()
"""
    )
    native: dict[str, object] = {}
    exec(source, native)
    assert native["result"] == "class value"
    run = _solve(source)
    cls = run.index.resolve_qualname("fixture.TestClass")
    assert cls is not None
    field = run.intern.intern_slot(ids.make_field_slot_desc(cls, "db"))
    assert run.solver.get_slot_val(field) == Value.bottom()


@pytest.mark.parametrize(
    ("prefix", "initializer", "suffix", "source_proof", "accepted"),
    [
        ("", "TypeError('literal')", "", True, True),
        ("", "TypeError('literal')", "", False, True),
        ("", "TypeError('literal')", "    unrelated()\n", True, False),
        ("", "TypeError(str('computed'))", "", True, True),
        ("def TypeError(value): return str(value)\n", "TypeError('literal')", "", True, True),
        (
            "def mutate(arg: globals().__setitem__('TypeError', str)): pass\n",
            "TypeError('literal')",
            "",
            True,
            True,
        ),
    ],
)
def test_only_proven_literal_exception_can_preserve_constructor_inventory(
    prefix: str, initializer: str, suffix: str, source_proof: bool, accepted: bool
) -> None:
    source = (
        prefix
        + "class Resource(object):\n"
        + f"    marker = {initializer}\n"
        + suffix
        + "    def __init__(self): self.initialized = 7\n"
        + "result = Resource()\n"
    )
    run = _solve(source, authenticate_source=source_proof)
    slot = run.intern.intern_slot(ids.make_var_slot_desc(run.module.scope_id, "result"))
    value = run.solver.get_slot_val(slot)
    assert value.omega_open
    assert run.atom_names(value) == ({"fixture.Resource"} if accepted else set())
    assert (
        "fixture.Resource.__init__" in {edge.callee_qualname for edge in run.solver.call_edges()}
    ) is accepted


def test_constructor_literal_exception_depends_on_live_call_target() -> None:
    run = _solve(
        """
        def substitute(value): return None
        class Resource(object):
            marker = TypeError("literal")
        result = Resource()
        """,
        authenticate_source=True,
    )
    scope = next(
        run.index.get_scope_unit(sid)
        for sid in run.index.scope_ids_in_project()
        if run.index.get_scope_unit(sid).qualname == "fixture.Resource"
    )
    call = next(stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt))
    anchor = run.anchor(call)
    output = run.intern.intern_slot(ids.make_var_slot_desc(run.module.scope_id, "result"))
    result_producer = run.intern.intern_slot(
        ids.make_anchor_slot_desc(run.site("Resource").stmt_id)
    )
    assert anchor in run.solver.incoming_producers(result_producer)
    assert run.atom_names(run.solver.get_slot_val(output)) == {"fixture.Resource"}
    replacement = run.index.resolve_qualname("fixture.substitute")
    assert replacement is not None
    cert = ids.CertId(41)
    assert run.solver.redirect_producer_anchor(
        anchor,
        scope.scope_id,
        (),
        Value.from_exact_atom(replacement),
        cert,
        DependencyFingerprint((), frozenset(), 0),
        True,
        True,
    )
    outcome = run.solver.get_slot_val(output)
    assert outcome.omega_open and run.atom_names(outcome) == {"fixture.Resource"}
    run.solver.invalidate_certificate(cert)
    assert run.atom_names(run.solver.get_slot_val(output)) == {"fixture.Resource"}


@pytest.mark.parametrize("argument_shape", ["missing", "keyword", "starred"])
def test_constructor_proof_requires_matching_initializer_argument_shape(
    argument_shape: str,
) -> None:
    def rewrite(item: InclusionConstraint) -> InclusionConstraint:
        ((argument, starred),) = item.pos_arg_slots
        assert not starred and not item.kw_arg_slots
        if argument_shape == "keyword":
            return replace(item, pos_arg_slots=(), kw_arg_slots=(("message", argument),))
        if argument_shape == "starred":
            return replace(item, pos_arg_slots=((argument, True),))
        return replace(item, pos_arg_slots=())

    run = _solve(
        """
        class Resource(object):
            marker = TypeError("literal")
        result = Resource()
        """,
        authenticate_source=True,
        rewrite_initializer=rewrite,
    )
    output = run.intern.intern_slot(ids.make_var_slot_desc(run.module.scope_id, "result"))
    result = run.solver.get_slot_val(output)
    assert result.omega_open and run.atom_names(result) == {"fixture.Resource"}


def test_constructor_requires_liveness_of_the_source_authenticated_literal() -> None:
    run = _solve(
        """
        class Resource(object):
            marker = TypeError("literal")
        result = Resource()
        """,
        authenticate_source=True,
        settle=False,
    )
    scope = next(
        run.index.get_scope_unit(sid)
        for sid in run.index.scope_ids_in_project()
        if run.index.get_scope_unit(sid).qualname == "fixture.Resource"
    )
    initializer = next(stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt))
    ((name, _),) = initializer.pos_args
    slot = run.intern.intern_slot(ids.make_var_slot_desc(scope.scope_id, name))
    open_argument = run.intern.intern_port(
        ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, initializer.stmt_id)
    )
    run.solver.add_base_fact(slot, Value.from_open_port(open_argument))
    run.solver.solve_to_fixpoint()

    output = run.intern.intern_slot(ids.make_var_slot_desc(run.module.scope_id, "result"))
    result_producer = run.intern.intern_slot(
        ids.make_anchor_slot_desc(run.site("Resource").stmt_id)
    )
    assert {slot, run.anchor(initializer)} <= set(run.solver.incoming_producers(result_producer))
    assert run.solver.get_slot_val(run.anchor(initializer)).is_closed_exact()
    result = run.solver.get_slot_val(output)
    assert result.omega_open and run.atom_names(result) == {"fixture.Resource"}


@pytest.mark.parametrize(
    ("prefix", "class_members", "native_result", "projects_payload"),
    [
        ("", "", 17, True),
        ("", "    def __get__(self, obj, owner): return Other()\n", 23, False),
        ("def TypeError(message): return message\n", "", 17, False),
        (
            "def action(): pass\n",
            "    action()\n",
            17,
            False,
        ),
    ],
)
def test_class_copy_accepts_only_plain_payloads_with_proven_inert_initializers(
    tmp_path: Path, prefix: str, class_members: str, native_result: int, projects_payload: bool
) -> None:
    source = (
        prefix + "class DB(object):\n"
        "    marker = TypeError('literal')\n"
        "    def get(self): return 17\n" + class_members + "class Other(object):\n"
        "    def get(self): return 23\n"
        "shared = DB()\n"
        "class Consumer(object):\n"
        "    copy = shared\n"
        "    def query(self): return self.copy.get()\n"
        "result = Consumer().query()\n"
    )
    env: dict[str, object] = {}
    exec(compile(source, "sample.py", "exec", dont_inherit=True), env)
    assert env["result"] == native_result
    output = _project_container_source(tmp_path, source)
    symbols, solver, intern = output.sym_index, output.pt_solver, output.intern
    owner = symbols.resolve_qualname("sample.Consumer")
    assert owner is not None
    field = intern.intern_slot(ids.make_field_slot_desc(owner, "copy"))
    scopes = {
        unit.qualname: unit for unit in map(symbols.get_scope_unit, symbols.scope_ids_in_project())
    }
    query = scopes["sample.Consumer.query"]
    ret = intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.RET, query.scope_id, "return"))
    value = solver.get_slot_val(field)
    if not projects_payload:
        assert not value.all_known_atoms()
        shared = intern.intern_slot(ids.make_var_slot_desc(scopes["sample"].scope_id, "shared"))
        assert bool(solver.get_slot_val(shared).v_exact) is ("action()" not in class_members)
        assert "sample.DB.get" not in {
            edge.callee_qualname
            for edge in solver.call_edges()
            if edge.caller_scope == query.qualname
        }
        return

    assert value.omega_open
    assert {intern.get_atom(ids.AtomId(atom)).qualname for atom in value.v_exact} == {"sample.DB"}
    returned = solver.get_slot_val(ret)
    assert returned.omega_open
    assert {intern.get_atom(ids.AtomId(atom)).const_val for atom in returned.v_exact} == {17}
    body = scopes["sample.DB"]
    initializer = next(stmt for stmt in body.stmts if isinstance(stmt, ir.IRCallStmt))
    ((arg, _),) = initializer.pos_args
    argument = intern.intern_slot(ids.make_var_slot_desc(body.scope_id, arg))
    callee = intern.intern_slot(ids.make_call_target_slot_desc(initializer.stmt_id))
    assert {argument, callee} <= set(solver.incoming_producers(field))


_ENTRY_CLASS = """class TestService(object):
    token = 17
    def test_lookup(self, /):
{body}
{members}
{tail}
"""


@pytest.mark.parametrize(
    ("body", "members", "tail", "native_return", "verified"),
    [
        ("        return self.token", "", "", 17, True),
        ("        return self.token", "", "TestService.token = 23", 23, False),
        (
            "        return self.token",
            "    def __getattribute__(self, name):\n"
            "        if name == 'token': return 23\n"
            "        return object.__getattribute__(self, name)",
            "",
            23,
            False,
        ),
        (
            "        return self.token",
            "",
            "def replacement(obj): return 23\nTestService.test_lookup = replacement",
            23,
            False,
        ),
        (
            "        self = Other()\n        return self.token",
            "",
            "class Other(object): token = 23",
            23,
            False,
        ),
    ],
)
def test_synthetic_receiver_projects_passive_class_values_from_its_actual_entry(
    tmp_path: Path, body: str, members: str, tail: str, native_return: int, verified: bool
) -> None:
    source = _ENTRY_CLASS.format(body=body, members=members, tail=tail)
    env: dict[str, object] = {}
    exec(compile(source + "\nobserved = TestService().test_lookup()", "tests.py", "exec"), env)
    assert env["observed"] == native_return
    (tmp_path / "tests.py").write_text(source, encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols, solver, intern = output.sym_index, output.pt_solver, output.intern
    cls = symbols.resolve_qualname("tests.TestService")
    assert cls is not None
    method = next(
        symbols.get_scope_unit(sid)
        for sid in symbols.scope_ids_in_project()
        if symbols.get_scope_unit(sid).qualname == "tests.TestService.test_lookup"
    )
    result = intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.RET, method.scope_id, "return"))
    val = solver.get_slot_val(result)
    assert (17 in {intern.get_atom(ids.AtomId(atom)).const_val for atom in val.v_exact}) is verified
    field = intern.intern_slot(ids.make_field_slot_desc(cls, "token"))
    if verified:
        assert val.omega_open and not solver.is_all_callers_closed(method.scope_id)
        kinds = {intern.get_port(ids.PortId(port)).kind for port in val.omega_open}
        assert ids.OpenPortKind.UNRESOLVED_PARAM in kinds
        assert {
            intern.get_atom(ids.AtomId(atom)).const_val
            for atom in solver.get_slot_val(field).v_exact
        } == {17}
        assert any(
            intern.get_slot(slot).key_label == "argument:self"
            for slot in solver.incoming_producers(field)
        )
    else:
        assert 17 not in {
            intern.get_atom(ids.AtomId(atom)).const_val
            for atom in solver.get_slot_val(field).v_exact
        }


@pytest.mark.parametrize("redirected", ["callee", "argument"])
def test_synthetic_class_field_depends_on_live_entry_producers(
    tmp_path: Path, redirected: str
) -> None:
    source = _ENTRY_CLASS.format(
        body="        return self.token", members="", tail="def alternative(obj): return 31"
    )
    (tmp_path / "tests.py").write_text(source, encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols, solver, intern = output.sym_index, output.pt_solver, output.intern
    cls = symbols.resolve_qualname("tests.TestService")
    alternative = symbols.resolve_qualname("tests.alternative")
    assert cls is not None and alternative is not None
    field = intern.intern_slot(ids.make_field_slot_desc(cls, "token"))
    initial = solver.get_slot_val(field)
    assert {intern.get_atom(ids.AtomId(atom)).const_val for atom in initial.v_exact} == {17}
    producers = solver.incoming_producers(field)
    (anchor,) = [
        slot for slot in producers if intern.get_slot(slot).kind is ids.SlotKind.CALL_TARGET_ANCHOR
    ]
    (argument,) = [slot for slot in producers if intern.get_slot(slot).key_label == "argument:self"]

    selected = anchor if redirected == "callee" else argument
    cert = ids.CertId(97)
    assert solver.redirect_producer_anchor(
        selected,
        ScopeId(intern.get_slot(selected).owner_id),
        (),
        Value.from_exact_atom(alternative),
        cert,
        DependencyFingerprint((), frozenset(), 0),
        True,
        True,
    )
    assert solver.get_slot_val(field) == Value.bottom()
    solver.invalidate_certificate(cert)
    assert solver.get_slot_val(field) == initial


def test_synthetic_looking_receiver_without_an_entry_producer_stays_open() -> None:
    run = _solve(
        _ENTRY_CLASS.format(body="        return self.token", members="", tail=""),
        settle=False,
    )
    scopes = {
        unit.qualname: unit
        for unit in map(run.index.get_scope_unit, run.index.scope_ids_in_project())
    }
    owner = scopes["fixture.TestService"]
    method = scopes["fixture.TestService.test_lookup"]
    receiver = run.intern.intern_atom(
        ids.AtomDescriptor(
            ids.AtomKind.INSTANCE,
            owner.qualname,
            StmtId(-2 - owner.scope_id),
            owner.qualname,
        )
    )
    target = run.index.resolve_qualname(method.qualname)
    assert target is not None
    port = run.intern.intern_port(
        ids.OpenBoundaryPort(
            ids.OpenPortKind.UNRESOLVED_PARAM, StmtId(-2 - method.scope_id), target
        )
    )
    parameter = run.intern.intern_slot(
        ids.SlotDescriptor(ids.SlotKind.PARAM, method.scope_id, "self")
    )
    seen = Value.from_exact_atom(receiver)
    run.solver.add_base_fact(parameter, replace(seen, omega_open=seen.omega_open.add(port)))
    run.solver.solve_to_fixpoint()

    owner_atom = run.index.resolve_qualname(owner.qualname)
    assert owner_atom is not None
    field = run.intern.intern_slot(ids.make_field_slot_desc(owner_atom, "token"))
    assert run.solver.get_slot_val(field) == Value.bottom()
    result = run.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.RET, method.scope_id, "return"))
    value = run.solver.get_slot_val(result)
    assert port in value.omega_open and not value.all_known_atoms()


@pytest.mark.parametrize("ordinary_call", [False, True])
def test_source_annotation_rebinding_blocks_passive_namespace_reads(
    tmp_path: Path, ordinary_call: bool
) -> None:
    source = """class TestService(object):
    token = 17
    def test_lookup(self: (token := 23)):
        return self.token
"""
    call = "observed = TestService().test_lookup()\n"
    env: dict[str, object] = {}
    exec(compile(source + call, "tests.py", "exec", dont_inherit=True), env)
    assert env["observed"] == 23
    (tmp_path / "tests.py").write_text(source + (call if ordinary_call else ""), encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols, intern = output.sym_index, output.intern
    method = next(
        symbols.get_scope_unit(sid)
        for sid in symbols.scope_ids_in_project()
        if symbols.get_scope_unit(sid).qualname == "tests.TestService.test_lookup"
    )
    ret = intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.RET, method.scope_id, "return"))
    value = output.pt_solver.get_slot_val(ret)
    assert value.omega_open and not value.all_known_atoms()


def test_payload_proof_cannot_authenticate_the_receiving_class_namespace(tmp_path: Path) -> None:
    source = """
class DB(object):
    marker = TypeError("literal")
    def get(self): return 17
class Other(object):
    def get(self): return 23
shared = DB()
class Consumer(object):
    copy = shared
    def query(self: (copy := Other())): return self.copy.get()
result = Consumer().query()
"""
    env: dict[str, object] = {}
    exec(compile(source, "sample.py", "exec", dont_inherit=True), env)
    assert env["result"] == 23
    output = _project_container_source(tmp_path, source)
    units = {
        unit.qualname: unit
        for unit in map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project())
    }
    intern, solver = output.intern, output.pt_solver
    shared = intern.intern_slot(ids.make_var_slot_desc(units["sample"].scope_id, "shared"))
    assert solver.get_slot_val(shared).v_exact
    ret = intern.intern_slot(
        ids.SlotDescriptor(ids.SlotKind.RET, units["sample.Consumer.query"].scope_id, "return")
    )
    value = solver.get_slot_val(ret)
    assert value.omega_open and not value.all_known_atoms()


@pytest.mark.parametrize("ordinary_call", [False, True])
@pytest.mark.parametrize(
    "mutation",
    [
        "del TestService.token",
        "get = getattr\nget(type, '__' + 'setattr__')(TestService, 'token', 23)",
        "from operator import attrgetter as acquire\n"
        "acquire('__setattr__')(type)(TestService, 'token', 23)",
    ],
)
def test_source_namespace_mutators_keep_passive_class_reads_open(
    tmp_path: Path, ordinary_call: bool, mutation: str
) -> None:
    source = """class TestService(object):
    token = 17
    def test_lookup(self):
        try: return self.token
        except AttributeError: return 23
"""
    source += mutation + "\n"
    call = "observed = TestService().test_lookup()\n"
    env: dict[str, object] = {}
    exec(compile(source + call, "tests.py", "exec", dont_inherit=True), env)
    assert env["observed"] == 23
    (tmp_path / "tests.py").write_text(source + (call if ordinary_call else ""), encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols, intern = output.sym_index, output.intern
    method = next(
        symbols.get_scope_unit(sid)
        for sid in symbols.scope_ids_in_project()
        if symbols.get_scope_unit(sid).qualname == "tests.TestService.test_lookup"
    )
    ret = intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.RET, method.scope_id, "return"))
    value = output.pt_solver.get_slot_val(ret)
    assert value.omega_open
    assert 17 not in {intern.get_atom(ids.AtomId(atom)).const_val for atom in value.v_exact}


def test_class_factory_read_is_reached_when_entry_constraints_arrive_later() -> None:
    run = _solve(
        """
        class Resource:
            def ping(self): return 17

        def build(): return Resource()

        class TestCarrier:
            handle = build()
            def test_read(self): return self.handle.ping()
        """,
        authenticate_source=True,
    )
    solver, index, intern = run.solver, run.index, run.intern
    scopes = {
        unit.qualname: unit for unit in map(index.get_scope_unit, index.scope_ids_in_project())
    }
    caller = scopes["fixture.TestCarrier.test_read"]
    (read,) = (
        stmt
        for stmt in caller.stmts
        if isinstance(stmt, ir.IRLoadAttr) and stmt.attr_name == "handle"
    )
    read_slot = intern.intern_slot(ids.make_anchor_slot_desc(read.stmt_id))
    assert not solver.get_slot_val(read_slot).all_known_atoms()
    roots = discover_entry_roots(EntryPointDiscoveryMode.FRAMEWORK_AWARE_ROOTS, index, intern)
    entries = emit_entry_root_constraints(roots, index, intern)
    solver.load_constraints(entries)
    solver.solve_to_fixpoint()
    value = solver.get_slot_val(read_slot)
    assert value.omega_open and not value.v_exact
    assert {intern.get_atom(ids.AtomId(atom)).class_qualname for atom in value.v_heur} == {
        "fixture.Resource"
    }
    assert not solver.is_all_callers_closed(caller.scope_id)


def test_final_caller_records_follow_binding_and_certificate_rederivation() -> None:
    source = dedent(
        """
        def _valid(value): return value
        def _invalid(value): return value
        result = _valid(17)
        try:
            _invalid()
        except TypeError:
            caught = True
        """
    )
    native: dict[str, object] = {}
    exec(compile(source, "fixture.py", "exec"), native)
    assert native["result"] == 17 and native["caught"] is True

    run = _solve(source, authenticate_source=True)
    solver = run.solver
    scopes = {
        run.index.get_scope_unit(sid).qualname: sid for sid in run.index.scope_ids_in_project()
    }
    valid, invalid = scopes["fixture._valid"], scopes["fixture._invalid"]
    call = run.site("_valid")
    source_site = run.module.scope_id, call.stmt_id
    assert solver.callers_of_scope(valid) == (source_site,)
    assert solver.is_all_callers_closed(valid) and solver.closed_function_count() == 1
    failed = solver.call_site_evidence(run.module.scope_id, run.site("_invalid").stmt_id)
    assert failed.callee_closed and failed.binding_errors and not failed.opaque_effect
    assert not solver.is_all_callers_closed(invalid) and not solver.callers_of_scope(invalid)

    certificate = run.intern.alloc_cert_id()
    port = run.intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, call.stmt_id))
    solver.add_base_fact(run.anchor(call), Value.from_open_port(port), certificate)
    assert not solver.is_all_callers_closed(valid) and solver.closed_function_count() == 0
    solver.solve_to_fixpoint()
    assert solver.callers_of_scope(valid) == (source_site,)
    assert not solver.is_all_callers_closed(valid)
    assert not solver._caller_closure.is_scope_callers_closed(valid)
    solver.invalidate_certificate(certificate)
    assert solver.callers_of_scope(valid) == (source_site,)
    assert solver.is_all_callers_closed(valid) and solver.closed_function_count() == 1


def test_final_caller_records_distinguish_rejected_external_entry_from_other_scopes() -> None:
    run = _solve(
        """
        def _exposed(value): return value
        def _private(value): return value
        visible = _exposed(17)
        hidden = _private(23)
        """,
        authenticate_source=True,
    )
    solver = run.solver
    targets = {
        run.index.get_scope_unit(sid).qualname: sid for sid in run.index.scope_ids_in_project()
    }
    exposed, private = targets["fixture._exposed"], targets["fixture._private"]
    assert solver.closed_function_count() == 2
    callable_atom = run.index.resolve_qualname("fixture._exposed")
    assert callable_atom is not None
    site, external = StmtId(-30), ScopeId(-30)
    callee = run.intern.intern_slot(ids.make_call_target_slot_desc(site))
    solver.load_constraints(
        (
            InclusionConstraint(
                ConstraintKind.BASE_FACT,
                site,
                external,
                None,
                callee,
                Value.from_exact_atom(callable_atom),
            ),
            InclusionConstraint(
                ConstraintKind.CALL, site, external, callee, None, synthetic_entry=True
            ),
        )
    )
    solver.solve_to_fixpoint()
    entry = solver.call_site_evidence(external, site)
    assert entry.binding_errors and entry.opaque_effect
    assert solver.callers_of_scope(exposed) == (
        (run.module.scope_id, run.site("_exposed").stmt_id),
    )
    assert not solver.is_all_callers_closed(exposed)
    assert solver.is_all_callers_closed(private) and solver.closed_function_count() == 1


@pytest.fixture
def reflection_router_run(tmp_path: Path) -> _Run:
    source = dedent(
        """
        def stable():
            return 17

        def drive(receiver, name):
            bound = getattr(receiver, name)
            bound()
            return stable()

        def use_default(receiver, name):
            bound = getattr(receiver, name, stable)
            bound()

        drive(external_receiver, external_name)
        use_default(external_receiver, external_name)
        """
    )
    (tmp_path / "fixture.py").write_text(source, encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, enable_backfill=False
    )
    index, solver = output.sym_index, output.pt_solver
    assert isinstance(index, ProjectSymbolIndex)
    assert isinstance(solver, IncrementalPointsToSolver)
    (module,) = (
        index.get_scope_unit(scope_id)
        for scope_id in index.scope_ids_in_project()
        if index.get_scope_unit(scope_id).qualname == "fixture"
    )
    return _Run(solver, index, output.intern, module)


def _reflection_router_sites(run: _Run, name: str) -> dict[str, ir.IRCallStmt]:
    scope = next(
        run.index.get_scope_unit(site)
        for site in run.index.scope_ids_in_project()
        if run.index.get_scope_unit(site).qualname == f"fixture.{name}"
    )
    return {stmt.func_var: stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt)}


def test_session_router_spends_value_budget_before_open_reflective_call(
    reflection_router_run: _Run,
) -> None:
    run = reflection_router_run
    drive = _reflection_router_sites(run, "drive")
    fallback = _reflection_router_sites(run, "use_default")
    value_sites = (drive["getattr"].stmt_id, fallback["getattr"].stmt_id)
    open_call = drive["bound"]
    fallback_call = fallback["bound"]
    assert open_call.target is fallback_call.target is None
    fallback_val = run.solver.get_slot_val(run.anchor(fallback_call))
    assert run.atom_names(fallback_val) == {"fixture.stable"} and fallback_val.omega_open
    open_call_value = run.solver.get_slot_val(run.anchor(open_call))
    assert not open_call_value.v_exact and open_call_value.omega_open
    closed_result = ids.make_anchor_slot_desc(drive["stable"].stmt_id)
    (allocated,) = (
        ids.SlotId(index)
        for index in range(run.intern.slot_count())
        if run.intern.get_slot(ids.SlotId(index)) == closed_result
    )
    closed_value = run.solver.get_slot_val(allocated)
    assert closed_value.is_closed_exact()
    (exact_atom,) = closed_value.v_exact
    literal = run.intern.get_atom(ids.AtomId(exact_atom))
    assert literal.kind is ids.AtomKind.CONST_INT and literal.const_val == 17

    def schedule(limit: int) -> tuple[tuple[StmtId, QueryTargetKind], ...]:
        queries = collect_session_queries(run.index, run.solver, run.intern, limit)
        return tuple((query.stmt_id, query.target_kind) for query in queries)

    expected = tuple((site, QueryTargetKind.VALUE) for site in value_sites)
    assert schedule(0) == ()
    assert schedule(1) == expected[:1]
    assert schedule(2) == expected
    complete = (*expected, (open_call.stmt_id, QueryTargetKind.CALL_CALLEE))
    assert schedule(3) == schedule(20) == complete


def test_session_router_requires_live_exact_reflection_binding(
    reflection_router_run: _Run,
) -> None:
    run = reflection_router_run
    drive = _reflection_router_sites(run, "drive")
    anchor = run.anchor(drive["getattr"])
    raw = run.solver.get_slot_val(anchor)
    assert raw.is_closed_exact() and run.atom_names(raw) == {"builtins.getattr"}

    def schedule() -> tuple[QuerySpec, ...]:
        return collect_session_queries(run.index, run.solver, run.intern, 20)

    before = schedule()
    reflected = before[-1]
    assert reflected.stmt_id == drive["bound"].stmt_id
    assert reflected.target_kind is QueryTargetKind.CALL_CALLEE
    name_param = run.intern.intern_slot(
        ids.SlotDescriptor(ids.SlotKind.PARAM, reflected.scope_id, "name")
    )
    lexical = collect_prioritized_queries(run.index, run.solver, run.intern, 20)
    assert any(
        query.stmt_id == drive["getattr"].stmt_id
        and query.target_kind is QueryTargetKind.REFLECT_ARGUMENT
        and query.target_slot == name_param
        for query in lexical
    )

    uncertainty = run.intern.alloc_cert_id()
    port = run.intern.intern_port(
        ids.OpenBoundaryPort(ids.OpenPortKind.EXTERNAL_MUT, drive["getattr"].stmt_id)
    )
    run.solver.add_base_fact(anchor, Value.from_open_port(port), uncertainty)
    run.solver.solve_to_fixpoint()
    assert run.solver.get_slot_val(anchor).omega_open.contains(port)
    assert schedule() == before[:-1]
    assert run.solver.get_slot_val(run.anchor(drive["bound"])).omega_open
    run.solver.invalidate_certificate(uncertainty)
    assert run.solver.get_slot_val(anchor) == raw
    assert schedule() == before


@pytest.mark.parametrize(
    ("binding", "factory", "provenance"),
    (
        ("from functools import partial as bind", "bind(callback, 17, 29, scale=3)", "Exact"),
        ("from functools import partial as bind", "bind(callback, *(17, 29), scale=3)", "Exact"),
        (
            "from functools import partial\nbind = partial",
            "bind(callback, 17, 29, scale=3)",
            "Exact",
        ),
        ("import functools", "functools.partial(callback, 17, 29, scale=3)", "HeuristicSeed"),
    ),
)
def test_native_partial_binds_captured_operands_and_keyword_override(
    tmp_path: Path, binding: str, factory: str, provenance: str
) -> None:
    source = (
        f"{binding}\ndef callback(first, second, *, scale):\n    return scale\n"
        f"wrapped = {factory}\nanswer = wrapped(scale=37)\n"
    )
    native: dict[str, object] = {}
    exec(compile(source, "authored_partial.py", "exec"), native)
    assert native["answer"] == 37
    output = _project_container_source(tmp_path, source)
    scopes = tuple(map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project()))
    (module,) = (scope for scope in scopes if scope.kind is ir.ScopeKind.MODULE)
    (callback,) = (scope for scope in scopes if scope.qualname == "sample.callback")
    creation, call = (stmt for stmt in module.stmts if isinstance(stmt, ir.IRCallStmt))
    wrappers = output.pt_solver.get_slot_val(
        output.intern.intern_slot(ids.make_call_target_slot_desc(call.stmt_id))
    )
    known = wrappers.v_exact if provenance == "Exact" else wrappers.v_heur
    (atom,) = map(ids.AtomId, known)
    wrapper = output.intern.get_atom(atom)
    assert wrapper.kind is ids.AtomKind.PARTIAL_CALLABLE
    assert wrapper.alloc_stmt_id == creation.stmt_id
    assert wrapper.receiver_atom == output.sym_index.resolve_qualname(callback.qualname)
    for name, expected in (("first", 17), ("second", 29), ("scale", 37)):
        slot = output.intern.intern_slot(
            ids.SlotDescriptor(ids.SlotKind.PARAM, callback.scope_id, name)
        )
        value = output.pt_solver.get_slot_val(slot)
        constants = {
            output.intern.get_atom(ids.AtomId(i)).const_val for i in value.all_known_atoms()
        }
        assert expected in constants
        assert name != "scale" or 3 not in constants
    assert any(
        edge.callee_qualname == callback.qualname
        and edge.callsite_line == call.span.start_line
        and edge.provenance == provenance
        for edge in output.pt_solver.call_edges()
    )


@pytest.mark.parametrize("keyword_mode", tuple(KeywordContextMode))
def test_bound_keyword_order_reaches_the_session_context_selector(
    tmp_path: Path, keyword_mode: KeywordContextMode
) -> None:
    source = (
        "from functools import partial as bind\n"
        "def _echo(value, **extras): return value\n"
        "wrapped = bind(_echo, value=1, captured=0)\n"
        "first = wrapped(alpha=True, beta=False, value=41)\n"
        "second = wrapped(beta=True, alpha=False, value='second')\n"
    )
    native: dict[str, object] = {}
    exec(compile(source, "sample.py", "exec", dont_inherit=True), native)
    assert (native["first"], native["second"]) == (41, "second")

    with patch.object(
        ContextSelector,
        "select_call_context",
        autospec=True,
        side_effect=ContextSelector.select_call_context,
    ) as selected:
        output = _project_container_source(
            tmp_path, source, PointerAnalysisOptions(keyword_context_mode=keyword_mode)
        )
    contexts = {
        call.args[2]: call.args[6]
        for call in selected.call_args_list
        if call.args[3].qualname == "sample._echo"
    }
    enabled = keyword_mode is KeywordContextMode.RECEIVER_KEY_V1
    assert tuple(keys for _, keys in sorted(contexts.items())) == (
        (("value", "captured", "alpha", "beta"), ("value", "captured", "beta", "alpha"))
        if enabled
        else ((), ())
    )
    for name, actual in (("first", 41), ("second", "second")):
        result = _slot_value(output, "sample", ids.SlotKind.VAR, name)
        assert result.is_closed_exact()
        assert _tuple_literals(output, result) == ({actual} if enabled else {41, "second"})


@pytest.mark.parametrize("kind", ("missing", "keyword-mutation", "constructor-replacement"))
def test_native_partial_does_not_publish_unverified_callback(tmp_path: Path, kind: str) -> None:
    if kind == "missing":
        source = """\
from functools import partial as bind
def callback(first, second):
    return first
wrapped = bind(callback, 17)
try:
    answer = wrapped()
except TypeError:
    answer = 31
"""
        expected = 31
    elif kind == "keyword-mutation":
        source = """\
from functools import partial as bind
def callback(first):
    return first
wrapped = bind(callback, first=17)
wrapped.keywords["first"] = 23
answer = wrapped()
"""
        expected = 23
    else:
        source = """\
import functools
def callback(first):
    return first
def replacement(*args):
    return lambda: 41
old = functools.partial
try:
    functools.partial = replacement
    wrapped = functools.partial(callback, 17)
    answer = wrapped()
finally:
    functools.partial = old
"""
        expected = 41
    native: dict[str, object] = {}
    exec(compile(source, "authored_partial.py", "exec"), native)
    assert native["answer"] == expected
    output = _project_container_source(tmp_path, source)
    assert all(edge.callee_qualname != "sample.callback" for edge in output.pt_solver.call_edges())


@pytest.mark.parametrize(
    "binding",
    (
        "wrapped.__setstate__(state)",
        "alias = wrapped\nalias.__setstate__(state)",
        "change = wrapped.__setstate__\nchange(state)",
        "bind.__setstate__(wrapped, state)",
        "def change(value):\n    value.__setstate__(state)\nchange(wrapped)",
        "change = getattr(wrapped, '__setstate__')\nchange(state)",
    ),
)
def test_partial_state_replacement_invalidates_target_and_captured_arguments(
    tmp_path: Path, binding: str
) -> None:
    source = (
        "from functools import partial as bind\n"
        "def original(first, *, extra): return first + extra\n"
        "def replacement(first, *, extra): return first * extra\n"
        "wrapped = bind(original, 2, extra=4)\n"
        "state = (replacement, (3,), {'extra': 4}, {})\n"
        f"{binding}\nanswer = wrapped()\n"
    )
    native: dict[str, object] = {}
    exec(compile(source, "authored_partial.py", "exec"), native)
    assert native["answer"] == 12

    output = _project_container_source(tmp_path, source)
    solver, intern = output.pt_solver, output.intern
    (module,) = (
        scope
        for scope in map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project())
        if scope.kind is ir.ScopeKind.MODULE
    )
    (call,) = (
        stmt
        for stmt in module.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "wrapped"
    )
    anchor = intern.intern_slot(ids.make_call_target_slot_desc(call.stmt_id))
    value = solver.get_slot_val(anchor)
    assert value.omega_open and not value.all_known_atoms()
    evidence = solver.call_site_evidence(module.scope_id, call.stmt_id)
    assert not evidence.callee_closed and evidence.opaque_effect
    assert all(edge.callsite_line != call.span.start_line for edge in solver.call_edges())


def test_partial_binding_does_not_claim_exact_when_import_did_not_complete(tmp_path: Path) -> None:
    source = """\
if False:
    from functools import partial as bind
def callback(first):
    return first
try:
    wrapped = bind(callback, 17)
    answer = wrapped()
except NameError:
    answer = 51
"""
    native: dict[str, object] = {}
    exec(compile(source, "authored_partial.py", "exec"), native)
    assert native["answer"] == 51
    output = _project_container_source(tmp_path, source)
    assert all(
        edge.callee_qualname != "sample.callback" or edge.provenance != "Exact"
        for edge in output.pt_solver.call_edges()
    )


def test_partial_binding_keeps_foreign_startup_replacement_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import functools

    startup_name = "authored_foreign_partial_startup"
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / f"{startup_name}.py").write_text(
        "import functools\n"
        "def replacement(*args, **kwargs): return lambda: 19\n"
        "functools.partial = replacement\n",
        encoding="utf-8",
    )
    source = (
        f"import {startup_name}\nfrom functools import partial as bind\n"
        "def callback(first): return first\nwrapped = bind(callback, 17)\nanswer = wrapped()\n"
    )
    monkeypatch.syspath_prepend(str(foreign))
    native: dict[str, object] = {}
    original = functools.partial
    try:
        exec(compile(source, "authored_partial.py", "exec"), native)
    finally:
        functools.partial = original
        sys.modules.pop(startup_name, None)
    assert native["answer"] == 19
    project = tmp_path / "project"
    project.mkdir()
    output = _project_container_source(project, source)
    assert not any(
        edge.callee_qualname == "sample.callback" and edge.provenance == "Exact"
        for edge in output.pt_solver.call_edges()
    )
    (module,) = (
        scope
        for scope in map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project())
        if scope.kind is ir.ScopeKind.MODULE
    )
    result_slot = output.intern.intern_slot(ids.make_var_slot_desc(module.scope_id, "answer"))
    assert output.pt_solver.get_slot_val(result_slot).omega_open


def test_stored_partial_reaches_callback_in_its_actual_caller(tmp_path: Path) -> None:
    source = """\
from functools import partial as bind
class Holder:
    pass
def callback(first):
    return first
def call(holder):
    return holder.fn()
holder = Holder()
holder.fn = bind(callback, 17)
answer = call(holder)
"""
    native: dict[str, object] = {}
    exec(compile(source, "authored_partial.py", "exec"), native)
    assert native["answer"] == 17
    output = _project_container_source(tmp_path, source)
    (caller,) = (
        scope
        for scope in map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project())
        if scope.qualname == "sample.call"
    )
    (call,) = (stmt for stmt in caller.stmts if isinstance(stmt, ir.IRCallStmt))
    anchor = output.intern.intern_slot(ids.make_call_target_slot_desc(call.stmt_id))
    value = output.pt_solver.get_slot_val(anchor)
    assert value.omega_open
    (wrapper,) = (output.intern.get_atom(ids.AtomId(atom)) for atom in value.v_exact)
    assert (wrapper.kind, wrapper.qualname) == (ids.AtomKind.PARTIAL_CALLABLE, "sample.callback")
    assert any(
        edge.caller_scope == caller.qualname
        and edge.callee_qualname == wrapper.qualname
        and edge.callsite_line == call.span.start_line
        for edge in output.pt_solver.call_edges()
    )


def test_native_async_generator_methods_preserve_identity_and_defer_advance(tmp_path: Path) -> None:
    source = dedent("""
        events = []
        async def stream():
            events.append('resumed')
            yield 17

        receiver = stream()
        alias = receiver
        try:
            alias.__aiter__ = lambda: 99
        except AttributeError:
            pass
        iterate = alias.__aiter__
        advance = alias.__anext__
        identity = iterate()
        pending = advance()
        later = advance()
    """)
    native = {}
    exec(compile(source, "sample.py", "exec", dont_inherit=True), native)
    assert native["identity"] is native["receiver"]
    assert native["events"] == []
    assert native["pending"] is not native["later"]
    first = native["pending"]
    assert type(first).__name__ == "async_generator_asend"
    with pytest.raises(StopIteration) as yielded:
        first.send(None)
    assert yielded.value.value == 17 and native["events"] == ["resumed"]
    native["later"].close()

    run = _project_container_source(tmp_path, source)

    def value(name: str) -> Value:
        return _slot_value(run, "sample", ids.SlotKind.VAR, name)

    (receiver,) = value("receiver").v_exact
    assert value("identity").v_exact == value("receiver").v_exact
    assert value("identity").omega_open
    (pending,) = value("pending").v_exact
    (later,) = value("later").v_exact
    assert pending != later
    for advance in (pending, later):
        descriptor = run.intern.get_atom(ids.AtomId(advance))
        assert descriptor.kind is ids.AtomKind.INSTANCE
        assert descriptor.receiver_atom == receiver
        assert descriptor.class_qualname == "builtins.async_generator_asend"
    assert value("pending").omega_open
    assert {
        run.intern.get_atom(ids.AtomId(atom)).qualname for atom in value("iterate").v_exact
    } == {"builtins.async_generator.__aiter__"}
    hooks = {
        edge.callee_qualname
        for edge in run.pt_solver.call_edges()
        if edge.callee_qualname.startswith("builtins.async_generator.")
    }
    assert hooks == {"builtins.async_generator.__aiter__", "builtins.async_generator.__anext__"}


def test_async_advance_requires_native_receiver_and_valid_call_shape(tmp_path: Path) -> None:
    source = dedent("""
        async def stream():
            yield 17

        class Adjacent:
            def __anext__(self):
                return 19

        instance = Adjacent()
        result = instance.__anext__()
        receiver = stream()
        advance = receiver.__anext__
        try:
            invalid = advance(3)
        except TypeError:
            invalid = None
    """)
    native = {}
    exec(compile(source, "sample.py", "exec", dont_inherit=True), native)
    assert native["result"] == 19 and native["invalid"] is None

    run = _project_container_source(tmp_path, source)
    for name in ("result", "invalid"):
        value = _slot_value(run, "sample", ids.SlotKind.VAR, name)
        assert all(
            run.intern.get_atom(ids.AtomId(atom)).class_qualname != "builtins.async_generator_asend"
            for atom in value.v_exact
        )


@pytest.mark.parametrize(
    "mode",
    ["native", "sync-receiver", "sync-label", "foreign-callee", "foreign-next",
     "foreign-load", "wrong-result", "wrong-anchor", "wrong-copy"],
)
def test_typed_async_iteration_keeps_advancement_separate_from_await(mode: str) -> None:
    declaration = "def" if mode == "sync-receiver" else "async def"
    source = f"{declaration} stream():\n    yield 17\nreceiver = stream()\n"
    tree = ast.parse(source)
    units, graphs = IRAndCFGBuilder().build_module("fixture.py", "fixture", source, tree)
    module = units[0]
    last = max(stmt.stmt_id for scope in units for stmt in scope.stmts)
    span = module.stmts[-1].span
    selected, pending, completed = "selected", "pending", "completed"
    iterator = ops.IRUnaryOp(
        StmtId(last + 1), span, selected, ops.UnaryOpKind.ITER_INIT, "receiver",
        is_async_iteration=True,
    )
    advance = ops.IRUnaryOp(
        StmtId(last + 2), span, pending, ops.UnaryOpKind.ITER_NEXT, selected,
        is_async_iteration=True,
    )
    await_step = ops.IRYieldFromStmt(StmtId(last + 3), span, completed, pending, is_await=True)
    sibling = replace(advance, stmt_id=StmtId(last + 4), target="sibling_pending")
    module = replace(
        module,
        stmts=(*module.stmts, iterator, advance, await_step, sibling),
        local_vars=module.local_vars | {selected, pending, completed, sibling.target},
    )
    units = module, *units[1:]
    graphs = build_three_channel_cfg(module, {}), *graphs[1:]
    intern = ids.SessionInternTable()
    index = ProjectSymbolIndex()
    norm = ConstantQuotientNormalizer(intern)
    index.register_module_units(units, graphs, intern, module_trees={module.scope_id: tree})
    index.finalize_reexports()
    solver = IncrementalPointsToSolver(intern, norm, index, StubTamperIndexView())
    constraints = ConservativeConstraintBuilder().build_project_constraints(
        units, index, intern, norm
    )
    completed_slot = intern.intern_slot(ids.make_var_slot_desc(module.scope_id, completed))
    init_callee = intern.intern_slot(ids.make_call_target_slot_desc(iterator.stmt_id))
    sibling_callee = intern.intern_slot(ids.make_call_target_slot_desc(sibling.stmt_id))
    if mode == "sync-label":
        synchronous = {iterator.stmt_id: "__iter__", advance.stmt_id: "__next__"}
        constraints = tuple(
            replace(item, member_name=synchronous[item.stmt_id])
            if item.stmt_id in synchronous and item.member_name is not None else item
            for item in constraints
        )
    changed_kind, changed_fields = {
        "foreign-callee": (ConstraintKind.CALL, {"src_slot": init_callee}),
        "foreign-next": (ConstraintKind.CALL, {"src_slot": sibling_callee}),
        "foreign-load": (ConstraintKind.LOAD_ATTR, {"dst_slot": completed_slot}),
        "wrong-result": (ConstraintKind.CALL, {"dst_slot": completed_slot}),
        "wrong-anchor": (ConstraintKind.CALL, {"anchor_slot": completed_slot}),
        "wrong-copy": (ConstraintKind.COPY, {"dst_slot": completed_slot}),
    }.get(mode, (None, {}))
    constraints = tuple(
        replace(item, **changed_fields)
        if item.stmt_id == advance.stmt_id and item.kind is changed_kind else item
        for item in constraints
    )
    solver.load_constraints(constraints)
    solver.solve_to_fixpoint()

    def value(name: str) -> Value:
        slot = intern.intern_slot(ids.make_var_slot_desc(module.scope_id, name))
        return solver.get_slot_val(slot)

    def methods(site: StmtId) -> set[str]:
        return {
            edge.callee_qualname
            for where, edge in solver.call_edges_by_statement()
            if where == site
        }

    if mode in ("sync-receiver", "sync-label"):
        assert not value(selected).v_exact and not methods(iterator.stmt_id)
    else:
        assert value(selected).v_exact == value("receiver").v_exact
        assert methods(iterator.stmt_id) == {"builtins.async_generator.__aiter__"}
        assert methods(sibling.stmt_id) == {"builtins.async_generator.__anext__"}
    if mode == "native":
        (receiver,) = value("receiver").v_exact
        (raw,) = value(pending).v_exact
        descriptor = intern.get_atom(ids.AtomId(raw))
        assert descriptor.class_qualname == "builtins.async_generator_asend"
        assert descriptor.receiver_atom == receiver and descriptor.alloc_stmt_id == advance.stmt_id
        assert methods(advance.stmt_id) == {"builtins.async_generator.__anext__"}
    else:
        assert not value(pending).v_exact and not methods(advance.stmt_id)
    assert value(completed).omega_open and not value(completed).v_exact


# ==============================================================================
# CARD-S1-A: Condensation SCC Wave Scheduler & Large Constant Container Folding
# ==============================================================================


def test_build_condensation_wave_plan_topological_order_and_nontrivial_sccs() -> None:
    from pythonstan.tcb_core.global_base.scc_wave_scheduler import (
        CondensationWavePlan,
        build_condensation_wave_plan,
    )
    from pythonstan.tcb_core.global_base.solver_invalidation import ActiveEdge, EdgeKind

    s0, s1, s2, s3, s4 = map(ids.SlotId, range(5))
    edges: dict[ids.SlotId, tuple[ActiveEdge, ...]] = {
        s0: (ActiveEdge(s0, s1, EdgeKind.BASE_INCLUSION),),
        s1: (ActiveEdge(s1, s2, EdgeKind.BASE_INCLUSION),),
        s2: (
            ActiveEdge(s2, s1, EdgeKind.BASE_INCLUSION),
            ActiveEdge(s2, s3, EdgeKind.BASE_INCLUSION),
        ),
        s3: (ActiveEdge(s3, s4, EdgeKind.BASE_INCLUSION),),
    }
    plan = build_condensation_wave_plan((s4, s2, s0, s1, s3), edges)
    assert isinstance(plan, CondensationWavePlan)
    assert plan.scc_id_of_slot[s1] == plan.scc_id_of_slot[s2]
    assert plan.scc_id_of_slot[s1] in plan.non_trivial_sccs
    assert len(plan.non_trivial_sccs) == 1
    for u, out in edges.items():
        for edge in out:
            su, sv = plan.scc_id_of_slot[u], plan.scc_id_of_slot[edge.dst]
            if su != sv:
                assert plan.topo_rank_of_scc[su] < plan.topo_rank_of_scc[sv]


def test_build_condensation_wave_plan_iterative_tarjan_exceeds_recursion_limit() -> None:
    import sys
    from pythonstan.tcb_core.global_base.scc_wave_scheduler import build_condensation_wave_plan
    from pythonstan.tcb_core.global_base.solver_invalidation import ActiveEdge, EdgeKind

    depth = sys.getrecursionlimit() + 2_500
    slots = [ids.SlotId(i) for i in range(depth)]
    edges = {
        slots[i]: (ActiveEdge(slots[i], slots[i + 1], EdgeKind.BASE_INCLUSION),)
        for i in range(depth - 1)
    }
    plan = build_condensation_wave_plan((slots[0],), edges)
    assert len(plan.topo_rank_of_scc) == depth
    assert plan.topo_rank_of_scc[plan.scc_id_of_slot[slots[0]]] == 0
    assert plan.topo_rank_of_scc[plan.scc_id_of_slot[slots[-1]]] == depth - 1


def test_scc_wave_convergence_and_tamper_epoch_settlement(tmp_path: Path) -> None:
    from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

    lines = [
        "def f0(x):",
        "    return f1(x)",
        "def f1(y):",
        "    return y",
        "seed = f0('alpha')",
    ]
    for idx in range(24):
        prev = "seed" if idx == 0 else f"v{idx - 1}"
        lines.append(f"v{idx} = {prev}")
    (tmp_path / "wave_mod.py").write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    solver = out.pt_solver
    assert isinstance(solver, IncrementalPointsToSolver)
    assert solver._settled is True
    assert solver._budget_exhausted is False
    assert solver.settled_publication() is not None


def test_fold_constant_container_literal_preserves_plugin_callables(tmp_path: Path) -> None:
    import ast
    from pythonstan.tcb_core.global_base.constraints_initializers import (
        fold_constant_container_literal,
    )
    from pythonstan.tcb_core.lattice.product_lattice import ConstantQuotientNormalizer
    from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

    intern = ids.SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    small_ast = ast.parse("x = [" + ", ".join(str(i) for i in range(16)) + "]").body[0].value  # type: ignore[attr-defined]
    assert fold_constant_container_literal(small_ast, intern, norm) is None

    entries = [f"'k{i}': 'v{i}'" for i in range(1_050)] + ["'handler': plugin_fn", "'cls': PluginCls"]
    src = (
        "def plugin_fn():\n    return 7\n"
        "class PluginCls:\n    pass\n"
        "REGISTRY = {" + ", ".join(entries) + "}\n"
        "picked = REGISTRY['handler']\n"
        "out = picked()\n"
    )
    dict_node = ast.parse(src).body[2].value  # type: ignore[attr-defined]
    folded = fold_constant_container_literal(dict_node, intern, norm)
    assert folded is not None
    assert folded.folded_constant_count == 1_050
    assert len(folded.preserved_items) == 2
    assert folded.quotient_val.v_exact.contains(ids.STR_TOP_ID)

    (tmp_path / "registry_mod.py").write_text(src, encoding="utf-8")
    out = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    solver = out.pt_solver
    assert isinstance(solver, IncrementalPointsToSolver)
    assert solver._settled is True
    assert solver.settled_publication() is not None
    fn_atom = out.sym_index.resolve_qualname("registry_mod.plugin_fn")
    assert fn_atom is not None
    mod_sid = next(
        sid
        for sid in out.sym_index.scope_ids_in_project()
        if out.sym_index.get_scope_unit(sid).qualname == "registry_mod"
    )
    picked_slot = out.intern.intern_slot(ids.make_var_slot_desc(mod_sid, "picked"))
    assert fn_atom in solver.get_slot_val(picked_slot).all_known_atoms()
