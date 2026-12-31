"""Checks for anonymous expression-level evidence and native verification visits."""
from __future__ import annotations

from collections import Counter

import pytest

from scripts.s3 import claim_evidence as facts, claim_summary as summary


def item(chosen, observed, checks=None, final=(), coordinate=(2,)):
    k = "first"
    op = dict(reason="request" if chosen else "abstain", members=len(chosen))
    r = dict(span="a"*64, members=facts.opaque(k, chosen), seen=facts.opaque(k, observed),
             sites=list(coordinate), children=[])
    return summary.analyze(k, r, op, {2: Counter(checks or {})}, {2: final})


def test_hash_salt_stops_linkage_across_requests_and_merges_aliases():
    a = facts.opaque("alpha", ["src.pkg.Name", "pkg.Name"])
    assert len(a) == 1 and a == facts.opaque("alpha", ["pkg.Name"])
    assert a != facts.opaque("beta", ["pkg.Name"])


def test_missing_witness_is_unassessed_even_with_a_native_proof():
    t = item(["a"], [], {"verified": 4}, ["a"])
    summary.consistency(t)
    assert t["supported"] == t["supported_nominee"] == t["unevaluated_nomination"] == 1
    assert t["matched"] == t["matched_pairs"] == t["unmatched_nomination"] == 0


def test_repeated_visits_withdrawals_and_no_position_are_distinct():
    x = item(["a"], ["a", "b"], {"refused": 2, "verified": 1})
    y = item(["a"], ["a"], coordinate=[])
    z = item(["a"], ["a"], {"refused": 5})
    t = Counter()
    for item_counts in (x, y, z):
        t.update(item_counts)
    summary.consistency(t)
    assert t["matched"] == 3 and t["matched_visited"] == 2
    assert t["matched_verified_without_publication"] == t["matched_no_direct"] == t["matched_refused"] == 1
    assert t["matched_published"] == 0 and t["observed_subset"] == 2


def test_only_the_nominated_member_with_a_witness_counts():
    t = item(["a", "b"], ["b", "c"], {"verified": 1}, ["a", "b"])
    summary.consistency(t)
    assert t["matched_published"] == t["matched_pairs"] == 1
    assert t["witness_pairs"] == 2 and t["observed_subset"] == 0
    with pytest.raises(AssertionError):
        item([], ["b"], {"verified": 1})
