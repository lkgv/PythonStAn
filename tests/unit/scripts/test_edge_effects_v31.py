"""Distinguish a single sufficient change from shared and joint dependencies."""

from __future__ import annotations

from copy import deepcopy

import pytest
from scripts.v31.indirect_edges import analyze, detail, evidence, pattern
from scripts.v31.replay_indirect_edges import check_separation, recount


def report(old, new, observed, view="Production"):
    gain, changes = analyze(old, new, observed)
    edges = [
        detail(view == "Production", edge, data, new, set(), set())
        for edge, data in changes.items()
    ]
    return dict(
        view=view, queries=evidence(gain, changes, view), edges=edges, counts=pattern(gain, changes)
    )


def test_chain_needs_two_edges():
    d = {("a", "b"), ("b", "c")}
    row = report(set(), d, d)
    result = recount(row)
    assert result["no_single_edge"] == 1 and result["one_sufficient"] == 0
    assert result["several_necessary"] == 1 and result["any_necessary"] == 1
    assert result["both"] == 0


def test_one_suffices_and_is_needed():
    d = {("a", "b"), ("b", "c"), ("a", "x")}
    row = report({("a", "b")}, d, d)
    result = recount(row)
    assert result["one_sufficient"] == result["any_necessary"] == result["both"] == 1
    assert result["direct_changes"] == 2


def test_substitute_direct_changes():
    d = {("a", "b"), ("b", "z"), ("a", "c"), ("c", "z")}
    row = report({("a", "b"), ("a", "c")}, d, d)
    result = recount(row)
    assert result["several_sufficient"] == 1 and result["any_necessary"] == 0
    assert result["largest_single"] == 1 and result["largest_necessary"] == 0


def test_direct_endpoint_omitted_in_both_views():
    d = {("a", "b"), ("b", "z"), ("a", "z")}
    row = report(set(), d, d)
    assert recount(row)["endpoints"] == 0


def test_nongold_universe_is_rejected():
    with pytest.raises(AssertionError):
        analyze(set(), {("a", "b")}, set())


def test_hidden_origin_and_replayed_counts():
    d = {("a", "b"), ("b", "z")}
    row = report({("a", "b")}, d, d, "All")
    assert recount(row)["one_sufficient"] == 1
    assert all(not r["scope"] for r in row["edges"]) and not row["queries"][0]["caller"]
    with pytest.raises(AssertionError):
        check_separation([row | dict(project="PyJWT", direction="gain")])


@pytest.mark.parametrize(
    "what", ["sufficient", "necessary", "duplicate", "counts", "caller", "scope"]
)
def test_inconsistent_controls(what):
    d = {("a", "b"), ("b", "z")}
    row = deepcopy(report({("a", "b")}, d, d))
    if what in ("sufficient", "necessary"):
        row["queries"][0][what].clear()
    elif what == "duplicate":
        row["queries"] *= 2
    elif what == "counts":
        row["counts"]["largest_single"] = 13
    elif what == "caller":
        row["queries"][0]["caller"] = "changed"
    else:
        row["edges"][0]["scope"][0] = "changed"
    with pytest.raises(AssertionError):
        recount(row)
