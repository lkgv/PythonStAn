"""Maintain certificate ownership, coarse fallback, and graph rederivation."""

from __future__ import annotations

from collections import deque
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

from pythonstan.graph.cfg_model import ScopeId
from pythonstan.tcb_core.errors import TCBInvariantViolationError
from pythonstan.tcb_core.lattice import product_lattice as lattice
from pythonstan.tcb_core.lattice.intern_table import CertId, SlotId

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver


class EdgeKind(Enum):
    """Evidence that establishes an active inclusion edge."""

    BASE_INCLUSION = "base"
    DEFAULT_COARSE_SUB = "default_coarse"
    VERIFIED_ADDITIVE = "verified_add"
    CERTIFIED_REDIRECT = "certified_redirect"
    HEURISTIC_SEED = "heur_seed"


@dataclass(frozen=True, slots=True)
class DependencyFingerprint:
    """Dependencies whose change invalidates a certificate."""

    ast_hashes: tuple[tuple[str, str], ...]
    sealed_modules: frozenset[str]
    tamper_epoch: int
    config_hash: str | None = None


@dataclass(frozen=True, slots=True)
class ActiveEdge:
    """One directed inclusion edge and its optional proof owner."""

    src: SlotId
    dst: SlotId
    kind: EdgeKind
    cert_id: CertId | None = None


@dataclass(frozen=True, slots=True)
class ActiveAnchorRedirect:
    """An installed redirect and its session-local acceptance identity."""

    cert_id: CertId
    anchor: SlotId
    acceptance_id: object


_EMPTY_FP = DependencyFingerprint((), frozenset(), 0)


@dataclass(slots=True)
class _Certificate:
    fingerprint: DependencyFingerprint = _EMPTY_FP
    facts: list[SlotId] = field(default_factory=list)
    edges: list[tuple[SlotId, ActiveEdge]] = field(default_factory=list)
    redirects: dict[SlotId, ActiveAnchorRedirect] = field(default_factory=dict)


def compute_forward_cone_nodes(
    seeds: Sequence[SlotId],
    out_edges: Mapping[SlotId, Sequence[ActiveEdge]],
) -> tuple[SlotId, ...]:
    """Find the downstream graph closure of the seed slots in stable order."""
    pending = deque(seeds)
    seen = set(seeds)
    while pending:
        for edge in out_edges.get(pending.popleft(), ()):
            if edge.dst not in seen:
                seen.add(edge.dst)
                pending.append(edge.dst)
    return tuple(sorted(seen))


def _redirect_producer_anchor(
    self: IncrementalPointsToSolver,
    anchor: SlotId,
    host_scope: ScopeId,
    verified_sources: Sequence[SlotId],
    direct_val: lattice.ProductLatticeVal,
    cert_id: CertId,
    fp: DependencyFingerprint,
    is_closed_exact: bool,
    all_callers_covered: bool,
) -> bool:
    """Temporarily replace coarse production under a closed certificate."""
    if not (is_closed_exact and all_callers_covered and direct_val.is_closed_exact()):
        msg = "Requires closed exact & universal caller coverage"
        raise TCBInvariantViolationError("UNSAFE_ANCHOR_REDIRECT", str(anchor), msg)
    sources = tuple(verified_sources)
    if (
        anchor in self._fallbacked_anchors
        or fp.tamper_epoch != self._tamper_indexer.current_epoch()
    ):
        return False
    record = self._cert_index.setdefault(cert_id, _Certificate())
    if record.redirects and record.fingerprint != fp:
        return False
    self._publication = None
    record.fingerprint = fp
    record.redirects[anchor] = ActiveAnchorRedirect(cert_id, anchor, object())
    self._suspend_coarse_producers(anchor)
    for src in sources:
        self.add_edge(src, anchor, EdgeKind.CERTIFIED_REDIRECT, cert_id)
    self.add_base_fact(anchor, direct_val, cert_id)
    self._rederive((anchor,))
    self.solve_to_fixpoint()
    return True


def _decrement_incoming_source(self: IncrementalPointsToSolver, src: SlotId, dst: SlotId) -> None:
    counts = self._incoming_sources[dst]
    count = counts[src] - 1
    if count:
        counts[src] = count
        return
    self._ordering.incidence_changed = True
    del counts[src]
    if not counts:
        del self._incoming_sources[dst]


