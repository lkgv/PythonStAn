"""Counterfactual queue status requires both graph changes and identical admissions."""

from __future__ import annotations

import pytest
from scripts.v31.queue_checks import check_timing, explain, source_counts, validate_paths
from scripts.v31.replay_completion import paths


def case(timeline, pending=(2, 1, 0)):
    site = dict(
        stmt=101,
        line=88,
        short_pending=pending[0],
        mid_pending=pending[1],
        long_pending=pending[2],
        candidates=[],
    )
    states = [
        dict(export=x, at=[88] if x else [], exact=False, raw=True, heuristic=False, policy=True)
        for x in timeline
    ]
    return dict(caller="example.f", callee="example.a", sites=[site], states=states)


def test_nonmonotone_path_stays_visible():
    rows = [case([False, True, False])]
    validate_paths(15, rows)
    [detail] = list(paths(15, "AO2", rows))
    assert detail["trajectory"] == "-Y-" and detail["pending"] == "YY-"
    assert source_counts(rows, 0, True)["source_lost"] == 0
    assert source_counts(rows, 1, True)["source_lost"] == 1


def test_controls_and_site_evidence():
    p = case([False, False, True])
    assert source_counts([p], 1, True)["recovered_in_policy_control"] == 1
    assert source_counts([p], 1, False)["recovered_in_policy_control"] == 0
    assert source_counts([p], 1, False)["recovered_at_line"] == 1
    assert explain([p], 1)["recovered_supported_line"] == 0
    p["sites"][0]["candidates"] = [["one", False], ["two", True]]
    assert explain([p], 1)["recovered_supported_line"] == 1
    assert explain([p], 1)["recovered_ambiguous"] == 1


def test_pending_by_occurrence():
    rows = [case([False, False, False], (3, 1, 1))]
    a = source_counts(rows, 0, False)
    assert a["missing_still_deferred"] == a["source_advanced"] == 1
    assert source_counts(rows, 1, False)["source_advanced"] == 0


@pytest.mark.parametrize("mode", ["duplicates", "ghost", "line", "flags", "trend", "spurious"])
def test_impossible_record(mode):
    q = case([False, False, True])
    rows = [q]
    if mode == "duplicates":
        rows.append(q)
    elif mode == "ghost":
        q["states"][0]["exact"] = True
    elif mode == "line":
        q["states"][2]["at"] = [94]
    elif mode == "flags":
        q["states"][2]["export"] = 1
    elif mode == "trend":
        q["sites"][0]["long_pending"] = 2
    elif mode == "spurious":
        q["sites"][0]["candidates"] = [["x", True]]
    with pytest.raises(AssertionError):
        validate_paths(15, rows)


def test_reuse_only_completed_measurements():
    short = dict(limit=60, perf=dict(deferred=2))
    mid = dict(limit=300, perf=dict(deferred=1))
    with pytest.raises(AssertionError):
        check_timing(15, "H", [short, mid, mid], [])


def test_changed_admissions_fail_even_given_a_longer_run():
    short = dict(limit=60, accepted="a")
    mid = dict(limit=300, accepted="a", perf=dict(deferred=2))
    final = dict(limit=3600, accepted="b")
    with pytest.raises(AssertionError):
        check_timing(15, "H", [short, mid, final], [])
