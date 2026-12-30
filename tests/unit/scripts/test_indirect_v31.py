"""Test bounded directed reachability independently of solver implementation."""

from __future__ import annotations

from itertools import product

import pytest
from scripts.v31.indirect import adjacency, evaluate, levels, ratios, single_view
from scripts.v31.replay_indirect import validate


def brute(edges, start, n):
    reached = set()
    front = {start}
    for _ in range(n):
        front = {v for u, v in edges if u in front}
        reached.update(front)
    reached.discard(start)
    return reached


def test_every_three_vertex_digraph():
    alphabet = "abc"
    all_edges = list(product(alphabet, repeat=2))
    for mask in range(2 ** len(all_edges)):
        g = {k for i, k in enumerate(all_edges) if mask & (1 << i)}
        graph = adjacency(g)
        for root in alphabet:
            banned = {v for u, v in g if u == root}
            for k, s in levels(graph, root, banned).items():
                assert s == brute(g, root, k) - banned


def test_cycles_and_cutoff():
    graph = adjacency(set(zip("abcdef", "bcdefg", strict=True)) | {("c", "a"), ("a", "a")})
    r = levels(graph, "a", {"a", "b"})
    assert r[3] == set("cd") and r[5] == set("cdef")


def test_three_distinct_kinds_of_support():
    truth = {("a", "b"), ("b", "c")}
    h = {("a", "c"), ("a", "x"), ("x", "c")}
    arms = {"control": (truth, truth), "H": (h, h), "mixed": (truth, {("a", "b")})}
    metrics = evaluate(truth, arms)
    for k in (3, 5):
        ref = metrics["H", k]
        assert ref["starts"] == 2 and ref["indirect_starts"] == 1
        assert ref["predictions"] == 2 and ref["unsupported"] == 1
        assert ref["matched_endpoints"] == ref["shortcut_only"] == 1
        assert ref["supported"] == ref["exact_supported"] == 0
        assert metrics["mixed", k]["supported"] == 1
        assert metrics["mixed", k]["exact_supported"] == 0
        assert metrics["control", k]["exact_supported"] == 1
        assert metrics["control", k]["origins_ahead"] == 1
        assert metrics["control", k]["unsupported_lost"] == 1


def test_equal_counts_can_hide_origin_turnover():
    t = {("w", "x"), ("x", "y"), ("x", "z")}
    a = t - {("x", "z")}
    b = t - {("x", "y")}
    r = evaluate(t, {"H": (a, a), "A": (b, b)})["A", 3]
    assert r["origins_different"] == 1 and r["origins_ahead"] == r["origins_behind"] == 0
    assert r["supported_gained"] == r["supported_lost"] == 1


def test_test_scope_inside_path_removed_before_traversal():
    graph = {("p.a", "tests.m.b"), ("tests.m.b", "p.c"), ("p.b", "p.c")}
    data = {"H": dict(edges=[(*q, 2, "Exact") for q in graph])}
    obs, arms = single_view(data, "Production", graph)
    assert obs == {("p.b", "p.c")}
    assert evaluate(obs, arms)["H", 3]["supported"] == 0
    obs, arms = single_view(data, "All", graph)
    assert evaluate(obs, arms)["H", 3]["supported"] == 1


def test_zero_denominator_has_no_score():
    x = {("a", "a")}
    row = evaluate(x, {"H": (x, x)})["H", 3]
    assert all(r is None for r in ratios(row).values())


def test_no_unwitnessed_bridges_in_supported_count():
    t = {("a", "b"), ("b", "c")}
    h = {("a", "q"), ("q", "c")}
    row = evaluate(t, {"H": (h, h)})["H", 3]
    assert row["shortcut_only"] == 1 and row["supported"] == 0


def test_reject_bad_exact_edges():
    with pytest.raises(AssertionError):
        evaluate({("a", "b")}, {"H": (set(), {("a", "c")})})


@pytest.mark.parametrize(
    "name",
    [
        "supported",
        "exact_supported",
        "matched_endpoints",
        "unsupported",
        "origins_lost",
        "reference",
    ],
)
def test_accounting_disallows_overclaim(name):
    t = {("a", "b"), ("b", "c")}
    row = evaluate(t, {"H": (t, t)})["H", 3]
    ref = dict(row, arm="H")
    validate(ref, ref)
    bad = dict(ref)
    bad[name] += 1
    with pytest.raises(AssertionError):
        validate(bad, ref)
