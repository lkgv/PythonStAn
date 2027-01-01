"""Native negative checks and collapse are two distinct interventions."""
from __future__ import annotations

import pytest

from scripts.s3 import native_controls as controls
from scripts.v31.fp_silence import NEG, UNKNOWN


def pair(arm, key):
    reach = dict(before={"pkg.f": NEG, "pkg.g": NEG}, after={"pkg.f": UNKNOWN, "pkg.g": NEG},
                 withdrawn={"pkg.f": "read"})
    row = controls.record(dict(uid=6, reach=reach), {"pkg.f", "pkg.unknown"}, "Production")
    official = row["after" if arm == "L" else "before"]
    closed = dict(retained=1, missed=[], checked=1)
    neg = dict(native={"combined": official}, closed_policy=closed)
    obj = dict(uid=6, mode="library", label=arm, views={"Production": dict(negatives=neg)}, receipt=key)
    return obj, {"Production": row}


def test_identical_graph_can_show_reported_difference():
    a, left = pair("L", "left")
    b, right = pair("CL", "right")
    data = dict(left=left, right=right)
    r = controls.compare((a, b), data, "Production", "L", "false_silences")
    assert r["registered_gap"] == 1 and r["gap_before"] == r["gap_after"] == 0
    assert r["observed"] == 2 and r["protected_checked"] == r["merged_checked"] == 1
    assert r["merged_removed"] == r["protected_removed"] == 1
    assert controls.compare((a, b), data, "Production", "L", "negatives")["protected_after"] == 1


def test_mismatched_negative_or_denominator_fails():
    row, data = pair("CL", "one")
    data["Production"]["after"]["failures"] = ["unseen"]
    with pytest.raises(AssertionError):
        controls.verify(row, "Production", data["Production"])
    row, data = pair("L", "two")
    data["Production"]["before"]["omitted"] += 1
    with pytest.raises(AssertionError):
        controls.verify(row, "Production", data["Production"])
