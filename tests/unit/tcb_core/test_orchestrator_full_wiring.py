"""Probe early repairs without using a synthetic induction step."""

from __future__ import annotations

import json
import sys
from ast import Module
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace
from typing import NoReturn, cast
from unittest.mock import Mock, patch

import pytest

from pythonstan.clients_and_eval.type_inference_client import TypeInferenceClient
from pythonstan.frontend.closure_and_scope_binder import load_lexically_validated_source
from pythonstan.graph.cfg_model import BlockId, ControlFlowGraph, EdgeChannel, ScopeId, StmtId
from pythonstan.tcb_core import (
    ir_nodes as ir,
    ir_ops,
    orchestrator as orchestration,
    slice_telemetry_collector,
    telemetry as tm,
)
from pythonstan.tcb_core.backfill.producer_backfill import BackfillRecord
from pythonstan.tcb_core.errors import FrontendSyntaxIsolationError, TCBInvariantViolationError
from pythonstan.tcb_core.gates.inductive_proof_gate import InductiveProofGate
from pythonstan.tcb_core.gates.sound_abstraction_gate import SoundAbstractionGate
from pythonstan.tcb_core.global_base import fast_path
from pythonstan.tcb_core.global_base.constraint_builder import ConservativeConstraintBuilder
from pythonstan.tcb_core.global_base.incremental_solver import EdgeKind, IncrementalPointsToSolver
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine import interproc_slice_runner as replay
from pythonstan.tcb_core.local_refine.backward_slicer import (
    ASTDirectGraphView,
    MethodSafeBackwardSlicer,
)
from pythonstan.tcb_core.local_refine.local_state import LocalExecState
from pythonstan.tcb_core.local_refine.transfer_engine import (
    FrontendModuleSources,
    GuidedBranchCheck,
    GuidedBranchReplayUnavailable,
    LocalAbstractInterpreter,
    SliceRefinementSummary,
)
from pythonstan.tcb_core.options import (
    AbstractInterpOptions,
    ContainerSensitivityMode,
    EntryPointDiscoveryMode,
    InterprocSliceMode,
    MRODescriptorMode,
    PointerAnalysisOptions,
    TracePartitionMode,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, SessionOutput
from pythonstan.tcb_core.protocols import (
    GatedLoopSummarizer,
    GatedPartitionAdvisor,
    GatedSeedInjector,
    LeakageSlotDiff,
    PartitionStrategy,
    PointsToGraphView,
    QFUFIDLFormula,
    RelInvProposal,
    SliceTelemetryDTO,
    SymbolIndexView,
    VerifiedSeedReceipt,
)
from pythonstan.tcb_core.smt_seal import (
    multi_hop_encoder,
    qf_ufidl_native,
    qf_ufidl_z3,
    safety_exemptions,
)
from pythonstan.untrusted_llm.budget_and_cache import (
    DeterministicMockLLMClient,
    PriorityTokenBudgetLedger,
    SQLiteResponseCache,
)
from pythonstan.untrusted_llm.galois_strat import GaloisStratAgent
from pythonstan.utils.immutable_map import ImmutableMap, immutable_map_from_pairs

_VALUE = ProductLatticeVal.from_exact_atom


def _project(tmp_path: Path, source: str, **files: str) -> SessionOutput:
    for name, text in {"main.py": source, **files}.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    return DemandDrivenOrchestrator().run_project(str(tmp_path))


@pytest.mark.parametrize(
    ("mode", "roots", "public_open", "test_open"),
    [
        (EntryPointDiscoveryMode.MODULE_TOP_ONLY, 2, False, False),
        (EntryPointDiscoveryMode.PUBLIC_API_AND_MAIN, 3, True, False),
        (EntryPointDiscoveryMode.FRAMEWORK_AWARE_ROOTS, 4, True, True),
    ],
)
def test_entry_mode_preserves_normal_root_and_parameter_evidence(
    tmp_path: Path,
    mode: EntryPointDiscoveryMode,
    roots: int,
    public_open: bool,
    test_open: bool,
) -> None:
    (tmp_path / "library.py").write_text("def public(value): return value\n", encoding="utf-8")
    (tmp_path / "tests.py").write_text("def test_read(fixture): return fixture\n", encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_local_refine=False,
        pointer_opts=PointerAnalysisOptions(entry_point_discovery=mode),
    )
    (event,) = (
        event
        for event in output.telemetry_events
        if (event.stage, event.event_name) == ("Stage1_Global", "solve")
    )
    assert dict(event.counters)["synthesized_entry_roots"] == roots
    expected = {"library.public": ("value", public_open), "tests.test_read": ("fixture", test_open)}
    for sid in output.sym_index.scope_ids_in_project():
        scope = output.sym_index.get_scope_unit(sid)
        if scope.qualname not in expected:
            continue
        name, is_open = expected.pop(scope.qualname)
        slot = output.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.PARAM, sid, name))
        value = output.pt_solver.get_slot_val(slot)
        kinds = {output.intern.get_port(ids.PortId(port)).kind for port in value.omega_open}
        assert (ids.OpenPortKind.UNRESOLVED_PARAM in kinds) is is_open
        if is_open:
            assert not output.pt_solver.is_all_callers_closed(sid)
    assert not expected


def test_project_shares_the_pointer_policy_with_the_global_builder(tmp_path: Path) -> None:
    (tmp_path / "sample.py").write_text(
        "fixed = (11, 23, 37)\nvalue = fixed[1]\n", encoding="utf-8"
    )
    policy = PointerAnalysisOptions(
        container_sensitivity=ContainerSensitivityMode.COARSE_ELEM, max_tuple_exact_slots=2
    )
    builder = ConservativeConstraintBuilder
    with patch.object(
        builder,
        "build_project_constraints",
        autospec=True,
        side_effect=builder.build_project_constraints,
    ) as build:
        output = DemandDrivenOrchestrator().run_project(
            str(tmp_path), enable_local_refine=False, pointer_opts=policy
        )
    build.assert_called_once()
    assert build.call_args.kwargs["pointer_opts"] is output.pt_solver._options is policy
    assert not output.syntax_residuals


@pytest.mark.parametrize(
    ("enabled", "starred", "chain_timeout", "mode"),
    [
        (False, False, 37, None),
        (True, False, 37, None),
        (True, False, 0, None),
        (True, True, 37, None),
        (True, False, 37, InterprocSliceMode.ROOT_SCOPE_ONLY),
        (False, False, 37, InterprocSliceMode.ROOT_SCOPE_ONLY),
    ],
)
def test_project_uses_one_backend_and_separate_deadlines_for_real_nested_calls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    enabled: bool,
    starred: bool,
    chain_timeout: int,
    mode: InterprocSliceMode | None,
) -> None:
    expression = "leaf(*(value,))" if starred else "leaf(value)"
    source = (
        "def leaf(value, /): return value\n"
        f"def middle(value, /): return {expression}\n"
        "def entry():\n    if True:\n        return middle(17)\n    return 31\n"
        "result = entry()\n"
    )
    path = tmp_path / "specimen.py"
    path.write_text(source, encoding="utf-8")
    assert run_path(str(path))["result"] == 17
    backend = Mock(wraps=qf_ufidl_native.NativeQFUFIDLSolver())
    factory = Mock(return_value=backend)
    monkeypatch.setattr(qf_ufidl_z3, "create_smt_backend", factory)
    encoder = multi_hop_encoder.MultiHopFeasibilityEncoder
    ai_opts = None if mode is None else AbstractInterpOptions(interprocedural_slice_mode=mode)
    with patch.object(
        encoder, "chain_checker", autospec=True, side_effect=encoder.chain_checker
    ) as chain_factory:
        output = DemandDrivenOrchestrator().run_project(
            str(tmp_path),
            enable_smt=enabled,
            enable_backfill=False,
            smt_branch_timeout_ms=71,
            smt_chain_timeout_ms=chain_timeout,
            ai_opts=ai_opts,
        )
    root_only = mode is InterprocSliceMode.ROOT_SCOPE_ONLY
    check_chains = enabled and not root_only
    assert [call.args[2] for call in chain_factory.call_args_list] == (
        [chain_timeout] if check_chains else []
    )
    assert factory.call_count == int(enabled)
    assert not output.syntax_residuals
    sites = [
        stmt
        for sid in output.sym_index.scope_ids_in_project()
        for stmt in output.sym_index.get_scope_unit(sid).stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "middle"
    ]
    (call,) = sites
    local = output.refined_queries.get(call.stmt_id)
    assert local is not None
    if starred or root_only:
        assert local.omega_open
    else:
        assert local.is_closed_exact()
    if not starred:
        atoms = {output.intern.get_atom(ids.AtomId(atom)).const_val for atom in local.v_exact}
        assert atoms == {17}

    queries = [call.args for call in backend.solve.call_args_list]
    chains = [(formula, deadline) for formula, deadline in queries if formula.diff_constraints]
    branches = [
        (formula, deadline) for formula, deadline in queries if not formula.diff_constraints
    ]
    expected = ({1} if starred else {1, 2}) if check_chains else set()
    assert {len(formula.diff_constraints) for formula, _ in chains} == expected
    assert all(deadline == chain_timeout for _, deadline in chains)
    assert bool(branches) is enabled and all(deadline == 71 for _, deadline in branches)
    assert output.activation_counters.smt_chains_checked == len(chains)
    events = [e for e in output.telemetry_events if e.event_name == "chain_check"]
    assert len(events) == len(chains)
    assert all(e.stage == "Stage2_SMT" and e.duration_ms >= 0 for e in events)


def test_stage2_smt_uses_inherited_truth_hooks_on_the_queried_operand(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = """class Base:
    def __len__(self):
        return 0

class Child(Base):
    pass

def use(value):
    if value:
        return 11
    return 23
"""
    native: dict[str, object] = {}
    exec(source + "\nanswer = use(Child())\n", native)
    assert native["answer"] == 23
    (tmp_path / "main.py").write_text(source, encoding="utf-8")
    recorder = tm.InMemoryTelemetryRecorder()
    metrics = orchestration._Telemetry(recorder, tm.NoOpTelemetrySink())
    session, _, _, residuals = orchestration._frontend(str(tmp_path), metrics)
    assert not residuals
    use = next(
        scope
        for sid in session.sym_index.scope_ids_in_project()
        if (scope := session.sym_index.get_scope_unit(sid)).qualname == "main.use"
    )
    guard = next(stmt for stmt in use.stmts if isinstance(stmt, ir.IRJumpCond))
    atom = session.intern.intern_atom(
        ids.AtomDescriptor(ids.AtomKind.INSTANCE, "child", class_qualname="main.Child")
    )
    names = guard.pred_operands or (guard.cond_var,)
    env = immutable_map_from_pairs(((use.scope_id, name), _VALUE(atom)) for name in names)
    state = LocalExecState(env, *(ImmutableMap.empty(),) * 5)
    gate = Mock(wraps=safety_exemptions.check_predicate_safety_exemption)
    monkeypatch.setattr(multi_hop_encoder, "check_predicate_safety_exemption", gate)
    traffic = orchestration._SmtTraffic()
    prune, _, _ = orchestration._smt_callbacks(session, metrics, False, (50, 150), traffic=traffic)
    assert prune is not None
    assert not prune(guard, True, state)
    assert gate.call_args.args[3] == frozenset({"__len__"})
    assert traffic.calls == 0

    literal = immutable_map_from_pairs(
        ((use.scope_id, name), _VALUE(ids.TRUE_ATOM_ID)) for name in names
    )
    assert prune(guard, False, replace(state, env_map=literal))
    assert not gate.call_args.args[3]
    assert recorder.build_activation_counters().smt_branches_pruned == 1
    assert traffic.calls == 1


def test_attribute_projection_authenticates_live_routing_sources_and_future_slots(
    tmp_path: Path,
) -> None:
    path = tmp_path / "specimen.py"
    path.write_text("def probe(x): return x.left, x.right\n", encoding="utf-8")
    metrics = orchestration._Telemetry(tm.InMemoryTelemetryRecorder(), orchestration._NOOP)
    session, _, snapshot, residuals = orchestration._frontend(str(tmp_path), metrics)
    assert not residuals
    view = orchestration._global(session, orchestration.SessionConfiguration(), metrics, residuals)
    solver, symbols, intern = session.pt_solver, session.sym_index, session.intern
    assert view is solver
    queries = fast_path.collect_session_queries(symbols, solver, intern, 200)
    revision = solver.settled_publication()
    assert revision is not None
    sites = orchestration._observation_queries(session, queries, revision)
    ((scope, selected),) = sites.items()
    expected = {
        stmt.stmt_id for stmt in symbols.get_scope_unit(scope).stmts if type(stmt) is ir.IRLoadAttr
    }
    assert len(expected) == 2 and selected.keys() == expected
    first, second = (site.query for site in selected.values())
    assert all(site.owner.can_capture for site in selected.values())
    assert not orchestration._observation_queries(
        session, (replace(first, routing_revision=object()), second), revision
    )
    assert not orchestration._observation_queries(
        session, (replace(first, target_slot=second.target_slot), second), revision
    )

    origin = intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.UNBOUND_LOCAL, first.stmt_id))
    future = ids.SlotId(intern.slot_count())
    solver.add_base_fact(future, ProductLatticeVal.from_open_port(origin))
    solver.solve_to_fixpoint()
    current = solver.settled_publication()
    assert current is not None and current is not revision
    window = orchestration._AttributeWindow(
        session,
        LocalAbstractInterpreter(),
        snapshot,
        slice_telemetry_collector.SliceSourceEvidence(),
        metrics,
        current,
        session.tamper_indexer.current_epoch(),
        orchestration._SmtTraffic(),
        sites,
    )
    reader, other = orchestration._ProofReads(solver), orchestration._ProofReads(solver)
    window.issued = reader, reader
    assert not window._verify_provider(reader, other, (origin,))
    reader.frozen = True
    assert not window._verify_provider(reader, reader, (origin,))
    reader.frozen = False
    assert window._verify_provider(reader, reader, (origin,))
    assert reader.get_slot_val(future).omega_open.contains(origin)
    assert not window._verify_provider(reader, reader, (origin,))
    window.issued = other, other
    assert intern.intern_slot(ids.make_var_slot_desc(scope, "different_registered_slot")) == future
    assert solver.settled_publication() is current
    assert not window._verify_provider(other, other, (origin,))

    slicer = MethodSafeBackwardSlicer(symbols, symbols.statement_owner_snapshot)
    cut = slicer.extract_slice(scope, first.stmt_id, first.target_slot, symbols, solver, intern)
    assert window._sources_current(cut)
    path.write_text("def probe(x): return x.right, x.left\n", encoding="utf-8")
    assert not window._sources_current(cut)


_GUIDED_BRANCH_SOURCE = """def observe(receiver):
    ignored = 11
    spare = 17
    unused = 19
    extra = 23
    if spare is None:
        ignored = 29
    first = receiver.first
    second = receiver.second
    return first, second
"""


def _guided_project(
    root: Path,
    telemetry: tm.TelemetrySink = orchestration._NOOP,
    *,
    enable_backfill: bool = True,
) -> SessionOutput:
    cache = SQLiteResponseCache(":memory:")
    try:
        agent = GaloisStratAgent(
            DeterministicMockLLMClient({"sample.observe": '{"strategy":"0-Insensitive"}'}),
            PriorityTokenBudgetLedger(),
            cache,
            SoundAbstractionGate(),
            "deterministic-mock",
        )
        return DemandDrivenOrchestrator().run_project(
            str(root),
            telemetry=telemetry,
            enable_backfill=enable_backfill,
            partition_advisor=agent,
            ai_opts=AbstractInterpOptions(
                trace_partition_mode=TracePartitionMode.GALOIS_STRAT_GUIDED
            ),
        )
    finally:
        cache.close()


