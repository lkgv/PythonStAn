"""Reconcile provider accounting. Private verification decodes cache hits without a transport."""

from __future__ import annotations

import csv
import json
import math
import sqlite3
import sys
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256

from scripts.v31.native import write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.profile import csv_rows
from scripts.v31.provider import (
    LEDGER,
    LIMIT,
    MODEL,
    OLD_RESERVE,
    NEW_LIMIT,
    START_ID,
    START_KEYS,
    START_UPPER,
    PRIVATE,
    D,
    ask,
    canonical,
    cost,
    money,
)

RESULT = PUB / "api_accounting.csv"
PROOF = PUB / "cache_audit.json"


def parse():
    with LEDGER.open() as f:
        header, *rows = csv.DictReader(f)
    assert header["status"] == "reserve_only" and header["reserved_usd"] == money(OLD_RESERVE)
    assert len({r["request_sha256"] for r in rows}) == len(rows)
    total = OLD_RESERVE
    for n, r in enumerate(rows, 1):
        assert int(r["attempt"]) == n
        ih, inp, out = (
            int(r[k]) for k in ("cache_hit_tokens", "input_tokens", "completion_tokens")
        )
        assert inp >= ih >= 0 and out >= 0
        upper = cost(ih, inp - ih, out)
        assert upper <= Decimal(r["reserved_usd"]) * D
        assert money(upper) == r["peak_usd"]
        assert r["estimated_usd"] in (money(upper), money(upper // 2))
        total += upper
        assert r["cumulative_upper_usd_incl_prior_reserve"] == money(total) and total <= LIMIT
    if len(rows) >= START_ID:
        keys = "".join(r["request_sha256"] for r in rows[:START_ID])
        assert sha256(keys.encode()).hexdigest() == START_KEYS
        assert sum(Decimal(r["peak_usd"]) * D for r in rows[:START_ID]) == START_UPPER
        assert total - OLD_RESERVE - START_UPPER <= NEW_LIMIT
    return rows


def group(name, rows):
    def add(k):
        return sum(int(x[k]) for x in rows)

    def usd(k):
        return format(sum(Decimal(x[k]) for x in rows), ".9f")

    times = sorted(float(x["latency_ms"]) for x in rows)
    hit = add("cache_hit_tokens")
    inp = add("input_tokens")
    return dict(
        experiment=name,
        requests=len(rows),
        ok=sum(x["status"] == "ok" for x in rows),
        truncated=sum(x["status"] == "truncated" for x in rows),
        input_tokens=inp,
        cache_hit_tokens=hit,
        cache_miss_tokens=inp - hit,
        cache_pct=round(100 * hit / inp, 4),
        completion_tokens=add("completion_tokens"),
        estimated_usd=usd("estimated_usd"),
        peak_usd=usd("peak_usd"),
        p50_ms=round(times[math.ceil(0.50 * len(rows)) - 1], 3),
        p95_ms=round(times[math.ceil(0.95 * len(rows)) - 1], 3),
    )


def by_family(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r["experiment"].split(".")[0]].append(r)
    return [group(k, v) for k, v in sorted(groups.items())] + [group("total", rows)]


def verify_reply(row, r):
    envelope = json.loads(r["envelope"])
    assert row["experiment"] == r["label"] and row["request_sha256"] == r["req"]
    assert row["status"] == envelope["status"] == r["status"] and envelope["from_real_api"] == 1
    assert (row["returned_model"], float(row["latency_ms"])) == (
        envelope["model"],
        envelope["latency_ms"],
    )
    counts = envelope["usage"]
    for a, b in [
        ("input_tokens", "prompt_tokens"),
        ("cache_hit_tokens", "prompt_cache_hit_tokens"),
        ("completion_tokens", "completion_tokens"),
    ]:
        assert int(row[a]) == counts.get(b, 0)
    created = datetime.fromtimestamp(envelope["created"], UTC)
    peak = created.weekday() < 5 and (1 <= created.hour < 4 or 6 <= created.hour < 10)
    assert money(r["peak"] if peak else r["peak"] // 2) == row["estimated_usd"]
    job = json.loads(r["prompt"])
    digest = sha256((MODEL + canonical(job)).encode()).hexdigest()
    assert digest == r["req"] == envelope["request_sha256"]
    cached = ask(job, execute=False)
    assert canonical(cached) == r["envelope"]
    return job, cached


def verify_batches(records):
    consumed = set()
    for path in sorted(PRIVATE.glob("*.responses.json")):
        jobs = json.loads(path.with_name(path.name.replace(".responses.json", ".json")).read_text())
        replies = []
        for job in jobs:
            digest = sha256((MODEL + canonical(job)).encode()).hexdigest()
            assert digest not in consumed and records[digest][0] == job
            consumed.add(digest)
            replies.append(records[digest][1])
        assert path.read_bytes() == (canonical(replies) + "\n").encode()
    leftover = [records[k][0]["label"] for k in set(records) - consumed]
    assert len(leftover) == 1 and leftover[0].startswith("smoke")
    return len(consumed)


def retired(rows):
    """The interrupted provisional run has signed SQLite responses and no active batches."""
    data = json.loads((PUB / "scale3_retired.json").read_bytes())
    first, last = data["ids"]
    assert (first, last) == (START_ID+1, 3699)
    subset = rows[first-1:last]
    assert len(subset) == data["attempts"] == 1046
    masked = [(int(r["attempt"]), r["request_sha256"], r["status"],
               int(D*Decimal(r["peak_usd"])), int(D*Decimal(r["estimated_usd"])),
               int(r["input_tokens"]), int(r["cache_hit_tokens"]), int(r["completion_tokens"]))
              for r in subset]
    assert sha256(canonical(masked).encode()).hexdigest() == data["prompt_ledger"]
    assert sum(x[3] for x in masked) == data["upper"]
    assert sum(x[4] for x in masked) == data["estimated"]
    return {r["request_sha256"] for r in subset}


def verify_private(rows):
    source = PRIVATE / "responses.sqlite3"
    start = sha256(source.read_bytes()).digest()
    con = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    assert con.execute("pragma integrity_check").fetchone()[0] == "ok"
    db = con.execute("select * from attempts order by id").fetchall()
    con.close()
    records = {r["req"]: verify_reply(row, r) for row, r in zip(rows, db, strict=True)}
    assert len(records) == len(rows)
    inactive = retired(rows)
    n = verify_batches({k: v for k, v in records.items() if k not in inactive})
    assert sha256(source.read_bytes()).digest() == start
    return dict(
        integrity="ok",
        cache_hits=len(records),
        identical_batch_replies=n,
        smoke_replies=len(records) - n - len(inactive),
        quarantined_replies=len(inactive),
        unchanged_database=True,
        requests_digest=fingerprint([r["request_sha256"] for r in rows]),
        ledger_sha256=sha256(LEDGER.read_bytes()).hexdigest(),
    )


def run(private):
    rows = parse()
    table = by_family(rows)
    if private:
        proof = verify_private(rows)
        write(PROOF, proof)
        csv_rows(RESULT, table)
    with RESULT.open() as f:
        assert list(csv.DictReader(f)) == [{k: str(v) for k, v in row.items()} for row in table]
    evidence = json.loads(PROOF.read_text())
    assert evidence["ledger_sha256"] == sha256(LEDGER.read_bytes()).hexdigest()
    assert evidence["requests_digest"] == fingerprint([r["request_sha256"] for r in rows])
    assert evidence["smoke_replies"] == 1 and evidence["quarantined_replies"] == len(retired(rows))
    assert evidence["cache_hits"] == len(rows) == (
        evidence["identical_batch_replies"] + evidence["quarantined_replies"] + 1)
    print(table[-1])
    print("Verified SQLite cache and batch files" if private else "Verified public accounting")


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--private"]):
        raise SystemExit("Use assertions, optional --private requires the local research journal")
    run(bool(sys.argv[1:]))
