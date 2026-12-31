"""Audit the complete decision grid, then decompose without a preferred order."""

from __future__ import annotations

import sys
from pathlib import Path

from scripts.v31.complete_audit import coverage, extraction
from scripts.v31.grid_effect import attribution, furl
from scripts.v31.grid_measure import gather
from scripts.v31.isolate_decisions import key, options
from scripts.v31.isolate_receipts import guard
from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.replay_complete import read
from scripts.v31.replay_isolate import arm_summary, negative_report
from scripts.v31.replay_library import audit
from scripts.v31.supplement_grid import blends, groups, schedule
from scripts.v31.trial_tables import difference, safe_counts, store, transitions

STEM = "extension_grid"


def check_lock(uid, lock, table, planned):
    parts = groups(uid, table, planned)
    assert lock == dict(
        uid=uid, conditions=fingerprint(table), parts=parts, jobs=schedule(table, parts)
    )
    cells = {}
    for row in lock["jobs"]:
        arm, mask = row["arm"], row["mask"]
        trial = blends(table, arm, parts, mask)
        assert row["identity"] == key(trial, arm)
        cells[arm + "." + mask] = (row, trial)
    assert len(cells) == 2 ** (len(parts) + 1)
    return cells


def restore(report, base, table, arm):
    field = "model" if arm == "O2" else "static"
    supplied = {r["key"]: bool(r[field]) for r in table["offers"] if r["protected"]}
    original = base["guard"]
    items = {k: dict(v, offered=supplied[k]) for k, v in original["items"].items()}
    inventory = dict(original, items=items)
    assert fingerprint(inventory) == report["guard"]
    guard(arm, dict(report, guard=inventory), options(table, arm))
    negative_report(report["negatives"])
    return inventory


def admitted(entry, row, item, field):
    assert entry["key"] == row["key"] and entry["callee"] == row[field]
    assert entry["scope"] == row["scope"] and entry["line"] == row["line"]
    assert entry["stmt"] == item["stmt"] and entry["slot"] == item["slot"]
    assert item["offered"] and item["reason"] == "open"
    assert entry["raw"] == ["HeuristicSeed"] and entry["action"] == "coarse"
    assert entry["kind"] == ["BoundMethod"] and not entry["errors"]
    assert entry["opaque"] and not entry["anchor_closed"] and not entry["target_closed"]
    assert entry["ports"] >= 1


def bindings(entries, parts, table, arm, inventory):
    if table["uid"] != 41:
        assert not entries
        return
    target = "model" if arm == "O2" else "static"
    by_key = {r["key"]: r for r in table["offers"]}
    assert len({r["slot"] for r in entries}) == len(parts) == 4
    for row, (identifier,) in zip(entries, parts, strict=True):
        admitted(row, by_key[identifier], inventory["items"][identifier], target)


def baseline(cell, arm, complete):
    report = complete["reports"][arm]
    assert cell["report"] == dict(report, guard=fingerprint(report["guard"]))
    assert cell["sites"] == complete["sites"][arm]
    assert cell["library"] == complete["library"][arm]
    effect = cell["effect"]
    assert arm_summary(effect, 0) == arm_summary(effect, 1)
    assert effect["source"]["unchanged"] == effect["source"]["before"]
    assert effect["fallback"]["unchanged"] == effect["fallback"]["before"]


def linked(cell, job, complete, control):
    arm = job["arm"]
    if job["reuse"]:
        baseline(cell, arm, complete)
    effect, report, lib = cell["effect"], cell["report"], cell["library"]
    assert arm_summary(effect, 0) == control
    assert effect["emissions"] == [complete["reports"][arm]["emissions"], report["emissions"]]
    assert effect["proof"] == report["published"]
    info = arm_summary(effect, 1)
    assert lib["surface_hash"] == complete["library"][arm]["surface_hash"]
    assert lib["seal"] == report["seal"]
    audit(lib, report, info["safety"])
    return info


def panel(uid, data, complete, planned, results):
    table = complete["plan"]["choices"]
    lock = data["lock"]
    cells = check_lock(uid, lock, table, planned)
    controls = extraction(complete["effects"], complete["reports"])
    assert cells.keys() == data["rows"].keys()
    details, sites = {}, {}
    for label, (job, trial) in cells.items():
        name = NAMES[uid]
        a = job["arm"]
        cell = data["rows"][label]
        pre = restore(cell["report"], complete["reports"][a], trial, a)
        bindings(cell["entries"], lock["parts"], trial, a, pre)
        details[label] = linked(cell, job, complete, controls[a])
        sites[label] = cell["sites"]
        evidence = cell["effect"]
        results["checks"].append(safe_counts(name, label, evidence, "global"))
        for r in transitions(name, label, evidence["changes"]):
            results["changes"].append(dict(**r, **difference(r)))
    results["arms"].extend(coverage(uid, details, sites))


def analyze(data, complete, plan):
    assert set(data) == set(map(str, DEV))
    results = dict(changes=[], checks=[], arms=[])
    for uid in DEV:
        k = str(uid)
        panel(uid, data[k], complete[k], plan[k], results)
    assert len(results["checks"]) == 48
    results["paths"] = attribution(data, complete)
    table = complete["41"]["plan"]["choices"]
    lookup = {r["key"]: r for r in table["offers"]}
    results["marginals"], results["pairs"] = furl(lookup, data["41"])
    return results


def run(directory=None):
    record = directory is not None
    data = gather(directory) if record else read(STEM)
    results = analyze(data, read("complete_panel"), read("complete_schedule")["projects"])
    if record:
        store(STEM, data)
    for name, rows in results.items():
        verify_file(PUB / f"{STEM}_{name}.csv", rows, record)
    for r in results["paths"]:
        if r["project"] == "Dev-6" and r["metric"] == "hits":
            print(
                r["view"],
                "opportunity",
                r["opportunity_average"],
                "choice",
                r["choice_average"],
                "interaction",
                r["interaction"],
            )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use assertions and an optional trials directory")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
