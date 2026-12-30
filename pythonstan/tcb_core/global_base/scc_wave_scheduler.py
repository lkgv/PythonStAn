"""Compute iterative Tarjan condensation SCCs and drive min-rank wave queues."""

from __future__ import annotations

import heapq
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType

from pythonstan.tcb_core.global_base.solver_invalidation import ActiveEdge, EdgeKind
from pythonstan.tcb_core.lattice.intern_table import SlotId

_EMPTY_EDGES: tuple[ActiveEdge, ...] = ()


@dataclass(frozen=True, slots=True)
class CondensationWavePlan:
    """Condensation DAG partition and upstream-first topological wave ranks."""

    scc_id_of_slot: Mapping[SlotId, int]
    topo_rank_of_scc: tuple[int, ...]
    non_trivial_sccs: frozenset[int]


@dataclass(slots=True)
class _TarjanState:
    indices: dict[SlotId, int] = field(default_factory=dict)
    lowlinks: dict[SlotId, int] = field(default_factory=dict)
    on_stack: set[SlotId] = field(default_factory=set)
    scc_stack: list[SlotId] = field(default_factory=list)
    scc_id_of_slot: dict[SlotId, int] = field(default_factory=dict)
    non_trivial: set[int] = field(default_factory=set)
    next_index: int = 0
    num_sccs: int = 0


def _pop_component(root: SlotId, state: _TarjanState) -> None:
    scc_id = state.num_sccs
    state.num_sccs += 1
    count = 0
    while True:
        member = state.scc_stack.pop()
        state.on_stack.remove(member)
        state.scc_id_of_slot[member] = scc_id
        count += 1
        if member == root:
            break
    if count > 1:
        state.non_trivial.add(scc_id)


def _push_vertex(
    vertex: SlotId, out_edges: Mapping[SlotId, Sequence[ActiveEdge]], state: _TarjanState,
    nodes: list[SlotId], edges_stack: list[Sequence[ActiveEdge]], pos_stack: list[int],
) -> None:
    state.indices[vertex] = state.lowlinks[vertex] = state.next_index
    state.next_index += 1
    state.on_stack.add(vertex)
    state.scc_stack.append(vertex)
    nodes.append(vertex)
    edges_stack.append(out_edges.get(vertex, _EMPTY_EDGES))
    pos_stack.append(0)


def _visit_component_cone(root: SlotId, out_edges: Mapping[SlotId, Sequence[ActiveEdge]], state: _TarjanState) -> None:
    nodes, edges_stack, pos_stack = list[SlotId](), list[Sequence[ActiveEdge]](), list[int]()
    _push_vertex(root, out_edges, state, nodes, edges_stack, pos_stack)
    while nodes:
        vertex, edges, pos = nodes[-1], edges_stack[-1], pos_stack[-1]
        if pos < len(edges):
            pos_stack[-1] = pos + 1
            neighbor = edges[pos].dst
            if neighbor not in state.indices:
                _push_vertex(neighbor, out_edges, state, nodes, edges_stack, pos_stack)
            elif neighbor in state.on_stack and state.indices[neighbor] < state.lowlinks[vertex]:
                state.lowlinks[vertex] = state.indices[neighbor]
            continue
        nodes.pop()
        edges_stack.pop()
        pos_stack.pop()
        if nodes and state.lowlinks[vertex] < state.lowlinks[nodes[-1]]:
            state.lowlinks[nodes[-1]] = state.lowlinks[vertex]
        if state.lowlinks[vertex] == state.indices[vertex]:
            _pop_component(vertex, state)


def build_condensation_wave_plan(
    active_slots: Iterable[SlotId],
    out_edges: Mapping[SlotId, Sequence[ActiveEdge]],
) -> CondensationWavePlan:
    """Compute condensation SCCs in O(|V| + |E|) iterative Tarjan pass (no recursion limit risk)."""
    roots = tuple(sorted(set(active_slots)))
    if not roots:
        return CondensationWavePlan(MappingProxyType({}), (), frozenset())
    state = _TarjanState()
    for root in roots:
        if root not in state.indices:
            _visit_component_cone(root, out_edges, state)
    total = state.num_sccs
    topo_ranks = tuple(total - 1 - sid for sid in range(total))
    return CondensationWavePlan(MappingProxyType(state.scc_id_of_slot), topo_ranks, frozenset(state.non_trivial))


