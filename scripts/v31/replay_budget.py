"""Reconcile the short and long queues without needing the original observation files."""

from __future__ import annotations

import json

from scripts.v31.budget_cases import witnesses
from scripts.v31.check_public import load
from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import COMMON, PUB, valid
from scripts.v31.replay_native import aggregate, check


def lookup(items, with_view):
    result = {}
    for row in items:
        key = (row["project"], row["arm"], row.get("view", "") if with_view else "")
        assert key not in result
        result[key] = row
    return result


def verify_case(row):
    pair = row["caller"], row["callee"]
    assert row["production"] == valid("Production", pair)
    assert row["direction"] in ("gained", "lost")
    assert row["arm"] in COMMON and row["uid"] in DEV and row["sites"]
    for site in row["sites"]:
        expected = witnesses().get((row["uid"], *pair, site["line"]), [])
        assert site["candidates"] == expected
        assert site["short_pending"] >= site["long_pending"] >= 0
    assert not row["native_long" if row["direction"] == "lost" else "native_short"]


def count_lines(gains):
    return sum(
        any(
            s["line"] in r["native_long"] and any(y for _, y in s["candidates"]) for s in r["sites"]
        )
        for r in gains
    )


def case_counts(items):
    gains = [r for r in items if r["direction"] == "gained"]
    lines = count_lines(gains)
    stats = dict(
        source_recovered=len(gains),
        source_lost=len(items) - len(gains),
        recovered_advanced=sum(
            any(s["short_pending"] > s["long_pending"] for s in r["sites"]) for r in gains
        ),
        recovered_at_line=sum(bool(r["native_long"]) for r in gains),
        recovered_exact=sum(r["exact_long"] for r in gains),
        recovered_in_short_raw=sum(r["raw_short"] for r in gains),
        recovered_in_long_raw=sum(r["raw_long"] for r in gains),
        recovered_in_H=sum(r["heuristic_control"] for r in gains),
        recovered_in_policy_control=sum(r["policy_control"] for r in gains),
    )
    return stats, lines


def audit_counts(row, before, after):
    for col, k in (
        ("hits", "short_hits"),
        ("source_witnessed", "source_observed"),
        ("source_witnessed_exported", "source_short"),
        ("admitted_observed", "proposals_observed"),
    ):
        assert row[k] == before[col]
    assert row["long_hits"] == after["hits"]
    assert row["source_observed"] == after["source_witnessed"]
    assert row["source_long"] == after["source_witnessed_exported"]
    assert int(row["long_hits"]) - int(row["short_hits"]) == int(row["new_hits"]) - int(
        row["lost_hits"]
    )
    assert int(row["source_long"]) - int(row["source_short"]) == int(row["source_recovered"]) - int(
        row["source_lost"]
    )
    assert int(row["source_still_missing"]) + int(row["source_long"]) == int(row["source_observed"])


def verify_windows(short, long):
    rows = load("cpu_delta.csv")
    groups = [(arm, view) for arm in COMMON for view in ("Production", "All")]
    assert len(rows) == (len(DEV) + 1) * len(groups)
    aggregate(rows, ("arm", "view"), groups)
    assert len(lookup(rows, True)) == len(rows)
    for row in rows:
        k = (row["project"], row["arm"], row["view"])
        audit_counts(row, short[0][k], long[0][k])
        before, after = [source[1][(*k[:2], "")] for source in (short, long)]
        assert before["scheduled"] == after["scheduled"]
        assert int(row["advanced"]) == int(after["visited"]) - int(before["visited"])
        assert (
            row["short_deferred"] == before["deferred"]
            and row["long_deferred"] == after["deferred"]
        )
        assert int(row["advanced"]) >= 0
    return rows


def audit_events(rows):
    cases = json.loads((PUB / "budget_recoveries.json").read_text())
    assert len(cases) == len({(r["uid"], r["arm"], r["caller"], r["callee"]) for r in cases})
    for r in cases:
        verify_case(r)
    for row in rows:
        chosen = [
            r
            for r in cases
            if row["project"] in (NAMES[r["uid"]], "Dev-6")
            and row["arm"] == r["arm"]
            and (row["view"] == "All" or r["production"])
        ]
        measured, at_line = case_counts(chosen)
        assert all(int(row[k]) == v for k, v in measured.items())
        if row["project"] == "Dev-6" and row["view"] == "Production":
            print(
                row["arm"],
                row["short_hits"],
                row["long_hits"],
                "recovered",
                row["source_recovered"],
                "independent line support",
                at_line,
                "also static",
                row["recovered_in_H"],
            )


def window(seconds):
    prefix = f"cpu{seconds}"
    check(prefix)
    metrics = lookup(load(prefix + "_dev6.csv"), True)
    perf = lookup(load(prefix + "_runs.csv"), False)
    receipts = json.loads((PUB / (prefix + "_audits.json")).read_text())
    return metrics, perf, {(r["uid"], r["arm"]): r["seeds"] for r in receipts}


def verify_disk(short, long):
    rows = load("disk_queue.csv")
    expected = {(a, d) for a in COMMON for d in (60, 300, 3600)} | {("U", 3600)}
    seen = {}
    for row in rows:
        arm, seconds = row["arm"], int(row["limit_s"])
        expected.remove((arm, seconds))
        assert seen.setdefault(arm, row["decisions"]) == row["decisions"]
        assert int(row["visited"]) + int(row["deferred"]) == int(row["scheduled"])
        assert int(row["global_exhausted"]) == int(row["unsettled"]) == 0
        if seconds < 3600:
            metrics, perf, receipts = short if seconds == 60 else long
            assert receipts[17, arm] == row["decisions"]
            assert perf[NAMES[17], arm, ""]["visited"] == row["visited"]
            for view in ("Production", "All"):
                for k in ("hits", "exports", "closed_typed", "exact_hits", "observed"):
                    assert metrics[NAMES[17], arm, view][k] == row[view.lower() + "_" + k]
    assert not expected
    print("DiskCache queue usage and constant proposal receipts reconciled")


def verify():
    short = window(60)
    long = window(300)
    assert short[2] == long[2]
    rows = verify_windows(short, long)
    audit_events(rows)
    verify_disk(short, long)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    verify()
