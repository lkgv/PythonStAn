"""Recompute controls and shared-pair outcomes without access to the provider."""

from copy import deepcopy

import pytest
from scripts.s3 import agile_routed_results as d, report_agile_routed as r


def test_nested_decisions_and_costs():
    report = r.run("inner")
    assert "303 attempts" in report
    totals, charges, rows = d.tables("inner", False)
    assert len(charges) == len(rows) == 303 and sum(int(t["valid"]) for t in charges) == 302
    assert {t["finish"] for t in charges} == {"stop"}
    assert sum(int(t["peak"]) for t in charges) == 491812764
    assert sum(int(t["picked"]) for t in charges) == 180
    assert sum(t["answers"] == [] for t in rows) == 143
    index = r.indexes(totals)
    for scope in ("increment", "residual"):

        def stats(arm, scope=scope):
            return index("All9", arm, scope)

        assert (stats("model")["observed"], stats("model")["aligned"]) == (78, 78)
        assert (stats("model")["pairs"], stats("allocate")["pairs"]) == (134, 134)
        assert (stats("all")["pairs"], stats("all")["observed"]) == (625, 85)
        for policy, n in (
            ("native", 68),
            ("static", 68),
            ("allocate", 56),
            ("hash", 57),
            ("original", 62),
            ("scatter", 15),
        ):
            assert stats(policy)["picks"] == 180 and stats(policy)["observed"] == n
        assert (stats("allocate")["model_only"], stats("allocate")["control_only"]) == (23, 1)
        assert (stats("static")["model_only"], stats("static")["control_only"]) == (10, 0)
        assert [index(f"p{u}", "allocate", scope)["net"] for u in r.PROJECT] == [
            0,
            5,
            15,
            0,
            2,
            0,
            0,
            0,
            0,
        ]
        assert r.review(index, "allocate", scope)[1:4] == (3, 6, 0)


@pytest.mark.parametrize("name", ["model", "allocate", "static", "native", "native_first"])
def test_prevent_control_substitution(name):
    rec = d.read(d.record("inner"))
    row = next(t for t in rec["decisions"].values() if t["assignment"][name])
    row["assignment"][name].clear()
    rec["assignments"] = d.f.stable({k: t["assignment"] for k, t in rec["decisions"].items()})
    with pytest.raises(AssertionError):
        d.validate("inner", rec)


def test_overlap_and_alignment():
    choice = dict(identity="a", old=False, earlier=True, seen=True, aligned=False, primary=False)
    row = dict(uid=6, assignment={"model": [0]}, choices=[choice])
    also = deepcopy(row)
    also["choices"][0]["aligned"] = True
    rows = [row, also, dict(row, uid=39)]
    assert len(d.collect(rows, "model", "total")) == 2
    assert not d.collect(rows, "model", "residual")
    result = next(d.totals(rows, ("model",), "increment"))
    assert (result["observed"], result["aligned"], result["picks"]) == (2, 1, 3)
    with pytest.raises(ValueError):
        d.collect(rows, "model", "partial")


def test_continuation_cannot_reuse_pilot_choices():
    digest, entries, slices = d.routing.source("extension")
    assert len(entries) == 3770 and len(slices) == 9 and len(digest) == 64
    assert {r["group"] for r in entries}.isdisjoint(d.read(d.old.RESULT)["decisions"])
    assert d.routing.arms("extension") == d.old.rules.ARMS
    with pytest.raises(ValueError):
        d.routing.source(slices[0])
