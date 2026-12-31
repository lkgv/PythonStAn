"""Control differences distinguish a deferred queue entry from a model-unique gain."""

from collections import Counter

import pytest
from scripts.v31.budget_delta import Window, _check, quantify

PAIR = ("pkg.run", "pkg.call")


def window(pending, provenance=None, line=31, source=True, raw=False):
    exports = [[*PAIR, line, provenance]] if provenance else []
    accepted = [["pkg.run", 31, 77, 33, "pkg:call", True]]
    if source:
        accepted[0].append("source")
    q = dict(visited=6 - len(pending), scheduled=6, deferred=len(pending), deferred_stmt=pending)
    rec = dict(accepted=accepted, edges=exports, max_queries=200, local_budget=q)
    return Window(
        rec,
        {PAIR} if exports else set(),
        {PAIR} if provenance == "Exact" else set(),
        Counter(pending),
        {PAIR} if raw else set(),
    )


def test_deferred_recovery_is_also_exported_by_both_controls():
    early = window([77, 3, 77])
    late = window([77], "Exact", raw=True)
    r = quantify(early, late, "Production", {PAIR}, late, late)
    assert r["source_recovered"] == r["recovered_exact"] == r["recovered_at_line"] == 1
    assert r["advanced"] == 2 and r["recovered_advanced"] == 1
    assert r["recovered_in_short_raw"] == 0 and r["recovered_in_long_raw"] == 1
    assert r["recovered_in_policy_control"] == r["recovered_in_H"] == 1


def test_other_line_non_exact_and_ineligible_deferral():
    x = window([13, 14, 15])
    y = window([], "HeuristicSeed", line=51, raw=True)
    r = quantify(x, y, "All", {PAIR}, x, x)
    assert r["source_recovered"] == 1
    assert r["recovered_exact"] == r["recovered_at_line"] == r["recovered_advanced"] == 0
    assert r["source_advanced"] == r["recovered_in_H"] == 0


def test_static_fallback_not_counted_as_model_proposal():
    x = window([77], source=False)
    y = window([], "Exact", source=False)
    r = quantify(x, y, "Production", {PAIR}, x, x)
    assert r["new_hits"] == r["proposals_observed"] == 1
    assert r["source_observed"] == r["source_recovered"] == 0


def test_losses_retained_and_repeated_coordinates_match_only_once():
    x = window([77, 77, 77], "Exact")
    y = window([77])
    r = quantify(x, y, "Production", {PAIR}, x, x)
    assert r["lost_hits"] == r["source_lost"] == r["missing_still_deferred"] == 1
    assert r["source_short"] == 1 and r["source_long"] == 0


@pytest.mark.parametrize("edit", ["decisions", "queries", "length", "suffix", "more_work"])
def test_not_a_matched_window(edit):
    x = window([77, 3, 4])
    y = window([4])
    if edit == "decisions":
        x.record["accepted"][0][2] = 12
    elif edit == "queries":
        x.record["max_queries"] = 100
    elif edit == "length":
        x.record["local_budget"]["scheduled"] = 5
    elif edit == "suffix":
        y = window([77])
    else:
        y = window([4, 77, 3, 4])
    with pytest.raises(AssertionError):
        _check(x, y)
