"""Reconstruct the change in selector advantage from complete and restricted pairs."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.complete_audit import coverage, external, extraction, reconcile, schedule
from scripts.v31.complete_effect import PAIRINGS, gather
from scripts.v31.indirect import VIEWS
from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, pooled, ratio
from scripts.v31.order_report import verify_file
from scripts.v31.replay_supplement import run as check_accounting
from scripts.v31.trial_tables import safe_counts, store, tables, transitions

STEM = "complete_panel"


def advantage(item, name, view):
    changes = item["effects"][name]["changes"][view]
    return changes["after"]["hits"] - changes["before"]["hits"]


def contrast(uid, item, view):
    restricted, full, static, llm = (advantage(item, a + "." + b, view) for a, b in PAIRINGS)
    assert full - restricted == llm - static
    return dict(
        project=NAMES[uid],
        view=view,
        limited_lead=restricted,
        complete_lead=full,
        extra_static=static,
        extra_model=llm,
        change=full - restricted,
    )


def rates(row):
    assert row["exports"] == row["hits"] + row["unwitnessed"]
    if row["project"] == "Dev-6":
        assert row["observed"] == {"All": 5009, "Production": 1412}[row["view"]]
    return dict(
        recall_pct=ratio(row["hits"], row["observed"], 100),
        witnessed_pct=ratio(row["hits"], row["exports"], 100),
        mean_width=ratio(row["width_sum"], row["sites"]),
    )


def records(data, plans, original, prior):
    sets = dict(shifts=[], checks=[], inventory=[], panels=[], controls=[], gaps=[])
    for uid in DEV:
        k = str(uid)
        x = data[k]
        info = schedule(uid, x["plan"], original[k], plans[k])
        sets["inventory"].append(info)
        details = extraction(x["effects"], x["reports"])
        reconcile(x, original[k], details)
        sets["controls"].extend(external(uid, x, original[k], prior[k], details))
        sets["panels"].extend(coverage(uid, details, x["sites"]))
        for first, second in PAIRINGS:
            name = first + "." + second
            row = x["effects"][name]
            sets["shifts"].extend(transitions(NAMES[uid], name, row["changes"]))
            sets["checks"].append(safe_counts(NAMES[uid], name, row, "global"))
        sets["gaps"].extend(contrast(uid, x, v) for v in VIEWS)
    return sets


def read(name):
    return json.loads((PUB / (name + ".json")).read_text())


def run(directory=None):
    record = directory is not None
    check_accounting()
    data = gather(directory) if record else read(STEM)
    assert set(data) == set(map(str, DEV))
    cols = records(
        data, read("complete_schedule")["projects"], read("isolated_tree"), read("library_entry")
    )
    if record:
        store(STEM, data)
    tables(STEM, cols["shifts"], cols["checks"], record)
    inventory = pooled(cols["inventory"], (), lambda r: {})
    assert [inventory[-1][k] for k in ("tickets", "earlier", "added")] == [363, 298, 65]
    panels = pooled(cols["panels"], ("arm", "view"), rates)
    controls = pooled(cols["controls"], ("arm", "policy"), lambda r: {})
    gaps = pooled(cols["gaps"], ("view",), lambda r: {})
    for name, rows in (
        ("inventory", inventory),
        ("arms", panels),
        ("library", controls),
        ("gaps", gaps),
    ):
        verify_file(PUB / f"{STEM}_{name}.csv", rows, record)
    for r in gaps:
        if r["project"] == "Dev-6":
            print(r["view"], "selector lead", r["limited_lead"], "to", r["complete_lead"])


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Enable assertions and provide an optional trial directory")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