@pytest.mark.parametrize("literal", [False, True])
def test_guided_projection_preserves_native_timed_checks_and_formula_fallback(
    tmp_path: Path, literal: bool
) -> None:
    source = (
        _GUIDED_BRANCH_SOURCE.replace("if spare is None:", "if True:")
        if literal
        else _GUIDED_BRANCH_SOURCE
    )
    path = tmp_path / "sample.py"
    path.write_text(source, encoding="utf-8")
    assert run_path(str(path))["observe"](SimpleNamespace(first=13, second=37)) == (13, 37)
    reference = _guided_project(tmp_path, tm.InMemoryTelemetryRecorder())
    candidate = _guided_project(tmp_path)
    assert list(candidate.refined_queries.items()) == list(reference.refined_queries.items())
    assert candidate.pt_solver.call_edges() == reference.pt_solver.call_edges()
    assert candidate.intern._ports == reference.intern._ports
    assert candidate.backfill_records == reference.backfill_records
    expected_work = 2 if literal else 1
    assert candidate.activation_counters.local_slices_executed == expected_work
    staged = [
        event
        for event in candidate.telemetry_events
        if event.event_name == "guided_attribute_projection"
    ]
    assert len(staged) == int(not literal)
    branch_flags = [
        event.counters for event in candidate.telemetry_events if event.event_name == "branch_check"
    ]
    assert branch_flags == [
        event.counters for event in reference.telemetry_events if event.event_name == "branch_check"
    ]
    assert len(branch_flags) == (4 if literal else 2)
    assert candidate.activation_counters.smt_branches_pruned == (2 if literal else 0)


def test_guided_explicit_operations_keep_generated_unpack_native(tmp_path: Path) -> None:
    path = tmp_path / "sample.py"
    path.write_text(
        "def observe(receiver, fn):\n"
        "    spare = 17\n"
        "    if spare is None:\n"
        "        ignored = 29\n"
        "    first = receiver.first\n"
        "    middle = receiver[1]\n"
        "    a, b = receiver.items\n"
        "    call = fn(first)\n"
        "    last = receiver[0]\n"
        "    return first, middle, a, b, call, last\n",
        encoding="utf-8",
    )
    effects: list[tuple[str, int]] = []

    class Receiver:
        first = 13
        items = 17, 19

        def __getitem__(self, index: int) -> int:
            effects.append(("getitem", index))
            return (29, 31)[index]

    def fn(value: int) -> int:
        effects.append(("call", value))
        return value + 10

    native = run_path(str(path))["observe"]
    assert native(Receiver(), fn) == (13, 31, 17, 19, 23, 29)
    assert effects == [("getitem", 1), ("call", 13), ("getitem", 0)]

    cold = _guided_project(tmp_path, tm.InMemoryTelemetryRecorder())
    candidate = _guided_project(tmp_path)
    (scope,) = (
        unit
        for sid in candidate.sym_index.scope_ids_in_project()
        if (unit := candidate.sym_index.get_scope_unit(sid)).qualname == "sample.observe"
    )
    donor, sibling = (stmt for stmt in scope.stmts if type(stmt) is ir.IRLoadAttr)
    first, generated_a, generated_b, last = (
        stmt for stmt in scope.stmts if type(stmt) is ir.IRLoadSubscr
    )
    unpack, call = (stmt for stmt in scope.stmts if type(stmt) is ir.IRCallStmt)
    assert unpack.func_var == "$opaque_unpack" and call.func_var == "fn"
    assert generated_a.span == generated_b.span == unpack.span
    projections = {
        dict(event.counters)["target_stmt_id"]: dict(event.counters)["source_stmt_id"]
        for event in candidate.telemetry_events
        if event.event_name == "guided_attribute_projection"
    }
    assert projections == {stmt.stmt_id: sibling.stmt_id for stmt in (donor, first, call, last)}
    for stmt in (generated_a, generated_b, call):
        assert candidate.refined_queries.get(stmt.stmt_id) is not None
    assert candidate.refined_queries.get(unpack.stmt_id) is None
    assert list(candidate.refined_queries.items()) == list(cold.refined_queries.items())
    assert candidate.intern._ports == cold.intern._ports
    assert candidate.pt_solver.call_edges() == cold.pt_solver.call_edges()
    assert candidate.backfill_records == cold.backfill_records
    assert [e.counters for e in candidate.telemetry_events if e.event_name == "branch_check"] == [
        e.counters for e in cold.telemetry_events if e.event_name == "branch_check"
    ]
    assert (
        candidate.activation_counters.local_slices_executed + len(projections)
        == cold.activation_counters.local_slices_executed
    )


def test_guided_call_demands_an_authored_assigned_value_at_the_same_anchor(tmp_path: Path) -> None:
    (tmp_path / "sample.py").write_text(
        "def observe(receiver, fn, seq):\n"
        "    first = receiver.first\n"
        "    result = fn(first)\n"
        "    fn(first)\n"
        "    a, b = seq\n"
        "    stream = (x for x in seq)\n"
        "    del receiver[0]\n"
        "    return result, stream\n",
        encoding="utf-8",
    )
    metrics = orchestration._Telemetry(tm.InMemoryTelemetryRecorder(), orchestration._NOOP)
    session, _, _, residuals = orchestration._frontend(str(tmp_path), metrics)
    assert not residuals
    units = tuple(map(session.sym_index.get_scope_unit, session.sym_index.scope_ids_in_project()))
    (scope,) = (unit for unit in units if unit.qualname == "sample.observe")
    (donor,) = (stmt for stmt in scope.stmts if type(stmt) is ir.IRLoadAttr)
    call, unassigned, unpack, generator, delete = (
        stmt for stmt in scope.stmts if type(stmt) is ir.IRCallStmt
    )
    assert call.target is not None and unassigned.target is None
    assert unpack.func_var == "$opaque_unpack"
    assert generator.generator_body is not None and delete.subscript_delete is not None
    owners = orchestration._observation_owners(
        session,
        {stmt.stmt_id for stmt in (donor, call, unassigned, unpack, generator, delete)},
        guided=True,
        wide_calls=True,
    )
    assert owners == {
        donor.stmt_id: orchestration._ObservationOwner(scope.scope_id, True),
        call.stmt_id: orchestration._ObservationOwner(scope.scope_id, False, True),
        unassigned.stmt_id: None,
        unpack.stmt_id: None,
        generator.stmt_id: None,
        delete.stmt_id: None,
    }
    intern = session.intern
    revision = object()
    query = fast_path.QuerySpec(
        call.stmt_id,
        scope.scope_id,
        intern.intern_slot(ids.make_anchor_slot_desc(call.stmt_id)),
        fast_path.QueryObsKind.RUNTIME_TYPE,
        routing_revision=revision,
    )
    route = orchestration._observation_route
    observed = route(query, owners[call.stmt_id], intern, revision)
    assert observed is not None and observed.query is query
    assert observed.owner is owners[call.stmt_id]
    for other in (
        replace(query, target_kind=fast_path.QueryTargetKind.CALL_CALLEE),
        replace(query, target_slot=intern.intern_slot(ids.make_anchor_slot_desc(donor.stmt_id))),
        replace(query, scope_id=units[0].scope_id),
        replace(query, routing_revision=object()),
    ):
        assert route(other, owners[call.stmt_id], intern, revision) is None
    duplicate = replace(scope, stmts=(*scope.stmts, replace(call, stmt_id=StmtId(-1))))
    ambiguous = orchestration._authored_observations(
        session.module_trees,
        tuple(duplicate if unit is scope else unit for unit in units),
        guided=True,
    )
    assert (ir.IRCallStmt, call.span) not in ambiguous
    assert (ir.IRCallStmt, unassigned.span) in ambiguous