def suspend_coarse_producers_batch(
    self: IncrementalPointsToSolver, anchors: Collection[SlotId]
) -> None:
    """Suspend DEFAULT_COARSE_SUB incoming edges for anchors in O(sum deg_in) via reverse index."""
    target_set = set(anchors)
    if not target_set:
        return
    for anchor in target_set:
        self._suspended_coarse_edges.setdefault(anchor, [])
    candidate_srcs = {
        src for anchor in target_set for src in self._incoming_sources.get(anchor, ())
    }
    coarse_kind = EdgeKind.DEFAULT_COARSE_SUB
    for src in sorted(candidate_srcs):
        edges = self._out_edges.get(src)
        if not edges:
            continue
        kept: list[ActiveEdge] = []
        removed_any = False
        for edge in edges:
            if edge.kind is coarse_kind and edge.dst in target_set:
                self._suspended_coarse_edges[edge.dst].append(edge)
                _decrement_incoming_source(self, src, edge.dst)
                removed_any = True
            else:
                kept.append(edge)
        if removed_any:
            self._out_edges[src] = kept


def _suspend_coarse_producers(self: IncrementalPointsToSolver, anchor: SlotId) -> None:
    suspend_coarse_producers_batch(self, (anchor,))


def _rederive(self: IncrementalPointsToSolver, seeds: Sequence[SlotId]) -> None:
    self._context_returns.clear()
    self._frames.reset()
    self._context_progress = False
    outgoing = {src: list(edges) for src, edges in self._out_edges.items()}
    for src, targets in self._dependencies.items():
        deps = (ActiveEdge(src, dst, EdgeKind.BASE_INCLUSION) for dst in targets)
        outgoing.setdefault(src, []).extend(deps)
    cone = set(compute_forward_cone_nodes(seeds, outgoing))
    for slot in sorted(cone):
        self._vals.pop(slot, None)
        for value, _ in self._base_facts.get(slot, ()):
            self._join_into(slot, value)
    for src in sorted(self._out_edges.keys() - cone):
        for edge in self._out_edges[src]:
            if edge.dst in cone:
                self._join_into(edge.dst, self._slot(src))
    self._callers, self._call_evidence = {}, {}
    self._reset_call_projections()
    self._class_init_bindings.clear()
    self._resumed_generator_expressions.clear()
    self._settled = False


def _remove_certificate(self: IncrementalPointsToSolver, cert_id: CertId) -> None:
    links = self.contracts.release(cert_id)
    record = self._cert_index.pop(cert_id, None)
    if record is None:
        return
    self._publication = None
    affected = set(record.facts) | {edge.dst for _, edge in record.edges}
    for slot in record.facts:
        self._base_facts[slot] = [fact for fact in self._base_facts[slot] if fact[1] != cert_id]
    for src, edge in record.edges:
        self._remove_owned_edge(src, edge)
    for slot in sorted(affected):
        saved = self._suspended_coarse_edges.pop(slot, None)
        if saved is not None:
            self._fallbacked_anchors.add(slot)
            for edge in saved:
                self.add_edge(edge.src, edge.dst, edge.kind, edge.cert_id)
    # Dispatch decisions own a transfer at the call, not a suspended value producer.
    self._rederive(tuple(sorted(affected.union(links))))


def _remove_owned_edge(self: IncrementalPointsToSolver, src: SlotId, edge: ActiveEdge) -> None:
    outgoing = self._out_edges.get(src, [])
    suspended = self._suspended_coarse_edges.get(edge.dst, [])
    if edge in outgoing:
        self._remove_active_edge(edge)
    if edge in suspended:
        suspended.remove(edge)


def _remove_active_edge(self: IncrementalPointsToSolver, edge: ActiveEdge) -> None:
    self._out_edges[edge.src].remove(edge)
    _decrement_incoming_source(self, edge.src, edge.dst)


def _invalidate_certificate(self: IncrementalPointsToSolver, cert_id: CertId) -> None:
    """Remove owned facts and edges, restore coarse edges, and rederive."""
    self._remove_certificate(cert_id)
    self.solve_to_fixpoint()
