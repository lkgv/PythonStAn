"""Measure the selector ablation on matched observed expressions.

Reindex -O independently. Its seed choices agree with P0 but its admission
and export behavior may differ. L shares all other directed requests and
the selected scheduling prefix with -O. An earlier abstention may change a
later placement even where both arms returned identical symbolic targets.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import sys

from scripts.s3 import placement, seed_paths, seeds
from scripts.v31.fp_domain import digest
from scripts.v31.native import write
from scripts.v31.native_report import PUB
from scripts.v31.s3_choices import attach, track
from scripts.v31.s3_graph import filtered
from scripts.v31.s3_solve import filename
from scripts.v31.s3_tables import collect, emit, read
from scripts.v31.s3_type_scores import reference

FILE = PUB / "scale3_seed_control.json"
STABLE = ("signature", "n", "reason", "first", "selected")


def acquire(base, folder, uid, mode):
    raw = read(filename(base, "s2r", mode, uid, "-O", 200))
    ports = read(filename(base, "s2r_ports", mode, uid, "-O", 200))
    assert digest(raw) == ports["receipt"]
    panel = read(base/"physical"/mode/f"{uid}.json")
    assert raw["source_sha256"] == panel["source"]
    idx = attach(raw, panel)
    observed = reference(base, uid, mode, {}, folder)
    witnesses = defaultdict(set)
    for *pos, target in filtered(uid, "Production", observed["expression"]):
        witnesses[tuple(pos)].add(target)
    rows = {}
    for key, point in panel["records"].items():
        span = tuple(point["span"])
        result = track(idx, point, key, witnesses[span], span[0])
        rows[point["ticket"]] = dict(labels=len(witnesses[span]), data=result)
    return dict(ports=ports, rows=rows)


def aligned(items, evidence):
    assert items.keys() == evidence.keys()
    replacement = {}
    for key, item in items.items():
        entry = evidence[key]
        sample = entry["data"]
        assert entry["labels"] == item["labels"]
        assert all(item["static"][k] == sample[k] for k in STABLE)
        value = dict(item, static=sample)
        seeds.check(value)
        replacement[key] = value
    return replacement


def arm(group, label):
    [r] = [r for r in group["arms"] if r["label"] == label and r["k"] == 200]
    return r


def match(group, record, guided):
    primary, control, other = [arm(group, a) for a in ("L", "-O", "P0")]
    assert primary["inputs"] == control["inputs"] == other["inputs"]
    assert primary["label_order"] == control["label_order"]
    for k in ("roles_plan", "queries_plan"):
        assert control["signatures"][k] == primary["signatures"][k]
    assert control["signatures"]["selection_plan"] == other["signatures"]["selection_plan"]
    for f in ("ordered", "plan"):
        assert control["execution"]["schedule"][f] == primary["execution"]["schedule"][f]
    proof = record["ports"]
    placement.verify(proof, control)
    assert [p["ticket"] for p in proof["rows"]] == [p["ticket"] for p in guided["rows"]]
    # Restore the static role name only inside the reusable expression counter.
    return dict(proof, label="P0")


def work(g, control, reference, project):
    columns = ("cpu_ns", "elapsed", "replayed", "contracts_ns", "candidates", "refused", "phases")
    costs = {k: control[k] for k in columns}
    before, after = reference["rows"], control["rows"]
    assert len(before) == len(after) == len(project)
    same = sum(a["route"] == b["route"] and a["earlier_atoms"] == b["earlier_atoms"]
               for a, b in zip(before, after, strict=True) if a["ticket"] == b["ticket"])
    return dict(uid=g["uid"], mode=g["mode"], offers=len(project), identical_prefix_and_route=same,
                scored=digest(project), receipt=control["receipt"], **costs)


def matched(groups, ledger):
    projects, ports = seeds.load(), read(placement.PORTS)
    assert {arm(g, "-O")["receipt"] for g in groups} == ledger.keys()
    revised, current, history = {}, {}, []
    for g in groups:
        key = g["uid"], g["mode"]
        rec = ledger[arm(g, "-O")["receipt"]]
        prior, guided = (ports[arm(g, a)["receipt"]] for a in ("P0", "L"))
        ctrl = match(g, rec, guided)
        revised[key] = aligned(projects[key], rec["rows"])
        for evidence in (ctrl, guided):
            current[evidence["receipt"]] = evidence
        history.append(work(g, ctrl, prior, revised[key]))
    return revised, current, history


def release(base=None, folder=None):
    groups = collect()
    build = base is not None
    if build:
        write(FILE, {arm(g, "-O")["receipt"]: acquire(base, folder, g["uid"], g["mode"]) for g in groups})
    projects, evidence, history = matched(groups, read(FILE))
    emit("seed_control_work", history, build)
    items = list(seed_paths.paths(projects, evidence))
    for row in items:
        if row["arm"] == "P0":
            row["arm"] = "-O"
    emit("seed_control_paths", items, build)
    emit("seed_control_changes", seed_paths.changes(projects, evidence), build)


if __name__ == "__main__":
    if not __debug__ or (sys.argv[1:] and (len(sys.argv) != 4 or sys.argv[1] != "--build")):
        raise ValueError("Use --build STAGING TYPE_DIRECTORY or no arguments")
    release(*map(Path, sys.argv[2:]))
