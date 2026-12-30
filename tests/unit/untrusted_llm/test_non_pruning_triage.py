"""Check stable advisory scores and complete preservation of sound edges."""

from __future__ import annotations

from dataclasses import replace

import pytest

from pythonstan.tcb_core.errors import TCBInvariantViolationError
from pythonstan.tcb_core.protocols import RawCallEdgeDTO
from pythonstan.untrusted_llm.non_pruning_triage import (
    NonPruningTriageBypass,
    TriageScoreRecord,
    compute_edge_confidence_score,
    emit_non_pruning_triage_report,
)


def test_rank_preserves_edges_and_breaks_ties_by_caller_scope() -> None:
    """Open and heuristic edges remain present below stronger exact evidence."""
    first = RawCallEdgeDTO("pkg", "first", 1, "pkg:fn", "Exact")
    second = replace(first, caller_scope="second")
    heuristic = replace(first, provenance="HeuristicSeed", caller_scope="approx")
    opened = replace(first, caller_scope="open")
    sound_edges = frozenset({first, second, heuristic, opened})
    records = NonPruningTriageBypass().rank_call_graph(sound_edges, {"open": 0.25})
    assert tuple(row.edge for row in records) == (first, second, opened, heuristic)
    assert tuple(row.rationale_tag for row in records) == (
        "closed_exact",
        "closed_exact",
        "open_coexisting",
        "verified_heuristic_seed",
    )
    assert tuple(row.confidence_score for row in records) == (0.95, 0.95, 0.75, 0.55)
    assert emit_non_pruning_triage_report(sound_edges, records[::-1]) == records
    assert compute_edge_confidence_score(opened, 2.0) == (0.35, "open_coexisting")


def test_ranking_detects_missing_foreign_and_duplicate_edges() -> None:
    """Altered membership or duplicate rows invalidate a purported edge report."""
    edge = RawCallEdgeDTO("pkg", "caller", 1, "pkg:fn", "Exact")
    expected_other = replace(edge, caller_scope="other")
    unexpected = replace(edge, caller_scope="invented")
    expected = frozenset({edge, expected_other})
    record = TriageScoreRecord(edge, 0.95, "closed_exact")
    foreign = replace(record, edge=unexpected)
    for incomplete in ((record,), (record, record), (record, foreign)):
        with pytest.raises(TCBInvariantViolationError, match="SOUND_EDGE_DELETED"):
            emit_non_pruning_triage_report(expected, incomplete)
