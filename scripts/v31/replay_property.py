"""Can a conditional getter view recover support without recursive seeds?"""

from __future__ import annotations

import sys
from pathlib import Path

from scripts.v31.indirect import VIEWS
from scripts.v31.isolate_decisions import key
from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, pooled
from scripts.v31.order_report import verify_file
from scripts.v31.property_audit import audit_pair, check_measure, check_rows
from scripts.v31.property_measure import BASE, RULES, gather, root_name
from scripts.v31.property_trial import design
from scripts.v31.replay_complete import read
from scripts.v31.trial_tables import difference, store, transitions

STEM = "getter_view"


def control(uid, name, arm, iso, grid):
    if arm == "H":
        detail = iso["effects"]["H.full"]
        return iso["reports"]["H"], {v: detail["changes"][v]["before"] for v in VIEWS}, None
    label = name if uid == 41 else name + "."
    if uid != 41:
        label += ("0" if arm == "S2" else "1") * len(grid["lock"]["parts"])
    cell = grid["rows"][label]
    summary = cell["effect"]["changes"]
    return cell["report"], {v: summary[v]["after"] for v in VIEWS}, cell["sites"]


def linked(uid, expected, cell, iso, grid):
    name, arm, trial = expected
    item = cell["item"]
    assert name == item["name"] and arm == item["arm"]
    assert item["treatment"] == key(trial, arm)
    report, points, index = control(uid, name, arm, iso, grid)
    assert item["signature"] == report["published"] and item["emissions"] == report["emissions"]
    if index is not None:
        assert index == cell["initial"]
    for v, entry in points.items():
        data = cell["initial"][v]
        assert data["sites"] == entry["sites"]
        assert round(data["width_sum"] / max(1, data["sites"]), 4) == entry["mean_width"]
    return points


def contrasts(uid, views, pairs):
    assert len(pairs) == 6
    for a, b in (("H", "S2"), ("H", "O2"), ("S2", "O2")):
        for rule in RULES:
            data = audit_pair(pairs, views, rule, a, b)
            yield from transitions(NAMES[uid], a + "." + b + "." + rule, data)


def detail(uid, cell, points, label):
    seen = check_rows(uid, cell)
    for policy in RULES:
        counts = {r["view"]: r for r in check_measure(cell, seen, points, cell["initial"], policy)}
        pulse = cell["policies"][policy]
        changes = transitions(NAMES[uid], label + "." + policy, pulse["changes"])
        for row in changes:
            view = row["view"]
            width = pulse["width"][view]
            extra = {k: v for k, v in counts[view].items() if k != "view"}
            assert extra["new_pair_reads"] <= extra["proposals"]
            assert row["new_hits"] <= row["added"] <= extra["distinct"]
            yield dict(
                **row,
                **extra,
                old_sum=cell["initial"][view]["width_sum"],
                new_sum=width["width_sum"],
                observed=width["observed"],
            )


def rates(r):
    return dict(
        **difference(r),
        old_mean=round(r["old_sum"] / max(1, r["old_sites"]), 4),
        new_mean=round(r["new_sum"] / max(1, r["sites"]), 4),
    )


def panel(uid, data, complete, plan, iso, grid):
    cases = list(design(complete["plan"]["choices"], plan))
    assert {name for name, _, _ in cases} == set(data["cells"])
    views, main, extras = {}, [], []
    for job in cases:
        name, arm, _ = job
        current = data["cells"][name]
        before = linked(uid, job, current, iso, grid)
        if name == root_name(uid, arm):
            views[arm] = current
            main.extend(detail(uid, current, before, arm))
        if uid == 41 and arm != "H":
            extras.extend(detail(uid, current, before, name))
    return main, list(contrasts(uid, views, data["comparisons"])), extras


def analyze(data):
    assert set(data) == set(map(str, DEV))
    sources = (
        read("complete_panel"),
        read("complete_schedule")["projects"],
        read("isolated_tree"),
        read("extension_grid"),
    )
    rows, pairs, more = [], [], []
    for uid in DEV:
        name = str(uid)
        a, b, c = panel(uid, data[name], *(s[name] for s in sources))
        rows.extend(a)
        pairs.extend(b)
        more.extend(c)
    assert len(rows) == len(pairs) == len(DEV) * len(BASE) * len(RULES) * len(VIEWS)
    assert len(more) == 32 and sum(len(r["cells"]) for r in data.values()) == 24
    return dict(
        effects=pooled(rows, ("comparison", "view"), rates),
        pairs=pooled(pairs, ("comparison", "view"), difference),
        furl=[dict(**r, **rates(r)) for r in more],
    )


def run(directory=None):
    record = directory is not None
    data = gather(directory) if record else read(STEM)
    tables = analyze(data)
    if record:
        store(STEM, data)
    for label, entries in tables.items():
        verify_file(PUB / f"{STEM}_{label}.csv", entries, record)
    for r in tables["effects"]:
        if r["project"] == "Dev-6" and r["view"] == "Production":
            print(
                r["comparison"],
                r["old_hits"],
                "to",
                r["hits"],
                "without witness",
                r["new_unwitnessed"],
                "additional indirect support",
                r["supported_gained"],
            )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use assertions with an optional trial directory")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
