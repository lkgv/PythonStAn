"""Check published aggregate invariants, paired deltas and safety counters without private traces."""

from __future__ import annotations

import json
from collections import Counter

from scripts.v31.check_public import ART, load
from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import COMMON, STANDARD, derive


def aggregate(table, fields, groups):
    for group in groups:
        select = [row for row in table if tuple(row[k] for k in fields) == group]
        assert len(select) == len(DEV) + 1
        (summary,) = [r for r in select if r["project"] == "Dev-6"]
        rows = [r for r in select if r is not summary]
        assert {r["project"] for r in rows} == set(NAMES.values())
        check_totals(rows, summary, fields)


def check_totals(rows, summary, fields):
    skipped = ("project", *fields, *ratios(summary))
    for k, v in summary.items():
        if k not in skipped:
            assert abs(sum(float(r[k]) for r in rows) - float(v)) < 1e-5, k


def ratios(row):
    if "exports" not in row:
        return {}
    counts = {k: float(v) for k, v in row.items() if k not in ("arm", "project", "view") and v}
    return derive(counts)


def check_metrics(table, arms):
    groups = [(arm, view) for arm in arms for view in ("Production", "All")]
    assert len(table) == len(groups) * (len(DEV) + 1)
    aggregate(table, ("arm", "view"), groups)
    base = {(x["project"], x["view"]): x for x in table if x["arm"] == "H"}
    for r in table:
        h = base[r["project"], r["view"]]
        assert r["observed"] == h["observed"] and r["roots"] == h["roots"]
        assert int(r["exports"]) == int(r["hits"]) + int(r["unwitnessed"])
        for k, up, down in [
            ("exports", "added", "removed"),
            ("hits", "new_hits", "lost_hits"),
            ("exact_hits", "exact_hit_additions", "exact_hit_losses"),
        ]:
            assert int(r[k]) - int(h[k]) == int(r[up]) - int(r[down])
        assert int(r["exact_hits"]) <= int(r["hits"]) <= int(r["observed"])
        assert (
            int(r["source_witnessed_exported"])
            <= int(r["source_witnessed"])
            <= int(r["source_suggestions"])
        )
        for k, v in ratios(r).items():
            assert not r[k] if v is None else v == float(r[k]), (k, r["project"])


def check_perf(label, arms):
    perf = load(label + "_runs.csv")
    receipts = json.loads((ART / (label + "_audits.json")).read_text())
    checks = {(NAMES[x["uid"]], x["arm"]): x for x in receipts}
    assert len(receipts) == len(checks) == len(DEV) * len(arms)
    aggregate(perf, ("arm",), [(arm,) for arm in arms])
    for r in perf:
        if r["project"] == "Dev-6":
            continue
        rec = checks[r["project"], r["arm"]]
        assert len(rec["closed_failures"]) == int(r["closed_violations"])
        assert int(r["visited"]) + int(r["deferred"]) == int(r["scheduled"])
        assert int(r["cutoffs"]) == int(int(r["deferred"]) > 0)
        assert all(len(bytes.fromhex(rec[n])) == 32 for n in ("seeds", "edges", "types"))
        assert bool(int(r["timed"])) == (label != "native")


def check_binding(label, metrics):
    rows = load(label + "_binding.csv")
    for r in rows:
        if r["mechanism"] != "all":
            continue
        (m,) = [
            x
            for x in metrics
            if x["arm"] == r["arm"] and x["project"] == r["project"] and x["view"] == "Production"
        ]
        assert m["source_witnessed_exported"] == r["witnessed_exported"]
        assert r["witnessed"] == m["source_witnessed"]
        assert int(r["witnessed"]) == sum(
            int(r[k]) for k in ("witnessed_exported", "export_filter", "absent_both")
        )
        if r["project"] == "Dev-6":
            check_categories(rows, r)


def check_categories(rows, r):
    checked = Counter()
    for e in rows:
        if e["project"] != "Dev-6" and e["arm"] == r["arm"] and e["mechanism"] != "all":
            checked.update({k: int(e[k]) for k in list(e)[3:]})
    assert all(int(r[k]) == v for k, v in checked.items())


def check(label):
    arms = STANDARD if label == "native" else COMMON
    table = load(label + "_dev6.csv")
    check_metrics(table, arms)
    check_perf(label, arms)
    check_binding(label, table)
    print(label, len(arms) * len(DEV), "native snapshots, both views and binding counts reconciled")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Use Python with assertions enabled")
    check("native")
