"""Tests for post-hoc question alignment, missed-pair counting and veto profiles."""
from __future__ import annotations

from collections import Counter

import pytest

from scripts.s3 import demand_headroom as h

A, B, C = "a" * 64, "b" * 64, "c" * 64


def questions():
    return {
        A: dict(members=["x", "y"], seen=["y", "x"], sites=[1]),
        B: dict(members=["z"], seen=["z"], sites=[2]),
        C: dict(members=["q"], seen=[], sites=[]),
    }


def arm(events=()):
    sites = dict(layout="stamps", known=[2])
    return dict(label_order="labels", inputs="inputs", execution=dict(directions=events),
                views={"All": dict(values=dict(labels=80)),
                       "Production": dict(values=dict(labels=10), sites=sites)})


def test_sparse_full_build_ordinals_are_valid_in_production():
    links = [[A, 22], [A, 79], [B, 22]]
    pair_ids = h.align(questions(), links, 80)
    assert pair_ids == {A: {22, 79}, B: {22}}
    for bad in (links[:-1], links + [[C, 3]], links[::-1], [[A, 22], [A, 22], [B, 22]],
                [[A, 22], [A, 80], [B, 22]], [[A, True], [A, 22], [B, 22]], [[A, -1], [A, 3], [B, 2]]):
        with pytest.raises(AssertionError):
            h.align(questions(), bad, 80)


def test_private_extract_is_only_a_bridge_and_flags_are_recomputed():
    original = dict(key=A, index=6, stmts=[2], slots=1, reached=1, export=1, joint=0)
    assert h.crosswalk([original]) == [[A, 6]]
    with pytest.raises(AssertionError):
        h.crosswalk([dict(original, text="private")])
    row = dict(request=A, pair=6, sites="[2]", slots=1, attempts=4, baseline_export=1, baseline_joint=0)
    h.verify_extract([original], [row])
    for key, value in (("stmts", [4]), ("slots", 2), ("reached", 0), ("export", 0), ("joint", 1)):
        with pytest.raises(AssertionError):
            h.verify_extract([dict(original, **{key: value})], [row])


def test_overlapping_subgroups_do_not_inflate_the_pair_ceiling():
    directed = arm([(1, "refused", "validate@7", 3), (1, "refused", "order@2", 2)])
    links = [[A, 22], [A, 79], [B, 22]]
    cases = list(h.observations(6, questions(), links, arm(), directed))
    matches = list(h.annotated(cases, dict(exported={79}, joint=set()), dict(exported={22, 79}, joint={22})))
    assert len(matches) == 3
    assert [r["state"] for r in matches] == ["refused", "refused", "unvisited"]
    assert [r["anchor"] for r in matches] == ["empty", "empty", "known"]
    assert [r["guided_joint"] for r in matches] == [1, 0, 1]
    missing = dict(export={(6, 22)}, joint={(6, 22), (6, 79)})
    totals = h.summarize(cases, missing)
    assert (totals["nominated"], totals["matched"], totals["reached"]) == (3, 2, 1)
    assert (totals["matched_instances"], totals["pairs"]) == (3, 2)
    assert (totals["export_missing"], totals["joint_missing"]) == (1, 2)
    assert totals["export_reached"] == totals["export_refused_only"] == totals["export_mixed"] == 1
    assert totals["joint_empty_only"] == 1 and totals["joint_known_only"] == 0
    strata, reasons = h.breakdown(cases, missing)
    assert sum(c["nominated"] for c in strata) == 3
    assert sum(r["checks"] for r in reasons) == 5
    assert sum(r["export_missing"] for r in reasons) == 2  # Same missed pair at two vetoes.
    assert all(r["matched"] == 1 for r in reasons)


def test_identical_ordinals_in_different_projects_are_distinct():
    links = [[A, 22], [A, 79], [B, 22]]
    records = [r for u in (6, 39) for r in h.observations(u, questions(), links, arm(), arm())]
    missing = dict(export={(6, 22), (39, 22)}, joint={(6, 22), (39, 22)})
    stats = h.summarize(records, missing)
    assert (stats["matched_instances"], stats["pairs"], stats["export_missing"]) == (6, 4, 2)
    assert stats["joint_unreached"] == 2 and stats["joint_refused_only"] == 0


def test_approval_after_refusal_is_not_a_veto_or_a_publication():
    calls = {1: Counter({("verified", "RequestedFieldInvocation"): 1, ("refused", "gate@1"): 3})}
    row = h.classify(questions()[A], calls, set())
    assert row == dict(state="verified", anchor="empty", attempts=4, reasons={"gate@1": 3})
    records = [dict(uid=6, request=A, slots=1, sites=[1], witnessed=True, pairs={2}, **row)]
    missing = dict(export={(6, 2)}, joint={(6, 2)})
    strata, vetoes = h.breakdown(records, missing)
    assert strata[0]["export_verified"] == 1 and not vetoes
    no_hit = dict(exported=set(), joint=set())
    annotated, = h.annotated(records, no_hit, no_hit)
    assert annotated["guided_export"] == annotated["guided_joint"] == 0


def test_unmapped_sites_and_unwitnessed_nominations_are_distinct():
    assert h.classify(questions()[C], {}, set())["state"] == "no_direct"
    assert h.classify(questions()[A], {}, set())["state"] == "unvisited"
    for k in ("inputs", "label_order"):
        with pytest.raises(AssertionError):
            list(h.observations(6, {}, [], arm(), dict(arm(), **{k: "changed"})))
    with pytest.raises(AssertionError):
        h.directions(arm([(1, "refused", "path / private", 1)]))
