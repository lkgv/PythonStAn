"""Exercise the conjunctive decision and keep all observed denominators fixed."""
from copy import deepcopy

import pytest

from scripts.s3 import study_verdict as verdict


def test_recovery_uses_unrounded_ratios_not_displayed_values_or_edge_totals():
    before = dict(labels=1_000_000, exported_hits=500_000, exported=1_000_000, joint_hits=3, wrong1=0, wrong5=0)
    after = dict(before, exported_hits=500_001, exported=1_000_002)
    key = ("Dev9", "full", "Production")
    data = {(*key, "P0"): before, (*key, "L"): after}
    result = verdict.recovery(data, *key)
    assert result["recall"] and not result["share"]
    after["exported"] -= 1
    assert verdict.recovery(data, *key)["share"]
    after["labels"] -= 1
    with pytest.raises(AssertionError):
        verdict.recovery(data, *key)


def test_alternative_root_false_silence_is_a_library_safety_failure():
    key = ("Dev6", "library", "Production")
    complete = dict.fromkeys(verdict.SAFETY, 0)
    complete.update(closed=20, checked=5, exits=4)
    arms = {(*key, name): dict(complete, residual=int(name in ("C0", "CL")))
            for name in ("P0", "L", "C0", "CL")}
    report = verdict.safety(arms, *key)
    assert report["zero"] and report["separated"]
    for count in ("residual", "false_silences", "dead", "convention_false_silence_count",
                  "inclusive_false_silence_count"):
        other = deepcopy(arms)
        other[(*key, "P0")][count] += 1
        assert not verdict.safety(other, *key)["zero"]


def test_quarantine_separates_attempt_and_admission_mismatches():
    rows = []
    for uid in ("6", "39", "40", "46"):
        item = {k + "_" + name: 2 for k in verdict.SPLIT for name in ("shared", "split")}
        item["wrong5_split"] = 1
        rows.append(dict(item, uid=uid, view="Production", same_plan="True",
                         same_attempts=str(uid != "6"), same_admissions=str(uid != "39")))
    large, same, extra = verdict.split(rows)
    assert large["projects"] == [6, 39, 40]
    assert same["projects"] == [40] and extra["projects"] == [46]
    assert all(r["fewer_five"] for r in (large, same, extra))
    rows[-1]["same_plan"] = "False"
    with pytest.raises(AssertionError):
        list(verdict.split(rows))
