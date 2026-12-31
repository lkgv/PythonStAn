"""Measure one-reader counterfactuals without conflating raw and exported calls."""

from __future__ import annotations

import json

from scripts.v31.anchor_measure import record_pair
from scripts.v31.complete_effect import describe_library, read_trial, site_counts
from scripts.v31.grid_measure import intervention
from scripts.v31.indirect import VIEWS
from scripts.v31.intervention import study
from scripts.v31.isolate_measure import manifest
from scripts.v31.native import canonical, truth_for
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.property_locations import prepare
from scripts.v31.property_measure import prior, record
from scripts.v31.recursive_trial import SCOPE, schedule
from scripts.v31.supplement_grid import blends


def adjacency(jobs):
    labels = {j["arm"] + "." + j["mask"] for j in jobs}
    assert len(labels) == 16
    for a in sorted(labels):
        for i in range(3):
            if a[3 + i] == "1":
                continue
            b = a[: 3 + i] + "1" + a[4 + i :]
            assert b in labels
            yield a, b, i


def select_rows(raw, obs):
    def outside(key):
        return fingerprint([r for r in raw[key] if r[0] != SCOPE])

    return dict(
        incoming=sorted(x for x in raw["raw"] if x[1] == SCOPE),
        direct=sorted(x for x in raw["raw"] if x[0] == SCOPE),
        exported=sorted(x for x in raw["edges"] if x[0] == SCOPE),
        others=dict(raw=outside("raw"), edges=outside("edges")),
        receiver=[
            x[3:] for x in raw["types"] if canonical(x[0] + "." + x[1]) == SCOPE and x[2] == "self"
        ],
        observed=sorted(b for a, b in obs if a == SCOPE),
    )


def load_trial(base, job, table):
    arm, mask = job["arm"], job["mask"]
    old = job["prior"]
    if old is None:
        folder = base / "cube" / mask
        raw = read_trial(folder, table, arm)
        candidate = folder / "candidate" / (arm + ".json")
    else:
        name = arm + "." + old
        raw = prior(base, 41, name, arm, table)
        candidate = base / "properties" / "41" / (name + ".json")
    item = json.loads(candidate.read_text())
    assert raw["treatment"] == job["identity"]
    assert item["name"] == arm + "." + (old or mask)
    return raw, item


def cell(raw, table, parts, obs):
    info = manifest(raw, obs)
    info["guard"] = fingerprint(info["guard"])
    return dict(
        report=info,
        entries=intervention(raw, table, raw["arm"], parts),
        sites={v: site_counts(raw, v, obs) for v in VIEWS},
        library=describe_library(raw, obs),
        evidence=select_rows(raw, obs),
    )


def one_pair(a, b, index, data, obs):
    first, x = data[a]
    second, y = data[b]
    return dict(
        source=a,
        destination=b,
        slot=index + 1,
        effect=record_pair((first, second), obs),
        projected=study(x, y, obs),
    )


def gather(base):
    source = base / "complete" / "treatments" / "41" / "conditions.json"
    table = json.loads(source.read_text())["choices"]
    plan = json.loads((PUB / "complete_schedule.json").read_text())["projects"]["41"]
    design = schedule(table, plan)
    assert design == json.loads((base / "cube" / "schedule.json").read_text())
    coordinates = prepare(41, base)
    obs, _ = truth_for(41)
    data, cells = {}, {}
    for job in design["jobs"]:
        arm, mask = job["arm"], job["mask"]
        label = arm + "." + mask
        spec = blends(table, arm, design["parts"], mask)
        raw, item = load_trial(base, job, spec)
        subset = cell(raw, spec, design["parts"], obs)
        details, conditional = record(raw, item, obs, coordinates)
        data[label] = (raw, conditional["named"])
        cells[label] = dict(**subset, projection=details)
    rows = [one_pair(a, b, i, data, obs) for a, b, i in adjacency(design["jobs"])]
    return dict(lock=design, cells=cells, comparisons=rows)
