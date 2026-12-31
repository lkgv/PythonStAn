"""Neither a successful static check nor a changed selector can erase an old conflict."""

import pytest
from scripts.v31.isolate_reasons import KEYS, TRIALS, check, contradict, decompose


def event():
    return dict(symbol="core.read", incoming_test=1, incoming_retained=0)


def panels():
    return {k: dict(negatives=[] if k.startswith("original") else [event()]) for k in TRIALS}


def test_multiple_conflicts_have_one_stable_identity():
    (row,) = contradict("Library", panels())
    assert row["symbol"] == "core.read" and row["original_S2"] == row["original_O2"] == 0
    assert row["H"] == row["fixed_O2"] == row["S2"] == row["O2"] == 1


@pytest.mark.parametrize("kind", ("repeat", "mismatch", "partial"))
def test_changing_an_observation_is_rejected(kind):
    sources = panels()
    if kind == "repeat":
        sources["full"]["negatives"].append(event())
    if kind == "mismatch":
        sources["S2"]["negatives"][0]["incoming_test"] += 1
    if kind == "partial":
        del sources["original_S2"]
    with pytest.raises(AssertionError):
        list(contradict("Library", sources))


def triplet():
    def state(i):
        return dict({k: i for k in KEYS if k != "unwitnessed"}, exports=2 * i + 1)

    def cell(a, b):
        return dict(changes={"Production": dict(before=state(a), after=state(b))})

    return {
        "original_S2.fixed_S2": cell(13, 3),
        "fixed_S2.S2": cell(3, 8),
        "original_S2.S2": cell(13, 8),
    }


def test_deleting_code_and_rebuilding_the_schedule_can_act_in_opposite_directions():
    steps = list(decompose("P", "S2", "Production", triplet()))
    assert len(steps) == len(KEYS)
    for r in steps:
        assert not check(r)
        assert r["tree_delta"] + r["offer_delta"] == (-10 if r["metric"] == "exports" else -5)
    (r,) = [r for r in steps if r["metric"] == "unwitnessed"]
    assert (r["full_tree"], r["tree_delta"], r["offer_delta"]) == (14, -10, 5)
    with pytest.raises(AssertionError):
        check(dict(r, total_delta=1))


@pytest.mark.parametrize("leg", list(triplet()))
def test_all_three_measurements_reuse_the_same_endpoints(leg):
    edges = triplet()
    edges[leg]["changes"]["Production"]["after"]["hits"] += 1
    with pytest.raises(AssertionError):
        list(decompose("P", "S2", "Production", edges))
