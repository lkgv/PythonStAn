"""The native CPU budget timer covers more than descriptor evaluation."""
from __future__ import annotations

import pytest

from scripts.s3 import cluster_review, local_timing
from scripts.s3.cluster_accounting import account
from tests.soundness.test_s3_cluster_accounting import inputs


def fixture(n, issued, seen):
    plan, raw, groups, desc = inputs(n, issued, seen)
    order = ("cpu_limit_ms", "cpu_used_ms", "scheduled", "visited", "deferred", "deferred_stmt")
    raw["projection"]["telemetry"][0][1].sort(key=lambda pair: order.index(pair[0]))
    if issued > 250:
        groups = [list(range(i, min(i+3, issued))) for i in range(0, issued, 3)]
    plan.update(eligible=n+13, outside=13)
    plan = account(plan, raw, groups, desc)
    m = dict(scheduled=n, visited=seen, local_ms=11, deadline=n-seen,
             interpreted=seen, local_cpu_ns=7_100_000)
    run = dict(uid=6, mode="library", label="Uniform", k=n, measures=m,
               execution=dict(schedule=plan), receipt="example")
    return run, raw["projection"]["telemetry"]


@pytest.mark.parametrize(("n", "issued", "seen"), [(512, 250, 247), (200, 200, 178), (512, 512, 512)])
def test_same_native_event_and_distinct_timers(n, issued, seen):
    row, fields = fixture(n, issued, seen)
    a = cluster_review.totals(row)
    b = local_timing.measure(row, fields)
    assert a["withheld"] == b["withheld"] == n-issued
    assert a["cpu_deferred"] == b["cpu_deferred"] == issued-seen
    assert b["difference_ns"] == 3_900_000
    assert b["cold_slices"] is None
    fields.append(("additive_rounds", [("rounds", 1), ("facts", 3)]))
    assert local_timing.measure(row, fields)["additive_facts"] == 3


def test_incoherent_native_event_is_not_a_latency_observation():
    row, fields = fixture(512, 250, 247)
    fields[0][1][2] = ("scheduled", 251)
    with pytest.raises(AssertionError):
        local_timing.measure(row, fields)
    row["execution"]["schedule"]["cluster_accounting"]["timed"] = []
    with pytest.raises(AssertionError):
        cluster_review.totals(row)


def test_sweep_never_includes_dev_anchors_in_the_panel_sum(monkeypatch):
    rows = []
    for mode in ("full", "library"):
        for cap in local_timing.CAPS:
            for arm in local_timing.SCHEDULERS:
                for uid in local_timing.PANEL:
                    rows.append(dict(mode=mode, k=str(cap), arm=arm, uid=str(uid), local_ms="1000",
                                     evaluation_ns="500000000", difference_ns="500000000", evaluations="1",
                                     cold_slices="1", additive_rounds="0", additive_facts="0"))
    rows.append(dict(rows[0], k="200", arm="L", uid="15", local_ms="9000"))
    monkeypatch.setattr(local_timing, "read", lambda name: rows)
    report = local_timing.summary()
    assert report.count("3.000") == 36 and "12.000" not in report
    rows.pop(0)
    with pytest.raises(AssertionError):
        local_timing.summary()
