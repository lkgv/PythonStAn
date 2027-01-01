"""A treatment-level difference can overlap several leave-one-out changes."""
from __future__ import annotations

import pytest

from scripts.s3 import attribution


def fixture():
    return {
        "L": {1, 2, 3, 4, 5},
        "P0": {4, 5, 6, 7, 8},
        "-A": {1, 3, 4, 8, 9},
        "-V": {1, 4, 5, 7, 8},
        "-O": {1, 2, 4, 5, 7, 8},
    }


def test_gross_swaps_can_cancel_and_overlap():
    data = fixture()
    attribution.check_intersections(data)
    added = attribution.membership(data, "joint", "gain", {3})
    dropped = attribution.membership(data, "joint", "loss", {3})
    assert added["count"] == dropped["count"] == 3
    assert added["only_none"] == added["only_AV"] == added["only_VO"] == 1
    assert added["supported"] == 1 and dropped["supported"] == 0
    assert dropped["only_none"] == dropped["only_VO"] == dropped["only_AVO"] == 1
    assert added["multiple"] == 2 and dropped["multiple"] == 2
    assert dropped["also_in_Scan"] == ""


def test_cannot_claim_current_joint_support_at_a_lost_joint_edge():
    with pytest.raises(AssertionError):
        attribution.membership(fixture(), "joint", "loss", {7})


def test_differing_truth_orders_cannot_be_joined():
    hits = {k: [2] for k in (*attribution.MEASURES, "linked")}
    view = dict(values=dict(labels=3, joint_hits=1, exact_hits=1, exported_hits=1), hits=hits)
    arms = [dict(k=200, label=label, label_order="a", inputs="test",
                 views={"Production": view}) for label in attribution.REQUIRED]
    groups = [dict(uid=6, mode="full", arms=arms)]
    assert set(attribution.cohort(arms, "Production", "joint")) == set(attribution.REQUIRED)
    arms[-1]["label_order"] = "b"
    with pytest.raises(AssertionError):
        list(attribution.rows(groups))