def merge_small_incidence(
    out_edges: Mapping[SlotId, Sequence[ActiveEdge]], dependencies: Mapping[SlotId, set[SlotId]], cap: int,
) -> Mapping[SlotId, Sequence[ActiveEdge]]:
    """Combine explicit edges with dynamic dependencies on small graphs."""
    if not dependencies or len(out_edges) > cap:
        return out_edges
    merged: dict[SlotId, Sequence[ActiveEdge]] = dict(out_edges)
    for src, targets in dependencies.items():
        extra = tuple(ActiveEdge(src, dst, EdgeKind.BASE_INCLUSION) for dst in targets)
        prev = out_edges.get(src)
        merged[src] = (*prev, *extra) if prev else extra
    return merged


def extract_nontrivial_components(plan: CondensationWavePlan) -> dict[SlotId, frozenset[SlotId]]:
    """Materialize slot-to-cycle lookup map for non-trivial SCCs."""
    if not plan.non_trivial_sccs:
        return {}
    groups: dict[int, list[SlotId]] = {}
    for slot, sid in plan.scc_id_of_slot.items():
        if sid in plan.non_trivial_sccs:
            groups.setdefault(sid, []).append(SlotId(slot))
    components: dict[SlotId, frozenset[SlotId]] = {}
    for members in groups.values():
        if len(members) > 1:
            comp = frozenset(members)
            components.update((m, comp) for m in comp)
    return components


class WavePriorityBuffer:
    """Min-rank heap with intra-SCC LIFO tie-breaking synchronized to a solver deque."""

    def __init__(self) -> None:
        self.plan: CondensationWavePlan | None = None
        self.active = False
        self.buffered_count = 0
        self._heap: list[tuple[int, int, SlotId]] = []
        self._in_heap: set[SlotId] = set()
        self._seq = 0

    def slot_rank(self, slot: SlotId) -> int:
        plan = self.plan
        if plan is None:
            return 0
        sid = plan.scc_id_of_slot.get(slot)
        return plan.topo_rank_of_scc[sid] if sid is not None else len(plan.topo_rank_of_scc)

    def reset(self) -> None:
        self._heap.clear()
        self._in_heap.clear()
        self.buffered_count = 0
        self.active = False

    def update_plan(self, plan: CondensationWavePlan) -> None:
        self.plan = plan
        if self._heap:
            self._heap = [(self.slot_rank(s), neg_seq, s) for _, neg_seq, s in self._heap]
            heapq.heapify(self._heap)

    def has_pending(self) -> bool:
        return bool(self._heap)

    def ingest_all(self, queue: deque[SlotId]) -> None:
        while queue:
            slot = queue.popleft()
            if slot not in self._in_heap:
                self._seq += 1
                heapq.heappush(self._heap, (self.slot_rank(slot), -self._seq, slot))
                self._in_heap.add(slot)

    def pop_direct(self) -> SlotId:
        _, _, chosen = heapq.heappop(self._heap)
        self._in_heap.discard(chosen)
        return chosen

    def flush_direct(self, queue: deque[SlotId], in_queue: set[SlotId]) -> None:
        for _, _, slot in sorted(self._heap):
            in_queue.add(slot)
            queue.append(slot)
        self.reset()

    def materialize_queue(self, queue: deque[SlotId]) -> None:
        if not self.buffered_count:
            return
        arrived = [queue.pop() for _ in range(max(0, len(queue) - self.buffered_count))]
        ordered = [slot for _, _, slot in sorted(self._heap)]
        ordered.extend(s for s in reversed(arrived) if s not in self._in_heap)
        queue.clear()
        queue.extend(ordered)
        self.reset()

    def pop_next(self, queue: deque[SlotId]) -> SlotId:
        if len(queue) < self.buffered_count:
            self.reset()
        new_items = len(queue) - self.buffered_count
        if new_items > 0:
            arrived = [queue.pop() for _ in range(new_items)]
            for slot in reversed(arrived):
                if slot not in self._in_heap:
                    self._seq += 1
                    heapq.heappush(self._heap, (self.slot_rank(slot), -self._seq, slot))
                    self._in_heap.add(slot)
                    queue.appendleft(slot)
                    self.buffered_count += 1
        _, _, chosen = heapq.heappop(self._heap)
        self._in_heap.discard(chosen)
        self.buffered_count -= 1
        queue.popleft()
        if not self.buffered_count:
            self.active = False
        return chosen
