"""Confirm query identity, visit logs and non-overlapping graph effects."""

from __future__ import annotations

import pytest
from scripts.v31.queue_attribution import classify, menu_at
from scripts.v31.queue_cost import project, workrow
from scripts.v31.queue_trace import LIMIT, transfer
from scripts.v31.replay_queue import change_row


def item(i):
    return [
        "caller",
        i,
        i + 1,
        "CallCallee",
        "RuntimeType",
        "UpperBound",
        ["anchor", i, "slot", []],
    ]


def test_matching_uses_the_destination_session():
    objects = [object() for i in range(LIMIT * 2)]
    pool = [item(i) for i in range(len(objects))]
    requested = [item(i) for i in range(LIMIT * 2 - 1, -1, -2)]
    selected = transfer(objects, pool, requested)
    assert all(a is b for a, b in zip(selected, objects[::-2], strict=True))


@pytest.mark.parametrize("index", [0, 1, 2, 3, 4, 5, 6])
def test_matching_checks_every_query_component(index):
    pool = [item(i) for i in range(LIMIT)]
    requested = [item(i) for i in range(LIMIT)]
    requested[0][index] = "different"
    with pytest.raises(AssertionError):
        transfer(range(LIMIT), pool, requested)


def test_no_ambiguous_matches_or_omissions():
    requested = [item(i) for i in range(LIMIT)]
    with pytest.raises(AssertionError):
        transfer(range(LIMIT + 1), requested + [item(0)], requested)
    with pytest.raises(AssertionError):
        transfer(range(LIMIT), requested, [item(3)] * LIMIT)
    with pytest.raises(AssertionError):
        transfer(range(LIMIT), requested, requested[1:])


def test_journal_distinguishes_tag_replacement_from_pair_gain():
    old = ["x", "y", 5, "HeuristicSeed"]
    new = ["x", "y", 5, "Exact"]
    event = dict(
        query=item(5),
        accepted=True,
        changes=[["test", ["Param", 1, "p", []]]],
        watchdog=False,
        slice=dict(truncated=False, statements=4, upstream=False),
        added=[new],
        removed=[old],
    )
    project([old], [event], [new])
    row = workrow(event)
    assert row["adds"] == row["removes"] == 1 and row["plus"] == row["minus"]


def test_no_double_use_or_lost_rows():
    row = ["x", "y", 6, "Exact"]
    event = dict(added=[row], removed=[])
    with pytest.raises(AssertionError):
        project([], [event, event], [row])
    with pytest.raises(AssertionError):
        project([], [], [row])
    with pytest.raises(AssertionError):
        project([], [dict(removed=[row], added=[])], [])


def test_menu_match_is_typed_and_scope_specific():
    rows = [item(1)[:5], item(2)[:5], item(3)[:5]]
    rows[1][0] = "different"
    rows[2][3] = "Value"
    assert menu_at({"menu": {"3": rows}}, "caller", {1, 2, 3}, 3) == [1]


def test_global_and_direct_classification():
    x = dict(global_export=True, local_selected=False)
    y = dict(global_export=False, local_selected=True)
    assert classify(dict(direction="lost", reference=x, counterpart=y)) == "global_only_in_winner"
    x["global_export"] = False
    assert classify(dict(direction="gained", reference=x, counterpart=y)) == "local_menu_differs"


def test_restore_keep_and_new_differences_are_separate():
    def case(direction, present):
        return dict(
            production=True, direction=direction, stages={"AO2_hmenu": {"present": present}}
        )

    def trial(gain, loss):
        return {"All": {"direct": dict(new_hits=gain, lost_hits=loss)}}

    studies = dict(
        base=trial(2, 2), source_only=trial(0, 0), exchange=trial(2, 1), residual=trial(2, 1)
    )
    data = dict(
        cases=[case(d, v) for d in ("gained", "lost") for v in (True, False)],
        more=[dict(production=False)],
        missing=[],
        studies=studies,
        source_changes=[],
    )
    result = change_row(data, "All")
    assert result["restored"] == result["retained"] == result["other_gain"] == 1
    assert result["still_missing"] == result["forgone"] == 1
