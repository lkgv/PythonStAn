"""Intervene on a fixed selector input without editing original choices."""

import pytest
from scripts.v31.supplement_grid import blends, groups, schedule


def fixture():
    offers = [
        dict(
            key=k,
            request=k,
            allowed=["a", "b"],
            static="a",
            model=v,
            available=True,
            protected=False,
        )
        for k, v in zip("abcdef", ("b", "a", "b", None, "b", "b"), strict=True)
    ]
    return dict(offers=offers, source="x"), dict(
        items=[dict(key=k, request=k, fresh=k != "a") for k in "abcdef"]
    )


def test_grouped_extension_keeps_old_background_and_abstention():
    table, plan = fixture()
    blocks = groups(17, table, plan)
    assert blocks == [list("cdef")]
    changed = blends(table, "S2", blocks, "1")
    assert [r["static"] for r in changed["offers"]] == ["a", "a", "b", None, "b", "b"]
    assert [r["static"] for r in table["offers"]] == ["a"] * 6
    reverse = blends(table, "O2", blocks, "0")
    assert [r["model"] for r in reverse["offers"]] == ["b"] + ["a"] * 5
    assert len(schedule(table, blocks)) == 4


def test_complete_four_factor_design_keeps_controls_once():
    table, plan = fixture()
    factor = groups(41, table, plan)
    assert factor == [[k] for k in "cdef"]
    trials = schedule(table, factor)
    assert len(trials) == 32
    assert [(x["arm"], x["mask"]) for x in trials if x["reuse"]] == [("S2", "0000"), ("O2", "1111")]


def test_empty_panel_needs_only_original_handles():
    table, _ = fixture()
    assert len(schedule(table, [])) == 2 and all(r["reuse"] for r in schedule(table, []))


@pytest.mark.parametrize("mask", ["", "11", "A"])
def test_rejects_bad_switch(mask):
    table, _ = fixture()
    with pytest.raises(ValueError):
        blends(table, "S2", [["c"]], mask)


def test_evidence_cannot_be_expanded():
    table, plan = fixture()
    table["offers"][2]["model"] = "novel"
    with pytest.raises(AssertionError):
        schedule(table, groups(17, table, plan))


def test_unmatched_or_duplicated_keys_do_not_disappear():
    table, _ = fixture()
    with pytest.raises(AssertionError):
        blends(table, "O2", [["z"]], "0")
    with pytest.raises(AssertionError):
        blends(table, "S2", [["c"], ["c"]], "01")
