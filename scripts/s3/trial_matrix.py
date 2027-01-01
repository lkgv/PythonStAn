"""Offline matched treatments with sealed property directions and the C baseline.

Solver workers read no labels, provider journal or runtime observations.
The guided condition replaces only the original 1,070 PropertyInvocation votes.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from dataclasses import replace
from hashlib import sha256
from unittest.mock import patch

from scripts.s3 import launch, sprint_matrix as main, sprint_telemetry, study_launch, study_measure
from scripts.v31 import s3_collect, s3_decisions, s3_design, s3_solve, type_audit
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native import ROOT

# One frozen engine per comparison. The D conditions are all offline.
SOURCES = {"s6cl": "first", "s6cr": "feedback", "s6d": "cached", "s6dn": "omit",
           "s6dr": "rank", "s6df": "feedback"}
TAGS = tuple(SOURCES)
OFFLINE = ("s6d", "s6dr", "s6dn", "s6df")
read, scrub = main.read, main.scrub


def selected(tag):
    assert tag in TAGS
    labels = ("L", "Scan") if tag == "s6d" else ("L",)
    modes = ("full",) if tag in ("s6dr", "s6dn") else main.MODES
    cells = [(uid, mode, label, 200) for uid in main.IDS for mode in modes for label in labels]
    return {":".join(map(str, item)):item for item in cells}


def adapters():
    return dict(main.adapters("s6c"), **{
        name: sha256((ROOT / "scripts/s3" / name).read_bytes()).hexdigest()
        for name in ("trial_matrix.py", "trial_workers.py")})


def validate(base, tag, uid):
    spec = read(base/tag/"calibration.json")
    assert spec["study"] == tag and spec["api_calls"] == spec["budget"] == 0
    assert spec["adapters"] == adapters() and spec["sources"] == digest(s3_design.hashes())
    assert spec["inputs"][str(uid)] == study_launch.files(base, uid)
    assert digest(spec["treatments"]) == digest(selected(tag))
    assert spec["protocol"] == SOURCES[tag]
    assert digest(spec) == (base/tag/"signature").read_text().strip()
    assert spec["control"] == digest(read(base/"s6c/calibration.json"))
    return spec


def baseline(base, tag, uid, mode):
    original = s3_solve.filename(base, "s6c", mode, uid, "B", 200)
    dest = s3_solve.filename(base, tag, mode, uid, "B", 200)
    assert original.read_bytes() == dest.read_bytes()
    item = read(original)
    assert (item["uid"], item["mode"], item["label"], item["k"]) == (uid, mode, "B", 200)
    s3_solve.validate(item)


def overlay(rows, votes, replacement):
    keys = [r["request"] for r in rows if r.get("task",{}).get("kind") == "PropertyInvocation"]
    assert len(keys) == len(set(keys)) and set(keys) == set(replacement) <= set(votes)
    new = votes.copy()
    for key in keys:
        vote = replacement[key]
        assert set(vote) == {"reason", "members"}
        assert type(vote["members"]) is list and 0 <= len(vote["members"]) <= 4
        assert all(type(name) is str and name for name in vote["members"])
        assert len(vote["members"]) == len(set(vote["members"]))
        assert bool(vote["members"]) == (vote["reason"] == "request")
        new[key] = vote
    assert all(votes[k] is new[k] for k in votes.keys()-replacement.keys())
    return new


def ballots(base, tag, uid, need):
    rows, votes = s3_decisions.tasks(base, uid, need)
    if not need or tag == "s6d":
        return rows, votes
    supplement = read(base/tag/"offers"/f"{uid}.json")
    assert digest(supplement) == read(base/tag/"calibration.json")["votes"][str(uid)]
    return rows, overlay(rows, votes, supplement)


@contextmanager
def expanded(tag):
    plan = selected(tag)
    with (patch.object(s3_solve, "PANEL", main.IDS), patch.object(s3_design, "manifest", lambda: plan),
          patch.object(s3_collect, "manifest", lambda: plan)):
        yield


@contextmanager
def monitor(base, tag, name, target):
    # Use the original observation tap at the identical clock boundary. Isolate
    # telemetry paths so repeated subject labels in other studies cannot collide.
    counter = {}
    original = s3_solve.measure

    def measure(out, edges, **kwargs):
        result = original(out, edges, **kwargs)
        counter.update({k:v for k, v in out.pt_solver.contracts.counters.items() if k.startswith("demand_")})
        return result

    def record(path, data):
        assert path.parent == base/"s6c_search" and data["cell"] == name
        assert not counter or tag in OFFLINE
        use(base/(tag+"_search")/path.name, dict(data, branches=counter))

    with (patch.object(s3_solve, "measure", measure), patch.object(sprint_telemetry, "use", record),
          sprint_telemetry.capture(base, name, target)):
        yield


def start(base, tag, name):
    scrub()
    uid, mode, arm, cap = selected(tag)[name]
    validate(base, tag, uid)
    target = s3_solve.filename(base, tag, mode, uid, arm, cap)
    if target.exists():
        raise FileExistsError(target)
    baseline(base, tag, uid, mode)
    base_config = s3_solve.config

    def config(*args):
        cfg, seeds, advisor, meta = base_config(*args)
        if tag in OFFLINE:
            fix = replace(cfg.pointer.fixpoint, demand_property_calls=True)
            cfg = replace(cfg, pointer=replace(cfg.pointer, fixpoint=fix))
        return cfg, seeds, advisor, meta

    def tasks(home, project, need):
        assert project == uid and home == base
        return ballots(home, tag, project, need)

    tap = study_launch.observe(base, tag, name, target) if arm == "L" else nullcontext()
    with (expanded(tag), patch.object(type_audit, "MeasuredLookup", study_measure.StudyLookup),
          patch.object(s3_solve, "tasks", tasks), patch.object(s3_solve, "config", config),
          monitor(base, tag, name, target), tap):
        launch.launch(base, tag, name)
