"""Collect refinement proof reads, run SMT callbacks, and commit verified backfills."""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from time import perf_counter_ns
from typing import TYPE_CHECKING, Never, TypeVar

from pythonstan.frontend.global_tamper_indexer import GlobalTamperIndexer
from pythonstan.graph.cfg_model import ControlFlowGraph, ScopeId, StmtId
from pythonstan.frontend.symbol_index import ProjectSymbolIndex
from pythonstan.tcb_core import errors, ir_nodes as ir, protocols, slice_telemetry_collector
from pythonstan.tcb_core import telemetry as tm
from pythonstan.tcb_core.backfill import producer_backfill as backfill
from pythonstan.tcb_core.global_base import fast_path as routing, incremental_solver
from pythonstan.tcb_core.lattice import intern_table as ids, product_lattice as lattice
from pythonstan.tcb_core.local_refine import (
    backward_slicer as slicing,
    interproc_slice_runner,
    local_state,
    transfer_engine,
)
from pythonstan.tcb_core.session_models import (
    _Redirect,
    _owned_backfills,
    _revoke_changed_sources,
    _same_redirect,
    _unavailable_publication,
)
from pythonstan.tcb_core.slice_telemetry_collector import SliceTelemetryCollector, SourceSnapshot
from pythonstan.tcb_core.smt_seal import multi_hop_encoder, qf_ufidl_z3

if TYPE_CHECKING:
    from pythonstan.tcb_core.orchestrator import AnalysisSession

_NOOP = tm.NoOpTelemetrySink()
_Val = lattice.ProductLatticeVal


@dataclass(frozen=True, slots=True)
class _Telemetry(tm.RecordingTelemetryFanout):
    slice_collector: SliceTelemetryCollector = field(default_factory=SliceTelemetryCollector)


_Prune = Callable[[ir.IRJumpCond, bool, local_state.LocalExecState], bool]
_SmtTimeouts = tuple[int, int | None]
_ReplayPruner = Callable[[], _Prune]


@dataclass(slots=True)
class _SmtTraffic:
    backend: protocols.QFUFIDLSolverBackend | None = None
    calls: int = 0

    def solve(
        self, formula: protocols.QFUFIDLFormula, timeout_ms: int = 50
    ) -> protocols.SolveStatus:
        assert self.backend is not None
        self.calls += 1
        return self.backend.solve(formula, timeout_ms)


def _smt_callbacks(
    session: AnalysisSession,
    metrics: _Telemetry,
    prefer_z3: bool,
    timeouts: _SmtTimeouts | None,
    *,
    record_branch_proofs: bool = False,
    traffic: _SmtTraffic | None = None,
) -> tuple[_Prune | None, interproc_slice_runner.CheckCallChain | None, _ReplayPruner | None]:
    if timeouts is None:
        return None, None, None
    tamper: GlobalTamperIndexer = session.tamper_indexer
    hooks = sorted(multi_hop_encoder.PREDICATE_SAFETY_HOOKS)
    branch_ms, chain_ms = timeouts

    def current_hook_classes() -> dict[str, frozenset[str]]:
        return {hook: tamper.all_custom_hook_classes(frozenset({hook})) for hook in hooks}

    epoch = tamper.current_epoch if record_branch_proofs else None
    backend = qf_ufidl_z3.create_smt_backend(prefer_z3, receipt_epoch=epoch)
    if traffic is not None:
        traffic.backend = backend
    encoder = multi_hop_encoder.MultiHopFeasibilityEncoder(
        backend if traffic is None else traffic, session.intern, current_hook_classes()
    )

    def replay() -> _Prune:
        snapshot = qf_ufidl_z3.create_smt_backend(replay_from=backend)
        replay_encoder = multi_hop_encoder.MultiHopFeasibilityEncoder(
            snapshot, session.intern, current_hook_classes()
        )
        return replay_encoder.branch_pruner(_NOOP, branch_ms)

    chain = None if chain_ms is None else encoder.chain_checker(metrics, chain_ms)
    return (
        encoder.branch_pruner(metrics, branch_ms),
        chain,
        replay if record_branch_proofs else None,
    )


@dataclass(frozen=True, slots=True)
class _Refinement:
    settings: protocols.SessionConfiguration
    prune: _Prune | None
    chain: interproc_slice_runner.CheckCallChain | None
    replay: _ReplayPruner | None
    partition: protocols.GatedPartitionAdvisor | None
    traffic: _SmtTraffic | None = None


_ReadKey = TypeVar("_ReadKey")
_ReadValue = TypeVar("_ReadValue")


class _MissingReplayRead(Exception):
    """A replay needs evidence beyond the original coarse proof."""


class _ProofReads(protocols.PointsToGraphView):
    """Capture original coarse reads and replay them without using the tentative redirect."""

    def __init__(self, view: protocols.PointsToGraphView) -> None:
        self.view = view
        self.frozen = False
        self.slots: dict[ids.SlotId, _Val] = {}
        self.producers: dict[ids.SlotId, tuple[ids.SlotId, ...]] = {}
        self.callers: dict[ScopeId, tuple[tuple[ScopeId, StmtId], ...]] = {}
        self.closure: dict[ScopeId, bool] = {}

    def _read(
        self,
        cache: dict[_ReadKey, _ReadValue],
        key: _ReadKey,
        live: Callable[[_ReadKey], _ReadValue],
    ) -> _ReadValue:
        if not self.frozen:
            cache[key] = live(key)
        if key not in cache:
            raise _MissingReplayRead
        return cache[key]

    def get_slot_val(self, slot: ids.SlotId) -> _Val:
        return self._read(self.slots, slot, self.view.get_slot_val)

    def incoming_producers(self, slot: ids.SlotId) -> tuple[ids.SlotId, ...]:
        return self._read(self.producers, slot, self.view.incoming_producers)

    def callers_of_scope(self, scope_id: ScopeId) -> tuple[tuple[ScopeId, StmtId], ...]:
        return self._read(self.callers, scope_id, self.view.callers_of_scope)

    def is_all_callers_closed(self, scope_id: ScopeId) -> bool:
        return self._read(self.closure, scope_id, self.view.is_all_callers_closed)


