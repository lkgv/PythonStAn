"""Regression tests for read-only anchor screening, data accounting and failure modes."""

from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest
from scripts.v31.anchor_guard import Anchor, Controlled, decision, inventory, unversioned
from scripts.v31.anchor_measure import admissions, record_changes
from scripts.v31.replay_anchor import screen, validate_site
from scripts.v31.trial_tables import difference, queue


def baseline(**changes):
    return replace(Anchor(8, 1, True, 0, 0, 1, False), **changes)


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({}, "open"),
        ({"ports": 0}, "closed_or_empty"),
        ({"ports": 0, "exact": 1}, "closed_or_empty"),
        ({"exact": 1}, "exact_atom"),
        ({"heuristic": 1}, "open"),
        ({"ranked": False}, "unavailable"),
        ({"exact_edge": True}, "exact_edge"),
    ],
)
def test_shield_decisions_replay_without_symbol_access(changes, reason):
    item = decision([8], {8: baseline(**changes)})
    assert item["reason"] == reason
    assert screen(dict(item, offered=True)) == (reason == "open")
    with pytest.raises(AssertionError):
        screen(dict(item, offered=True, reason="edited"))


@pytest.mark.parametrize(
    "ids,states,why",
    [
        ([], {}, "ambiguous_span"),
        ([8, 9], {8: baseline()}, "ambiguous_span"),
        ([8], {}, "no_unique_anchor"),
        ([8], {8: baseline(stmt=9)}, "no_unique_anchor"),
    ],
)
def test_missing_and_non_unique_inputs_fail_closed(ids, states, why):
    item = decision(ids, states)
    assert item["reason"] == why and not screen(dict(item, offered=True))


def symbols():
    items = [
        NS(kind=NS(value=tag), owner_id=owner, version_tag=version)
        for tag, owner, version in [
            ("CallTargetAnchor", 7, 1),
            ("CallTargetAnchor", 8, 0),
            ("CallTargetAnchor", 9, 0),
            ("CallTargetAnchor", 9, 0),
            ("Local", 10, 0),
        ]
    ]
    return NS(get_slot=items.__getitem__, slot_count=lambda: len(items))


def test_inventory_requires_unique_unversioned_owner_and_stable_publication():
    intern = symbols()
    assert unversioned(intern) == {8: 1}
    flag = object()
    current = NS(
        settled_publication=lambda: flag,
        _budget_exhausted=False,
        call_edges_by_statement=lambda: [
            (7, NS(provenance="Exact")),
            (8, NS(provenance="HeuristicSeed")),
        ],
        get_slot_val=lambda i: NS(v_exact=(), v_heur=(), omega_open=(i,)),
    )
    ports = [(1, 8, 0)]
    assert inventory(current, intern, ports) == {8: baseline()}
    assert not inventory(current, intern, {})[8].ranked
    current.call_edges_by_statement = lambda: [(8, NS(provenance="Exact"))]
    assert inventory(current, intern, ports)[8].exact_edge
    current._budget_exhausted = True
    assert inventory(current, intern, ports) == {}
    current._budget_exhausted = False
    current.settled_publication = iter((object(), object())).__next__
    assert inventory(current, intern, ports) == {}


def test_filter_touches_only_protected_calls_and_keeps_abstentions():
    site = NS(host=NS(name="h"), node=NS(lineno=3, col_offset=4, end_lineno=3, end_col_offset=9))
    guard = Controlled(
        None, [("a", site, "x", True), ("b", site, None, True), ("c", site, "z", False)], "coarse"
    )
    scope = ("h", 3, 4, 3, 9)
    with patch("scripts.v31.anchor_guard.locations", return_value={scope: [8]}):
        assert guard.filter_rows(None) == [(site, "x", True), (site, "z", False)]
        guard.facts = {8: baseline()}
        assert guard.filter_rows(None) == [(site, "x", False), (site, "z", False)]
    assert set(guard.evidence) == {"a", "b"} and not guard.evidence["b"]["offered"]
    guard.used = True
    with pytest.raises(RuntimeError):
        guard.propose_verified_seeds([], None, None, None)
    with pytest.raises(RuntimeError):
        guard.inspect(lambda v, i: [])(None, None)


def test_excluded_ticket_cannot_be_credited_for_same_line_export():
    item = dict(decision([8], {8: baseline(exact=1)}), offered=True)
    res = dict(
        target="x", matched=True, line=True, installed=False, action="none", tags=[], exported=True
    )
    fact = ({"static": "x"}, {"x"}, {"x"})
    score = validate_site(item, res, fact, "static")
    assert score["line_match"] and not score["admitted_line_export"]
    with pytest.raises(AssertionError):
        validate_site(item, dict(res, installed=True, action="plain"), fact, "static")


def test_count_diff_exposes_losses_even_with_constant_closed_count():
    def graph(name):
        return {"types": [["p", "s", "l", [name], False]], "edges": [["s", name, 7, "Exact"]]}

    assert record_changes(graph("a"), graph("b"), "All") == {
        "closed": {"lost": 1, "gained": 1},
        "exact_rows": {"lost": 1, "gained": 1},
    }


def test_cap_counts_accepted_receipts_separately_from_application():
    def seeds(count):
        return dict(
            activation={"open_seed_accepted": 1},
            accepted=[["a", 5, 2, 1, "b", True, "source"], ["c", 3, 4, 7, "d", False]]
            + [["f", k, k, k, "g", True] for k in range(count)],
        )

    out = admissions((seeds(199), seeds(198)))
    assert out["accepted"] == [200, 199] and out["applied"] == [1, 1]
    assert out["fallback"]["unchanged"] == 198 and out["source"]["unchanged"] == 1
    with pytest.raises(AssertionError):
        admissions((seeds(200), seeds(0)))


def test_queue_and_precision_proxy():
    row = dict(
        hits=8,
        old_hits=9,
        exports=10,
        old_exports=13,
        exact_hits=4,
        old_exact_hits=4,
        supported=19,
        old_supported=15,
        unsupported=37,
        old_unsupported=45,
    )
    result = difference(row)
    assert result["gain"] == -1 and result["unmatched_delta"] == -2 and result["share_pct"] == 80
    q = dict(visited=198, deferred=2, scheduled=200, cpu_limit_ms=3600000)
    queue(q, "local")
    with pytest.raises(AssertionError):
        queue(q, "global")
    with pytest.raises(AssertionError):
        queue(dict(q, visited=200), "local")
