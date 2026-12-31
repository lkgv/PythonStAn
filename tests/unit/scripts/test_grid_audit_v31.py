"""Reject incomplete switch schedules, attribution shortcuts and invalid bindings."""

from itertools import product

import pytest
from scripts.v31.grid_effect import describe, inspect_pairs, paths, permutation_effects, verify
from scripts.v31.native_report import fingerprint
from scripts.v31.replay_grid import admitted, check_lock
from scripts.v31.supplement_grid import groups, schedule


def test_order_average_counts_effects_of_the_extension_exactly_once():
    result = paths(10, 14, 11, 17, 21, 16)
    verify(result)
    assert result["limited_lead"] == 4
    assert result["complete_lead"] == 5
    assert result["opportunity_static"] == 6 and result["choice_model"] == -5
    assert result["opportunity_model"] == -5 and result["choice_static"] == 6
    assert result["opportunity_average"] == result["choice_average"] == 0.5
    assert result["interaction"] == -11
    with pytest.raises(AssertionError):
        verify(dict(result, choice_average=6))


def test_empty_extension_and_equal_choices_are_distinct():
    assert paths(1, 2, 1, 1, 2, 2)["change"] == 0
    extension = paths(1, 2, 2, 2, 6, 6)
    assert extension["choice_average"] == extension["interaction"] == 0
    assert extension["opportunity_average"] == 3


def fixture():
    return {
        "".join(map(str, bits)): sum(bits) - 9 * bits[2] * bits[3]
        for bits in product(range(2), repeat=4)
    }


def test_four_switch_interaction_is_averaged_over_all_orders():
    values = fixture()
    shares = [describe(x) for x in permutation_effects(values)]
    assert [q["mean"] for q in shares] == [1, 1, -3.5, -3.5]
    assert sum(q["numerator"] for q in shares) == -5 * 24
    assert shares[-1]["negative"] == shares[-1]["positive"] == 12
    assert inspect_pairs(values, 2, 3) == [-9] * 4
    assert inspect_pairs(values, 1, 2) == [0] * 4


def test_interaction_is_reported_for_each_background():
    values = fixture()
    values["1111"] += 1
    assert sorted(inspect_pairs(values, 2, 3)) == [-9, -9, -9, -8]
    del values["0000"]
    with pytest.raises(AssertionError):
        permutation_effects(values)


@pytest.mark.parametrize("field", ("missing", "reuse", "identity", "entries", "seed"))
def test_lock_rejects_relabeling_and_missing_rows(field):
    row = dict(
        key="x", request="r", static="a", model=None, available=True, allowed=["a"], protected=True
    )
    plan = dict(items=[dict(key="x", request="r", fresh=True)])
    table = dict(uid=28, source="h", offers=[row])
    parts = groups(28, table, plan)
    lock = dict(uid=28, conditions=fingerprint(table), parts=parts, jobs=schedule(table, parts))
    assert len(check_lock(28, lock, table, plan)) == 4
    if field == "missing":
        lock["jobs"].pop()
    elif field == "reuse":
        lock["jobs"][0]["reuse"] = False
    elif field == "identity":
        lock["jobs"][0]["identity"] = lock["jobs"][1]["identity"]
    elif field == "entries":
        lock["parts"] = [["other"]]
    else:
        row["protected"] = False
    with pytest.raises(AssertionError):
        check_lock(28, lock, table, plan)


@pytest.mark.parametrize(
    "field,bad",
    [
        ("callee", "x"),
        ("stmt", 4),
        ("slot", 5),
        ("raw", ["Exact"]),
        ("anchor_closed", True),
        ("target_closed", True),
        ("scope", "wrong"),
        ("ports", 0),
        ("kind", ["Unbound"]),
        ("errors", ["missing"]),
        ("action", "abstain"),
        ("opaque", False),
    ],
)
def test_changed_record_or_upgrade_at_a_bound_slot_is_rejected(field, bad):
    decision = dict(scope="b.f", line=1, key="key", model="b.g", static="x")
    assignment = dict(stmt=3, slot=4, offered=True, reason="open")
    entry = dict(
        key="key",
        scope="b.f",
        line=1,
        stmt=3,
        slot=4,
        callee="b.g",
        action="coarse",
        ports=2,
        opaque=True,
        kind=["BoundMethod"],
        raw=["HeuristicSeed"],
        errors=[],
        anchor_closed=False,
        target_closed=False,
    )
    admitted(entry, decision, assignment, "model")
    with pytest.raises(AssertionError):
        admitted(dict(entry, **{field: bad}), decision, assignment, "model")
