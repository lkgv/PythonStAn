"""Audit all isolated test-side replacements and the control for reordering."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.exchange_measure import gather
from scripts.v31.indirect import VIEWS
from scripts.v31.intervention import validate
from scripts.v31.native import canonical, is_test
from scripts.v31.native_report import PUB
from scripts.v31.order_report import verify_file
from scripts.v31.site_exchange import COUNT, TASK
from scripts.v31.trial_tables import safe_counts, store

STEM = "test_proposals"


def validate_shifts(trial):
    report = trial["report"]
    validate(report["changes"])
    for view in VIEWS:
        item = trial["delta"][view]
        add, rem = map(set, (item["plus"], item["minus"]))
        scores = report["changes"][view]["direct"]
        assert add.isdisjoint(rem)
        assert scores["new_hits"] == len(item["plus"]) == len(add)
        assert scores["lost_hits"] == len(item["minus"]) == len(rem)
        assert all(len(bytes.fromhex(d)) == 32 for d in add | rem)


def check_comparison(name, series, expected, n):
    stable = series["stable"]
    combined = series["trials"]["all"]
    ordering = series["reordering"]
    for trial in (stable, combined, ordering):
        validate_shifts(trial)
    assert len(series["plan"]) == n
    assert len({q["position"] for q in series["plan"]}) == n
    assert all(is_test(canonical(k[0])) for p in series["plan"] for k in (p["removed"], p["added"]))
    assert stable["report"]["emissions"] == expected["order"]["anchor"]["emissions"]
    assert set(series["trials"]) == {"all"} | {str(i) for i in range(n)}
    x, y = stable["report"]["emissions"]
    u, v = combined["report"]["emissions"]
    assert x == u and ordering["report"]["emissions"] == [v, y]
    for view in VIEWS:
        restored = series["restored"][view]
        assert len(restored) == len(set(restored)) == expected["recovered"][view]["restored"]
        assert set(restored) <= set(stable["delta"][view]["plus"])


def aggregate(series, view, n, direction):
    sets = [set(series["trials"][str(i)]["delta"][view][direction]) for i in range(n)]
    union = set.union(*sets)
    joint = set(series["trials"]["all"]["delta"][view][direction])
    return {
        direction + "_individual_sum": sum(map(len, sets)),
        direction + "_individual_union": len(union),
        direction + "_group": len(joint),
        direction + "_only_group": len(joint - union),
        direction + "_only_individual": len(union - joint),
        direction + "_in_both": len(union & joint),
    }


def summarize(d, view, arm, n):
    target = set(d["restored"][view])
    alone = [set(d["trials"][str(i)]["delta"][view]["plus"]) & target for i in range(n)]
    order = d["reordering"]["report"]
    graph = order["changes"][view]["direct"]
    return dict(
        arm=arm,
        view=view,
        positions=n,
        restored=len(target),
        restored_individually=len(set.union(*alone)),
        largest_restore=max(map(len, alone)),
        individual_restoring_cases=sum(map(bool, alone)),
        **aggregate(d, view, n, "plus"),
        **aggregate(d, view, n, "minus"),
        order_new_hits=graph["new_hits"],
        order_lost_hits=graph["lost_hits"],
        order_added=graph["added"],
        order_removed=graph["removed"],
        raw_identical=int(order["emissions"][0]["raw"] == order["emissions"][1]["raw"]),
        types_identical=int(order["emissions"][0]["types"] == order["emissions"][1]["types"]),
    )


def location(row):
    return f"{canonical(row[0])}@{row[1]} to {canonical(row[4])}"


def result(d, arm, view, index):
    trial = d["trials"][str(index)]
    report = trial["report"]
    validate_shifts(trial)
    fixed = d["stable"]["report"]["emissions"][0]
    assert report["emissions"][0] == fixed
    assert fixed["accepted"] != report["emissions"][1]["accepted"]
    assert set(report["accepted"]) == {200}
    assert len(set(report["source"].values())) == 1
    swap = None if index == "all" else d["plan"][index]
    m = report["changes"][view]
    dx = m["direct"]
    restored = len(set(d["restored"][view]) & set(trial["delta"][view]["plus"]))
    return dict(
        arm=arm,
        view=view,
        replacement=str(index),
        verified_position=swap["position"] + 1 if swap else None,
        withdrawn=location(swap["removed"]) if swap else None,
        introduced=location(swap["added"]) if swap else None,
        restored=restored,
        **dx,
        hits=m["after"]["hits"],
        exports=m["after"]["exports"],
        exact_hits=m["after"]["exact_hits"],
        exact_losses=m["exact"]["lost_hits"],
        closed_lost=report["shifts"][view]["closed"]["lost"],
        five_added=m["indirect"]["supported_gained"],
        five_removed=m["indirect"]["supported_lost"],
    )


def validate_series(data, reference):
    assert set(data) == set(dict(COUNT))
    rows, summary, checks = [], [], []
    for arm, n in COUNT:
        d = data[arm]
        check_comparison(arm, d, reference[arm], n)
        for view in VIEWS:
            rows.extend(result(d, arm, view, i) for i in (*range(n), "all"))
            summary.append(summarize(d, view, arm, n))
        for key, v in sorted(d["trials"].items()):
            checks.append(safe_counts("Furl", f"{arm}.{key}", v["report"], "global"))
    return {"effects": rows, "summary": summary, "checks": checks}


def run(directory=None):
    path = PUB / (STEM + ".json")
    old = json.loads((PUB / "fallback_order.json").read_text())[str(TASK)]["arms"]
    data = gather(directory) if directory else json.loads(path.read_text())
    tables = validate_series(data, old)
    if directory:
        store(STEM, data)
    for label, rows in tables.items():
        verify_file(PUB / f"{STEM}_{label}.csv", rows, directory is not None)
    for r in tables["summary"]:
        print(
            r["arm"],
            r["view"],
            "recoveries",
            r["restored_individually"],
            "of",
            r["restored"],
            "ordering",
            r["order_new_hits"],
            r["order_lost_hits"],
        )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use optional input folder of completed intervention runs")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