def _backfill(
    session: AnalysisSession,
    query: routing.QuerySpec,
    cut: slicing.BackwardSlice,
    summary: transfer_engine.SliceRefinementSummary,
    scopes: tuple[ir.IRScopeUnit, ...],
    snapshot: SourceSnapshot,
    metrics: _Telemetry,
    verify: Callable[[], bool] | None,
    batch: backfill.AdditiveRound | None = None,
) -> tuple[tuple[backfill.BackfillRecord, ...], object | None, bool]:
    started = perf_counter_ns()
    symbols, tamper = session.sym_index, session.tamper_indexer
    solver, intern = session.pt_solver, session.intern
    epoch = tamper.current_epoch()
    certificates, sealed = slice_telemetry_collector.collect_slice_module_seals(
        cut, scopes, symbols, tamper
    )
    names = {scope.module_qualname for scope in scopes}
    dependencies = summary.dependency_hashes(names, snapshot.hashes)
    fingerprint = incremental_solver.DependencyFingerprint(dependencies, sealed, epoch)
    record = backfill.DualModeBackfillBridge(batch).apply_refinement(
        query.target_slot, cut, summary, certificates, fingerprint, solver, intern, epoch
    )
    counters: tuple[tuple[str, int], ...] = ()
    accepted = True
    if record is not None and record.mode is backfill.BackfillMode.CERTIFIED_ANCHOR_REDIRECT:
        if not _accept_redirect(session, record, verify):
            record, accepted = None, False
        else:
            newly_sealed = record.dep_fingerprint.sealed_modules - session.backfill_sealed_modules
            session.backfill_sealed_modules.update(newly_sealed)
            counters = (("mode_b_producer_redirects", 1), ("modules_sealed", len(newly_sealed)))
    expected = solver.settled_publication()
    tm.emit_metric_safe(metrics, "Stage4_Backfill", "apply_refinement", started, counters)
    return (() if record is None else (record,)), expected, accepted


def _active_redirect(
    solver: incremental_solver.IncrementalPointsToSolver, record: backfill.BackfillRecord
) -> _Redirect:
    matches = tuple(
        redirect
        for redirect in solver.active_anchor_redirects()
        if redirect.cert_id == record.cert_id
    )
    if len(matches) != 1 or matches[0].anchor != record.target_slot:
        _unavailable_publication("Backfill certificate lacks an unambiguous accepted anchor")
    return matches[0]


def _accept_redirect(
    session: AnalysisSession, record: backfill.BackfillRecord, verify: Callable[[], bool] | None
) -> bool:
    solver = session.pt_solver
    initial = _active_redirect(solver, record)
    verified = verify is None or (
        solver.settled_publication() is not None
        and record.dep_fingerprint.tamper_epoch == session.tamper_indexer.current_epoch()
        and verify()
    )
    if not _same_redirect(initial, _active_redirect(solver, record)):
        _unavailable_publication("Backfill redirect was reinstalled during verification")
    if verified:
        session.owned_redirects[record.cert_id] = initial
    else:
        solver.invalidate_certificate(record.cert_id)
    return verified


def _abort_changed_graph(
    session: AnalysisSession,
    snapshot: SourceSnapshot,
    records: Sequence[backfill.BackfillRecord],
    sources: slice_telemetry_collector.SliceSourceEvidence,
) -> Never:
    owned = _owned_backfills(session.pt_solver, records, session.owned_redirects)
    _revoke_changed_sources(session, snapshot, owned, sources)
    for record in reversed(owned):
        session.pt_solver.invalidate_certificate(record.cert_id)
    raise errors.TCBInvariantViolationError(
        "REFINEMENT_PUBLICATION_CHANGED", "Stage2/4", "The graph changed after refinement"
    )


def _backfill_evidence_changed(
    solver: incremental_solver.IncrementalPointsToSolver,
    expected: object | None,
    records: Sequence[backfill.BackfillRecord],
) -> bool:
    if expected is not None:
        return solver.settled_publication() is not expected
    return any(record.mode is backfill.BackfillMode.CERTIFIED_ANCHOR_REDIRECT for record in records)


@dataclass(frozen=True, slots=True)
class _RefinableSymbols:
    """Present only unaffected scopes to query routing and its shared query budget."""

    symbols: ProjectSymbolIndex
    blocked: Collection[str]

    def scope_ids_in_project(self) -> tuple[ScopeId, ...]:
        return tuple(
            scope
            for scope in self.symbols.scope_ids_in_project()
            if self.symbols.get_scope_unit(scope).module_qualname not in self.blocked
        )

    def get_scope_unit(self, scope_id: ScopeId) -> ir.IRScopeUnit:
        return self.symbols.get_scope_unit(scope_id)

    def get_cfg(self, scope_id: ScopeId) -> ControlFlowGraph:
        return self.symbols.get_cfg(scope_id)

    def resolve_qualname(self, qual_spec: str) -> ids.AtomId | None:
        return self.symbols.resolve_qualname(qual_spec)

    def all_module_qualnames(self) -> tuple[str, ...]:
        modules = self.symbols.all_module_qualnames()
        return tuple(name for name in modules if name not in self.blocked)

def _refinable_symbols(session: AnalysisSession) -> protocols.SymbolIndexView:
    if session.residual_ports:
        return _RefinableSymbols(session.sym_index, session.residual_ports)
    return session.sym_index
