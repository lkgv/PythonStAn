"""Recreate the locked routes, budget, gains and losses without model access."""

import csv

import pytest
from scripts.s3 import agile_rule_results as r, report_agile_rules as show


def one(uid, pair, *, old=False, earlier=False, seen=True, aligned=True):
    return dict(
        uid=uid,
        choices=[
            dict(
                identity=pair,
                old=old,
                earlier=earlier,
                seen=seen,
                aligned=seen and aligned,
                primary=seen and aligned,
            )
        ],
    )


def test_paired_identity_and_scope():
    data = dict(
        a=one(6, "x"),
        b=one(6, "x", aligned=False),
        c=one(39, "x"),
        d=one(39, "z", old=True),
        e=one(40, "p", earlier=True),
        f=one(40, "q", seen=False),
    )
    picks = [(s, 0) for s in data]
    total = r.measured(data, picks, "all")
    assert len(total["distinct"]) == 5 and len(total["aligned"]) == len(total["hits"]) == 4
    assert r.measured(data, picks, "increment")["hits"] == {(6, "x"), (39, "x"), (40, "p")}
    assert r.measured(data, picks, "residual")["hits"] == {(6, "x"), (39, "x")}
    assert r.measured(data, [("b", 0)], "residual")["aligned"] == set()
    with pytest.raises(ValueError):
        r.measured(data, picks, "other")
    data["f"]["choices"][0]["aligned"] = True
    with pytest.raises(AssertionError):
        r.measured(data, picks, "residual")


def test_joint_decision():
    base = dict(hits=4, retained=7, aligned=3)
    plus = dict(hits=8, retained=14, aligned=4)
    assert show.decide(plus, base)
    assert not show.decide(plus | dict(retained=15), base)
    assert not show.decide(plus | dict(aligned=3), base)
    assert not show.decide(plus | dict(hits=4, retained=4), base)
    assert not show.decide(plus, dict(hits=0, retained=0, aligned=0))


def test_aggregate_and_gain_checks():
    sites = {}
    directions = {}
    for u in r.U:
        a, b = f"{u}a", f"{u}b"
        sites[a] = one(u, "p")
        sites[b] = one(u, "q", seen=u == r.U[0])
        for q in r.z.BUDGETS:
            for k in r.z.NAMES:
                directions[f"{k}.{u}.{q}"] = [(a if k == "consensus" else b, 0)]
    stats = list(r.stats(sites, directions))
    ix = r.verify(stats)
    row = ix["All9", 4, "residual", "remove_votes"]
    assert (row["hits_gained"], row["hits_lost"]) == (9, 1)
    flip = show.tests(ix, "remove_votes", 4, "hits")
    assert (flip["net"], flip["tail"], flip["space"]) == (8, 2, 256)
    assert (flip["wins"], flip["ties"], flip["losses"]) == (8, 1, 0)
    assert (flip["minimum"], flip["maximum"]) == (7, 8)
    row["hits_lost"] = 0
    with pytest.raises(AssertionError):
        r.verify(stats)


def test_cost_conservation():
    with r.a.COST.open() as f:
        receipts = list(csv.DictReader(f))
    rows, totals = show.settlement(receipts)
    assert len(rows) == 4843 and totals["full"] == 46_282_442_322
    with pytest.raises(AssertionError):
        show.settlement(receipts[:-1])


def test_reproduce_all_schedules_and_report():
    show.main(False)