@pytest.fixture
def wide_call_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    dependency = tmp_path / "sample_wide_dep.py"
    dependency.write_text("def choose(value):\n    return value.first\n", encoding="utf-8")
    source = tmp_path / "sample.py"
    source.write_text(
        "from sample_wide_dep import choose\n"
        "def observe(receiver):\n"
        "    spare = 17\n"
        "    if spare is None:\n"
        "        spare = 23\n"
        "    first = choose(receiver)\n"
        "    second = choose(receiver)\n"
        "    return first, second\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        assert run_path(str(source))["observe"](SimpleNamespace(first=19)) == (19, 19)
    finally:
        sys.modules.pop("sample_wide_dep", None)
    return dependency


@pytest.mark.parametrize("enable_backfill", [True, False])
def test_guided_wide_call_becomes_donor_only_after_stage4(
    wide_call_source: Path, enable_backfill: bool
) -> None:
    published: list[tuple[StmtId, tuple[ScopeId, ...]]] = []
    original_publish = orchestration._AttributeWindow._publish_wide_donor

    def observe_publication(
        window: orchestration._AttributeWindow,
        query: fast_path.QuerySpec,
        amendments: tuple[BackfillRecord, ...],
        revision: object | None,
        accepted: bool,
    ) -> None:
        pending = window.pending_wide
        if pending is not None:
            assert window.wide_capture is None and pending[0] is query
            assert not amendments and accepted
            event = window.metrics.output.events()[-1]
            assert (event.stage, event.event_name) == ("Stage4_Backfill", "apply_refinement")
        original_publish(window, query, amendments, revision, accepted)
        if pending is not None and window.wide_capture is pending[1]:
            published.append((query.stmt_id, pending[1].cut.included_scopes))

    final: list[list[tuple[StmtId, SliceRefinementSummary, bool]]] = []
    run = orchestration._RefinementPass._run_query

    def observe_result(
        owner: orchestration._RefinementPass, query: fast_path.QuerySpec, view: PointsToGraphView
    ) -> tuple[SliceRefinementSummary, bool]:
        summary, accepted = run(owner, query, view)
        final[-1].append((query.stmt_id, summary, accepted))
        return summary, accepted

    with (
        patch.object(orchestration._RefinementPass, "_run_query", observe_result),
        patch.object(orchestration._AttributeWindow, "_publish_wide_donor", observe_publication),
    ):
        final.append([])
        warm = _guided_project(wide_call_source.parent, enable_backfill=enable_backfill)
        final.append([])
        cold = _guided_project(
            wide_call_source.parent, tm.InMemoryTelemetryRecorder(), enable_backfill=enable_backfill
        )
    assert final[0] == final[1]
    assert warm.pt_solver.call_edges() == cold.pt_solver.call_edges()
    assert warm.intern._ports == cold.intern._ports
    assert warm.backfill_records == cold.backfill_records
    assert [e.counters for e in warm.telemetry_events if e.event_name == "branch_check"] == [
        e.counters for e in cold.telemetry_events if e.event_name == "branch_check"
    ]
    projections = [
        dict(e.counters)
        for e in warm.telemetry_events
        if e.event_name == "guided_attribute_projection"
    ]
    assert len(published) == len(projections) == int(enable_backfill)
    if enable_backfill:
        ((site, scopes),) = published
        (expected,) = projections
        assert len(scopes) > 1 and expected["source_stmt_id"] == site
        assert expected["target_stmt_id"] != site
        assert warm.activation_counters.local_slices_executed + 1 == (
            cold.activation_counters.local_slices_executed
        )
    else:
        assert not any(e.event_name == "apply_refinement" for e in warm.telemetry_events)
        assert warm.activation_counters.local_slices_executed == (
            cold.activation_counters.local_slices_executed
        )


class _FixedCertificateProbe:
    def __init__(self) -> None:
        self.requests: list[tuple[str, BlockId, str]] = []

    def synthesize_verified_loop(
        self,
        scope: ir.IRScopeUnit,
        header: BlockId,
        source: str,
        verifier: Callable[[RelInvProposal], tuple[bool, tuple[LeakageSlotDiff, ...], str]],
    ) -> RelInvProposal | None:
        self.requests.append((scope.qualname, header, source))
        return None


def _fixed_certificate_project(
    path: Path, agent: _FixedCertificateProbe, telemetry: tm.TelemetrySink = orchestration._NOOP
) -> SessionOutput:
    return DemandDrivenOrchestrator().run_project(
        str(path),
        telemetry=telemetry,
        loop_summarizer=agent,
        ai_opts=AbstractInterpOptions(
            trace_partition_mode=TracePartitionMode.HEURISTIC_FIXED, widening_delay=1
        ),
    )


def _fixed_certificate_source(case: str) -> tuple[str, tuple[int, int]]:
    if case == "partitioned":
        return (
            _GUIDED_BRANCH_SOURCE.replace(
                "    first = receiver.first", "    receiver = True\n    first = receiver.real"
            ).replace("receiver.second", "receiver.imag"),
            (1, 0),
        )
    if case == "widened":
        return (
            _GUIDED_BRANCH_SOURCE.replace(
                "    first = receiver.first",
                "    while receiver.more:\n        spare += 1\n    first = receiver.first",
            ),
            (13, 37),
        )
    if case == "formula":
        return _GUIDED_BRANCH_SOURCE.replace("if spare is None:", "if True:"), (13, 37)
    return _GUIDED_BRANCH_SOURCE, (13, 37)


@pytest.mark.parametrize("case", ["ordinary", "partitioned", "widened", "formula", "unpublished"])
def test_fixed_certificate_attribute_donor_keeps_actual_stage4_and_proof_callbacks(
    tmp_path: Path, case: str
) -> None:
    path = tmp_path / "sample.py"
    source, expected = _fixed_certificate_source(case)
    path.write_text(source)
    native = run_path(str(path))["observe"]
    assert native(SimpleNamespace(first=13, second=37, more=False)) == expected
    accepted_donors: list[StmtId] = []
    pending_donors: list[StmtId] = []
    results: list[list[tuple[StmtId, SliceRefinementSummary, bool]]] = []
    run = orchestration._RefinementPass._run_query
    publish = orchestration._AttributeWindow._publish_wide_donor

    def observe_query(
        owner: orchestration._RefinementPass, query: fast_path.QuerySpec, view: PointsToGraphView
    ) -> tuple[SliceRefinementSummary, bool]:
        assert owner.verify_loop is not None and owner.opts.partition is None
        summary, accepted = run(owner, query, view)
        results[-1].append((query.stmt_id, summary, accepted))
        return summary, accepted

    def observe_publication(
        window: orchestration._AttributeWindow,
        query: fast_path.QuerySpec,
        amendments: tuple[BackfillRecord, ...],
        revision: object | None,
        accepted: bool,
    ) -> None:
        pending = window.pending_wide
        if pending is not None:
            assert pending[0] is query and accepted and not amendments
            assert revision is window.revision and window.wide_capture is None
            assert pending[1].cut.included_scopes == (query.scope_id,)
            event = window.metrics.output.events()[-1]
            assert (event.stage, event.event_name) == ("Stage4_Backfill", "apply_refinement")
            pending_donors.append(query.stmt_id)
        publish(window, query, amendments, revision, accepted and case != "unpublished")
        if pending is not None and window.wide_capture is pending[1]:
            accepted_donors.append(query.stmt_id)

    candidate_agent, cold_agent = _FixedCertificateProbe(), _FixedCertificateProbe()
    with (
        patch.object(orchestration._RefinementPass, "_run_query", observe_query),
        patch.object(orchestration._AttributeWindow, "_publish_wide_donor", observe_publication),
    ):
        results.append([])
        candidate = _fixed_certificate_project(tmp_path, candidate_agent)
        results.append([])
        cold = _fixed_certificate_project(tmp_path, cold_agent, tm.InMemoryTelemetryRecorder())
    assert results[0] == results[1]
    assert candidate_agent.requests == cold_agent.requests
    assert bool(candidate_agent.requests) is (case == "widened")
    assert candidate.backfill_records == cold.backfill_records
    assert candidate.pt_solver.call_edges() == cold.pt_solver.call_edges()
    assert candidate.intern._ports == cold.intern._ports
    assert [e.counters for e in candidate.telemetry_events if e.event_name == "branch_check"] == [
        e.counters for e in cold.telemetry_events if e.event_name == "branch_check"
    ]
    projected = [
        dict(event.counters)
        for event in candidate.telemetry_events
        if event.event_name == "guided_attribute_projection"
    ]
    assert len(accepted_donors) == len(projected) == int(case == "ordinary")
    if projected:
        assert [item["source_stmt_id"] for item in projected] == accepted_donors
    assert bool(pending_donors) is (case in {"ordinary", "unpublished"})
    assert candidate.activation_counters.local_slices_executed + len(projected) == (
        cold.activation_counters.local_slices_executed
    )
    assert candidate.activation_counters.smt_branches_pruned == (
        cold.activation_counters.smt_branches_pruned
    )


def test_fixed_certificate_window_indexes_authored_attributes_and_call_value_demands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "sample.py"
    path.write_text(
        "def observe(receiver, action):\n"
        "    first = receiver.first\n"
        "    subscript = receiver['second']\n"
        "    called = action()\n"
        "    receiver.count += 1\n"
        "    head, *rest = receiver\n"
        "    second = receiver.second\n"
        "    return first, subscript, called, second, head, rest\n"
        "def only_calls(action):\n"
        "    first = action()\n"
        "    second = action()\n"
        "    return first, second\n"
        "def only_augmented(receiver):\n"
        "    receiver.count += 1\n"
        "    receiver.total += 2\n"
    )
    prepared: list[frozenset[StmtId]] = []
    original = orchestration._RefinementPass._prepare_attributes

    def prepare(
        owner: orchestration._RefinementPass,
        queries: tuple[fast_path.QuerySpec, ...],
        view: PointsToGraphView,
        interpreter: LocalAbstractInterpreter,
    ) -> None:
        original(owner, queries, view, interpreter)
        window = owner.attributes
        assert (
            window is not None and window.guided is not None and window.guided.fixed_proof_attribute
        )
        prepared.extend(frozenset(sites) for sites in window.sites.values())
        call_sites = [
            site
            for group in window.sites.values()
            for site in group.values()
            if site.owner.wide_call
        ]
        assert len(call_sites) == 1 and not call_sites[0].owner.can_capture
        augmented = [
            site
            for group in window.sites.values()
            for site in group.values()
            if site.owner.authored_augmented_load
        ]
        assert len(augmented) == 1 and not augmented[0].owner.can_capture

    monkeypatch.setattr(orchestration._RefinementPass, "_prepare_attributes", prepare)
    result = _fixed_certificate_project(tmp_path, _FixedCertificateProbe())
    scope = next(
        unit
        for key in result.sym_index.scope_ids_in_project()
        if (unit := result.sym_index.get_scope_unit(key)).qualname == "sample.observe"
    )
    attrs = {stmt.stmt_id for stmt in scope.stmts if type(stmt) is ir.IRLoadAttr}
    assert len(attrs) == 3
    (called,) = [
        stmt.stmt_id
        for stmt in scope.stmts
        if type(stmt) is ir.IRCallStmt and stmt.target == "called"
    ]
    assert any(type(stmt) is ir.IRCallStmt and stmt.stmt_id != called for stmt in scope.stmts)
    assert prepared == [frozenset({called, *attrs})]


@pytest.mark.parametrize("call_first", [False, True])
def test_fixed_certificate_authored_call_keeps_original_value_and_effects(
    tmp_path: Path, call_first: bool
) -> None:
    path = tmp_path / "sample.py"
    source = _GUIDED_BRANCH_SOURCE.replace(
        "def observe(receiver):", "def observe(receiver, action):"
    ).replace("receiver.second", "action(first)")
    if call_first:
        source = source.replace(
            "    first = receiver.first\n    second = action(first)",
            "    second = action(13)\n    first = receiver.first",
        )
    path.write_text(source)
    native = run_path(str(path))["observe"]
    touches: list[tuple[str, int]] = []

    class Receiver:
        @property
        def first(self) -> int:
            touches.append(("receiver", 13))
            return 13

    def action(arg: int) -> int:
        touches.append(("action", arg))
        return arg + 24

    assert native(Receiver(), action) == (13, 37)
    order = ["action", "receiver"] if call_first else ["receiver", "action"]
    assert touches == [(step, 13) for step in order]
    candidate = _fixed_certificate_project(tmp_path, _FixedCertificateProbe())
    cold = _fixed_certificate_project(
        tmp_path, _FixedCertificateProbe(), tm.InMemoryTelemetryRecorder()
    )
    assert candidate.refined_queries == cold.refined_queries
    assert candidate.call_target_refinements == cold.call_target_refinements
    assert candidate.intern._ports == cold.intern._ports
    assert candidate.backfill_records == cold.backfill_records
    checks = [e.counters for e in candidate.telemetry_events if e.event_name == "branch_check"]
    assert checks == [e.counters for e in cold.telemetry_events if e.event_name == "branch_check"]
    projections = [
        dict(event.counters)
        for event in candidate.telemetry_events
        if event.event_name == "guided_attribute_projection"
    ]
    scope = next(
        candidate.sym_index.get_scope_unit(key)
        for key in candidate.sym_index.scope_ids_in_project()
        if candidate.sym_index.get_scope_unit(key).qualname == "sample.observe"
    )
    (value_call,) = [stmt for stmt in scope.stmts if type(stmt) is ir.IRCallStmt]
    (attribute,) = [stmt for stmt in scope.stmts if type(stmt) is ir.IRLoadAttr]
    assert projections == (
        []
        if call_first
        else [{"source_stmt_id": attribute.stmt_id, "target_stmt_id": value_call.stmt_id}]
    )
    assert candidate.activation_counters.local_slices_executed + len(projections) == (
        cold.activation_counters.local_slices_executed
    )


@pytest.mark.parametrize(
    "index_expr,subscript_first", [("-1", False), ("2", True), ("index", False)]
)
def test_fixed_certificate_observes_only_source_literal_subscripts_with_exact_effect_order(
    tmp_path: Path, index_expr: str, subscript_first: bool
) -> None:
    attr = "    first = receiver.first"
    subscript = f"    second = sequence[{index_expr}]"
    ordered = (subscript, attr) if subscript_first else (attr, subscript)
    source = _GUIDED_BRANCH_SOURCE.replace(
        "def observe(receiver):", "def observe(receiver, sequence, index):"
    ).replace(attr + "\n    second = receiver.second", "\n".join(ordered))
    path = tmp_path / "sample.py"
    path.write_text(source)
    native = run_path(str(path))["observe"]
    seen: list[str] = []

    class Receiver:
        @property
        def first(self) -> int:
            seen.append("attribute")
            return 13

    class Index:
        def __index__(self) -> int:
            seen.append("index")
            return -1

    class Sequence:
        def __init__(self, raises: bool) -> None:
            self.raises = raises

        def __getitem__(self, key: int | Index) -> int:
            seen.append("subscript")
            if self.raises:
                raise IndexError("custom lookup")
            return (37, 37, 37)[key]

    assert native(Receiver(), Sequence(False), Index()) == (13, 37)
    assert seen == (
        ["subscript", "attribute"]
        if subscript_first
        else ["attribute", "subscript", "index"]
        if index_expr == "index"
        else ["attribute", "subscript"]
    )
    seen.clear()
    with pytest.raises(IndexError, match="custom lookup"):
        native(Receiver(), Sequence(True), Index())
    assert seen == (["subscript"] if subscript_first else ["attribute", "subscript"])

    candidate = _fixed_certificate_project(tmp_path, _FixedCertificateProbe())
    cold = _fixed_certificate_project(
        tmp_path, _FixedCertificateProbe(), tm.InMemoryTelemetryRecorder()
    )
    assert candidate.refined_queries == cold.refined_queries
    assert candidate.call_target_refinements == cold.call_target_refinements
    assert candidate.backfill_records == cold.backfill_records
    assert candidate.intern._ports == cold.intern._ports
    checks = [e.counters for e in candidate.telemetry_events if e.event_name == "branch_check"]
    assert checks == [e.counters for e in cold.telemetry_events if e.event_name == "branch_check"]
    projections = [
        dict(event.counters)
        for event in candidate.telemetry_events
        if event.event_name == "guided_attribute_projection"
    ]
    assert len(projections) == int(not subscript_first and index_expr == "-1")
    if projections:
        scope = next(
            unit
            for key in candidate.sym_index.scope_ids_in_project()
            if (unit := candidate.sym_index.get_scope_unit(key)).qualname == "sample.observe"
        )
        (demand,) = [stmt for stmt in scope.stmts if type(stmt) is ir.IRLoadSubscr]
        (donor,) = [stmt for stmt in scope.stmts if type(stmt) is ir.IRLoadAttr]
        assert projections == [{"source_stmt_id": donor.stmt_id, "target_stmt_id": demand.stmt_id}]
    assert candidate.activation_counters.local_slices_executed + len(projections) == (
        cold.activation_counters.local_slices_executed
    )


def test_fixed_certificate_projection_discards_private_events_after_late_source_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "sample.py"
    path.write_text(_GUIDED_BRANCH_SOURCE)
    attempted: list[tuple[orchestration._Telemetry, tuple[tm.TelemetryEvent, ...]]] = []
    original = orchestration._private_branch_events

    def changed_source(
        pruner: multi_hop_encoder._TimedPruner, checks: tuple[GuidedBranchCheck, ...]
    ) -> tuple[tm.TelemetryEvent, ...] | None:
        events = original(pruner, checks)
        assert events and isinstance(pruner.metrics, orchestration._Telemetry)
        attempted.append((pruner.metrics, events))
        path.write_text(_GUIDED_BRANCH_SOURCE.replace("ignored = 29", "ignored = 41"))
        return events

    monkeypatch.setattr(orchestration, "_private_branch_events", changed_source)
    with pytest.raises(TCBInvariantViolationError, match="SOURCE_SNAPSHOT_CHANGED"):
        _fixed_certificate_project(tmp_path, _FixedCertificateProbe())
    ((metrics, staged),) = attempted
    published = metrics.output.events()
    assert all(trial is not event for trial in staged for event in published)
    assert not any(event.event_name == "guided_attribute_projection" for event in published)
    assert sum(event.event_name == "branch_check" for event in published) == 2 * len(staged)


@pytest.mark.parametrize("change", ["rejected", "smt", "epoch", "source", "stale", "reentry"])
def test_guided_wide_call_withholds_donor_when_publication_changes(
    wide_call_source: Path, change: str
) -> None:
    cold = _guided_project(wide_call_source.parent, tm.InMemoryTelemetryRecorder())
    pending_attempts: list[StmtId] = []
    active: list[tuple[orchestration._RefinementPass, PointsToGraphView]] = []
    original = orchestration._AttributeWindow._publish_wide_donor
    run = orchestration._RefinementPass._run_query

    def observe_query(
        owner: orchestration._RefinementPass, query: fast_path.QuerySpec, view: PointsToGraphView
    ) -> tuple[SliceRefinementSummary, bool]:
        active.append((owner, view))
        try:
            return run(owner, query, view)
        finally:
            active.pop()

    def replace_context(
        window: orchestration._AttributeWindow,
        query: fast_path.QuerySpec,
        amendments: tuple[BackfillRecord, ...],
        revision: object | None,
        accepted: bool,
    ) -> None:
        if window.pending_wide is not None and not pending_attempts:
            assert accepted and not amendments and revision is window.revision
            assert window.metrics.output.events()[-1].event_name == "apply_refinement"
            pending_attempts.append(query.stmt_id)
            match change:
                case "source":
                    wide_call_source.write_text("def choose(value):\n    return 29\n")
                case "smt":
                    previous = window.traffic.calls
                    window.traffic.solve(QFUFIDLFormula((), ()))
                    assert window.traffic.calls == previous + 1
                case "epoch":
                    tamper = window.session.tamper_indexer
                    module = ids.AtomDescriptor(ids.AtomKind.MODULE, "sample_wide_dep")
                    assert tamper.notify_points_to_delta(query.stmt_id, True, False, (module,))
                    assert tamper.current_epoch() != window.epoch
                case "stale":
                    solver = window.session.pt_solver
                    cert = window.session.intern.alloc_cert_id()
                    solver.add_base_fact(query.target_slot, _VALUE(ids.NONE_ATOM_ID), cert)
                    solver.solve_to_fixpoint()
                    assert solver.settled_publication() is not revision
                case "reentry":
                    owner, view = active[-1]
                    run(owner, query, view)
                    assert window.pending_wide is None
            original(window, query, amendments, revision, accepted and change != "rejected")
            assert window.pending_wide is None and window.wide_capture is None
            return
        original(window, query, amendments, revision, accepted)

    with (
        patch.object(orchestration._RefinementPass, "_run_query", observe_query),
        patch.object(orchestration._AttributeWindow, "_publish_wide_donor", replace_context),
    ):
        if change in {"source", "stale", "epoch"}:
            error = (
                "SOURCE_SNAPSHOT_CHANGED"
                if change == "source"
                else "REFINEMENT_PUBLICATION_CHANGED"
            )
            with pytest.raises(TCBInvariantViolationError, match=error):
                _guided_project(wide_call_source.parent)
        else:
            result = _guided_project(wide_call_source.parent)
            assert not any(
                event.event_name == "guided_attribute_projection"
                for event in result.telemetry_events
            )
            expected = cold.activation_counters.local_slices_executed + int(change == "reentry")
            assert result.activation_counters.local_slices_executed == expected
    assert len(pending_attempts) == 1


def test_guided_wide_call_drops_staged_events_when_dependency_changes(
    wide_call_source: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage = orchestration._private_branch_events
    trials: list[tuple[orchestration._Telemetry, tuple[tm.TelemetryEvent, ...]]] = []

    def change_source(
        pruner: multi_hop_encoder._TimedPruner, tape: tuple[GuidedBranchCheck, ...]
    ) -> tuple[tm.TelemetryEvent, ...] | None:
        events = stage(pruner, tape)
        assert events and isinstance(pruner.metrics, orchestration._Telemetry)
        trials.append((pruner.metrics, events))
        wide_call_source.write_text("def choose(value):\n    return 29\n")
        return events

    monkeypatch.setattr(orchestration, "_private_branch_events", change_source)
    with pytest.raises(TCBInvariantViolationError, match="SOURCE_SNAPSHOT_CHANGED"):
        _guided_project(wide_call_source.parent)
    ((sink, staged),) = trials
    visible = sink.output.events()
    assert all(event is not trial for event in visible for trial in staged)
    assert not any(event.event_name == "guided_attribute_projection" for event in visible)


def test_guided_subscript_source_match_refuses_duplicate_lifting_and_store(
    tmp_path: Path,
) -> None:
    (tmp_path / "sample.py").write_text(
        "def observe(seq, index):\n"
        "    first = seq[index]\n"
        "    seq[index] = first\n"
        "    return seq[index]\n",
        encoding="utf-8",
    )
    metrics = orchestration._Telemetry(tm.InMemoryTelemetryRecorder(), orchestration._NOOP)
    session, _, _, residuals = orchestration._frontend(str(tmp_path), metrics)
    assert not residuals
    module, scope = tuple(
        map(session.sym_index.get_scope_unit, session.sym_index.scope_ids_in_project())
    )
    first, last = (stmt for stmt in scope.stmts if type(stmt) is ir.IRLoadSubscr)
    (store,) = (stmt for stmt in scope.stmts if type(stmt) is ir.IRStoreSubscr)
    owners = orchestration._observation_owners(
        session, {first.stmt_id, last.stmt_id, store.stmt_id}, guided=True
    )
    assert owners == {
        first.stmt_id: orchestration._ObservationOwner(scope.scope_id, False),
        last.stmt_id: orchestration._ObservationOwner(scope.scope_id, False),
        store.stmt_id: None,
    }
    duplicate = replace(first, stmt_id=StmtId(-1))
    expanded = replace(scope, stmts=(*scope.stmts, duplicate))
    authored = orchestration._authored_observations(
        session.module_trees, (module, expanded), guided=True
    )
    assert (ir.IRLoadSubscr, first.span) not in authored
    assert (ir.IRLoadSubscr, last.span) in authored
    assert (ir.IRLoadSubscr, store.span) not in authored


@pytest.mark.parametrize("fixed_proof", [False, True])
def test_guided_augmented_attribute_preserves_descriptor_and_receiver_order(
    tmp_path: Path, fixed_proof: bool
) -> None:
    path = tmp_path / "sample.py"
    path.write_text(
        "def observe(receiver, factory, rhs):\n"
        "    spare = 17\n"
        "    if spare is None:\n"
        "        ignored = 29\n"
        "    first = receiver.first\n"
        "    factory().amount += rhs()\n"
        "    return first\n",
        encoding="utf-8",
    )
    trace: list[str] = []

    class Descriptor:
        value = 3

        @property
        def amount(self) -> int:
            trace.append("get")
            return self.value

        @amount.setter
        def amount(self, value: int) -> None:
            trace.append("set")
            self.value = value

    target, reloaded = Descriptor(), Descriptor()
    live = target

    def factory() -> Descriptor:
        trace.append("receiver")
        return live

    def rhs() -> int:
        nonlocal live
        trace.append("right")
        live = reloaded
        return 4

    native = run_path(str(path))["observe"]
    assert native(SimpleNamespace(first=13), factory, rhs) == 13
    assert (target.value, reloaded.value) == (7, 3)
    assert trace == ["receiver", "get", "right", "set"]

    def raising_rhs() -> NoReturn:
        trace.append("failure")
        raise RuntimeError("RHS failed")

    trace.clear()
    with pytest.raises(RuntimeError, match="RHS failed"):
        native(SimpleNamespace(first=13), factory, raising_rhs)
    assert trace == ["receiver", "get", "failure"] and reloaded.value == 3

    def foreign_receiver() -> object:
        trace.append("foreign receiver")
        return object()

    trace.clear()
    with pytest.raises(AttributeError):
        native(SimpleNamespace(first=13), foreign_receiver, rhs)
    assert trace == ["foreign receiver"]

    queries: list[list[tuple[fast_path.QuerySpec, SliceRefinementSummary, bool]]] = []
    run = orchestration._RefinementPass._run_query

    def record(
        owner: orchestration._RefinementPass,
        query: fast_path.QuerySpec,
        view: PointsToGraphView,
    ) -> tuple[SliceRefinementSummary, bool]:
        summary, accepted = run(owner, query, view)
        queries[-1].append((query, summary, accepted))
        return summary, accepted

    def run_project(sink: tm.TelemetrySink = orchestration._NOOP) -> SessionOutput:
        if fixed_proof:
            return _fixed_certificate_project(tmp_path, _FixedCertificateProbe(), sink)
        return _guided_project(tmp_path, sink)

    with patch.object(orchestration._RefinementPass, "_run_query", record):
        queries.append([])
        candidate = run_project()
        queries.append([])
        cold = run_project(tm.InMemoryTelemetryRecorder())
    assert [(query.stmt_id, result, accepted) for query, result, accepted in queries[0]] == [
        (query.stmt_id, result, accepted) for query, result, accepted in queries[1]
    ]
    (scope,) = (
        unit
        for sid in candidate.sym_index.scope_ids_in_project()
        if (unit := candidate.sym_index.get_scope_unit(sid)).qualname == "sample.observe"
    )
    donor, read = (stmt for stmt in scope.stmts if type(stmt) is ir.IRLoadAttr)
    first_call, second_call = (stmt for stmt in scope.stmts if type(stmt) is ir.IRCallStmt)
    projections = {
        dict(event.counters)["target_stmt_id"]: dict(event.counters)["source_stmt_id"]
        for event in candidate.telemetry_events
        if event.event_name == "guided_attribute_projection"
    }
    assert projections == {second_call.stmt_id: donor.stmt_id}
    (augmented,) = [
        summary
        for query, summary, accepted in queries[0]
        if query.stmt_id == read.stmt_id and accepted
    ]
    assert augmented.target_slot_val.omega_open
    assert {branch.exit_channel for branch in augmented.branch_summaries} >= {"Norm", "Exc"}
    assert list(candidate.refined_queries.items()) == list(cold.refined_queries.items())
    assert candidate.intern._ports == cold.intern._ports
    assert candidate.backfill_records == cold.backfill_records
    assert candidate.pt_solver.call_edges() == cold.pt_solver.call_edges()
    assert [e.counters for e in candidate.telemetry_events if e.event_name == "branch_check"] == [
        e.counters for e in cold.telemetry_events if e.event_name == "branch_check"
    ]
    assert (
        candidate.activation_counters.local_slices_executed + len(projections)
        == cold.activation_counters.local_slices_executed
    )


def test_guided_augmented_attribute_requires_a_unique_linked_source_operation(
    tmp_path: Path,
) -> None:
    (tmp_path / "sample.py").write_text(
        "def observe(receiver):\n"
        "    first = receiver.first\n"
        "    receiver.amount += 4\n"
        "    receiver.ordinary = first\n"
        "    del receiver.removed\n",
        encoding="utf-8",
    )
    metrics = orchestration._Telemetry(tm.InMemoryTelemetryRecorder(), orchestration._NOOP)
    session, _, _, residuals = orchestration._frontend(str(tmp_path), metrics)
    assert not residuals
    module, scope = tuple(
        map(session.sym_index.get_scope_unit, session.sym_index.scope_ids_in_project())
    )
    donor, load = (stmt for stmt in scope.stmts if type(stmt) is ir.IRLoadAttr)
    change, ordinary = (stmt for stmt in scope.stmts if type(stmt) is ir.IRStoreAttr)
    (update,) = (stmt for stmt in scope.stmts if type(stmt) is ir_ops.IRAugAssign)
    (delete,) = (stmt for stmt in scope.stmts if type(stmt) is ir.IRCallStmt)
    assert orchestration._observation_owners(
        session, {stmt.stmt_id for stmt in (donor, load, change, ordinary, delete)}, guided=True
    ) == {
        donor.stmt_id: orchestration._ObservationOwner(scope.scope_id, True),
        load.stmt_id: orchestration._ObservationOwner(scope.scope_id, False),
        change.stmt_id: None,
        ordinary.stmt_id: None,
        delete.stmt_id: None,
    }
    fixed = orchestration._observation_owners(
        session, {load.stmt_id, change.stmt_id}, guided=True, fixed_augmented_loads=True
    )
    assert fixed == {
        load.stmt_id: orchestration._ObservationOwner(
            scope.scope_id, False, authored_augmented_load=True
        ),
        change.stmt_id: None,
    }
    mismatched_operations: tuple[ir.IRStmt, ...] = (
        replace(load, stmt_id=StmtId(-1)),
        replace(update, stmt_id=StmtId(-2), base_var="different_value"),
        replace(change, stmt_id=StmtId(-3), base_var="different_receiver"),
        replace(load, stmt_id=StmtId(-4), span=ordinary.span, attr_name=ordinary.attr_name),
        replace(load, stmt_id=StmtId(-5), span=delete.span, attr_name="removed"),
    )
    for index, extra in enumerate(mismatched_operations):
        candidate = (*scope.stmts, extra)
        if index in (1, 2):
            removed = update if index == 1 else change
            candidate = tuple(extra if stmt == removed else stmt for stmt in scope.stmts)
        amended = replace(scope, stmts=candidate)
        found = orchestration._augmented_attribute_observations(
            session.module_trees, (module, amended)
        )
        assert found == ({load.stmt_id} if index in (3, 4) else set())
    for absent in (load, update, change):
        reduced = replace(scope, stmts=tuple(stmt for stmt in scope.stmts if stmt is not absent))
        assert not orchestration._augmented_attribute_observations(
            session.module_trees, (module, reduced)
        )
    for before, after in ((load, update), (update, change)):
        reversed_pair = tuple(
            after if stmt is before else before if stmt is after else stmt for stmt in scope.stmts
        )
        reordered = replace(scope, stmts=reversed_pair)
        assert not orchestration._augmented_attribute_observations(
            session.module_trees, (module, reordered)
        )


def test_fixed_augmented_attribute_keeps_multiple_receiver_alternatives_open(
    tmp_path: Path,
) -> None:
    path = tmp_path / "sample.py"
    path.write_text(
        "def observe(receiver, flag, rhs):\n"
        "    spare = 17\n"
        "    if spare is None:\n"
        "        ignored = 29\n"
        "    first = receiver.first\n"
        "    if flag is None:\n"
        "        target = 7\n"
        "    elif flag:\n"
        "        target = 'value'\n"
        "    else:\n"
        "        target = receiver\n"
        "    target.amount += rhs()\n"
        "    return first\n"
    )
    native = run_path(str(path))["observe"]
    receiver = SimpleNamespace(first=13, amount=3)
    calls: list[str] = []

    def rhs() -> int:
        calls.append("RHS")
        return 4

    for flag in (None, True):
        with pytest.raises(AttributeError):
            native(receiver, flag, rhs)
    assert not calls and receiver.amount == 3
    assert native(receiver, False, rhs) == 13 and receiver.amount == 7 and calls == ["RHS"]
    candidate = _fixed_certificate_project(tmp_path, _FixedCertificateProbe())
    cold = _fixed_certificate_project(
        tmp_path, _FixedCertificateProbe(), tm.InMemoryTelemetryRecorder()
    )
    scope = next(
        unit
        for sid in candidate.sym_index.scope_ids_in_project()
        if (unit := candidate.sym_index.get_scope_unit(sid)).qualname == "sample.observe"
    )
    donor, load = (stmt for stmt in scope.stmts if type(stmt) is ir.IRLoadAttr)
    intern = candidate.intern
    target = intern.intern_slot(ids.make_var_slot_desc(scope.scope_id, "target"))
    value = candidate.pt_solver.get_slot_val(target)
    descriptors = [intern.get_atom(ids.AtomId(atom)) for atom in value.v_exact]
    assert {atom.const_val for atom in descriptors} >= {7, "value"}
    assert value.omega_open
    assert candidate.refined_queries == cold.refined_queries
    refined = candidate.refined_queries.get(load.stmt_id)
    assert refined is not None and refined.omega_open
    assert candidate.intern._ports == cold.intern._ports
    projected = {
        dict(e.counters)["target_stmt_id"]: dict(e.counters)["source_stmt_id"]
        for e in candidate.telemetry_events
        if e.event_name == "guided_attribute_projection"
    }
    assert projected[load.stmt_id] == donor.stmt_id


def test_staged_guided_branch_demands_original_state_before_a_real_formula(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "sample.py"
    path.write_text(
        _GUIDED_BRANCH_SOURCE.replace("if spare is None:", "if True:"), encoding="utf-8"
    )
    original_bind = multi_hop_encoder._TimedPruner.bind_guard_scope
    bound: list[multi_hop_encoder._TimedPruner] = []

    def observe_binder(
        native: multi_hop_encoder._TimedPruner,
        graph: ControlFlowGraph,
        prefix: multi_hop_encoder._BranchPrefix,
    ) -> multi_hop_encoder._TimedPruner:
        pruner = original_bind(native, graph, prefix)
        bound.append(pruner)
        return pruner

    with monkeypatch.context() as hook:
        hook.setattr(multi_hop_encoder._TimedPruner, "bind_guard_scope", observe_binder)
        result = _guided_project(tmp_path)
    assert result.activation_counters.smt_branches_pruned == 2
    pruner = bound[-1]
    assert pruner.frame is not None
    scope = result.sym_index.get_scope_unit(pruner.frame[0])
    (jump,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRJumpCond))
    check = GuidedBranchCheck(jump, False)
    sink, traffic = pruner.metrics, pruner.encoder._solver
    assert isinstance(sink, orchestration._Telemetry)
    assert isinstance(traffic, orchestration._SmtTraffic)
    before = sink.output.events(), traffic.calls
    with pytest.raises(GuidedBranchReplayUnavailable):
        orchestration._private_branch_events(pruner, (check,))
    assert (sink.output.events(), traffic.calls) == before

    assert orchestration._native_branch_methods(pruner)
    original = pruner.encoder.is_branch_prunable

    def alternate(*args: object, **kwargs: object) -> bool:
        raise AssertionError("The observation must not call a substituted encoder method")

    with monkeypatch.context() as hook:
        hook.setattr(pruner.encoder, "is_branch_prunable", alternate)
        assert not orchestration._native_branch_methods(pruner)
    assert pruner.encoder.is_branch_prunable == original


def test_guided_projection_rechecks_compiled_source_before_any_staged_event_is_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "sample.py"
    path.write_text(_GUIDED_BRANCH_SOURCE, encoding="utf-8")
    original = orchestration._private_branch_events
    attempted: list[tuple[orchestration._Telemetry, tuple[tm.TelemetryEvent, ...]]] = []

    def change_source(
        pruner: multi_hop_encoder._TimedPruner,
        checks: tuple[GuidedBranchCheck, ...],
    ) -> tuple[tm.TelemetryEvent, ...] | None:
        staged = original(pruner, checks)
        assert staged is not None and len(staged) == 1
        assert isinstance(pruner.metrics, orchestration._Telemetry)
        attempted.append((pruner.metrics, staged))
        path.write_text(
            _GUIDED_BRANCH_SOURCE + "\n# Changed during branch staging\n", encoding="utf-8"
        )
        return staged

    monkeypatch.setattr(orchestration, "_private_branch_events", change_source)
    with pytest.raises(TCBInvariantViolationError, match="SOURCE_SNAPSHOT_CHANGED"):
        _guided_project(tmp_path)
    ((metrics, staged),) = attempted
    events = metrics.output.events()
    assert all(committed is not staged[0] for committed in events)
    assert sum(event.event_name == "branch_check" for event in events) == 2
    assert not any(event.event_name == "guided_attribute_projection" for event in events)


@pytest.mark.parametrize("prefer_z3", [False, True])
def test_routed_attribute_projection_preserves_native_effect_and_publication(
    tmp_path: Path, prefer_z3: bool
) -> None:
    path = tmp_path / "specimen.py"
    path.write_text(
        "def probe(value, fn, flag):\n"
        "    if flag is None:\n"
        "        marker = 17\n"
        "    first = value.left\n"
        "    fn()\n"
        "    return first, value.right\n",
        encoding="utf-8",
    )
    runtime_value = SimpleNamespace(left=17, right=23)
    native = run_path(str(path))
    assert native["probe"](runtime_value, lambda: setattr(runtime_value, "right", 37), None) == (
        17,
        37,
    )
    orchestrator = DemandDrivenOrchestrator()
    sink = tm.InMemoryTelemetryRecorder()
    cold = orchestrator.run_project(str(tmp_path), prefer_z3=prefer_z3, telemetry=sink)
    projected = orchestrator.run_project(str(tmp_path), prefer_z3=prefer_z3)
    assert not cold.syntax_residuals and not projected.syntax_residuals
    assert not any(event.event_name == "attribute_projection" for event in sink.events())
    (event,) = (
        event for event in projected.telemetry_events if event.event_name == "attribute_projection"
    )
    loads = [
        stmt
        for scope in projected.sym_index.scope_ids_in_project()
        for stmt in projected.sym_index.get_scope_unit(scope).stmts
        if type(stmt) is ir.IRLoadAttr
    ]
    first, second = loads
    assert dict(event.counters) == {
        "source_stmt_id": first.stmt_id,
        "target_stmt_id": second.stmt_id,
    }
    assert list(cold.refined_queries.items()) == list(projected.refined_queries.items())
    assert cold.pt_solver.call_edges() == projected.pt_solver.call_edges()
    assert cold.intern._ports == projected.intern._ports
    assert len(cold.backfill_records) == len(projected.backfill_records) == 0
    assert (
        cold.activation_counters.local_slices_executed
        == projected.activation_counters.local_slices_executed + 1
    )


@pytest.mark.parametrize(
    ("mode", "local_receiver", "warm_subscript"),
    [
        (TracePartitionMode.HEURISTIC_FIXED, False, True),
        (TracePartitionMode.HEURISTIC_FIXED, True, False),
        (TracePartitionMode.GALOIS_STRAT_GUIDED, False, False),
        (TracePartitionMode.UNPARTITIONED, False, True),
    ],
)
def test_routed_subscript_uses_the_prior_attribute_capture_or_runs_cold(
    tmp_path: Path,
    mode: TracePartitionMode,
    local_receiver: bool,
    warm_subscript: bool,
) -> None:
    path = tmp_path / "specimen.py"
    receiver = "    rows = (17, 31)\n" if local_receiver else ""
    path.write_text(
        "def probe(value, rows, fn, flag):\n"
        "    if flag is None:\n"
        "        marker = 17\n"
        "    first = value.left\n"
        f"{receiver}"
        "    item = rows[0]\n"
        "    fn()\n"
        "    return first, item, value.right\n",
        encoding="utf-8",
    )
    runtime_value = SimpleNamespace(left=11, right=23)
    native = run_path(str(path))
    assert native["probe"](
        runtime_value, (29, 41), lambda: setattr(runtime_value, "right", 37), None
    ) == (11, 17 if local_receiver else 29, 37)

    ai_opts = AbstractInterpOptions(trace_partition_mode=mode)
    runner = DemandDrivenOrchestrator()
    cold = runner.run_project(
        str(tmp_path), ai_opts=ai_opts, telemetry=tm.InMemoryTelemetryRecorder()
    )
    candidate = runner.run_project(str(tmp_path), ai_opts=ai_opts)
    assert not cold.syntax_residuals and not candidate.syntax_residuals
    first, subscript, last = [
        stmt
        for scope in candidate.sym_index.scope_ids_in_project()
        for stmt in candidate.sym_index.get_scope_unit(scope).stmts
        if isinstance(stmt, ir.IRLoadAttr | ir.IRLoadSubscr)
    ]
    assert isinstance(first, ir.IRLoadAttr) and isinstance(last, ir.IRLoadAttr)
    assert isinstance(subscript, ir.IRLoadSubscr)
    reuses = [
        dict(event.counters)
        for event in candidate.telemetry_events
        if event.event_name == "attribute_projection"
    ]
    targets = (subscript, last) if warm_subscript else (last,)
    assert reuses == [
        {"source_stmt_id": first.stmt_id, "target_stmt_id": target.stmt_id} for target in targets
    ]
    assert list(cold.refined_queries.items()) == list(candidate.refined_queries.items())
    assert cold.pt_solver.call_edges() == candidate.pt_solver.call_edges()
    assert cold.intern._ports == candidate.intern._ports
    assert len(cold.backfill_records) == len(candidate.backfill_records) == 0
    assert (
        cold.activation_counters.local_slices_executed
        == candidate.activation_counters.local_slices_executed + len(targets)
    )


def test_routed_call_projection_requires_authored_value_and_keeps_compiler_unpack_cold(
    tmp_path: Path,
) -> None:
    path = tmp_path / "specimen.py"
    path.write_text(
        "def probe(value, fn, flag):\n"
        "    if flag is None:\n"
        "        marker = 17\n"
        "    first = value.left\n"
        "    result = fn(first)\n"
        "    a, b = value.items\n"
        "    return result, value.right, a, b\n",
        encoding="utf-8",
    )
    runtime = SimpleNamespace(left=11, right=23, items=(17, 19))

    def native_call(first: int) -> int:
        runtime.right = 37
        return first + 11

    assert run_path(str(path))["probe"](runtime, native_call, None) == (22, 37, 17, 19)
    ai_opts = AbstractInterpOptions(trace_partition_mode=TracePartitionMode.HEURISTIC_FIXED)
    runner = DemandDrivenOrchestrator()
    cold = runner.run_project(
        str(tmp_path), ai_opts=ai_opts, telemetry=tm.InMemoryTelemetryRecorder()
    )
    candidate = runner.run_project(str(tmp_path), ai_opts=ai_opts)
    assert not cold.syntax_residuals and not candidate.syntax_residuals
    unit = next(
        scope
        for sid in candidate.sym_index.scope_ids_in_project()
        if (scope := candidate.sym_index.get_scope_unit(sid)).qualname == "specimen.probe"
    )
    authored, unpack = [stmt for stmt in unit.stmts if isinstance(stmt, ir.IRCallStmt)]
    first_site, middle_site, last_site = [
        stmt for stmt in unit.stmts if isinstance(stmt, ir.IRLoadAttr)
    ]
    assert authored.func_var == "fn" and unpack.func_var == "$opaque_unpack"
    projections = {
        dict(event.counters)["target_stmt_id"]: dict(event.counters)["source_stmt_id"]
        for event in candidate.telemetry_events
        if event.event_name == "attribute_projection"
    }
    assert (
        projections[first_site.stmt_id]
        == projections[authored.stmt_id]
        == projections[last_site.stmt_id]
        == middle_site.stmt_id
    )
    assert unpack.stmt_id not in projections
    value = candidate.refined_queries.get(authored.stmt_id)
    assert value is not None and value.omega_open and not value.v_exact
    assert candidate.refined_queries.get(unpack.stmt_id) is None
    assert list(cold.refined_queries.items()) == list(candidate.refined_queries.items())
    assert list(cold.call_target_refinements.items()) == list(
        candidate.call_target_refinements.items()
    )
    assert cold.pt_solver.call_edges() == candidate.pt_solver.call_edges()
    assert cold.intern._ports == candidate.intern._ports
    assert len(cold.backfill_records) == len(candidate.backfill_records) == 0
    assert (
        cold.activation_counters.local_slices_executed
        == candidate.activation_counters.local_slices_executed + len(projections)
    )


def test_call_callee_and_larger_value_cut_keep_their_native_queries(tmp_path: Path) -> None:
    path = tmp_path / "specimen.py"
    path.write_text(
        "def left(value): return value + 11\n"
        "def right(value): return value + 21\n"
        "def probe(value, flag):\n"
        "    first = value.left\n"
        "    fn = left if flag is None else right\n"
        "    call = fn(first)\n"
        "    return call, value.right\n",
        encoding="utf-8",
    )
    runtime = SimpleNamespace(left=11, right=23)
    probe = run_path(str(path))["probe"]
    assert probe(runtime, None) == (22, 23)
    assert probe(runtime, False) == (32, 23)
    runner = DemandDrivenOrchestrator()
    cold = runner.run_project(str(tmp_path), telemetry=tm.InMemoryTelemetryRecorder())
    candidate = runner.run_project(str(tmp_path))
    unit = next(
        scope
        for sid in candidate.sym_index.scope_ids_in_project()
        if (scope := candidate.sym_index.get_scope_unit(sid)).qualname == "specimen.probe"
    )
    (call,) = [stmt for stmt in unit.stmts if isinstance(stmt, ir.IRCallStmt)]
    _, last_site = [stmt for stmt in unit.stmts if isinstance(stmt, ir.IRLoadAttr)]
    (projected_event,) = [
        event for event in candidate.telemetry_events if event.event_name == "attribute_projection"
    ]
    assert dict(projected_event.counters)["target_stmt_id"] == last_site.stmt_id
    assert dict(projected_event.counters)["target_stmt_id"] != call.stmt_id
    assert candidate.refined_queries.get(call.stmt_id) == cold.refined_queries.get(call.stmt_id)
    callee = candidate.call_target_refinements.get(call.stmt_id)
    assert callee is not None and callee == cold.call_target_refinements.get(call.stmt_id)
    assert {candidate.intern.get_atom(ids.AtomId(atom)).qualname for atom in callee.v_exact} == {
        "specimen.left",
        "specimen.right",
    }


def test_standalone_ast_projection_preserves_real_attribute_and_call_values(tmp_path: Path) -> None:
    path = tmp_path / "specimen.py"
    path.write_text(
        "def probe(value, fn):\n"
        "    first = value.left\n"
        "    result = fn(first)\n"
        "    indexed = value.items[0]\n"
        "    return first, result, indexed, value.right\n",
        encoding="utf-8",
    )
    runtime = SimpleNamespace(left=11, right=23, items=(29,))

    def native_call(value: int) -> int:
        runtime.right = 37
        return value + 11

    assert run_path(str(path))["probe"](runtime, native_call) == (11, 22, 29, 37)
    config = orchestration.SessionConfiguration(
        enable_global_base=False, enable_smt=False, enable_backfill=False
    )
    cold = orchestration.run_demand_driven_session(
        str(tmp_path), telemetry=tm.InMemoryTelemetryRecorder(), config=config
    )
    candidate = orchestration.run_demand_driven_session(str(tmp_path), config=config)
    assert not cold.syntax_residuals and not candidate.syntax_residuals
    scope = next(
        unit
        for sid in candidate.sym_index.scope_ids_in_project()
        if (unit := candidate.sym_index.get_scope_unit(sid)).qualname == "specimen.probe"
    )
    first, _, last = [stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadAttr)]
    (call,) = [stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt)]
    (subscript,) = [stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadSubscr)]
    projections = {
        dict(event.counters)["target_stmt_id"]: dict(event.counters)["source_stmt_id"]
        for event in candidate.telemetry_events
        if event.event_name == "attribute_projection"
    }
    assert projections[call.stmt_id] == projections[last.stmt_id] == first.stmt_id
    assert subscript.stmt_id not in projections
    assert list(cold.refined_queries.items()) == list(candidate.refined_queries.items())
    assert list(cold.call_target_refinements.items()) == list(
        candidate.call_target_refinements.items()
    )
    assert cold.intern._ports == candidate.intern._ports
    assert candidate.pt_solver.settled_publication() is None
    assert not candidate.backfill_records
    assert all(
        event.stage not in {"Stage1_Global", "Stage2_SMT", "Stage4_Backfill"}
        for event in candidate.telemetry_events
    )
    assert (
        cold.activation_counters.local_slices_executed
        == candidate.activation_counters.local_slices_executed + len(projections)
    )


