"""Rank call-graph edges and open-site LLM candidates without pruning sound edges."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from pythonstan.tcb_core.errors import TCBInvariantViolationError
from pythonstan.tcb_core.protocols import RawCallEdgeDTO

_TOP3_RANK_SCORES: Final[tuple[float, float, float]] = (0.68, 0.62, 0.58)
_UNRANKED_HEURISTIC_SCORE: Final = 0.55
_TAIL_HEURISTIC_SCORE: Final = 0.52


@dataclass(frozen=True, slots=True)
class TriageScoreRecord:
    """Pair one unmodified edge with its advisory score and reason."""

    edge: RawCallEdgeDTO
    confidence_score: float
    rationale_tag: str


@dataclass(frozen=True, slots=True)
class OpenSiteCandidateRecord:
    """Store verified LLM candidates in confidence order with Top-1/Top-3 scores."""

    site_key: str
    enclosing_scope: str
    focus_line: int
    ranked_candidates: tuple[str, ...]
    top1_score: float
    top3_score: float
    advisory_score: float = 0.0


@dataclass(frozen=True, slots=True)
class OpenSiteTriageSummary:
    """Aggregate open-site LLM candidate Top-1 and Top-3 ranking metrics."""

    site_count: int
    seeded_site_count: int
    mean_top1_score: float
    mean_top3_score: float
    records: tuple[OpenSiteCandidateRecord, ...]
    mean_advisory_score: float = 0.0


def _normalize_symbol(qualname: str) -> str:
    return qualname.strip().replace(":", ".").removesuffix(".<module>")


def _prior_advisory_score(deduped: Sequence[str]) -> float:
    if not deduped:
        return 0.0
    head_count = min(3, len(deduped))
    return round(sum(_TOP3_RANK_SCORES[:head_count]) / head_count, 4)


def _expand_normalized_refs(reference_targets: frozenset[str]) -> set[str]:
    normalized_refs: set[str] = set()
    for target in reference_targets:
        if target:
            nt = _normalize_symbol(target)
            normalized_refs.add(nt)
            if nt.endswith((".__init__", ".__new__")):
                normalized_refs.add(nt.rsplit(".", 1)[0])
    return normalized_refs


def compute_open_site_rank_scores(
    ranked_candidates: Sequence[str],
    reference_targets: frozenset[str] | None = None,
) -> tuple[float, float]:
    """Compute Top-1 and Top-3 confidence or hit scores for an ordered candidate list."""
    deduped = tuple(dict.fromkeys(c for c in ranked_candidates if c))
    if not deduped:
        return 0.0, 0.0
    if reference_targets is not None:
        normalized_refs = _expand_normalized_refs(reference_targets)
        if not normalized_refs:
            return 0.0, 0.0
        normalized_cands = tuple(_normalize_symbol(cand) for cand in deduped)
        top1 = 1.0 if normalized_cands[0] in normalized_refs else 0.0
        top3 = 1.0 if any(cand in normalized_refs for cand in normalized_cands[:3]) else 0.0
        return top1, top3
    top1_advisory = _TOP3_RANK_SCORES[0]
    top3_advisory = max(top1_advisory, _prior_advisory_score(deduped))
    return top1_advisory, top3_advisory


def _index_reference_targets(
    reference_targets: Mapping[str, frozenset[str]]
) -> dict[str, frozenset[str]]:
    indexed: dict[str, set[str]] = {}
    for raw_key, vals in reference_targets.items():
        clean = {v for v in vals if v}
        if clean:
            indexed.setdefault(raw_key, set()).update(clean)
            indexed.setdefault(_normalize_symbol(raw_key), set()).update(clean)
    return {k: frozenset(v) for k, v in indexed.items()}


def _lookup_site_refs(
    rec: OpenSiteCandidateRecord, indexed: Mapping[str, frozenset[str]]
) -> frozenset[str] | None:
    for probe in (
        rec.site_key,
        _normalize_symbol(rec.site_key),
        rec.enclosing_scope,
        _normalize_symbol(rec.enclosing_scope),
    ):
        if probe and (hit := indexed.get(probe)):
            return hit
    return None


def _mean_pair(records: Sequence[OpenSiteCandidateRecord]) -> tuple[float, float]:
    if not records:
        return 0.0, 0.0
    denom = len(records)
    return (
        round(sum(r.top1_score for r in records) / denom, 4),
        round(sum(r.top3_score for r in records) / denom, 4),
    )


def _evaluate_referenced_sites(
    ordered_recs: Sequence[OpenSiteCandidateRecord],
    reference_targets: Mapping[str, frozenset[str]],
) -> tuple[tuple[OpenSiteCandidateRecord, ...], list[OpenSiteCandidateRecord]]:
    indexed = _index_reference_targets(reference_targets)
    evaluated, scored = list[OpenSiteCandidateRecord](), list[OpenSiteCandidateRecord]()
    for rec in ordered_recs:
        refs = _lookup_site_refs(rec, indexed)
        if rec.ranked_candidates and refs:
            t1, t3 = compute_open_site_rank_scores(rec.ranked_candidates, refs)
            rec = OpenSiteCandidateRecord(
                rec.site_key,
                rec.enclosing_scope,
                rec.focus_line,
                rec.ranked_candidates,
                t1,
                t3,
                rec.advisory_score,
            )
            scored.append(rec)
        evaluated.append(rec)
    return tuple(evaluated), scored


class NonPruningTriageBypass:
    """Offer an advisory ranking over edges and open-site LLM candidates."""

    def __init__(self) -> None:
        """Initialize empty open-site candidate rank tables."""
        self._site_records: dict[str, OpenSiteCandidateRecord] = {}
        self._scoped_ranks: dict[tuple[str, str], int] = {}
        self._global_ranks: dict[str, int] = {}

    def record_open_site_candidates(
        self,
        site_key: str,
        ranked_candidates: Sequence[str],
        *,
        enclosing_scope: str = "",
        focus_line: int = 0,
    ) -> OpenSiteCandidateRecord:
        """Record verified LLM candidates in confidence order (1-based rank)."""
        ordered = tuple(dict.fromkeys(c for c in ranked_candidates if c))
        top1, top3 = compute_open_site_rank_scores(ordered)
        adv = _prior_advisory_score(ordered)
        record = OpenSiteCandidateRecord(
            site_key=site_key,
            enclosing_scope=enclosing_scope,
            focus_line=focus_line,
            ranked_candidates=ordered,
            top1_score=top1,
            top3_score=top3,
            advisory_score=adv,
        )
        self._site_records[site_key] = record
        scope_norm = _normalize_symbol(enclosing_scope)
        for index, cand in enumerate(ordered, start=1):
            norm_cand = _normalize_symbol(cand)
            prev_global = self._global_ranks.get(norm_cand)
            if prev_global is None or index < prev_global:
                self._global_ranks[norm_cand] = index
            if scope_norm:
                scoped_key = (scope_norm, norm_cand)
                prev_scoped = self._scoped_ranks.get(scoped_key)
                if prev_scoped is None or index < prev_scoped:
                    self._scoped_ranks[scoped_key] = index
        return record

    def summarize_open_sites(
        self, reference_targets: Mapping[str, frozenset[str]] | None = None
    ) -> OpenSiteTriageSummary:
        """Summarize Top-1 and Top-3 scores across recorded open sites."""
        if not self._site_records:
            return OpenSiteTriageSummary(0, 0, 0.0, 0.0, (), 0.0)
        ordered_recs = tuple(self._site_records[k] for k in sorted(self._site_records))
        count = len(ordered_recs)
        mean_adv = round(sum(r.advisory_score for r in ordered_recs) / count, 4)
        if reference_targets is None:
            seeded = sum(1 for r in ordered_recs if r.ranked_candidates)
            m1, m3 = _mean_pair(ordered_recs)
            return OpenSiteTriageSummary(count, seeded, m1, m3, ordered_recs, mean_adv)
        evaluated, scored = _evaluate_referenced_sites(ordered_recs, reference_targets)
        m1, m3 = _mean_pair(scored)
        return OpenSiteTriageSummary(count, len(scored), m1, m3, evaluated, mean_adv)

    def _lookup_candidate_rank(self, edge: RawCallEdgeDTO) -> int | None:
        if not self._global_ranks:
            return None
        callee_norm = _normalize_symbol(edge.callee_qualname)
        scope_norm = _normalize_symbol(edge.caller_scope)
        scoped = self._scoped_ranks.get((scope_norm, callee_norm))
        if scoped is not None:
            return scoped
        return self._global_ranks.get(callee_norm)

    def rank_call_graph(
        self, sound_edges: frozenset[RawCallEdgeDTO], caller_open_density: Mapping[str, float]
    ) -> tuple[TriageScoreRecord, ...]:
        """Order the graph by advisory confidence and stable source coordinates."""
        records: list[TriageScoreRecord] = []
        for edge in sound_edges:
            rank = self._lookup_candidate_rank(edge) if edge.provenance == "HeuristicSeed" else None
            strength, reason = compute_edge_confidence_score(
                edge,
                caller_open_density.get(edge.caller_scope, 0.0),
                candidate_rank=rank,
            )
            records.append(TriageScoreRecord(edge, strength, reason))
        return emit_non_pruning_triage_report(sound_edges, records)


def compute_edge_confidence_score(
    edge: RawCallEdgeDTO,
    open_density: float,
    *,
    candidate_rank: int | None = None,
) -> tuple[float, str]:
    """Return the review score and rationale for one edge's provenance."""
    if edge.provenance == "HeuristicSeed":
        if candidate_rank is None or candidate_rank <= 0:
            return _UNRANKED_HEURISTIC_SCORE, "verified_heuristic_seed"
        if candidate_rank == 1:
            return _TOP3_RANK_SCORES[0], "verified_heuristic_top1"
        if candidate_rank <= 3:
            return _TOP3_RANK_SCORES[candidate_rank - 1], "verified_heuristic_top3"
        return _TAIL_HEURISTIC_SCORE, "verified_heuristic_tail"
    if open_density == 0.0:
        return 0.95, "closed_exact"
    return max(0.35, 0.85 - 0.4 * open_density), "open_coexisting"


def emit_non_pruning_triage_report(
    sound_edges: frozenset[RawCallEdgeDTO], records: Sequence[TriageScoreRecord]
) -> tuple[TriageScoreRecord, ...]:
    """Verify exact edge membership and return the stable review order."""
    if len(records) != len(sound_edges) or {record.edge for record in records} != sound_edges:
        raise TCBInvariantViolationError(
            "SOUND_EDGE_DELETED", "NonPruningTriageBypass", "Triage must never prune sound edges"
        )
    return tuple(
        sorted(
            records,
            key=lambda record: (
                -record.confidence_score,
                record.edge.caller_module,
                record.edge.callsite_line,
                record.edge.callee_qualname,
                record.edge.caller_scope,
                record.edge.provenance,
            ),
        )
    )
