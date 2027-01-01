"""The exploratory sweep can only consume its own anchors and matched controls."""
from copy import deepcopy

import pytest

from scripts.s3 import study_sweep as sw
from scripts.v31.fp_domain import digest


def example():
    group = dict(mode="full", uid=17, arms=[
        dict(label=a, k=200, receipt="R-" + a, views={"Production": {}})
        for a in ("B", "P0", "L", "CL", "C0")
    ])
    rows = {"R-" + a: {"Production": {}} for a in ("P0", "L", "C0", "CL")}
    return group, dict(group=digest(group), controls=rows, library={})


def test_join_requires_same_cell_and_score_stage(monkeypatch):
    group, valid = example()
    events = []
    monkeypatch.setattr(sw.native_controls, "verify",
                        lambda arm, view, _: events.append((arm["label"], view)))
    assert sw.validate(group, valid) == valid
    assert sorted(events) == [(k, "Production") for k in ("C0", "CL", "L", "P0")]
    bad = deepcopy(valid)
    bad["controls"]["R-B"] = bad["controls"].pop("R-P0")
    with pytest.raises(AssertionError):
        sw.validate(group, bad)
    bad = deepcopy(valid)
    del bad["controls"]["R-L"]["Production"]
    with pytest.raises(AssertionError):
        sw.validate(group, bad)
    with pytest.raises(AssertionError):
        sw.validate(group, dict(valid, library={"extra": {}}))
    with pytest.raises(AssertionError):
        sw.validate(dict(group, uid=41), valid)


def test_sweep_outputs_cannot_land_on_original_files(monkeypatch):
    events = []
    monkeypatch.setattr(sw.tables, "emit", lambda *args: events.append(args))
    sw.emit("native_worklist", [0], False)
    assert events == [("s6b_native_worklist", [0], False)]
    for suffix in ("", "a/b", "../../views", "summary.csv", "a\\b"):
        with pytest.raises(AssertionError):
            sw.emit(suffix, [0], True)


def test_sweep_preserves_graph_and_stage_crossing(monkeypatch):
    group, valid = example()
    monkeypatch.setattr(sw.native_controls, "verify", lambda *args: None)
    for arm in group["arms"]:
        arm["k"] = 512
    with pytest.raises(AssertionError):
        sw.validate(group, dict(valid, group=digest(group)))
