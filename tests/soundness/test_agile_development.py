"""Published paired identities, coverage, work, provenance and cost invariants."""

import csv

import pytest
from scripts.s3 import (
    agile_contracts as active,
    agile_native as n,
    agile_spending as spending,
    report_agile_contracts as contracts,
    report_agile_native as r,
)


def test_nine_vs_matched():
    data = n.verify(n.read(n.named("nine")))
    panels = data["panels"]
    for k, totals in {
        "C": (4028, 10911, 3300, 3101),
        "Matched": (4957, 13340, 3314, 3160),
        "Guided": (5009, 13264, 3314, 3160),
    }.items():
        t = r.tally(panels, k, "Production")
        assert (
            tuple(t[key] for key in ("exported_hits", "exported", "exact_hits", "joint_hits"))
            == totals
        )
        assert t["labels"] == 6716 and t["closed"] == 3084
        assert t["false_silences"] == t["dead"] == t["residual"] == 0
    for field, delta in (("exported", (79, 27)), ("exact", (0, 0)), ("joint", (0, 0))):
        assert r.paired(panels, "Production", field)[1:] == delta
    r.main("nine", False)


def test_mono_requires_same_target_and_heuristic_duplicate():
    site = dict(
        stmt=4, scope="a", span=[1, 0, 1, 4], mono=True, closed=True, exact=["a.f"], heuristic=[]
    )
    raw = dict(projection=dict(sites=[site]))
    mono, after = dict(sites=dict(mono=[4])), dict(sites=dict(mono=[]))
    value = dict(site, mono=False, heuristic=["a.f"])
    new = dict(projection=dict(sites=[value]))
    assert len(n.mono_loss(raw, new, mono, after)) == 1
    value["heuristic"] = ["b.g"]
    with pytest.raises(AssertionError):
        n.mono_loss(raw, new, mono, after)


def test_contract_cost_and_sets():
    src = active.read(active.LOCK)
    scores = list(contracts.combine(active.verify(src, active.design())))
    assert [r["total"] for r in scores] == [2589, 4532, 71247, 812, 1423, 11959]
    assert [r["joint_hits"] for r in scores] == [1013, 1032, 1032, 786, 786, 786]
    assert (
        contracts.text(src, active.verify(src, active.design()), scores)
        == contracts.OUT.read_text()
    )


def test_cost_checkpoint():
    data = spending.check(6)
    assert data["attempts"] == 5243 and data["inclusive"] == "47.706986082"
    with (active.v.P / "scale3_agile_duo00_cost.csv").open() as fp:
        payments = list(csv.DictReader(fp))
    assert len(payments) == 400
    assert sum(int(x["valid"]) for x in payments) == 339
    assert sum(int(x["peak"]) for x in payments) == 1424543760
