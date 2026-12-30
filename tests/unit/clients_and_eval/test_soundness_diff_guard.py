"""Tests for concrete missing items and explicit boundary attribution."""

from __future__ import annotations

import pytest

from pythonstan.clients_and_eval.call_graph_client import NormalizedCallEdge
from pythonstan.clients_and_eval.dynamic_truth_tracer import DynamicTraceBundle
from pythonstan.clients_and_eval.soundness_diff_guard import (
    FalseNegativeAlert,
    SoundnessDiffGuard,
    bisect_fn_introducing_stage,
)
from pythonstan.clients_and_eval.type_inference_client import NormalizedTypeRecord

pytestmark = pytest.mark.tier0


def test_reports_closed_edge_and_type_misses_with_exact_denominators() -> None:
    types = (NormalizedTypeRecord("pkg", "f", "a", ("builtins.int",), False),)
    static = frozenset({NormalizedCallEdge("pkg", "pkg.f", 1, "pkg:g", "Exact")})
    truth = DynamicTraceBundle(
        "pkg",
        frozenset({("pkg.f", "pkg.g"), ("pkg.f", "pkg.h"), ("external", "pkg.g")}),
        {("pkg", "f", "a"): frozenset({"int", "str"})},
        1,
        False,
    )
    result = SoundnessDiffGuard().audit(types, static, {"pkg.f": False}, truth)
    assert not result.passed_soundness
    assert result.cg_observed_recall == 1 / 3
    assert result.type_observed_recall == 1 / 2
    assert [bug.kind for bug in result.closed_bugs] == ["CLOSED_SOUNDNESS_BUG"] * 2
    assert [bug.location for bug in result.closed_bugs] == ["pkg.f", "pkg::f::a"]
    assert [bug.missing_item for bug in result.closed_bugs] == ["pkg.h", "builtins.str"]
    assert [(gap.kind, gap.location) for gap in result.open_gaps] == [
        ("OPEN_UNMATERIALIZED_GAP", "external")
    ]


def test_missing_and_alias_mixed_evidence_remains_open() -> None:
    truth = DynamicTraceBundle(
        "pkg",
        frozenset({("pkg.f", "pkg:g")}),
        {("pkg", "f", "x"): frozenset({"pkg.D"}), ("pkg", "f", "y"): frozenset({"str"})},
        0,
        False,
    )
    records = (
        NormalizedTypeRecord("pkg", "f", "x", ("pkg.C",), False),
        NormalizedTypeRecord("pkg", "f", "x", ("pkg.B",), True),
    )
    report = SoundnessDiffGuard().audit(
        records, frozenset(), {"pkg.f": False, "pkg:f": True}, truth
    )
    assert report.passed_soundness
    assert len(report.open_gaps) == 3
    assert not report.closed_bugs


def test_baseline_hit_pairs_flags_monotone_regression_even_when_caller_is_open() -> None:
    truth = DynamicTraceBundle(
        "pkg",
        frozenset({("pkg.f", "pkg.g"), ("pkg.f", "pkg.unmaterialized")}),
        {},
        1,
        False,
    )
    report = SoundnessDiffGuard().audit(
        (),
        frozenset(),
        {"pkg.f": True},
        truth,
        baseline_hit_pairs=frozenset({("pkg:f", "pkg:g")}),
    )
    assert not report.passed_soundness
    assert report.closed_bugs == (
        FalseNegativeAlert("CLOSED_SOUNDNESS_BUG", "pkg.f", "pkg.g", "MonotoneRegression"),
    )
    assert report.open_gaps == (
        FalseNegativeAlert("OPEN_UNMATERIALIZED_GAP", "pkg.f", "pkg.unmaterialized", "Unlocalized"),
    )


def test_empty_observation_sets_keep_unit_recall() -> None:
    result = SoundnessDiffGuard().audit(
        (), frozenset(), {}, DynamicTraceBundle("pkg", frozenset(), {}, 0, False)
    )
    assert result.passed_soundness
    assert result.closed_bugs == result.open_gaps == ()
    assert result.cg_observed_recall == result.type_observed_recall == 1.0


@pytest.mark.parametrize(
    ("observed", "stage"),
    [
        ((True, True, True, True), "NoFailure"),
        ((False, False, False, False), "Frontend_or_Stage1_Base"),
        ((True, True, False, False), "Stage2_SMT_or_Stage4_Backfill"),
        ((True, True, True, False), "Stage3_LLM"),
        ((True, False, True, False), "Stage3_LLM_or_Integration"),
    ],
)
def test_localizes_stage_of_first_missing_observation(
    observed: tuple[bool, bool, bool, bool], stage: str
) -> None:
    assert bisect_fn_introducing_stage(*observed) == stage
