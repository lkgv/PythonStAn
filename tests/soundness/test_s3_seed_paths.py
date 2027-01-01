"""A distinct menu miss, correct choice and observable export can coexist."""
from __future__ import annotations

from collections import Counter
import pytest

from scripts.s3 import seed_paths as paths


def row(match=True, pick=1, export=False, accepted=False, ordinary=False):
    return dict(selected=match, n=pick, recovered=export, accepted=accepted, ordinary=export or ordinary)


@pytest.mark.parametrize("selection,source,expected", [
    (row(export=True), "cap", "matching_export"),
    (row(ordinary=True), "cap", "other_export"),
    (row(), "cap", "cap"),
    (row(), "placed", "not_admitted"),
    (row(accepted=True), "placed", "admitted_no_export"),
    (row(False, 0), "empty", "abstained"),
    (row(False), "placed", "wrong"),
    (row(False), "no_ir", "wrong")
])
def test_coverage_precedes_choice_and_placement_reasons(selection, source, expected):
    assert paths.bucket(dict(labels=2, included=1), selection, source) == expected


def test_historical_lookup_licenses_match_beyond_initial_menu():
    c = Counter()
    r = dict(labels=1, included=0, one=False, outside=1, static=row(False), model=row(export=True))
    paths.add(c, r, "model", "placed")
    counts = paths.check(c)
    assert counts["beyond_menu"] == counts["new_coverage"] == counts["choice_and_export_gain"] == 1
    assert counts["uncovered"] == counts["menu"] == 0
    with pytest.raises(AssertionError):
        paths.add(Counter(), dict(r, outside=0), "model", "placed")


def test_export_from_a_different_symbol_is_not_a_selected_gap():
    c = Counter()
    r = dict(labels=2, included=2, one=False, outside=0, static=row(False), model=row(ordinary=True))
    paths.add(c, r, "model", "cap")
    counts = paths.check(c)
    assert counts["other_export"] == counts["other_hit_despite_match"] == 1
    assert counts["selected_gaps"] == counts["matching_export"] == 0


def test_unobserved_is_not_evidence_of_a_miss():
    assert paths.bucket(dict(labels=0), row(False), "cap") == "unobserved"


@pytest.mark.parametrize("reverse", [False, True])
def test_same_match_and_different_placement(reverse):
    a, b = dict(row(), signature="one"), dict(row(export=True), signature="one")
    left, right = ("cap", "placed") if not reverse else ("placed", "cap")
    item = dict(labels=1, positions=1, static=b if reverse else a, model=a if reverse else b)
    direction = "loss" if reverse else "gain"
    assert paths.change(item, left, right) == (direction, "same_cap_to_placed")
    b["signature"] = "two"
    assert paths.change(item, left, right) == (direction, "both_match_different")
    a["selected"] = False
    assert paths.change(item, left, right) == (direction, "match_change")
    b["recovered"] = False
    assert paths.change(item, left, right) == (direction, "other_export")
