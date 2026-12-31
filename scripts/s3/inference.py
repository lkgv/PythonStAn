"""Reconcile sealed batch membership, price components and KV savings at the recorded rate.

Only public data are used. Elapsed estimates end at start plus transport latency.
No part of this report changes a reservation, price, response or solver input.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
import json
import math
import sys

from scripts.v31.cost_audit import group, parse, retired
from scripts.v31.provider import D, NEW_LIMIT, START_ID, cost, money
from scripts.v31.s3_api import FILE, join
from scripts.v31.s3_commitments import LARGE, LOCK, check, digest
from scripts.v31.s3_tables import emit


def prices(row):
    """Use the settled rate recorded by the provider wrapper, even at rate boundaries."""
    p, c = (int(row[k]) for k in ("input_tokens", "completion_tokens"))
    h = int(row["cache_hit_tokens"])
    peak = cost(h, p-h, c)
    assert 0 <= h <= p and c >= 0 and peak > 0
    assert peak == int(Decimal(row["peak_usd"]) * D)
    charge = int(Decimal(row["estimated_usd"]) * D)
    factor = 1 if peak == charge else 2
    assert peak == charge * factor
    tokens = (cost(h, 0, 0), cost(0, p-h, 0), cost(0, 0, c))
    hit, miss, output = [t // factor for t in tokens]
    assert hit + miss + output == charge
    no_cache = cost(0, p, c) // factor
    assert no_cache >= charge
    return Counter(hit=hit, miss=miss, output=output, no_cache=no_cache,
                   discount=no_cache-charge, offpeak=int(factor == 2))


def span(rows):
    start = [datetime.fromisoformat(r["started_utc"]) for r in rows]
    delay = [float(r["latency_ms"]) for r in rows]
    end = [a + timedelta(milliseconds=d) for a, d in zip(start, delay, strict=True)]
    assert min(delay) >= 0 and all(t.tzinfo for t in start)
    return dict(first_utc=min(start).isoformat(), last_estimated_utc=max(end).isoformat(),
                span_estimated_s=round((max(end)-min(start)).total_seconds(), 6),
                aggregate_latency_s=round(sum(delay) / 1000, 6),
                p99_ms=sorted(delay)[math.ceil(.99*len(delay))-1])


def aggregate(scope, task, data):
    rows = sorted(data, key=lambda r: int(r["attempt"]))
    summary = group(scope, rows)
    amounts = Counter()
    for row in rows:
        amounts.update(prices(row))
    assert money(sum(amounts[k] for k in ("hit", "miss", "output"))) == summary["estimated_usd"]
    ids = [int(r["attempt"]) for r in rows]
    assert len(ids) == len(set(ids))
    opts = {k + "_usd": money(amounts[k]) for k in ("hit", "miss", "output", "no_cache", "discount")}
    return dict(task=task, **summary, **span(rows), **opts,
                saving_pct=round(100 * amounts["discount"] / amounts["no_cache"], 4),
                off_peak=amounts["offpeak"], first=ids[0], last=ids[-1],
                ordered_digest=digest([r["request_sha256"] for r in rows]))


def batches(project, index):
    keys = [r[0] for r in project["rows"]]
    offset = 0
    for batch in project["batches"]:
        selected = keys[offset:offset+batch["items"]]
        assert digest(selected) == batch["order"]
        data = aggregate(str(project["uid"]), batch["name"], [index[k] for k in selected])
        assert data["last"] - data["first"] + 1 == len(selected) == batch["items"]
        yield data
        offset += len(selected)
    assert offset == len(keys)


def report(entries):
    views = defaultdict(list)
    for uid, task, row in entries:
        panel = "Scale3" if uid in LARGE else "Dev6"
        for scope in ("All", panel, str(uid)):
            for kind in ("All", task):
                views[scope, kind].append(row)
    for (scope, kind), data in sorted(views.items()):
        yield aggregate(scope, kind, data)


def bins(scope, category, rows):
    values = Counter(v["reason"] for v in rows)
    if category == "roles":
        counts = Counter()
        for v in rows:
            assert sum(v["votes"].values()) <= v["roles"]
            counts.update(v["votes"])
        size = sum(v["roles"] for v in rows)
        return (dict(scope=scope, task=category, unit="scope", outcome=name, n=n, total=size)
                for name, n in sorted({**counts, "no_vote": size-sum(counts.values())}.items()))
    if category == "seeds":
        sizes = Counter(v["nominees"] for v in rows)
        assert set(sizes) <= set(range(4))
        return (dict(scope=scope, task=category, unit="offer", outcome=str(i), n=sizes[i], total=len(rows))
                for i in range(4))
    return (dict(scope=scope, task=category, unit="proposal", outcome=k, n=n, total=len(rows))
            for k, n in sorted(values.items()))


def histogram(records):
    pools = defaultdict(list)
    for p in records:
        uid = p["uid"]
        panel = "Scale3" if uid in LARGE else "Dev6"
        for v in p["operations"]:
            for scope in ("All", panel, str(uid)):
                pools[scope, v["task"]].append(v)
    for (scope, task), rows in sorted(pools.items()):
        data = list(bins(scope, task, rows))
        assert data and sum(v["n"] for v in data) == data[0]["total"]
        for v in data:
            yield dict(v, pct=round(100 * v["n"] / v["total"], 5))


def release(build):
    lock = json.loads(LOCK.read_bytes())
    check(lock)
    history = parse()
    pilot = retired(history)
    new = history[START_ID:]
    assert sum(Decimal(r["peak_usd"]) * D for r in new) <= NEW_LIMIT
    active = [r for r in new if r["request_sha256"] not in pilot]
    records = json.loads(FILE.read_bytes())
    entries = list(join(records, lock, active))
    assert len(entries) == len(active) == 5967 + sum(p["lookup_count"] for p in records)
    index = {r["request_sha256"]: r for r in active}
    groups = sorted((v for p in lock["projects"] for v in batches(p, index)), key=lambda x: x["first"])
    assert len(groups) == 47 and sum(g["requests"] for g in groups) == 5967
    assert all(x["last"] < y["first"] for x, y in zip(groups, groups[1:]))
    emit("inference_windows", groups, build)
    emit("inference_price", report(entries), build)
    emit("decision_histogram", histogram(records), build)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use --build to write new tables, or no arguments for an exact public replay")
    release(bool(sys.argv[1:]))
