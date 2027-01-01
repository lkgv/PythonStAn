"""One inclusive campaign cap. Historical solver and provider locks remain unchanged.

Pure budget arithmetic and a read-only, optional private audit. This does not
enable transport, modify any previous request envelope or issue a reservation.
"""
from __future__ import annotations

from collections import Counter
import csv
from decimal import Decimal
import json
import sqlite3
import sys

from scripts.v31.native_report import PUB
from scripts.v31.provider import D, LEDGER, PRIVATE, OLD_RESERVE, REVIEW, money
from scripts.v31.fp_prepare import use
from scripts.v31.s3_freeze import checksum

CAP = 200 * D
FILE = PUB / "scale3_cumulative_ceiling.json"
NO_INFERENCE = ("s6a", "s6b", "s6bx", "s6c", "s6d")


def units(value):
    number = Decimal(value) * D
    if not number.is_finite() or number < 0 or number != int(number):
        raise ValueError("Invalid charge")
    return int(number)


def check_allocation(previous, attempts, requested, study):
    """Test an upper-bound allocation. A future paid transport must check atomically."""
    amounts = (previous, attempts, requested)
    if any(type(n) is not int or n < 0 for n in amounts):
        raise ValueError("Use nonnegative integer nanodollars")
    if previous < OLD_RESERVE or previous + attempts + requested > CAP:
        raise ValueError("Inclusive campaign cap or prior reserve violated")
    if study in NO_INFERENCE and requested:
        raise ValueError("Offline study")
    return CAP - previous - attempts - requested


def amounts(rows):
    first, *calls = rows
    prior = units(first["reserved_usd"])
    assert first["attempt"] == "0" and first["status"] == "reserve_only"
    assert prior == OLD_RESERVE == units(first["cumulative_upper_usd_incl_prior_reserve"])
    total, expected = 0, 0
    seen = set()
    for i, row in enumerate(calls, 1):
        assert int(row["attempt"]) == i
        assert row["request_sha256"] not in seen
        seen.add(row["request_sha256"])
        charged = units(row["peak_usd"] or row["reserved_usd"])
        estimate = units(row["estimated_usd"] or "0")
        assert charged >= estimate
        total += charged
        expected += estimate
        assert prior + total == units(row["cumulative_upper_usd_incl_prior_reserve"])
    free = check_allocation(prior, total, 0, "s6c")
    return dict(ceiling_usd=money(CAP), unverified_reserve_usd=money(prior),
                observed_attempts=len(calls), statuses=dict(Counter(r["status"] for r in calls)),
                estimated_usd=money(expected), known_upper_usd=money(total),
                cumulative_upper_usd=money(prior+total), available_usd=money(free),
                offline_studies=list(NO_INFERENCE), offline_allowance_usd=money(0),
                review_step_usd=money(REVIEW), basis="inclusive", ledger_sha256=checksum(LEDGER))


def corroborate(rows):
    db = PRIVATE / "responses.sqlite3"
    con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        records = con.execute(
            "SELECT id,req,status,estimated,peak,reserved,input,hit,output FROM attempts ORDER BY id")
        for row, item in zip(rows[1:], records, strict=True):
            assert item[:3] == (int(row["attempt"]), row["request_sha256"], row["status"])
            assert item[3:6] == tuple(units(row[k]) if row[k] else None
                                      for k in ("estimated_usd", "peak_usd", "reserved_usd"))
            assert item[6:] == tuple(int(row[k]) if row[k] else None
                                     for k in ("input_tokens", "cache_hit_tokens", "completion_tokens"))
    finally:
        con.close()


def release(build):
    with LEDGER.open(newline="") as f:
        rows = list(csv.DictReader(f))
    entry = amounts(rows)
    if build:
        corroborate(rows)
        use(FILE, entry)
    assert json.loads(FILE.read_bytes()) == entry
    print("USD", entry["ceiling_usd"], "including reserve and outstanding attempts. Available USD",
          entry["available_usd"], "Offline budget USD", entry["offline_allowance_usd"])


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use --build for private journal corroboration or no arguments for replay")
    release(len(sys.argv) == 2)
