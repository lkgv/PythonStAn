"""Apply the registered summaries to the 286 cumulative-study records.

Keep a distinct file prefix and recompute every denominator from the follow-up.
The source checks below run on data from the same group and study as the score.
"""
from __future__ import annotations

from pathlib import Path
import sys
from unittest.mock import patch

from scripts.s3 import attribution, cluster_review, native_controls, negative_segments
from scripts.s3 import reconcile, risks, safety, scheduling, study_measure, study_pairs, study_plan, study_results
from scripts.v31 import s3_curves, s3_statistics, s3_tables as tables
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_freeze import frozen
from scripts.v31.s3_solve import filename

TAG = "s6b"


def emit(name, records, build):
    assert name and all(c.islower() or c == "_" for c in name)
    tables.emit(TAG + "_" + name, records, build)


def acquire(group, base, folder):
    uid, mode = group["uid"], group["mode"]
    obs = native_controls.reference(base, uid, mode, {}, folder)
    names = native_controls.executed(obs, obs["archive"], mode)["combined"]
    data = {}
    for arm in group["arms"]:
        if arm["label"] in native_controls.ARMS and arm["k"] == 200:
            source = filename(base, TAG, mode, uid, arm["label"], 200)
            raw = tables.read(source)
            assert digest(raw) == arm["receipt"] and raw["uid"] == uid
            assert raw["reach"]["after"] == raw["projection"]["policies"]["closed"]
            data[arm["receipt"]] = {v: native_controls.record(raw, names, v) for v in arm["views"]}
    library = safety.roster([group], base, TAG)
    return dict(group=digest(group), controls=data, library=library)


def validate(group, item):
    assert item["group"] == digest(group)
    controls = {r["receipt"]: r for r in group["arms"] if r["k"] == 200 and r["label"] in native_controls.ARMS}
    assert len(controls) == 4 and controls.keys() == item["controls"].keys()
    for key, arm in controls.items():
        rec = item["controls"][key]
        assert rec.keys() == arm["views"].keys()
        for view in arm["views"]:
            native_controls.verify(arm, view, rec[view])
    counts = list(safety.surfaces([group], item["library"]))
    assert len(counts) == (len(group["arms"]) * 3 if group["mode"] == "library" else 0)
    return item


def prepare(group, base, folder):
    uid, mode = group["uid"], group["mode"]
    study_pairs.check(TAG, group)
    path = base / (TAG + "_checks") / mode / f"{uid}.json"
    path.parent.mkdir(exist_ok=True, parents=True)
    if not path.is_file():
        use(path, validate(group, acquire(group, base, folder)))
    result = validate(group, tables.read(path))
    print("Library and controls", mode, uid, digest(result), flush=True)
    return result


def checks(groups, base=None, folder=None):
    path = PUB / f"scale3_{TAG}_negative_checks.json"
    if base:
        use(path, [prepare(g, base, folder) for g in groups])
    evidence = tables.read(path)
    controls, library = {}, {}
    for group, spec in zip(groups, evidence, strict=True):
        item = validate(group, spec)
        for bundle, name in ((controls, "controls"), (library, "library")):
            assert not bundle.keys() & item[name].keys()
            bundle.update(item[name])
    assert len(library) == 141 and len(controls) == 72
    build = bool(base)
    rows = list(safety.surfaces(groups, library))
    assert len(rows) == 423
    emit("library_retention", rows, build)
    emit("library_withdrawals", safety.causes(rows, library), build)
    emit("negative_segments", negative_segments.report(rows, library), build)
    emit("library_retention_summary", safety.summary(rows), build)
    emit("native_contrasts", native_controls.crossed(groups, controls), build)
    flags = list(safety.exceptions(groups))
    dest = PUB / f"scale3_{TAG}_flags.json"
    if build:
        use(dest, flags)
    assert tables.read(dest) == flags


def comparisons(groups, build):
    with patch.object(s3_curves, "one_view", reconcile.curve_view), patch.object(s3_curves, "emit", emit):
        s3_curves.compare(groups, build)
    for module in (scheduling, attribution, risks, cluster_review):
        with patch.object(module, "emit", emit):
            module.release(groups, build)
    adjusted = list(s3_statistics.adjusted(groups))
    assert len(adjusted) == 207
    emit("inference", adjusted, build)


def release(base=None, folder=None):
    groups = study_results.collect(TAG)
    before = [digest(g) for g in groups]
    assert len(before) == len(set(before)) == 18
    comparisons(groups, bool(base))
    checks(groups, base, folder)
    assert [digest(g) for g in groups] == before
    print("Cumulative follow-up", len(before), "groups", digest(before))


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__:
        raise ValueError("Use assertions")
    frozen()
    study_plan.check(TAG)
    study_measure.lock(TAG)
    if not args:
        release()
    elif len(args) == 3 and args[0] == "--build":
        release(Path(args[1]), Path(args[2]))
    elif len(args) > 3 and args[0] == "--prepare":
        base, folder = map(Path, args[1:3])
        for key in args[3:]:
            number, mode = key.split(":")
            uid = int(number)
            assert uid in tables.UIDS and mode in tables.MODES
            obj = tables.read(tables.release(base, TAG, uid, mode))
            assert (uid, mode) == (obj["uid"], obj["mode"])
            prepare(obj, base, folder)
    else:
        raise SystemExit("Use --prepare STAGING TYPE_DIRECTORY UID:MODE ..., --build STAGING TYPE_DIRECTORY or no arguments")
