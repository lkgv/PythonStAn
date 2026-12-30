"""Verify session isolation, stage switches, and retained frontend boundaries."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops, options
from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenPortKind,
    PortId,
    SessionInternTable,
    SlotId,
    make_var_slot_desc,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine import transfer_engine
from pythonstan.tcb_core.orchestrator import (
    DemandDrivenOrchestrator,
    SessionOutput,
    _native_branch_methods,
    run_demand_driven_session,
)
from pythonstan.tcb_core.protocols import (
    PartitionStrategy,
    SliceTelemetryDTO,
    SymbolIndexView,
    VerifiedSeedReceipt,
)
from pythonstan.tcb_core.smt_seal import multi_hop_encoder, qf_ufidl_native
from pythonstan.tcb_core.telemetry import InMemoryTelemetryRecorder, TelemetryLevel


def _project(base: Path, source: str, name: str = "main.py") -> Path:
    base.mkdir(parents=True, exist_ok=True)
    (base / name).write_text(source, encoding="utf-8")
    return base


def _value(result: SessionOutput, name: str) -> tuple[int | str | bool | bytes | None, ...]:
    scope = result.sym_index.scope_ids_in_project()[0]
    slot = result.intern.intern_slot(make_var_slot_desc(scope, name))
    val = result.pt_solver.get_slot_val(slot)
    return tuple(result.intern.get_atom(AtomId(atom)).const_val for atom in val.v_exact)


@pytest.mark.parametrize(
    ("owner", "method"),
    (
        (ConstantQuotientNormalizer, "normalize_atoms"),
        (SessionInternTable, "intern_port"),
        (transfer_engine._Transfer, "fresh_frame"),
        (transfer_engine._Transfer, "write"),
    ),
)
def test_native_entry_guard_checks_each_method_identity(
    owner: type, method: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    intern = SessionInternTable()
    machine = transfer_engine._Transfer(intern, ConstantQuotientNormalizer(intern))
    original = getattr(owner, method)

    assert type(machine).__bases__ == (object,)
    assert transfer_engine._native_entry_methods(machine)
    with monkeypatch.context() as patch:
        patch.setattr(owner, method, lambda *args, **kwargs: original(*args, **kwargs))
        assert not transfer_engine._native_entry_methods(machine)
    assert transfer_engine._native_entry_methods(machine)


@pytest.mark.parametrize(
    ("owner", "method"),
    (
        (multi_hop_encoder._TimedPruner, "__call__"),
        (multi_hop_encoder._TimedPruner, "bind_guard_scope"),
        (transfer_engine._Flow, "_prove_live_guard"),
        (multi_hop_encoder.MultiHopFeasibilityEncoder, "is_branch_prunable"),
    ),
)
def test_native_branch_guard_checks_each_method_identity(
    owner: type, method: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    encoder = multi_hop_encoder.MultiHopFeasibilityEncoder(
        qf_ufidl_native.NativeQFUFIDLSolver(), SessionInternTable()
    )
    pruner = multi_hop_encoder._TimedPruner(encoder, InMemoryTelemetryRecorder(), 100)
    original = getattr(owner, method)

    assert _native_branch_methods(pruner)
    with monkeypatch.context() as patch:
        patch.setattr(owner, method, lambda *args, **kwargs: original(*args, **kwargs))
        assert not _native_branch_methods(pruner)
    assert _native_branch_methods(pruner)


def test_default_runs_keep_same_named_projects_isolated(tmp_path: Path) -> None:
    first = _project(tmp_path / "first", "value: str = 'first'\n")
    second = _project(tmp_path / "second", "value: str = 'second'\n")
    recorder = InMemoryTelemetryRecorder()
    a = run_demand_driven_session(str(first), recorder)
    b = run_demand_driven_session(str(second))
    assert a.project_root == str(first)
    assert b.project_root == str(second)
    for field in ("intern", "norm", "sym_index", "tamper_indexer", "pt_solver"):
        assert getattr(a, field) is not getattr(b, field)
    assert a.sym_index.all_module_qualnames() == b.sym_index.all_module_qualnames() == ("main",)
    assert _value(a, "value") == ("first",)
    assert _value(b, "value") == ("second",)
    assert a.clue_bundle.type_hints[0].target_name == "value"
    assert recorder.events() == a.telemetry_events
    assert all(event.duration_ms >= 0 for event in a.telemetry_events)


class _Advisor:
    def __init__(self) -> None:
        self.features: list[SliceTelemetryDTO] = []

    def select_strategy(self, telemetry: SliceTelemetryDTO) -> PartitionStrategy:
        self.features.append(telemetry)
        return PartitionStrategy.ZERO_INSENSITIVE


@pytest.mark.parametrize(
    ("global_base", "local", "smt", "z3", "backfill"),
    (
        (True, False, False, False, False),
        (False, True, False, False, False),
        (True, True, True, False, True),
        (True, True, True, True, False),
    ),
)
def test_mode_switches_analyze_decorated_context_manager(
    tmp_path: Path,
    global_base: bool,
    local: bool,
    smt: bool,
    z3: bool,
    backfill: bool,
) -> None:
    root = _project(
        tmp_path,
        "from contextlib import contextmanager\n"
        "@contextmanager\n"
        "def manager():\n"
        "    yield 'inside'\n"
        "if True:\n"
        "    with manager() as value:\n"
        "        observed = value\n"
        "unknown = absent()\n",
    )
    advisor = _Advisor()
    result = DemandDrivenOrchestrator().run_project(
        str(root),
        enable_global_base=global_base,
        enable_local_refine=local,
        enable_smt=smt,
        prefer_z3=z3,
        enable_backfill=backfill,
        max_refinement_queries=5,
        partition_advisor=advisor if local else None,
    )
    assert result.sym_index.all_module_qualnames() == ("main",)
    stages = {event.stage for event in result.telemetry_events}
    assert "Frontend" in stages
    assert ("Stage1_Global" in stages) is global_base
    assert ("Stage2_Local" in stages) is local
    assert ("Stage4_Backfill" in stages) is backfill
    assert bool(result.refined_queries) is local
    assert bool(advisor.features) is local
    assert len(result.refined_queries) <= 5
    assert ("Stage2_SMT" in stages) is smt


def test_isolated_files_keep_registered_modules_and_report_real_coverage(tmp_path: Path) -> None:
    _project(tmp_path, "invalid =\n", "bad.py")
    _project(tmp_path / "pkg", "def utility():\n    return 7\n", "ok.py")
    _project(tmp_path, "async def test():\n    async with mgr():\n        pass\n", "supported.py")
    _project(
        tmp_path, "async def f():\n    async for item, *tail in xs: pass\n", "unmodeled.py"
    )
    result = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    warnings = {
        event.event_name for event in result.telemetry_events if event.level is TelemetryLevel.WARN
    }
    assert "SYNTAX_ERROR:bad" in warnings
    assert "UNSUPPORTED_SYNTAX:unmodeled" in warnings
    assert "UNSUPPORTED_SYNTAX:supported" not in warnings
    assert result.sym_index.all_module_qualnames() == ("pkg.ok", "supported", "unmodeled")
    assert result.sym_index.resolve_qualname("pkg.ok.utility") is not None
    scopes = {
        scope.qualname: scope
        for scope in map(result.sym_index.get_scope_unit, result.sym_index.scope_ids_in_project())
    }
    _check_async_context_is_registered(scopes["supported.test"])
    _check_async_for_residual(result, scopes["unmodeled.f"])


def _check_async_context_is_registered(context: ir.IRScopeUnit) -> None:
    (enter,) = (stmt for stmt in context.stmts if isinstance(stmt, ops.IRWithEnter))
    exits = [stmt for stmt in context.stmts if isinstance(stmt, ops.IRWithExit)]
    assert enter.is_async
    assert len(exits) == 2 and all(stmt.is_async for stmt in exits)
    assert {stmt.exc_var is None for stmt in exits} == {True, False}


def _check_async_for_residual(result: SessionOutput, owner: ir.IRScopeUnit) -> None:
    (residual,) = result.syntax_residuals
    assert (residual.scope_qualname, residual.node_type, residual.span.start_line) == (
        "unmodeled.f", "AsyncFor", 2
    )
    (marker,) = (
        stmt for stmt in owner.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "$opaque_SyntaxResidual_AsyncFor"
    )
    port = result.intern.get_port(PortId(residual.fallback_port_id))
    assert (port.kind, port.site_stmt_id) == (OpenPortKind.EXT_OPEN_TOP, marker.stmt_id)


def test_stage1_keeps_float_literal_as_a_closed_const_float(tmp_path: Path) -> None:
    root = _project(tmp_path, "value = 1.5\n")
    output = DemandDrivenOrchestrator().run_project(str(root), enable_local_refine=False)
    (scope,) = output.sym_index.scope_ids_in_project()
    slot = output.intern.intern_slot(make_var_slot_desc(scope, "value"))
    val = output.pt_solver.get_slot_val(slot)
    assert val.is_closed_exact()
    (atom,) = val.v_exact
    assert output.intern.get_atom(AtomId(atom)) == AtomDescriptor(
        AtomKind.CONST_FLOAT, "1.5", class_qualname="builtins.float"
    )


class _Injector:
    def __init__(self, *, accept_new: bool = True) -> None:
        self.accept_new = accept_new
        self.slot: SlotId | None = None

    def propose_verified_seeds(
        self,
        unresolved_ports: Sequence[tuple[SlotId, StmtId, str]],
        sym_index: SymbolIndexView,
        intern: SessionInternTable,
        norm: ConstantQuotientNormalizer,
    ) -> tuple[VerifiedSeedReceipt, ...]:
        self.slot = next(slot for slot, _, name in unresolved_ports if name == "unresolved")
        atom = sym_index.resolve_qualname("main.real")
        assert atom is not None
        return (
            VerifiedSeedReceipt(False, self.slot, None, None),
            VerifiedSeedReceipt(True, self.slot, AtomId(intern.atom_count()), None),
            VerifiedSeedReceipt(True, SlotId(intern.slot_count()), atom, None),
            VerifiedSeedReceipt(self.accept_new, self.slot, atom, None),
            VerifiedSeedReceipt(self.accept_new, self.slot, atom, None),
        )


def test_seed_receipts_cannot_turn_an_open_slot_into_exact_evidence(tmp_path: Path) -> None:
    root = _project(tmp_path, "from third_party import unresolved\ndef real():\n    return 1\n")
    seed = _Injector()
    result = DemandDrivenOrchestrator().run_project(
        str(root), enable_local_refine=False, seed_injector=seed
    )
    assert seed.slot is not None
    value = result.pt_solver.get_slot_val(seed.slot)
    real = result.sym_index.resolve_qualname("main.real")
    assert real is not None and tuple(value.v_heur) == (real,)
    assert value.v_exact.is_empty() and not value.omega_open.is_empty()
    assert any(event.stage == "Stage3_LLM" for event in result.telemetry_events)
    assert _global_events(result) == ["solve", "seed_replay", "activation"]
    assert result.activation_counters.open_seed_accepted == 1


def _global_events(result: SessionOutput) -> list[str]:
    return [event.event_name for event in result.telemetry_events if event.stage == "Stage1_Global"]


def _residual_project(path: Path, relationship: str) -> None:
    residual = (
        "async def first():\n    async for item, *tail in xs: pass\n"
        "async def second():\n    async for item, *tail in ys: pass\n"
    )
    control = "data = {0: 'other', 1: 17}\nkey = 0\nif True:\n    key = 1\nprobe = data[key]\n"
    if relationship == "consumer":
        control = "from residual import first\n" + control
    prefixes = {
        "provider": "import control\n",
        "unknown": "from importlib import import_module as load\nload(unknown)\n",
        "unknown_dotted": "import importlib.util\nimportlib.import_module(unknown)\n",
    }
    residual = prefixes.get(relationship, "") + residual
    if relationship == "hidden_import":
        residual = residual.replace("xs: pass", "xs:\n        import bridge")
        _project(path, "import control\n", "bridge.py")
    _project(path, residual, "residual.py")
    _project(path, control, "control.py")


@pytest.mark.parametrize(
    "relationship", ["none", "consumer", "provider", "unknown", "unknown_dotted", "hidden_import"]
)
def test_qa_residual_control_limits_ports_and_local_skip(tmp_path: Path, relationship: str) -> None:
    _residual_project(tmp_path, relationship)
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), max_refinement_queries=1)
    scopes = {
        unit.qualname: unit for unit in
        map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project())
    }
    assert {item.scope_qualname for item in output.syntax_residuals} == {
        "residual.first", "residual.second"
    }
    ports = {item.fallback_port_id for item in output.syntax_residuals}
    for item in output.syntax_residuals:
        (stmt,) = scopes[item.scope_qualname].stmts
        port = output.intern.get_port(PortId(item.fallback_port_id))
        assert port.site_stmt_id == stmt.stmt_id and port.kind is OpenPortKind.EXT_OPEN_TOP
    owner = scopes["control"]
    slot = output.intern.intern_slot(make_var_slot_desc(owner.scope_id, "probe"))
    coarse = output.pt_solver.get_slot_val(slot)
    (subscript,) = (stmt for stmt in owner.stmts if isinstance(stmt, ir.IRLoadSubscr))
    if relationship == "none":
        assert ports.isdisjoint(coarse.omega_open)
        refined = output.refined_queries.get(subscript.stmt_id)
        assert refined is not None and refined.is_closed_exact()
        assert [output.intern.get_atom(AtomId(atom)).const_val for atom in refined.v_exact] == [17]
    else:
        assert ports <= set(coarse.omega_open)
        assert subscript.stmt_id not in output.refined_queries


def test_existing_heuristic_seed_does_not_restart_global_solver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path, "from third_party import unresolved\ndef real():\n    return 1\n")
    real_solve = IncrementalPointsToSolver.solve_to_fixpoint
    calls: list[int] = []

    def with_existing_seed(solver: IncrementalPointsToSolver) -> int:
        calls.append(1)
        symbols, intern = solver._sym_index, solver._intern
        (scope,) = (unit for unit in map(symbols.get_scope_unit, symbols.scope_ids_in_project())
                    if unit.qualname == "main")
        slot = intern.intern_slot(make_var_slot_desc(scope.scope_id, "unresolved"))
        atom = symbols.resolve_qualname("main.real")
        assert atom is not None
        support = ProductLatticeVal.from_exact_atom(atom).v_exact
        solver.add_base_fact(slot, ProductLatticeVal(v_heur=support))
        return real_solve(solver)

    monkeypatch.setattr(IncrementalPointsToSolver, "solve_to_fixpoint", with_existing_seed)
    output = DemandDrivenOrchestrator().run_project(
        str(root), enable_local_refine=False, seed_injector=_Injector()
    )
    assert calls == [1]
    assert _global_events(output) == ["solve", "activation"]
    assert output.activation_counters.open_seed_accepted == 0
    assert output.pt_solver.settled_publication() is not None


@pytest.mark.parametrize("accept_new", [False, True])
def test_seed_path_preserves_an_unsettled_first_solve(tmp_path: Path, accept_new: bool) -> None:
    prefix = "from third_party import unresolved\ndef real():\n    return 1\nx0 = 1\n"
    chain = "".join(f"x{i} = x{i - 1}\n" for i in range(1, 1_100))
    root = _project(tmp_path, prefix + chain)
    injector = _Injector(accept_new=accept_new)
    output = DemandDrivenOrchestrator().run_project(
        str(root), enable_local_refine=False, seed_injector=injector,
        pointer_opts=options.PointerAnalysisOptions(max_solver_steps=1_000),
    )
    stages = {
        event.event_name: dict(event.counters)
        for event in output.telemetry_events if event.stage == "Stage1_Global"
    }
    assert injector.slot is not None
    assert stages["solve"]["steps"] == 1_000
    assert stages["solve"]["settled"] == 0
    assert output.activation_counters.open_seed_accepted == int(accept_new)
    if accept_new:
        assert stages["seed_replay"]["settled"] == int(
            output.pt_solver.settled_publication() is not None
        )
        assert not output.pt_solver.get_slot_val(injector.slot).is_closed_exact()
    else:
        assert list(stages) == ["solve", "activation"]
        assert output.pt_solver.settled_publication() is None
