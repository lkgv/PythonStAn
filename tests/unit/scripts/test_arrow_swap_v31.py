"""Single-query controls preserve cardinality and all unchanged positions."""

import pytest
from scripts.v31.queue_cost import entry
from scripts.v31.queue_swap import CONTROL, INCOMING, choose, exchange
from scripts.v31.queue_trace import keys
from scripts.v31.replay_swap import expected_labels, focus_row, summary, validate_pairs
from scripts.v31.swap_effect import tracked


def query(sid):
    return ["host", sid, 9, "CallCallee", "Callee", "Local", ["anchor", sid, "", []]]


def fixture():
    left = [query(i) for i in range(200)]
    right = list(left)
    left[94] = query(INCOMING)
    right[117] = query(CONTROL)
    data = {}
    for label, items in (("H", left), ("AO2", right)):
        data[label] = dict(pool=list(map(entry, items)), selected=keys(items))
    return left, right, data


@pytest.mark.parametrize(("arm", "position"), [("H", 94), ("AO2", 117)])
@pytest.mark.parametrize(("mode", "delta"), [("swap", 0), ("drop", 1)])
def test_stable_original_others(arm, position, mode, delta):
    h, a, data = fixture()
    source, i, other = choose(h, a, arm)
    assert i == position
    picked = exchange(source, i, other, mode == "drop")
    assert len(picked) == 200 - delta and picked[:i] == source[:i]
    assert picked[i + 1 - delta :] == source[i + 1 :]
    assert keys(picked) == expected_labels(arm + "_" + mode, data)
    assert expected_labels("AO2_repeat", data) == keys(h)


def test_control_refuses_any_later_exclusive_position_or_duplicate():
    h, a, _ = fixture()
    a[-1] = query(100005)
    with pytest.raises(AssertionError):
        choose(h, a, "H")
    a[-1] = a[117]
    with pytest.raises(AssertionError):
        choose(h, a, "H")
    with pytest.raises(AssertionError):
        exchange(h, 94, h[-1], True)


def test_visit_cannot_follow_a_dropped_query():
    rec = {"selected": ["a", "b"], "work": [dict(query="b", accepted=False)]}
    assert focus_row("H", rec, 7, "b")["visit"] == 1
    assert focus_row("H", rec, 7, "b")["position"] == 2
    assert focus_row("H", rec, 7, "c")["visit"] == 0
    rec["selected"] = ["a"]
    with pytest.raises(AssertionError):
        focus_row("H", rec, 7, "b")


def test_only_changing_observed_pairs_appear_once():
    def raw(labels):
        rows = [["x", name, 2, "Exact"] for name in labels]
        return {"edges": rows, "raw": rows}

    rows = tracked(
        {"H": raw("abcd"), "AO2": raw("abd"), "H_swap": raw("bcf"), "AO2_swap": raw("cf")},
        {("x", s) for s in "abcf"},
    )
    assert len(rows) == 4
    case = next(r for r in rows if r["published"] == ["AO2_swap", "H", "H_swap"])
    info = dict(cases=[dict(id=case["id"], stages={"H": dict(present=True)})])
    validate_pairs(info, rows)
    with pytest.raises(AssertionError):
        validate_pairs(info, rows + [case])
    case["exact"].append("AO2")
    with pytest.raises(AssertionError):
        validate_pairs(info, rows)


def test_recovery_of_h_only_is_separate_from_new_gain():
    def row(key, labels):
        return dict(id=key, published=labels)

    rows = [
        row("x", ["H", "AO2_swap"]),
        row("y", ["AO2"]),
        row("z", ["AO2_swap"]),
        row("w", ["H", "AO2"]),
    ]
    counts = dict(
        hits=2,
        exports=12,
        exact_hits=0,
        closed_typed=1,
        supported=2,
        exact_supported=0,
        unsupported=40,
    )
    result = dict(before=counts, after=counts, direct=dict(new_hits=2, lost_hits=2))
    score = summary("All", rows, "AO2", "AO2_swap", result)
    assert score["h_only_gain"] == score["other_gain"] == 1
    assert score["ao_only_loss"] == score["other_loss"] == 1