@pytest.mark.parametrize(
    ("mode", "known_receiver", "expected_projection"),
    [
        (TracePartitionMode.HEURISTIC_FIXED, False, True),
        (TracePartitionMode.HEURISTIC_FIXED, True, False),
        (TracePartitionMode.UNPARTITIONED, True, True),
        (TracePartitionMode.GALOIS_STRAT_GUIDED, False, False),
    ],
)
def test_standalone_subscript_uses_its_real_partition_key(
    tmp_path: Path,
    mode: TracePartitionMode,
    known_receiver: bool,
    expected_projection: bool,
) -> None:
    path = tmp_path / "specimen.py"
    receiver = "    rows = (29, 31)\n" if known_receiver else ""
    path.write_text(
        "def probe(value, rows):\n"
        "    first = value.left\n"
        f"{receiver}"
        "    indexed = rows[0]\n"
        "    return first, indexed, value.right\n",
        encoding="utf-8",
    )
    runtime = SimpleNamespace(left=11, right=37)
    assert run_path(str(path))["probe"](runtime, (17, 19)) == (11, 29 if known_receiver else 17, 37)
    config = orchestration.SessionConfiguration(
        enable_global_base=False,
        enable_smt=False,
        enable_backfill=False,
        ai_opts=AbstractInterpOptions(trace_partition_mode=mode),
    )
    cold = orchestration.run_demand_driven_session(
        str(tmp_path), telemetry=tm.InMemoryTelemetryRecorder(), config=config
    )
    candidate = orchestration.run_demand_driven_session(str(tmp_path), config=config)
    scope = next(
        unit
        for sid in candidate.sym_index.scope_ids_in_project()
        if (unit := candidate.sym_index.get_scope_unit(sid)).qualname == "specimen.probe"
    )
    first, last = [stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadAttr)]
    (subscript,) = [stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadSubscr)]
    targets = (subscript, last) if expected_projection else (last,)
    assert [
        dict(event.counters)
        for event in candidate.telemetry_events
        if event.event_name == "attribute_projection"
    ] == [{"source_stmt_id": first.stmt_id, "target_stmt_id": stmt.stmt_id} for stmt in targets]
    assert list(cold.refined_queries.items()) == list(candidate.refined_queries.items())
    assert cold.intern._ports == candidate.intern._ports
    assert not candidate.backfill_records


