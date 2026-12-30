"""Schedule condensation SCC topological waves and drive conservative convergence."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Final, assert_never

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core.global_base.constraints_initializers import LARGE_CONSTANT_LITERAL_THRESHOLD, fold_large_constant_containers
from pythonstan.tcb_core.global_base.scc_wave_scheduler import WavePriorityBuffer, build_condensation_wave_plan, extract_nontrivial_components, merge_small_incidence
from pythonstan.tcb_core.global_base.solver_dynamic_index import HEAP_SLOT_KINDS, DynamicEvalIndex, build_dynamic_index, eval_indexed_batch, pre_open_bottom_calls, select_affected_items
from pythonstan.tcb_core.global_base.solver_invalidation import ActiveEdge, EdgeKind, compute_forward_cone_nodes
from pythonstan.tcb_core.lattice.intern_table import SlotId, SlotKind
from pythonstan.tcb_core.options import WorklistSchedulePolicy

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver

_NO_CONSUMER = ScopeId(-1)
_WAVE_THRESHOLD: Final[int] = 16
_SMALL_GRAPH_CAP: Final[int] = 65_536
_ELEVATED_STEPS: Final[int] = 2_500_000
_DEFAULT_CAPS: Final[frozenset[int]] = frozenset({200_000, 500_000})


class _WorklistOrder:
    """Order pending slots via condensation SCC waves or policy-specific queues."""

    def __init__(self, policy: WorklistSchedulePolicy) -> None:
        self.policy, self.incidence_changed = policy, True
        self.native_incidence = policy is WorklistSchedulePolicy.LIFO_SCC_PRIORITY
        self.components: dict[SlotId, frozenset[SlotId]] = {}
        self.last_slot: SlotId | None = None
        self.last_consumer, self._planned_edges = _NO_CONSUMER, 0
        self._wave = WavePriorityBuffer()

    def refresh(
        self, out_edges: Mapping[SlotId, Sequence[ActiveEdge]], dependencies: Mapping[SlotId, set[SlotId]],
        producer_counts: Mapping[SlotId, dict[SlotId, int]] | None = None,
    ) -> None:
        if self.policy is not WorklistSchedulePolicy.LIFO_SCC_PRIORITY:
            return
        _ = producer_counts
        combined = merge_small_incidence(out_edges, dependencies, _SMALL_GRAPH_CAP)
        plan = build_condensation_wave_plan(combined.keys(), combined)
        self._wave.update_plan(plan)
        self.components, self._planned_edges = extract_nontrivial_components(plan), len(out_edges)

    @staticmethod
    def _remove_at(queue: deque[SlotId], index: int) -> SlotId:
        queue.rotate(-index)
        slot = queue.popleft()
        queue.rotate(index)
        return slot

    def _lifo(self, queue: deque[SlotId], pending: set[SlotId]) -> SlotId:
        if self._wave.active or len(queue) >= _WAVE_THRESHOLD:
            self._wave.active = True
            return self._wave.pop_next(queue)
        if self.last_slot is not None:
            cycle = self.components.get(self.last_slot)
            if cycle and not cycle.isdisjoint(pending):
                for offset, slot in enumerate(reversed(queue), start=1):
                    if slot in cycle:
                        return self._remove_at(queue, len(queue) - offset)
        return queue.pop()

    def _fair(self, queue: deque[SlotId], consumer: Callable[[SlotId], ScopeId]) -> SlotId:
        first_index: dict[ScopeId, int] = {}
        for index, slot in enumerate(queue):
            first_index.setdefault(consumer(slot), index)
        following = (scope for scope in first_index if scope > self.last_consumer)
        self.last_consumer = min(following, default=min(first_index))
        return self._remove_at(queue, first_index[self.last_consumer])

    def take(self, queue: deque[SlotId], pending: set[SlotId], consumer: Callable[[SlotId], ScopeId]) -> SlotId:
        match self.policy:
            case WorklistSchedulePolicy.FIFO:
                return queue.popleft()
            case WorklistSchedulePolicy.LIFO_SCC_PRIORITY:
                self.last_slot = self._lifo(queue, pending)
                return self.last_slot
            case WorklistSchedulePolicy.CONSUMER_FAIR:
                return self._fair(queue, consumer)
        assert_never(self.policy)


def _maybe_refresh_ordering(self: IncrementalPointsToSolver, force_post_first: bool) -> None:
    if not self._worklist or not (self._ordering.incidence_changed or force_post_first):
        return
    small = len(self._out_edges) + len(self._dependencies) <= _SMALL_GRAPH_CAP
    grown = len(self._out_edges) >= self._ordering._planned_edges + 8_192 and len(self._worklist) >= 4_096
    if self._ordering._wave.plan is None or force_post_first or small or grown:
        producers = self._incoming_sources if self._ordering.native_incidence else None
        self._ordering.refresh(self._out_edges, self._dependencies, producers)
        self._ordering.incidence_changed = False


def _can_direct_wave(self: IncrementalPointsToSolver) -> bool:
    ord_obj = self._ordering
    if ord_obj.policy is not WorklistSchedulePolicy.LIFO_SCC_PRIORITY:
        return False
    if type(ord_obj).take is not _WorklistOrder.take or "take" in ord_obj.__dict__:
        return False
    return ord_obj._wave.active or len(self._worklist) >= _WAVE_THRESHOLD


def _propagate_popped(self: IncrementalPointsToSolver, src: SlotId, slot_total: int) -> None:
    self._dirty_slots.add(src)
    if 0 <= src < slot_total and self._intern.get_slot(src).kind in HEAP_SLOT_KINDS:
        self._heap_dirty = True
    edges = self._out_edges.get(src)
    if edges:
        val = self._slot(src)
        for edge in edges:
            self._join_into(edge.dst, val)


def _drain_wave_worklist(self: IncrementalPointsToSolver, steps: int, limit: int, force_refresh: bool = False) -> int:
    _maybe_refresh_ordering(self, force_refresh)
    slot_total = self._intern.slot_count()
    if _can_direct_wave(self):
        wave = self._ordering._wave
        wave.active = True
        while (self._worklist or wave.has_pending()) and steps < limit:
            wave.ingest_all(self._worklist)
            src = wave.pop_direct()
            self._in_queue.discard(src)
            steps += 1
            _propagate_popped(self, src, slot_total)
        wave.flush_direct(self._worklist, self._in_queue)
        return steps
    while self._worklist and steps < limit:
        src = self._ordering.take(self._worklist, self._in_queue, self._consumer_scope)
        self._in_queue.remove(src)
        steps += 1
        _propagate_popped(self, src, slot_total)
    if self._worklist:
        self._ordering._wave.materialize_queue(self._worklist)
    return steps


def _prepare_fixpoint(self: IncrementalPointsToSolver) -> tuple[DynamicEvalIndex, int]:
    self._publication, self._budget_exhausted = None, False
    self._budget_unsettled_cone, self._dirty_slots, self._heap_dirty = frozenset(), set(), True
    if len(self._worklist) > LARGE_CONSTANT_LITERAL_THRESHOLD and not self._cert_index:
        fold_large_constant_containers(self._scopes, self._intern, self._norm, self._vals, self._out_edges, self._incoming_sources, self._worklist, self._in_queue)
    raw = self._options.max_solver_steps
    return build_dynamic_index(self), (_ELEVATED_STEPS if raw in _DEFAULT_CAPS else raw)


def _verify_and_settle(self: IncrementalPointsToSolver, index: DynamicEvalIndex, dormant: frozenset[ScopeId]) -> tuple[bool, bool]:
    pre_open_bottom_calls(self, index, dormant)
    if self._worklist:
        return False, False
    self._context_progress = False
    eval_indexed_batch(self, index, range(len(self._dynamic)), set(), dormant)
    if self._worklist or self._context_progress:
        return False, False
    epoch = self._tamper_indexer.current_epoch()
    self._refresh_call_evidence(dormant)
    had_inv = bool(self._invalidations)
    if self._end_pass():
        self._budget_unsettled_cone, self._settled = frozenset(), True
        self._record_settlement(epoch)
        return True, False
    return False, had_inv


def _solve_to_fixpoint(self: IncrementalPointsToSolver) -> int:
    """Drain structural deltas in SCC waves and re-evaluate conditional effects incrementally."""
    index, limit = _prepare_fixpoint(self)
    steps, first_pass, need_refresh = 0, True, False
    prev_dormant = self._deferred_generator_expressions - self._resumed_generator_expressions
    while True:
        self._dirty_slots.clear()
        self._heap_dirty = False
        steps = _drain_wave_worklist(self, steps, limit, need_refresh)
        need_refresh = False
        if self._worklist:
            self._budget_exhausted, self._settled = True, False
            self._budget_unsettled_cone = _compute_unsettled_cone(self)
            return steps
        dirty_snap = set(self._dirty_slots)
        dormant = self._deferred_generator_expressions - self._resumed_generator_expressions
        resumed, prev_dormant = prev_dormant - dormant, dormant
        if first_pass:
            first_pass, need_refresh = False, True
            eval_indexed_batch(self, index, range(len(self._dynamic)), None, dormant)
            if self._worklist:
                continue
        elif dirty_snap or resumed:
            indices, forced = select_affected_items(self, index, dirty_snap, resumed)
            eval_indexed_batch(self, index, indices, forced, dormant)
            if self._worklist:
                continue
        done, had_inv = _verify_and_settle(self, index, dormant)
        if done:
            return steps
        if had_inv:
            index, first_pass = build_dynamic_index(self), True


def _end_pass(self: IncrementalPointsToSolver) -> bool:
    if not self._invalidations:
        converged = not self._worklist and not self._context_progress
        self._context_progress = False
        return converged
    for cert in sorted(self._invalidations):
        self._remove_certificate(cert)
    self._invalidations.clear()
    return False


def _slot_scope(self: IncrementalPointsToSolver, slot: SlotId) -> ScopeId:
    if not 0 <= slot < self._intern.slot_count():
        return _NO_CONSUMER
    desc = self._intern.get_slot(slot)
    if desc.kind in {SlotKind.VAR, SlotKind.PARAM, SlotKind.RET}:
        return ScopeId(desc.owner_id)
    if desc.kind in {SlotKind.PRODUCER_ANCHOR, SlotKind.CALL_TARGET_ANCHOR}:
        return self._statement_scopes.get(StmtId(desc.owner_id), _NO_CONSUMER)
    return _NO_CONSUMER


def _consumer_scope(self: IncrementalPointsToSolver, source: SlotId) -> ScopeId:
    destinations = self._dependencies.get(source, set()) | {e.dst for e in self._out_edges.get(source, ())}
    known = (self._slot_scope(slot) for slot in destinations)
    return min((scope for scope in known if scope != _NO_CONSUMER), default=self._slot_scope(source))


def _compute_unsettled_cone(self: IncrementalPointsToSolver) -> frozenset[SlotId]:
    if not self._worklist:
        return frozenset()
    outgoing = {src: list(edges) for src, edges in self._out_edges.items()}
    for src, targets in self._dependencies.items():
        outgoing.setdefault(src, []).extend(ActiveEdge(src, dst, EdgeKind.BASE_INCLUSION) for dst in targets)
    return frozenset(compute_forward_cone_nodes(tuple(self._worklist), outgoing))


def _drain_delta_round(self: IncrementalPointsToSolver, cap: int, steps: int) -> tuple[int, set[SlotId]]:
    dirty_now: set[SlotId] = set()
    while self._worklist and steps < cap:
        src = self._worklist.pop()
        self._in_queue.discard(src)
        dirty_now.add(src)
        steps += 1
        for edge in self._out_edges.get(src, ()):
            self._join_into(edge.dst, self._slot(src))
    return steps, dirty_now


def _propagate_incremental_delta(self: IncrementalPointsToSolver, max_delta_steps: int = 35_000) -> int:
    if not self._budget_exhausted:
        return _solve_to_fixpoint(self)
    if not self._worklist:
        return 0
    self._publication = None
    cap, steps = max(2_000, min(max_delta_steps, self._options.max_solver_steps // 4)), 0
    dormant = self._deferred_generator_expressions - self._resumed_generator_expressions
    index = build_dynamic_index(self)
    for _ in range(4):
        if not self._worklist or steps >= cap:
            break
        steps, dirty_now = _drain_delta_round(self, cap, steps)
        if not dirty_now:
            break
        indices, forced = select_affected_items(self, index, dirty_now, frozenset())
        eval_indexed_batch(self, index, indices, forced, dormant)
    self._refresh_call_evidence(dormant)
    self._budget_exhausted, self._settled = True, False
    self._budget_unsettled_cone = _compute_unsettled_cone(self)
    return steps
