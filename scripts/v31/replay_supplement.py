"""Reconcile the complete panel with the earlier fixed 1,410-attempt prefix."""

from __future__ import annotations

import json
import sys
from decimal import Decimal

from scripts.v31.cost_audit import parse
from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, pooled, ratio
from scripts.v31.order_report import verify_file
from scripts.v31.provider import D, money
from scripts.v31.supplement_lock import ATTEMPTS, check, prior


def cost(item, row, label):
    assert item["request"] == row["request_sha256"] and row["experiment"] == label
    assert item["fresh"] == (int(row["attempt"]) > ATTEMPTS)
    if item["fresh"]:
        assert row["reserved_usd"] == money(item["reservation_nano"])
    assert row["status"] in {"ok", "truncated", "invalid_json"}
    return dict(
        requests=1,
        fresh=int(item["fresh"]),
        ok=int(row["status"] == "ok"),
        truncated=int(row["status"] == "truncated"),
        invalid=int(row["status"] == "invalid_json"),
        input_tokens=int(row["input_tokens"]),
        reused_tokens=int(row["cache_hit_tokens"]),
        output_tokens=int(row["completion_tokens"]),
        estimated_nano=int(Decimal(row["estimated_usd"]) * D),
        peak_nano=int(Decimal(row["peak_usd"]) * D),
        reserved_nano=item["reservation_nano"],
    )


def totals(table, rows, labels):
    sums = dict.fromkeys(
        (
            "requests",
            "fresh",
            "ok",
            "truncated",
            "invalid",
            "input_tokens",
            "reused_tokens",
            "output_tokens",
            "estimated_nano",
            "peak_nano",
            "reserved_nano",
        ),
        0,
    )
    for item in table:
        key = item["request"]
        values = cost(item, rows[key], labels[key])
        assert values.keys() == sums.keys()
        for k, v in values.items():
            sums[k] += v
    assert sums["requests"] == sums["ok"] + sums["truncated"] + sums["invalid"]
    assert sums["input_tokens"] >= sums["reused_tokens"]
    return sums


def rates(row):
    return dict(
        cache_pct=ratio(row["reused_tokens"], row["input_tokens"], 100),
        historical_estimate_usd=money(row["estimated_nano"]),
        historical_peak_usd=money(row["peak_nano"]),
        incremental_estimate_usd=money(row["estimated_nano"] if row["group"] == "new" else 0),
    )


def summarize(plan, ledger):
    labels, fresh = check(plan, prior())
    batch = ledger[ATTEMPTS : ATTEMPTS + len(fresh)]
    assert {r["request_sha256"]: r["experiment"] for r in batch} == fresh
    rows = {r["request_sha256"]: r for r in ledger}
    assert len(rows) == len(ledger) and labels.keys() <= rows.keys()
    result = []
    for uid in DEV:
        items = plan["projects"][str(uid)]["items"]
        for name, flag in (("earlier", False), ("new", True)):
            group = [r for r in items if r["fresh"] == flag]
            result.append(dict(project=NAMES[uid], group=name, **totals(group, rows, labels)))
    return pooled(result, ("group",), rates)


def run(record=False):
    plan = json.loads((PUB / "complete_schedule.json").read_text())
    result = summarize(plan, parse())
    verify_file(PUB / "supplement_accounting.csv", result, record)
    for r in result:
        if r["project"] == "Dev-6":
            print(
                r["group"],
                r["requests"],
                "attempts",
                r["ok"],
                "JSON replies",
                r["input_tokens"] + r["output_tokens"],
                "tokens",
                r["incremental_estimate_usd"],
                "added USD",
            )


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["record"]):
        raise SystemExit("Enable assertions, optional record")
    run(bool(sys.argv[1:]))