def test_direct_provider_rechecks_real_prior_lazy_reads_without_allocating(tmp_path: Path) -> None:
    (tmp_path / "specimen.py").write_text("def probe(value): return value.left\n", encoding="utf-8")
    metrics = orchestration._Telemetry(tm.InMemoryTelemetryRecorder(), orchestration._NOOP)
    session, _, snapshot, residuals = orchestration._frontend(str(tmp_path), metrics)
    config = orchestration.SessionConfiguration(enable_global_base=False, enable_smt=False)
    view = orchestration._global(session, config, metrics, residuals)
    assert type(view) is ASTDirectGraphView and not residuals
    symbols, intern = session.sym_index, session.intern
    owners = symbols.statement_owner_snapshot()
    assert owners is not None
    proof = orchestration._StandaloneObservation(
        view, owners, slice_telemetry_collector.SliceSourceEvidence(set(snapshot.hashes))
    )
    assert proof.matches_session(session)
    host = next(
        unit
        for sid in symbols.scope_ids_in_project()
        if (unit := symbols.get_scope_unit(sid)).qualname == "specimen.probe"
    )
    (load,) = [stmt for stmt in host.stmts if isinstance(stmt, ir.IRLoadAttr)]
    slot = intern.intern_slot(ids.make_anchor_slot_desc(load.stmt_id))
    variable = intern.intern_slot(ids.make_var_slot_desc(host.scope_id, load.target))
    reader = orchestration._ProofReads(view)
    before = intern.slot_count(), intern.atom_count(), len(intern._ports)
    assert reader.get_slot_val(slot).omega_open
    assert reader.incoming_producers(variable) == (slot,)
    assert not reader.is_all_callers_closed(host.scope_id)
    assert not reader.callers_of_scope(host.scope_id)
    registered = intern.slot_count(), intern.atom_count(), len(intern._ports)
    assert registered == (before[0], before[1], before[2] + 1)
    assert proof.verifies(reader, ())
    assert (intern.slot_count(), intern.atom_count(), len(intern._ports)) == registered
    assert not proof.verifies(reader, tuple(map(ids.PortId, reader.slots[slot].omega_open)))
    other, _, _, _ = orchestration._frontend(str(tmp_path), metrics)
    assert not proof.matches_session(other)


def test_standalone_projection_declines_when_other_compiled_source_changes(tmp_path: Path) -> None:
    (tmp_path / "specimen.py").write_text(
        "def probe(value): return value.left, value.right\n", encoding="utf-8"
    )
    sibling = tmp_path / "dependency.py"
    sibling.write_text("number = 17\n", encoding="utf-8")
    config = orchestration.SessionConfiguration(
        enable_global_base=False, enable_smt=False, enable_backfill=False
    )
    before = orchestration.run_demand_driven_session(str(tmp_path), config=config)
    assert any(event.event_name == "attribute_projection" for event in before.telemetry_events)
    run = orchestration._RefinementPass._run_query
    executed: list[int] = []

    def change_after_first(
        owner: orchestration._RefinementPass,
        query: fast_path.QuerySpec,
        view: PointsToGraphView,
    ) -> tuple[SliceRefinementSummary, bool]:
        assert type(view) is ASTDirectGraphView
        earlier = owner.executed
        result = run(owner, query, view)
        executed.append(owner.executed - earlier)
        if len(executed) == 1:
            sibling.write_text("number = 31\n", encoding="utf-8")
        return result

    with patch.object(orchestration._RefinementPass, "_run_query", change_after_first):
        after = orchestration.run_demand_driven_session(str(tmp_path), config=config)
    assert executed == [1, 1]
    assert not any(event.event_name == "attribute_projection" for event in after.telemetry_events)
    assert list(before.refined_queries.items()) == list(after.refined_queries.items())


