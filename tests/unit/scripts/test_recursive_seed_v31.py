"""Distinguish three slots on the same line and the last recursive proposal."""

from itertools import product

import pytest
from scripts.v31.recursive_audit import OTHER, OWNER, account, tuples
from scripts.v31.recursive_effect import adjacency
from scripts.v31.recursive_trial import METHODS, SCOPE, schedule
from scripts.v31.replay_recursive import local


def fixture():
    rows = []
    items = []
    for i, name in enumerate(("x", "y", *METHODS)):
        old = "load" if i < 2 else SCOPE
        rows.append(
            dict(
                key=str(i),
                request=str(i),
                available=True,
                scope=old,
                line=1433,
                column=10 + i,
                allowed=[old, name],
                model=name,
                static=old,
                protected=True,
            )
        )
        items.append(dict(key=str(i), request=str(i), fresh=i != 4))
    return dict(uid=41, source="a", offers=rows), dict(source="a", items=items)


def test_earlier_third_switch_is_held_in_half_of_the_cells():
    plan = schedule(*fixture())
    assert plan["parts"] == [["2"], ["3"], ["4"]]
    assert len(plan["jobs"]) == 16
    before = {(r["arm"], r["mask"]): r["prior"] for r in plan["jobs"] if r["prior"]}
    assert len(before) == 8
    assert before["S2", "110"] == "0011"
    assert before["O2", "001"] == "1100"
    changes = list(adjacency(plan["jobs"]))
    assert len(changes) == 24
    assert all(a[:2] == b[:2] and b[3 + i] == "1" for a, b, i in changes)


@pytest.mark.parametrize(
    "key,value",
    [
        ("scope", "alt"),
        ("column", 12),
        ("line", 1400),
        ("protected", False),
        ("static", "bad"),
        ("model", METHODS[1]),
    ],
)
def test_changing_a_slot_is_detected(key, value):
    table, plan = fixture()
    table["offers"][-1][key] = value
    with pytest.raises(AssertionError):
        schedule(table, plan)


def data(mask):
    getters = {f"m.c.x{i}" for i in range(9)}
    selected = [m if x == "1" else SCOPE for x, m in zip(mask, METHODS, strict=True)]
    entries = [dict(callee=k) for k in selected]
    active = "0" in mask
    raw = {OTHER, *selected}
    case = dict(
        observed=sorted(getters | {*METHODS, OTHER}),
        direct=tuples(raw),
        exported=tuples(raw | getters if active else raw),
        receiver=[[[OWNER] if active else [], True]],
        incoming=tuples({SCOPE} if active else set()),
    )
    return case, mask, entries, getters


def test_loss_of_the_last_false_recursive_seed_is_separate_from_direct_hits():
    result = {s: account(*data(s)) for s in map("".join, product("01", repeat=3))}
    for q in ("011", "101", "110"):
        gained = local(result[q], result["111"])
        assert gained == dict(
            raw_effect=1, export_effect=-8, conditional_effect=1, last_recursive=1
        )
    assert local(result["000"], result["001"])["export_effect"] == 1


@pytest.mark.parametrize("field", ["receiver", "incoming", "observed", "direct", "exported"])
def test_exported_only_property_cannot_be_credited_as_a_native_call(field):
    args = data("010")
    args[0][field] = []
    with pytest.raises(AssertionError):
        account(*args)


def test_adding_a_synthetic_receiver_to_a_non_recursive_case_is_detected():
    args = data("111")
    args[0]["receiver"] = [[[OWNER], True]]
    with pytest.raises(AssertionError):
        account(*args)
