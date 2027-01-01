"""Append a reviewed supplemental spending checkpoint. No network operations."""

from __future__ import annotations

import csv
import sys
from collections import Counter
from contextlib import closing

from scripts.s3 import agile_budget as meter
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.s3_freeze import checksum
from scripts.v31.s3_tables import read

p = meter.p


def path(n):
    assert type(n) is int and n > 1
    return meter.PUB / f"scale3_agile_review_{n}.json"


def audit(files):
    rows = []
    for name, expected in files.items():
        assert name.isidentifier() and name.isascii() and name.islower()
        receipt = meter.PUB / f"scale3_agile_{name}_cost.csv"
        assert checksum(receipt) == expected
        with receipt.open(newline="") as stream:
            rows.extend(list(csv.DictReader(stream)))
    rows.sort(key=lambda r: int(r["attempt"]))
    assert [int(r["attempt"]) for r in rows] == list(range(1, len(rows) + 1))
    assert len(rows) == len({r["request"] for r in rows}) > 0
    for r in rows:
        assert r["status"] != "pending"
        if r["model"]:
            assert int(r["peak"]) == p.cost(
                int(r["hit"]), int(r["input"]) - int(r["hit"]), int(r["output"])
            )
        else:
            assert int(r["held"]) == int(r["peak"])
        assert 0 <= int(r["estimate"]) <= int(r["peak"]) <= int(r["held"])
    return rows


def summary(n, files, rows):
    totals = {
        k: sum(int(r[k]) for r in rows)
        for k in ("input", "hit", "output", "reasoning", "peak", "estimate")
    }
    amount = meter.LAST + totals["peak"]
    cumulative = meter.INHERITED + totals["peak"]
    assert (n - 1) * p.REVIEW <= amount < n * p.REVIEW
    assert cumulative < meter.bank.LIMIT
    return dict(
        bracket=n,
        ledgers=files,
        hash=digest(rows),
        historical=meter.C_BILL,
        attempts=len(rows),
        totals=totals,
        status=dict(Counter(r["status"] for r in rows)),
        finish=dict(Counter(r["finish"] for r in rows)),
        supplemental=p.money(amount),
        inclusive=p.money(cumulative),
        headroom=p.money(meter.bank.LIMIT - cumulative),
        limit=p.money(meter.bank.LIMIT),
        next_supplemental_review=p.money((n + 1) * p.REVIEW),
    )


def build(n, names):
    meter.historical()
    assert (
        names
        and len(names) == len(set(names))
        and all(z.isidentifier() and z.isascii() for z in names)
    )
    files = {z: checksum(meter.PUB / f"scale3_agile_{z}_cost.csv") for z in names}
    rows = audit(files)
    record = summary(n, files, rows)
    with closing(meter.connect()) as db:
        db.row_factory = None
        db.execute("BEGIN IMMEDIATE")
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        items = db.execute(
            "SELECT id,req,status,reserved,coalesce(peak,reserved),"
            "coalesce(estimated,0) FROM attempts ORDER BY id"
        ).fetchall()
        assert items == [
            (
                int(r["attempt"]),
                r["request"],
                r["status"],
                int(r["held"]),
                int(r["peak"]),
                int(r["estimate"]),
            )
            for r in rows
        ]
        reviews = dict(db.execute("SELECT bracket,note FROM reviews ORDER BY bracket"))
        assert reviews[1] == meter.C_BILL and set(reviews) == set(range(1, max(reviews) + 1))
        assert max(reviews) in (n - 1, n)
        use(path(n), record)
        stamp = checksum(path(n))
        if n in reviews:
            assert reviews[n] == stamp
        else:
            db.execute("INSERT INTO reviews VALUES (?,?)", (n, stamp))
        db.commit()


def check(n):
    record = read(path(n))
    files = record["ledgers"]
    assert summary(n, files, audit(files)) == record
    return record


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) < 2:
        raise SystemExit("Use BRACKET [--review LEDGERS...]")
    bracket = int(sys.argv[1])
    if len(sys.argv) > 2:
        assert len(sys.argv) > 3 and sys.argv[2] == "--review"
        build(bracket, sys.argv[3:])
    result = check(bracket)
    print(result["attempts"], result["status"], result["inclusive"], result["headroom"])
