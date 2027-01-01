"""Reconstruct the experimental engine and reconcile paid calls before scoring."""

from __future__ import annotations

import csv

import pytest
from scripts.s3 import agile_coupled as c, agile_spending as s
from scripts.v31.s3_tables import read


@pytest.fixture(scope="module")
def source():
    return read(c.FILE)


def test_full_snapshot(source):
    v = c.restore(source, c.parent())
    assert c.v.source(v) == c.SOURCE
    assert c.v.base.sha(source["launcher"]) == c.audit(source)["launcher"]
    assert all(k in v for k in c.TESTS)


@pytest.mark.parametrize("field", ["source", "parent", "plan", "rules", "lock", "launcher"])
def test_reject_unsealed(source, field):
    with pytest.raises(AssertionError):
        c.audit(dict(source, **{field: "invalid"}))


def test_pairs(source):
    plan = c.audit(source)
    assert len(plan["cells"]) == 63
    policy = plan["policy"]
    assert policy["s6xg"][:-1] == policy["s6xk"][:-1]
    assert policy["s6xg"][:4] == policy["s6xd"][:4] == policy["s6xe"][:4]
    assert policy["s6xe"][4] == "all"
    assert set(policy["s6xz"][:-1]) == {None}
    assert policy["s6xm"][2:5] == ["static"] * 3
    assert policy["s6xa"][2:5] == ["allocate"] * 3


def test_invoices():
    s.check(4)
    latest = s.check(5)
    assert latest["attempts"] == 4549
    files = dict(latest["ledgers"])
    for key in ("carry08", "designs"):
        files[key] = c.v.checksum(c.P / f"scale3_agile_{key}_cost.csv")
    rows = s.audit(files)
    assert len(rows) == 4843 and all(x["finish"] == "stop" for x in rows)
    assert s.p.money(s.meter.INHERITED + sum(int(x["peak"]) for x in rows)) == "46.282442322"
    assert sum(int(x["valid"]) for x in rows[-108:]) == 108


def test_anonymous_cards():
    obj = read(c.rules.OUT)
    design = read(c.rules.d.DEST)
    assert c.v.checksum(c.rules.d.DEST) == obj["plan"]
    assert obj["invoices"] == c.v.checksum(c.rules.COST)
    assert len(obj["ballots"]) == 108
    assert obj["routes"] == c.Q
    assert len(obj["features"]) == 15891
    with c.rules.COST.open() as fd:
        index = {row["request"]: row for row in csv.DictReader(fd)}
    for ballot, job in zip(obj["ballots"], design["requests"], strict=True):
        uid, name, ans = ballot
        row = index[job["request"]]
        assert uid == job["uid"] == int(row["uid"])
        assert name == job["role"] == row["role"]
        assert c.rules.d.parse(c.rules.p.canonical(ans)) == ans
