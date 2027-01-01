"""Account for withdrawn predictions even if a type assertion stops failing."""
from copy import deepcopy

import pytest

from scripts.s3 import study_membership as membership


def test_forfeited_closures_remain_charged_when_the_observation_is_covered():
    old = [set(), {"x"}, {"y"}, {"x", "y"}]
    before = dict(enumerate([1, 1, 3, 1, 2, 1, 1, 0]))
    after = dict(enumerate([-1, -3, -1, 0, 2, 3, 1, -1]))
    metrics = membership.costs(before, after, old, old, {0, 6}, {0, 5}, {4})
    assert metrics["reopened_errors"] == metrics["reopened_missing"] == 1
    assert metrics["reopened_lost_members"] == metrics["reopened_wider"] == 1
    assert metrics["reopened_identical"] == 1
    assert metrics["reopened_observed_subset"] == 2 and metrics["reopened_clean"] == 2
    assert metrics["retained_errors"] == metrics["retained_external"] == 1
    assert metrics["prior_clean"] == 4
    assert metrics["removed_clean"] == 1 and metrics["retained_clean"] == 1
    with pytest.raises(AssertionError):
        membership.costs(before, after, old, old, {0}, {7}, set())
    with pytest.raises(AssertionError):
        membership.costs(before, after, old, old, {0}, {1}, {1})


def test_incident_labels_and_positive_sets_are_checked_after_reopening():
    entries = [
        dict(site=[tag], state=state, predicted=pred, missed=missing, production=prod)
        for tag, state, pred, missing, prod in [
            ("a", "open", ["X"], [], True), ("b", "open", ["X"], ["Y"], True),
            ("c", "closed", ["Y"], ["Z"], False), ("d", "absent", [], ["W"], True)
        ]
    ]
    obs = membership.snapshot(entries, {(x,): i for i, x in enumerate("abcd")}, {0, 1, 3})
    assert obs["positive_misses"] == [1, 2]
    out = dict(production=[0, 1, 3], outputs={"P0": dict(obs, states=[-1, -1, 2, 0])})
    sets = [set(), {membership.digest("X")}, {membership.digest("Y")}]
    views = {"P": {"values": dict(closed_violations=0, open_misses=1)}}
    row = dict(label="P0", views=views)
    codes = {0: -1, 1: -1, 3: 0}
    assert membership.verify(out, row, "P", codes, sets) == {1}
    bad = deepcopy(out)
    bad["outputs"]["P0"]["rechecks"]["0"]["predicted"] = ["Y"]
    with pytest.raises(AssertionError):
        membership.verify(bad, row, "P", codes, sets)
    bad = deepcopy(out)
    bad["outputs"]["P0"]["positive_misses"].append(3)
    with pytest.raises(AssertionError):
        membership.verify(bad, row, "P", codes, sets)
