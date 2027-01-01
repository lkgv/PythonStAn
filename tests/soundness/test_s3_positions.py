"""Audit seed capacity without turning a skipped candidate into a recalled edge."""
from __future__ import annotations

import pytest

from scripts.s3 import placement, seed_ports


def offer(key, size, atoms=0, *, physical=1, eligible=1, veto=False):
    return dict(ticket=key, size=size, placed=atoms, physical=physical, eligible=eligible, source_veto=veto)


def test_capacity_reserves_only_complete_groups_and_allows_a_later_singleton():
    rows = [offer("a", 2, 2), offer("b", 2), offer("c", 0), offer("d", 1, 1)]
    out = list(seed_ports.identify(rows, 3))
    assert [(x["route"], x["earlier_atoms"]) for x in out] == [
        ("placed", 0), ("cap", 2), ("empty", 2), ("placed", 2)
    ]


@pytest.mark.parametrize("point,outcome", [
    (offer("a", 2, veto=True), "source_veto"),
    (offer("b", 2, physical=0, eligible=0), "no_ir"),
    (offer("c", 2, eligible=0), "no_unique_open"),
    (offer("d", 2, physical=2, eligible=2), "no_unique_open"),
    (offer("e", 0), "empty"),
])
def test_do_not_bill_a_source_or_anchor_failure_to_the_seed_budget(point, outcome):
    assert seed_ports.reason(point, used=200, limit=200) == outcome


def test_native_incomplete_and_cap_exclusions_are_distinct():
    assert seed_ports.reason(offer("e", 2), 198, 200) == "native_group"
    assert seed_ports.reason(offer("e", 2), 199, 200) == "cap"
    with pytest.raises(AssertionError):
        seed_ports.reason(offer("e", 2, 1), 0, 200)


def test_fallback_stop_has_a_separate_counter():
    rows = list(seed_ports.identify([offer("a", 1, 1)], 200))
    stats = {"reviewed": 1, "cap_reached": 1, "routed": 200, "verified": 199,
             "groups": 1, "accepted source atoms": 1}
    seed_ports.prove(rows, stats, True)
    with pytest.raises(AssertionError):
        seed_ports.prove(rows, dict(stats, verified=5), True)


def test_matched_proposal_at_capacity_may_already_be_exported():
    rows = list(seed_ports.identify([offer(str(i), 1, 1) for i in range(200)] +
                                    [offer("200", 1), offer("201", 1)], 200))
    proof = dict(label="L", rows=rows)
    choices = {
        str(i): dict(positions=1, model=dict(n=1, selected=i>=199, accepted=i==199, recovered=i in (199, 200)))
        for i in range(202)
    }
    data = placement.count(proof, choices)
    assert data["matched_cap"] == 2
    assert data["cap_already_recovered"] == data["cap_without_matching_export"] == 1
    assert data["placed_admitted_and_exported"] == 1
    assert data["selected"] == 3
