"""Do not conflate different reasons why fallback support can change."""

import pytest
from scripts.v31.breadth_measure import recovered
from scripts.v31.replay_breadth import price, validate_window, verify_rescue


def test_losses_and_restored_edges_are_individually_accounted_for():
    row = recovered(set("abcde"), set("cdefg"), set("abcde"), set("acdfh"))
    assert (row["restored"], row["absent"]) == (1, 1)
    assert (row["retained"], row["sacrificed"]) == (1, 1)
    assert row["additional"] == row["collateral"] == 1
    old = dict(new_hits=2, lost_hits=2)
    verify_rescue(row, old, old)
    with pytest.raises(AssertionError):
        verify_rescue(dict(row, restored=2), old, old)
    with pytest.raises(AssertionError):
        verify_rescue(dict(row, collateral=0), old, old)


def table():
    pair = dict(
        source=dict(before=25, after=25, unchanged=25),
        fallback=dict(before=175, after=175, unchanged=171),
    )
    old = dict(distinct=50, rejected=0, routed=215)
    new = dict(distinct=54, rejected=0, routed=215)
    pre = dict(
        window=200,
        scanned=264,
        cap=175,
        qualified=200,
        original_unique=50,
        preferred_unique=54,
        substitutions=4,
        before="p",
        after="q",
    )
    return dict(pre=pre, old=old, new=new, offers=["static", "static"]), pair


def test_lookahead_work_is_charged_and_extended_reads_not_double_counted():
    row, pair = table()
    record = price("p", "anchor.S2", row, pair)
    assert record["extra_routes_read"] == 49 and record["accepted_changes"] == 4
    row["new"].update(rejected=51, routed=303, distinct=48)
    assert price("p", "anchor.S2", row, pair)["extra_routes_read"] == 88


@pytest.mark.parametrize("item", ["guard", "distinct", "prefix", "source", "capacity"])
def test_changed_control_raises(item):
    row, pair = table()
    if item == "guard":
        row["offers"][0] = "other"
    if item == "distinct":
        row["new"]["distinct"] -= 1
    if item == "prefix":
        row["pre"]["substitutions"] = 0
    if item == "source":
        pair["source"]["unchanged"] -= 1
    if item == "capacity":
        row["pre"]["cap"] = 180
    with pytest.raises(AssertionError):
        validate_window(row, pair)


def test_zero_change_requires_output_identity():
    row, pair = table()
    row["pre"].update(substitutions=0, preferred_unique=50, after="p")
    row["new"]["distinct"] = 50
    pair["emissions"] = ["x", "x"]
    validate_window(row, pair)
    with pytest.raises(AssertionError):
        validate_window(row, dict(pair, emissions=["x", "y"]))