def test_valid_unsupported_statement_keeps_real_cfir_and_open_boundary(tmp_path: Path) -> None:
    output = _project(
        tmp_path,
        "def peer():\n"
        "    return 'peer'\n"
        "async def worker(manager):\n"
        "    before = 'before'\n"
        "    try:\n"
        "        async for item, *tail in manager:\n"
        "            manager.value = 1\n"
        "    except RuntimeError:\n"
        "        after = 'caught'\n"
        "    neighbor = 7\n"
        "    yield neighbor\n",
        **{"bad.py": "missing =\n", "related.py": "from main import peer\nindependent = 27\n"},
    )
    assert output.sym_index.all_module_qualnames() == ("main", "related")
    scopes = {
        output.sym_index.get_scope_unit(sid).qualname: output.sym_index.get_scope_unit(sid)
        for sid in output.sym_index.scope_ids_in_project()
    }
    assert set(scopes) == {"main", "main.peer", "main.worker", "related"}
    (residual,) = output.syntax_residuals
    assert residual.node_type == "AsyncFor"
    assert residual.scope_qualname == "main.worker"
    assert (residual.span.start_line, residual.span.end_line) == (6, 7)
    port = output.intern.get_port(ids.PortId(residual.fallback_port_id))
    worker = scopes["main.worker"]
    marker = next(stmt for stmt in worker.stmts if stmt.stmt_id == port.site_stmt_id)
    assert isinstance(marker, ir.IRCallStmt)
    assert marker.pos_args == (("item", False), ("manager", False), ("tail", False))
    graph = output.sym_index.get_cfg(worker.scope_id)
    channels = {edge.channel for edge in graph.succs(BlockId(marker.stmt_id))}
    assert channels == {EdgeChannel.NORMAL, EdgeChannel.EXCEPTION}
    assert any(
        "RuntimeError" in edge.caught_exc_names
        for edge in graph.succs(BlockId(marker.stmt_id), EdgeChannel.EXCEPTION)
    )
    after = {
        var: stmt.lit_val
        for stmt in worker.stmts
        if isinstance(stmt, ir.IRAssignConst)
        for var in (stmt.target,)
        if var in {"before", "after", "neighbor"}
    }
    assert after == {"before": "before", "after": "caught", "neighbor": 7}
    yielded = next(stmt for stmt in worker.stmts if isinstance(stmt, ir.IRYieldStmt))
    assert graph.succs(BlockId(yielded.stmt_id), EdgeChannel.YIELD_SUSPEND)
    related = scopes["related"]
    slot = output.intern.intern_slot(ids.make_var_slot_desc(related.scope_id, "independent"))
    value = output.pt_solver.get_slot_val(slot)
    assert {output.intern.get_atom(ids.AtomId(atom)).const_val for atom in value.v_exact} == {27}
    assert value.omega_open.contains(residual.fallback_port_id)
    assert not output.refined_queries and not output.backfill_records


@pytest.mark.parametrize("enable_global_base", (True, False))
def test_implicit_return_projection_retains_residual_uncertainty(
    tmp_path: Path, enable_global_base: bool
) -> None:
    (tmp_path / "main.py").write_text(
        "async def worker(manager):\n    async for item, *tail in manager:\n        return 41\n",
        encoding="utf-8",
    )
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=enable_global_base
    )
    assert len(output.syntax_residuals) == 1
    records = TypeInferenceClient().extract_project_types(output)
    (result,) = [record for record in records if record.var_location == "<return>"]
    assert result.lexical_scope == "worker"
    assert result.has_open_boundary


def _loop_state(output: SessionOutput, scope: ir.IRScopeUnit) -> LocalExecState:
    base = LocalExecState(*(ImmutableMap.empty(),) * 6)
    initial = output.intern.intern_atom(
        ids.AtomDescriptor(ids.AtomKind.CONST_INT, "0", const_val=0)
    )
    env = base.env_map.put((scope.scope_id, "x"), _VALUE(initial))
    for name in ("test", "c", "d", "e"):
        env = env.put((scope.scope_id, name), _VALUE(ids.TRUE_ATOM_ID))
    for name in scope.local_vars:
        if name.startswith("$"):
            env = env.put((scope.scope_id, name), _VALUE(ids.NONE_ATOM_ID))
    return replace(base, env_map=env)


@pytest.mark.parametrize(
    ("assignment", "post_kind", "failure"),
    [
        ("x = 1", "int", ""),
        ("x = 'bad'", "int", "consecution"),
        ("x = 1", "str", "exit_entailment"),
        ("x = f()", "int", "unsupported_statement"),
    ],
)
def test_gate_uses_actual_ir_backedge_and_exit(
    tmp_path: Path, assignment: str, post_kind: str, failure: str
) -> None:
    output = _project(tmp_path, f"x = 0\ntest = True\nwhile test:\n    {assignment}\n")
    scope = output.sym_index.get_scope_unit(output.sym_index.scope_ids_in_project()[0])
    graph = output.sym_index.get_cfg(scope.scope_id)
    header = next(block.block_id for block in graph.blocks if block.is_loop_header)
    entry = _loop_state(output, scope)
    trusted = replay.build_trusted_loop_verify_callback(
        output.sym_index, output.intern, output.norm, InductiveProofGate().verify_proposal
    )
    proposal = RelInvProposal("TypeSub(x, {builtins.int})", f"TypeSub(x, {{builtins.{post_kind}}})")
    key = (scope.scope_id, "x")
    next_atom = output.intern.intern_atom(
        ids.AtomDescriptor(ids.AtomKind.CONST_INT, "1", const_val=1)
    )
    initial = entry.env_map.get(key)
    assert initial is not None
    bound = initial.join(_VALUE(next_atom), output.norm)
    widened = replace(entry, env_map=entry.env_map.put(key, bound))
    approved, post_state, diffs, reason = trusted(scope, header, entry, widened, proposal)
    if failure:
        assert not approved and post_state is None and failure in reason
        if diffs:
            assert {diff.obligation for diff in diffs} == {failure}
        return
    loop = replay._Replay(
        scope,
        graph,
        header,
        replay._loop_members(graph, header),
        output.sym_index,
        output.norm,
        output.intern,
    )
    back, exit_state = loop.run(entry)
    assert approved and post_state is not None and not diffs
    assert exit_state.env_map.get((scope.scope_id, "x")) == entry.env_map.get((scope.scope_id, "x"))
    assert back.env_map.get((scope.scope_id, "x")) != exit_state.env_map.get((scope.scope_id, "x"))


class _ProposalRecorder:
    def __init__(self) -> None:
        self.check_results: list[tuple[bool, tuple[LeakageSlotDiff, ...], str]] = []

    def synthesize_verified_loop(
        self,
        scope: ir.IRScopeUnit,
        header_block: BlockId,
        loop_source_snippet: str,
        check_fn: Callable[[RelInvProposal], tuple[bool, tuple[LeakageSlotDiff, ...], str]],
    ) -> RelInvProposal | None:
        proposal = RelInvProposal("TypeSub(a, {builtins.int})", "TypeSub(a, {builtins.int})")
        check = check_fn(proposal)
        self.check_results.append(check)
        return proposal if check[0] else None


@pytest.mark.parametrize("enable_global_base", (True, False))
def test_default_wiring_replays_operational_loop_at_actual_widening(
    tmp_path: Path, enable_global_base: bool
) -> None:
    (tmp_path / "main.py").write_text(
        "a = 0\nb = 1\nc = 2\nd = 3\ntest = True\n"
        "while test:\n    a = b\n    b = c\n    c = d\n    d = 3\n    test = False\n"
        "consumer = unresolved()\n",
        encoding="utf-8",
    )
    orchestrator = DemandDrivenOrchestrator()
    ordinary = orchestrator.run_project(
        str(tmp_path), enable_global_base=enable_global_base, enable_smt=False
    )
    agent = _ProposalRecorder()
    verified = orchestrator.run_project(
        str(tmp_path),
        enable_global_base=enable_global_base,
        enable_smt=False,
        loop_summarizer=agent,
    )
    assert agent.check_results == [(True, (), "{}")]
    counters = {
        event.event_name: dict(event.counters)
        for event in verified.telemetry_events
        if event.stage == "Stage2_Local"
    }
    assert counters["refine_queries"] == {"local_slices_executed": 1, "inductive_gate_accepted": 1}
    assert counters["inductive_gate_check"] == {"inductive_gate_checked": 1}
    assert ordinary.activation_counters.inductive_gate_checked == 0
    assert verified.refined_queries == ordinary.refined_queries
    assert verified.backfill_records == ordinary.backfill_records == ()


@pytest.mark.parametrize("enable_global_base", (True, False))
def test_widening_refuses_effectful_python_truth_dispatch(
    tmp_path: Path, enable_global_base: bool
) -> None:
    module = tmp_path / "main.py"
    module.write_text(
        "a = 0\nb = 1\nc = 2\nd = 3\n"
        "class Guard:\n"
        "    def __bool__(self):\n"
        "        global a\n"
        "        a = 'changed by truth test'\n"
        "        return False\n"
        "test = Guard()\n"
        "while test:\n    a = b\n    b = c\n    c = d\n    d = 3\n"
        "consumer = int(0)\n",
        encoding="utf-8",
    )
    agent = _ProposalRecorder()
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_global_base=enable_global_base,
        enable_smt=False,
        loop_summarizer=agent,
    )
    assert agent.check_results
    assert all(not accepted and not diffs for accepted, diffs, _ in agent.check_results)
    assert all(
        json.loads(reason)["abstain"].startswith("unproved_guard_truth:")
        for _, _, reason in agent.check_results
    )
    counters = next(
        dict(event.counters)
        for event in output.telemetry_events
        if event.event_name == "refine_queries"
    )
    assert counters == {"local_slices_executed": 2, "inductive_gate_accepted": 0}
    assert output.activation_counters.inductive_gate_checked == len(agent.check_results)


def test_distinct_pure_guard_exits_both_constrain_loop_postcondition(tmp_path: Path) -> None:
    output = _project(
        tmp_path,
        "def choose(c, d, e):\n"
        "    x = 0\n"
        "    while c:\n"
        "        if d:\n"
        "            x = 'early branch'\n"
        "            if e:\n"
        "                return x\n"
        "        x = 0\n"
        "    return x\n",
    )
    symbol = output.sym_index
    scope = next(
        symbol.get_scope_unit(sid)
        for sid in symbol.scope_ids_in_project()
        if symbol.get_scope_unit(sid).qualname == "main.choose"
    )
    graph = symbol.get_cfg(scope.scope_id)
    header = next(block.block_id for block in graph.blocks if block.is_loop_header)
    entry = _loop_state(output, scope)
    callback = replay.build_trusted_loop_verify_callback(
        symbol, output.intern, output.norm, InductiveProofGate().verify_proposal
    )
    formula = "TypeSub(x, {builtins.int})"
    accepted, post, diffs, _ = callback(
        scope, header, entry, entry, RelInvProposal(formula, formula)
    )
    assert not accepted and post is None
    assert [(diff.obligation, diff.leaked_atoms) for diff in diffs] == [
        ("exit_entailment", ("'early branch'",))
    ]


@pytest.mark.parametrize(
    ("source", "message", "line"),
    [
        ("break\n", "'break' outside loop", 1),
        ("continue\n", "'continue' outside loop", 1),
        ("return 1\n", "'return' outside function", 1),
        ("def f():\n    nonlocal missing\n", "no binding for nonlocal", 2),
        ("while True:\n    def f():\n        break\n", "'break' outside loop", 3),
        ("while False:\n    pass\nelse:\n    continue\n", "'continue' outside loop", 4),
        ("def f():\n    class Local:\n        return 1\n", "'return' outside function", 3),
    ],
)
def test_compiler_scope_errors_are_isolated_without_hiding_valid_neighbors(
    tmp_path: Path, source: str, message: str, line: int
) -> None:
    invalid = tmp_path / "bad.py"
    invalid.write_text(source, encoding="utf-8")
    with pytest.raises(FrontendSyntaxIsolationError) as caught:
        load_lexically_validated_source(str(invalid), "bad")
    assert caught.value.code == "SYNTAX_ERROR"
    assert caught.value.location == str(invalid)
    assert message in caught.value.detail and f"line {line}" in caught.value.detail

    output = _project(
        tmp_path,
        "def keep(v):\n    while v:\n        while False:\n            pass\n"
        "        else:\n            break\n    return 7\n",
    )
    assert output.sym_index.all_module_qualnames() == ("main",)
    assert output.sym_index.resolve_qualname("main.keep") is not None
    assert any(event.event_name == "SYNTAX_ERROR:bad" for event in output.telemetry_events)
    assert output.syntax_residuals == ()
    index = output.sym_index
    (keep,) = (
        scope
        for scope in map(index.get_scope_unit, index.scope_ids_in_project())
        if scope.qualname == "main.keep"
    )
    (leave,) = (
        stmt for stmt in keep.stmts if isinstance(stmt, ir.IRGoto) and stmt.span.start_line == 6
    )
    graph = index.get_cfg(keep.scope_id)
    (edge,) = graph.succs(BlockId(leave.stmt_id), EdgeChannel.NORMAL)
    assert edge.dst == leave.target_block and not graph.get_block(edge.dst).is_loop_header


@pytest.mark.parametrize("limit", (4, 8))
def test_project_pointer_options_bound_solved_string_atoms(tmp_path: Path, limit: int) -> None:
    words = tuple(f"value-{n}" for n in range(6))
    (tmp_path / "main.py").write_text(
        "".join(f"value = {word!r}\n" for word in words), encoding="utf-8"
    )
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_local_refine=False,
        pointer_opts=PointerAnalysisOptions(max_const_quotient_k=limit),
    )
    (scope,) = output.sym_index.scope_ids_in_project()
    slot = output.intern.intern_slot(ids.make_var_slot_desc(scope, "value"))
    result = output.pt_solver.get_slot_val(slot)
    if limit == 4:
        assert tuple(result.v_exact) == (ids.STR_TOP_ID,)
    else:
        assert set(output.intern.get_atom(ids.AtomId(a)).const_val for a in result.v_exact) == set(
            words
        )
    assert result.is_closed_exact() and result.v_heur.is_empty()


@pytest.mark.parametrize(
    ("mode", "initializes"),
    [(MRODescriptorMode.FULL_C3_AND_DESCRIPTORS, True), (MRODescriptorMode.DISABLED, False)],
)
def test_project_pointer_options_control_raw_constructor_dispatch(
    tmp_path: Path, mode: MRODescriptorMode, initializes: bool
) -> None:
    (tmp_path / "main.py").write_text(
        "class Resource:\n    def __init__(self): self.ready = True\nresource = Resource()\n",
        encoding="utf-8",
    )
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_local_refine=False,
        pointer_opts=PointerAnalysisOptions(mro_and_descriptor_mode=mode),
    )
    edges = {(edge.caller_scope, edge.callee_qualname) for edge in output.pt_solver.call_edges()}
    assert ("main", "main.Resource") in edges
    assert (("main", "main.Resource.__init__") in edges) is initializes
    index = output.sym_index
    root = next(
        unit
        for unit in map(index.get_scope_unit, index.scope_ids_in_project())
        if unit.qualname == "main"
    )
    slot = output.intern.intern_slot(ids.make_var_slot_desc(root.scope_id, "resource"))
    value = output.pt_solver.get_slot_val(slot)
    assert value.omega_open and bool(value.v_exact) is initializes


