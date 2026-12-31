"""Verify three independent component choices and publish their conditional effects."""

from __future__ import annotations

import sys
from pathlib import Path

from scripts.v31.native_report import PUB
from scripts.v31.order_report import verify_file
from scripts.v31.recursive_audit import accessors, account, admissions, projection, safety
from scripts.v31.recursive_effect import adjacency, gather
from scripts.v31.recursive_trial import METHODS, schedule
from scripts.v31.replay_complete import read
from scripts.v31.trial_tables import difference, store, transitions

STEM = "recursive_seed"


def contrast(data):
    checks, links = [], {}
    expected = list(adjacency(data["lock"]["jobs"]))
    assert len(expected) == 24
    for positions, item in zip(expected, data["comparisons"], strict=True):
        a, b, i = positions
        assert (a, b, i + 1) == (item["source"], item["destination"], item["slot"])
        row = safety(item, data["cells"], links)
        checks.append(row)
    assert links.keys() == data["cells"].keys()
    return checks, links


def rows(data, complete, grid, previous, plan, controls):
    lock = data["lock"]
    table = complete["plan"]["choices"]
    assert schedule(table, plan) == lock
    common = set()
    for job in lock["jobs"]:
        arm, mask = job["arm"], job["mask"]
        label = arm + "." + mask
        cell = data["cells"][label]
        admissions(job, table, lock["parts"], cell, complete["reports"][arm])
        summary = controls[label]
        common.add(projection(job, cell, summary, previous, grid))
        state = account(cell["evidence"], mask, cell["entries"], accessors(cell["projection"]))
        native = summary["views"]["Production"]
        layer = cell["projection"]["policies"]["named"]["changes"]["Production"]
        yield dict(
            arm=arm,
            switches=mask,
            reused=int(job["prior"] is not None),
            **state,
            production=native["hits"],
            exports=native["exports"],
            exact=native["exact_hits"],
            with_getters=layer["after"]["hits"],
            with_exports=layer["after"]["exports"],
        )
    assert len(common) == 1


def local(first, last):
    return dict(
        raw_effect=last["raw_hits"] - first["raw_hits"],
        export_effect=last["exported_hits"] - first["exported_hits"],
        conditional_effect=last["projected_hits"] - first["projected_hits"],
        last_recursive=int(first["self_pair"] > last["self_pair"]),
    )


def movement(data, counts):
    effects = []
    for item in data["comparisons"]:
        a, b = item["source"], item["destination"]
        method = METHODS[item["slot"] - 1]
        change = local(counts[a], counts[b])
        assert change["raw_effect"] == change["conditional_effect"] == 1
        assert change["export_effect"] == 1 - 9 * change["last_recursive"]
        for label, values in (("native", item["effect"]["changes"]), ("getter", item["projected"])):
            part = "export_effect" if label == "native" else "conditional_effect"
            for r in transitions("Furl", a + "." + b, values):
                other = r["hits"] - r["old_hits"] - change[part]
                effects.append(
                    dict(
                        **r,
                        **difference(r),
                        policy=label,
                        target=method,
                        **change,
                        other_observed_delta=other,
                    )
                )
    assert sum(x["last_recursive"] for x in effects) == 24
    return effects


def analyze(data, complete, grid, previous, plan):
    checks, states = contrast(data)
    outcomes = list(rows(data, complete, grid, previous, plan, states))
    counts = {r["arm"] + "." + r["switches"]: r for r in outcomes}
    assert len(counts) == 16 and sum(r["reused"] for r in outcomes) == 8
    return dict(checks=checks, cells=outcomes, effects=movement(data, counts))


def run(directory=None):
    record = directory is not None
    data = gather(directory) if record else read(STEM)
    result = analyze(
        data,
        read("complete_panel")["41"],
        read("extension_grid")["41"]["rows"],
        read("getter_view")["41"]["cells"],
        read("complete_schedule")["projects"]["41"],
    )
    if record:
        store(STEM, data)
    for label, entries in result.items():
        verify_file(PUB / f"{STEM}_{label}.csv", entries, record)
    print("Furl 16 cells, 24 changes, six last recursive switches tested")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Enable assertions with an optional trials folder")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