@pytest.mark.parametrize(
    ("role", "required"),
    [
        ("seed", "GatedSeedInjector"),
        ("loop", "GatedLoopSummarizer"),
        ("partition", "GatedPartitionAdvisor"),
    ],
)
def test_missing_agent_protocol_is_rejected_before_frontend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, role: str, required: str
) -> None:
    def unexpected_frontend(*args: object, **kwargs: object) -> NoReturn:
        pytest.fail("Invalid agents must be rejected before loading source")

    monkeypatch.setattr(orchestration, "_frontend", unexpected_frontend)
    incomplete = object()
    with pytest.raises(TCBInvariantViolationError) as raised:
        DemandDrivenOrchestrator().run_project(
            str(tmp_path),
            enable_global_base=False,
            enable_local_refine=False,
            seed_injector=cast("GatedSeedInjector", incomplete) if role == "seed" else None,
            loop_summarizer=cast("GatedLoopSummarizer", incomplete) if role == "loop" else None,
            partition_advisor=(
                cast("GatedPartitionAdvisor", incomplete) if role == "partition" else None
            ),
        )
    assert raised.value.code == "PROTOCOL_MISMATCH"
    assert required in raised.value.detail


class _FalseyStructuralAgents(_ProposalRecorder):
    def __init__(self) -> None:
        super().__init__()
        self.seed_calls = 0
        self.partition_calls = 0

    def __bool__(self) -> bool:
        return False

    def propose_verified_seeds(
        self,
        unresolved_ports: Sequence[tuple[ids.SlotId, StmtId, str]],
        sym_index: SymbolIndexView,
        intern: ids.SessionInternTable,
        norm: ConstantQuotientNormalizer,
    ) -> tuple[VerifiedSeedReceipt, ...]:
        self.seed_calls += 1
        return ()

    def select_strategy(self, telemetry: SliceTelemetryDTO) -> PartitionStrategy:
        self.partition_calls += 1
        return PartitionStrategy.ZERO_INSENSITIVE


def test_falsey_structural_agents_are_used_without_replacement(tmp_path: Path) -> None:
    (tmp_path / "main.py").write_text(
        "a = 0\nb = 1\nc = 2\nd = 3\ntest = True\n"
        "while test:\n    a = b\n    b = c\n    c = d\n    d = 3\n    test = False\n"
        "consumer = unresolved()\n",
        encoding="utf-8",
    )
    agent = _FalseyStructuralAgents()
    assert not agent
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_smt=False,
        seed_injector=agent,
        loop_summarizer=agent,
        partition_advisor=agent,
    )
    assert agent.seed_calls == agent.partition_calls == 1
    assert agent.check_results == [(True, (), "{}")]
    assert len(output.refined_queries) == 1


def test_global_activation_is_published_once_without_new_seeds(tmp_path: Path) -> None:
    (tmp_path / "sample.py").write_text(
        "class Item:\n"
        "    def __init__(self, value):\n"
        "        self.value = value\n"
        "item = Item('value')\n",
        encoding="utf-8",
    )
    agent = _FalseyStructuralAgents()
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, seed_injector=agent
    )

    assert agent.seed_calls == 1
    events = [event for event in output.telemetry_events if event.stage == "Stage1_Global"]
    assert [event.event_name for event in events] == ["solve", "activation"]
    assert output.pt_solver.settled_publication() is not None
    assert output.activation_counters.open_seed_accepted == 0
    assert output.activation_counters.class_init_bindings == 1


@pytest.mark.parametrize(
    ("annotation", "marker_type", "constructor_proved"),
    [
        ("", "TypeError", True),
        (": globals().__setitem__('TypeError', str)", "str", True),
    ],
)
def test_global_constructor_uses_original_source_snapshot(
    tmp_path: Path, annotation: str, marker_type: str, constructor_proved: bool
) -> None:
    source = (
        f"def before(flag{annotation}): pass\n"
        "class Resource(object):\n"
        "    marker = TypeError('literal')\n"
        "    def __init__(self): self.initialized = 7\n"
        "result = Resource()\n"
        "native_marker = type(Resource.marker).__name__\n"
    )
    native: dict[str, object] = {}
    exec(compile(source, "source.py", "exec", dont_inherit=True), native)
    assert native["native_marker"] == marker_type
    (tmp_path / "source.py").write_text(source)
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    scopes = map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project())
    module = next(unit for unit in scopes if unit.qualname == "source")
    slot = output.intern.intern_slot(ids.make_var_slot_desc(module.scope_id, "result"))
    value = output.pt_solver.get_slot_val(slot)
    assert value.omega_open
    assert {output.intern.get_atom(ids.AtomId(atom)).qualname for atom in value.v_exact} == (
        {"source.Resource"} if constructor_proved else set()
    )


@pytest.mark.parametrize("mismatch", ("replacement", "missing", "duplicate"))
def test_compiled_cfg_custody_rejects_different_control_flow(tmp_path: Path, mismatch: str) -> None:
    (tmp_path / "entry.py").write_text("def selected(): return 17\n", encoding="utf-8")
    metrics = orchestration._Telemetry(tm.InMemoryTelemetryRecorder(), tm.NoOpTelemetrySink())
    session, _, _, residuals = orchestration._frontend(str(tmp_path), metrics)
    assert not residuals
    symbols = session.sym_index
    orchestration._check_compiled_cfgs(symbols, session._compiled_cfgs)

    scope = next(
        scope
        for sid in symbols.scope_ids_in_project()
        if (scope := symbols.get_scope_unit(sid)).qualname == "entry.selected"
    )
    graph = symbols.get_cfg(scope.scope_id)
    compiled = session._compiled_cfgs
    if mismatch == "missing":
        units = tuple(map(symbols.get_scope_unit, symbols.scope_ids_in_project()))
        symbols = type(symbols)()
        symbols.register_module_units(units, (), session.intern)
    elif mismatch == "duplicate":
        compiled = (compiled[0],) * len(compiled)
    else:
        changed = replace(graph, normal_exit_block=graph.uncaught_exc_exit_block)
        compiled = tuple(changed if item is graph else item for item in compiled)
    with pytest.raises(TCBInvariantViolationError, match="no longer match the frontend"):
        orchestration._check_compiled_cfgs(symbols, compiled)


class _InitializerSeedProposals:
    target: ids.SlotId | None = None
    substitute: ids.AtomId | None = None
    graph: ControlFlowGraph | None = None

    def propose_verified_seeds(
        self,
        unresolved_ports: Sequence[tuple[ids.SlotId, StmtId, str]],
        sym_index: SymbolIndexView,
        intern: ids.SessionInternTable,
        norm: ConstantQuotientNormalizer,
    ) -> tuple[VerifiedSeedReceipt, ...]:
        scopes = (sym_index.get_scope_unit(sid) for sid in sym_index.scope_ids_in_project())
        body = next(scope for scope in scopes if scope.qualname == "entry.Resource")
        self.graph = sym_index.get_cfg(body.scope_id)
        initializer = next(stmt for stmt in body.stmts if isinstance(stmt, ir.IRCallStmt))
        self.target = intern.intern_slot(ids.make_call_target_slot_desc(initializer.stmt_id))
        assert any(slot == self.target for slot, _, _ in unresolved_ports)
        self.substitute = sym_index.resolve_qualname("entry.Substitute")
        assert self.substitute is not None
        builtin = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, "builtins.TypeError"))
        return (
            VerifiedSeedReceipt(False, self.target, self.substitute, None),
            VerifiedSeedReceipt(True, self.target, ids.AtomId(-1), None),
            VerifiedSeedReceipt(True, self.target, builtin, None),
            VerifiedSeedReceipt(True, self.target, self.substitute, None),
        )


def test_source_initializer_proof_cannot_be_replaced_by_a_seed(tmp_path: Path) -> None:
    (tmp_path / "entry.py").write_text(
        "from outside_project import TypeError\n"
        "class Resource(object):\n"
        "    marker = TypeError('literal')\n"
        "class Substitute(object): pass\n"
        "result = Resource()\n",
        encoding="utf-8",
    )
    proposals = _InitializerSeedProposals()
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, seed_injector=proposals
    )
    assert proposals.target is not None and proposals.substitute is not None
    assert proposals.graph is not None
    assert proposals.graph is output.sym_index.get_cfg(proposals.graph.scope_id)
    callee = output.pt_solver.get_slot_val(proposals.target)
    assert callee.omega_open and not callee.v_exact
    assert tuple(callee.v_heur) == (proposals.substitute,)
    assert output.activation_counters.open_seed_accepted == 1

    scopes = (
        output.sym_index.get_scope_unit(sid) for sid in output.sym_index.scope_ids_in_project()
    )
    module = next(scope for scope in scopes if scope.qualname == "entry")
    slot = output.intern.intern_slot(ids.make_var_slot_desc(module.scope_id, "result"))
    value = output.pt_solver.get_slot_val(slot)
    assert value.omega_open and {
        output.intern.get_atom(ids.AtomId(atom)).qualname for atom in value.v_exact
    } == {"entry.Resource"}


@pytest.mark.parametrize("external_withdrawal", (False, True))
@pytest.mark.parametrize("seeded", (False, True))
def test_post_return_settlement_retires_real_redirect(
    tmp_path: Path, external_withdrawal: bool, seeded: bool
) -> None:
    source = "data={0:'other',1:17}\nkey=0\nif True:\n    key=1\nprobe=data[key]\n"
    (tmp_path / "main.py").write_text(source, encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), seed_injector=_FalseyStructuralAgents() if seeded else None
    )
    proof = output._publication
    assert proof is not None
    assert (proof.compiled_cfgs is not None) is seeded
    (record,) = output.backfill_records
    captured = output.refined_queries
    solver, intern = output.pt_solver, output.intern
    assert type(solver) is IncrementalPointsToSolver
    (module,) = output.sym_index.scope_ids_in_project()
    original = solver.settled_publication()
    assert original is not None
    assert output.read_current(lambda graph: graph) is output
    assert solver.settled_publication() is original
    with pytest.raises(TCBInvariantViolationError, match="UNSAFE_ANCHOR_REDIRECT"):
        solver.redirect_producer_anchor(
            record.target_slot,
            module,
            (),
            solver.get_slot_val(record.target_slot),
            intern.alloc_cert_id(),
            record.dep_fingerprint,
            is_closed_exact=False,
            all_callers_covered=True,
        )
    assert output.read_current(lambda graph: graph) is output
    assert solver.settled_publication() is original

    source_slot = intern.intern_slot(ids.make_var_slot_desc(module, "$late_coarse"))
    atom = intern.intern_atom(
        ids.AtomDescriptor(ids.AtomKind.CONST_STR, "'other'", const_val="other")
    )
    cert = intern.alloc_cert_id()
    solver.add_base_fact(source_slot, _VALUE(atom), cert)
    solver.add_edge(source_slot, record.target_slot, EdgeKind.DEFAULT_COARSE_SUB, cert)
    with pytest.raises(TCBInvariantViolationError, match="Settle the points-to solver"):
        output.read_current(TypeInferenceClient().extract_project_types)
    solver.solve_to_fixpoint()
    assert not solver.get_slot_val(record.target_slot).v_exact.contains(atom)
    if external_withdrawal:
        solver.invalidate_certificate(record.cert_id)
    before = solver.settled_publication()
    rows = output.read_current(TypeInferenceClient().extract_project_types)
    (row,) = (item for item in rows if item.var_location == "probe")
    assert {"builtins.int", "builtins.str"} == set(row.inferred_types)
    assert row.has_open_boundary
    assert output.refined_queries is captured and output.backfill_records == (record,)
    settled = solver.settled_publication()
    assert settled is not None and settled is not original
    assert (settled is before) == external_withdrawal
    assert output.read_current(TypeInferenceClient().extract_project_types) == rows
    assert solver.settled_publication() is settled
    downgrade = output.read_current(lambda graph: graph)
    assert not downgrade.refined_queries and not downgrade.backfill_records
    assert downgrade._publication is not None
    assert downgrade._publication.compiled_cfgs is proof.compiled_cfgs

    solver.invalidate_certificate(cert)
    assert output.read_current(TypeInferenceClient().extract_project_types)
    assert output.telemetry_events and output.backfill_records == (record,)


@pytest.mark.parametrize("during_read", (False, True))
def test_seeded_checked_read_rejects_a_replaced_compiled_cfg(
    tmp_path: Path, during_read: bool
) -> None:
    source = "data={0:'other',1:17}\nkey=0\nif True:\n    key=1\nprobe=data[key]\n"
    (tmp_path / "main.py").write_text(source, encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), seed_injector=_FalseyStructuralAgents()
    )
    (record,) = output.backfill_records
    (redirect,) = output.pt_solver.active_anchor_redirects()
    assert redirect.cert_id == record.cert_id
    current = TypeInferenceClient()
    (row,) = (
        item
        for item in current.extract_project_types(output, current=True)
        if item.var_location == "probe"
    )
    assert row.inferred_types == ("builtins.int",) and not row.has_open_boundary
    (module,) = output.sym_index.scope_ids_in_project()
    compiled = output.sym_index.get_cfg(module)
    equal = replace(compiled)
    assert equal == compiled and equal is not compiled

    def read_with_changed_index(checked: SessionOutput) -> None:
        checked.sym_index.register_module_units((), (equal,), checked.intern)

    without_replacement = output.pt_solver.settled_publication()
    assert without_replacement is not None
    if during_read:
        with pytest.raises(TCBInvariantViolationError, match="no longer match the frontend"):
            output.read_current(read_with_changed_index)
    else:
        read_with_changed_index(output)
        assert output.pt_solver.settled_publication() is without_replacement
        with pytest.raises(TCBInvariantViolationError, match="no longer match the frontend"):
            current.extract_project_types(output, current=True)
    assert not output.pt_solver.active_anchor_redirects()


def test_checked_consumer_rejects_graph_or_source_changes_during_read(tmp_path: Path) -> None:
    output = _project(tmp_path, "probe = 17\n")
    path = tmp_path / "main.py"
    solver = output.pt_solver

    def rederive(graph: SessionOutput) -> str:
        assert graph is output
        graph.pt_solver.solve_to_fixpoint()
        return "Retired during this projection"

    def edit_source(graph: SessionOutput) -> str:
        assert graph.pt_solver is solver
        path.write_text("probe = 'new source'\n", encoding="utf-8")
        return "Source changed during this projection"

    with pytest.raises(TCBInvariantViolationError, match="graph changed during the read"):
        output.read_current(rederive)
    with pytest.raises(TCBInvariantViolationError, match="SOURCE_SNAPSHOT_CHANGED"):
        output.read_current(edit_source)
    fresh = DemandDrivenOrchestrator().run_project(str(tmp_path))
    inference = TypeInferenceClient()
    old = next(
        row for row in inference.extract_project_types(output) if row.var_location == "probe"
    )
    new = next(
        row
        for row in fresh.read_current(inference.extract_project_types)
        if row.var_location == "probe"
    )
    assert old.inferred_types == ("builtins.int",)
    assert new.inferred_types == ("builtins.str",)


@pytest.mark.parametrize("reinstall", (False, True))
def test_checked_consumer_rejects_new_acceptance_under_owned_certificate(
    tmp_path: Path, reinstall: bool
) -> None:
    source = "data={0:'other',1:17}\nkey=0\nif True:\n    key=1\nprobe=data[key]\nspare=17\n"
    output = _project(tmp_path, source)
    solver, intern = output.pt_solver, output.intern
    (record,) = output.backfill_records
    (original,) = solver.active_anchor_redirects()
    (scope,) = output.sym_index.scope_ids_in_project()
    assert original.anchor == record.target_slot and original.cert_id == record.cert_id
    anchor = (
        original.anchor if reinstall else intern.intern_slot(ids.make_var_slot_desc(scope, "spare"))
    )
    assert (anchor == original.anchor) == reinstall
    exact = solver.get_slot_val(original.anchor)

    def install_again(inside: SessionOutput) -> None:
        assert inside.pt_solver is solver
        assert solver.redirect_producer_anchor(
            anchor,
            scope,
            (),
            exact,
            record.cert_id,
            record.dep_fingerprint,
            is_closed_exact=True,
            all_callers_covered=True,
        )
        (new,) = (item for item in solver.active_anchor_redirects() if item.anchor == anchor)
        assert new.acceptance_id is not original.acceptance_id
        # A simultaneous source failure must not cause teardown of the reused certificate.
        (tmp_path / "main.py").write_text(source + "# changed\n", encoding="utf-8")

    with pytest.raises(TCBInvariantViolationError, match="independently installed redirects"):
        output.read_current(install_again)
    after = solver.active_anchor_redirects()
    assert len(after) == (1 if reinstall else 2)
    assert solver.settled_publication() is not None and solver.get_slot_val(anchor) == exact
    with pytest.raises(TCBInvariantViolationError, match="independently installed redirects"):
        output.read_current(TypeInferenceClient().extract_project_types)
    assert solver.active_anchor_redirects() == after


@pytest.mark.parametrize("edit_source", (False, True))
def test_inflight_revision_retires_only_the_completed_redirect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, edit_source: bool
) -> None:
    source = "data={0:'other',1:17}\nkey=0\nif True:\n    key=1\nprobe=data[key]\nspare=17\n"
    path = tmp_path / "main.py"
    path.write_text(source, encoding="utf-8")
    assert run_path(str(path))["probe"] == 17
    sessions: list[orchestration.AnalysisSession] = []

    class ObservedSession(orchestration.AnalysisSession):
        def __init__(
            self,
            scopes: Sequence[ir.IRScopeUnit] = (),
            cfgs: Sequence[ControlFlowGraph] = (),
            *,
            pointer_opts: PointerAnalysisOptions,
            module_trees: Mapping[ScopeId, Module] | None = None,
        ) -> None:
            super().__init__(scopes, cfgs, pointer_opts=pointer_opts, module_trees=module_trees)
            sessions.append(self)

    modified: list[tuple[ids.SlotId, ids.CertId, ids.SlotId]] = []

    class EditDuringBackfill:
        def record(self, event: tm.TelemetryEvent) -> None:
            if (
                modified
                or event.event_name != "apply_refinement"
                or not dict(event.counters).get("mode_b_producer_redirects")
            ):
                return
            (session,) = sessions
            solver = session.pt_solver
            (record,) = solver.active_anchor_redirects()
            (module,) = session.sym_index.scope_ids_in_project()
            spare = session.intern.intern_slot(ids.make_var_slot_desc(module, "spare"))
            foreign = session.intern.alloc_cert_id()
            solver.add_base_fact(spare, _VALUE(ids.NONE_ATOM_ID), foreign)
            solver.solve_to_fixpoint()
            assert solver.active_anchor_redirects() == (record,)
            modified.append((record.anchor, foreign, spare))
            if edit_source:
                path.write_text(source.replace("if True", "if False"), encoding="utf-8")

    monkeypatch.setattr(orchestration, "AnalysisSession", ObservedSession)
    fault = "SOURCE_SNAPSHOT_CHANGED" if edit_source else "REFINEMENT_PUBLICATION_CHANGED"
    with pytest.raises(TCBInvariantViolationError, match=fault):
        DemandDrivenOrchestrator().run_project(str(tmp_path), telemetry=EditDuringBackfill())
    (session,) = sessions
    ((anchor, foreign, spare),) = modified
    solver = session.pt_solver
    assert solver.settled_publication() is not None
    assert not solver.active_anchor_redirects()
    coarse = solver.get_slot_val(anchor)
    assert coarse.omega_open
    assert solver.get_slot_val(spare).v_exact.contains(ids.NONE_ATOM_ID)
    solver.invalidate_certificate(foreign)
    assert not solver.get_slot_val(spare).v_exact.contains(ids.NONE_ATOM_ID)
    assert run_path(str(path))["probe"] == ("other" if edit_source else 17)


def test_live_reader_retires_redirect_after_tamper_epoch_changes(tmp_path: Path) -> None:
    source = "data={0:'other',1:17}\nkey=0\nif True:\n    key=1\nprobe=data[key]\n"
    output = _project(tmp_path, source)
    (record,) = output.backfill_records
    solver = output.pt_solver
    (active,) = solver.active_anchor_redirects()
    assert active.anchor == record.target_slot
    assert solver.get_slot_val(active.anchor).is_closed_exact()
    (scope,) = output.sym_index.scope_ids_in_project()
    module = output.sym_index.get_scope_unit(scope)
    site = module.stmts[-1].stmt_id
    atom = ids.AtomDescriptor(ids.AtomKind.MODULE, module.module_qualname)
    assert output.tamper_indexer.notify_points_to_delta(site, True, False, (atom,)) == ("main",)
    assert solver.settled_publication() is None

    retired = output.read_current(lambda current: current)
    assert retired is not output
    assert not retired.backfill_records and not retired.refined_queries
    assert not solver.active_anchor_redirects()
    assert solver.get_slot_val(active.anchor).omega_open
    assert retired.read_current(lambda current: current) is retired


_FIXED_UNPACK_SOURCE = """def observe(receiver, source):
    spare = 17
    if spare is None:
        ignored = 29
    first = receiver.first
    a, b, c = source()
    return (first, a, b, c)
"""


def _fixed_unpack_setup(path: Path, source: str) -> orchestration.AnalysisSession:
    path.write_text(source, encoding="utf-8")
    metrics = orchestration._Telemetry(tm.InMemoryTelemetryRecorder(), orchestration._NOOP)
    session, _, _, residuals = orchestration._frontend(str(path.parent), metrics)
    assert not residuals
    return session


def test_fixed_unpack_demands_preserve_native_iterable_effects(tmp_path: Path) -> None:
    path = tmp_path / "sample.py"
    path.write_text(_FIXED_UNPACK_SOURCE, encoding="utf-8")
    observe = run_path(str(path))["observe"]
    events: list[str] = []

    class Receiver:
        @property
        def first(self) -> int:
            events.append("attribute")
            return 13

    class Items:
        def __iter__(self) -> Iterator[int]:
            events.append("iter")
            yield from (7, 11, 37)

        def __getitem__(self, key: int) -> NoReturn:
            raise AssertionError(f"Unexpected indexing: {key}")

    def source() -> Items:
        events.append("source")
        return Items()

    assert observe(Receiver(), source) == (13, 7, 11, 37)
    assert events == ["attribute", "source", "iter"]
    with pytest.raises(ValueError, match="not enough values to unpack"):
        observe(Receiver(), lambda: iter((7,)))

    runs: list[list[tuple[StmtId, SliceRefinementSummary, bool]]] = []
    original = orchestration._RefinementPass._run_query

    def record(
        owner: orchestration._RefinementPass, query: fast_path.QuerySpec, view: PointsToGraphView
    ) -> tuple[SliceRefinementSummary, bool]:
        result, accepted = original(owner, query, view)
        runs[-1].append((query.stmt_id, result, accepted))
        return result, accepted

    with (
        patch.object(orchestration._RefinementPass, "_run_query", record),
        patch.object(
            orchestration.worklist,
            "order_clusters_for_execution",
            side_effect=lambda tasks: tuple(
                sorted(tasks, key=lambda t: int(t.representative_query.stmt_id))
            ),
        ),
    ):
        runs.append([])
        candidate = _fixed_certificate_project(tmp_path, _FixedCertificateProbe())
        runs.append([])
        cold = _fixed_certificate_project(
            tmp_path, _FixedCertificateProbe(), tm.InMemoryTelemetryRecorder()
        )
    assert runs[0] == runs[1]
    assert candidate.intern._ports == cold.intern._ports
    assert candidate.backfill_records == cold.backfill_records
    assert candidate.pt_solver.call_edges() == cold.pt_solver.call_edges()

    scopes = tuple(
        map(candidate.sym_index.get_scope_unit, candidate.sym_index.scope_ids_in_project())
    )
    function = next(scope for scope in scopes if scope.qualname == "sample.observe")
    (donor,) = [stmt.stmt_id for stmt in function.stmts if type(stmt) is ir.IRLoadAttr]
    demands = {stmt.stmt_id for stmt in function.stmts if type(stmt) is ir.IRLoadSubscr}
    projections = {
        dict(event.counters)["target_stmt_id"]: dict(event.counters)["source_stmt_id"]
        for event in candidate.telemetry_events
        if event.event_name == "guided_attribute_projection"
    }
    assert len(demands) == 3 and {site: projections[site] for site in demands} == dict.fromkeys(
        demands, donor
    )
    assert set(projections) <= {site for site, _, accepted in runs[0] if accepted}
    assert candidate.activation_counters.local_slices_executed + len(projections) == (
        cold.activation_counters.local_slices_executed
    )
    assert [e.counters for e in candidate.telemetry_events if e.event_name == "branch_check"] == [
        e.counters for e in cold.telemetry_events if e.event_name == "branch_check"
    ]


def _requested_subscripts(
    units: Sequence[ir.IRScopeUnit], wanted: set[StmtId] | None = None
) -> list[tuple[ScopeId, ir.IRStmt]]:
    return [
        (unit.scope_id, stmt)
        for unit in units
        for stmt in unit.stmts
        if type(stmt) is ir.IRLoadSubscr and (wanted is None or stmt.stmt_id in wanted)
    ]


def test_fixed_unpack_checks_later_stores_and_the_actual_source_scope(tmp_path: Path) -> None:
    path = tmp_path / "sample.py"
    source = _FIXED_UNPACK_SOURCE + "\ndef other(receiver):\n    return receiver.first\n"
    session = _fixed_unpack_setup(path, source)
    symbols = session.sym_index
    lookup = symbols.get_scope_unit
    units = tuple(map(lookup, symbols.scope_ids_in_project()))
    scope = next(unit for unit in units if unit.qualname == "sample.observe")
    foreign = next(unit for unit in units if unit.qualname == "sample.other")
    start = next(
        index
        for index, stmt in enumerate(scope.stmts)
        if type(stmt) is ir.IRCallStmt and stmt.func_var == "$opaque_unpack"
    )
    chain = scope.stmts[start : start + 10]
    _, _, first, _, later_index, later, later_store, *_ = chain
    assert isinstance(later_index, ir.IRAssignConst) and isinstance(later_store, ir.IRCopyVar)
    trees = session.module_trees
    assert type(trees) is FrontendModuleSources
    requested = _requested_subscripts(units, {first.stmt_id})
    demands = orchestration._fixed_unpack_observations(trees, units, requested)
    assert len(demands) == 3 and {first.stmt_id, later.stmt_id} <= demands

    # Structurally identical copies do not match the original frontend custody.
    copied = tuple(replace(unit) if unit is scope else unit for unit in units)
    assert not orchestration._fixed_unpack_observations(trees, copied, requested)
    assert not orchestration._fixed_unpack_observations(trees, units, [])
    assert set(
        orchestration._observation_owners(
            session, {first.stmt_id}, guided=True, fixed_subscripts=True
        )
    ) == {first.stmt_id}

    def authenticate_structure(altered: tuple[ir.IRScopeUnit, ...]) -> set[StmtId]:
        # Test the linker after custody separately using deliberate malformed lowers.
        proof = FrontendModuleSources(trees, altered)
        return orchestration._fixed_unpack_observations(
            proof, altered, _requested_subscripts(altered, {first.stmt_id})
        )

    alternatives = (
        (*chain[:4], replace(later_index, lit_val=2), *chain[5:]),
        (*chain[:6], replace(later_store, source=later_index.target), *chain[7:]),
        (*chain[:6], replace(later_store, target="foreign"), *chain[7:]),
        (*chain, replace(later, stmt_id=StmtId(-1))),
    )
    suffix = scope.stmts[start + 10 :]
    for malformed in alternatives:
        revised = replace(scope, stmts=(*scope.stmts[:start], *malformed, *suffix))
        assert not authenticate_structure(
            tuple(revised if unit is scope else unit for unit in units)
        )

    # A matching span and all original operands cannot move to a different lexical scope.
    moved = replace(foreign, stmts=(*foreign.stmts, *chain))
    reduced = replace(scope, stmts=(*scope.stmts[:start], *suffix))
    overrides = {moved.scope_id: moved, reduced.scope_id: reduced}
    assert not authenticate_structure(tuple(overrides.get(unit.scope_id, unit) for unit in units))

    clone = replace(foreign.stmts[0], stmt_id=first.stmt_id)
    duplicated = replace(foreign, stmts=(*foreign.stmts, clone))
    with patch.object(
        type(symbols),
        "get_scope_unit",
        side_effect=lambda scope_id: (
            duplicated if scope_id == foreign.scope_id else lookup(scope_id)
        ),
    ):
        owners = orchestration._observation_owners(
            session, demands, guided=True, fixed_subscripts=True
        )
    assert owners[first.stmt_id] is None


@pytest.mark.parametrize("change", ["source", "epoch"])
def test_fixed_unpack_drops_staged_branch_events_if_the_proof_changes(
    tmp_path: Path, change: str
) -> None:
    path = tmp_path / "sample.py"
    frontend = _fixed_unpack_setup(path, _FIXED_UNPACK_SOURCE)
    units = tuple(map(frontend.sym_index.get_scope_unit, frontend.sym_index.scope_ids_in_project()))
    demands = orchestration._fixed_unpack_observations(
        frontend.module_trees, units, _requested_subscripts(units)
    )
    assert len(demands) == 3
    active: list[tuple[orchestration.AnalysisSession, StmtId]] = []
    staged: list[tuple[orchestration._Telemetry, tuple[tm.TelemetryEvent, ...]]] = []
    original_query = orchestration._RefinementPass._run_query
    original_stage = orchestration._private_branch_events

    def record(
        owner: orchestration._RefinementPass, query: fast_path.QuerySpec, view: PointsToGraphView
    ) -> tuple[SliceRefinementSummary, bool]:
        active.append((owner.session, query.stmt_id))
        try:
            return original_query(owner, query, view)
        finally:
            active.pop()

    def retire(
        pruner: multi_hop_encoder._TimedPruner, checks: tuple[GuidedBranchCheck, ...]
    ) -> tuple[tm.TelemetryEvent, ...] | None:
        events = original_stage(pruner, checks)
        session, site = active[-1]
        if site in demands:
            assert events and isinstance(pruner.metrics, orchestration._Telemetry)
            staged.append((pruner.metrics, events))
            if change == "source":
                path.write_text(_FIXED_UNPACK_SOURCE.replace("ignored = 29", "ignored = 41"))
            else:
                module = ids.AtomDescriptor(ids.AtomKind.MODULE, "sample")
                assert session.tamper_indexer.notify_points_to_delta(site, True, False, (module,))
        return events

    reason = "SOURCE_SNAPSHOT_CHANGED" if change == "source" else "REFINEMENT_PUBLICATION_CHANGED"
    with (
        patch.object(orchestration._RefinementPass, "_run_query", record),
        patch.object(
            orchestration.worklist,
            "order_clusters_for_execution",
            side_effect=lambda tasks: tuple(
                sorted(tasks, key=lambda t: int(t.representative_query.stmt_id))
            ),
        ),
        patch.object(orchestration, "_private_branch_events", retire),
        pytest.raises(TCBInvariantViolationError, match=reason),
    ):
        _fixed_certificate_project(tmp_path, _FixedCertificateProbe())
    ((metrics, private_events),) = staged
    published = metrics.output.events()
    assert all(event is not private for event in published for private in private_events)
    assert not any(
        event.event_name == "guided_attribute_projection"
        and dict(event.counters)["target_stmt_id"] in demands
        for event in published
    )
