"""Recompute median construction cost using matched observations with equal ordered outputs."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from statistics import median

from scripts.v31.constraint_receipts import REPORT
from scripts.v31.construction_bench import FILES
from scripts.v31.native import DEV, NAMES, write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.paired_stats import paired

OBS = PUB / "construction_times.json"
RESULT = PUB / "construction_cost.csv"
AXES = ("cpu", "wall")
STAGES = ("front", "roots", "builder", "total")
VERSIONS = ("original", "snapshot")


def audit(row):
    for axis in AXES:
        stages = [row[f"{axis}_{k}_ns"] for k in STAGES]
        assert min(stages) > 0 and all(type(s) is int for s in stages)
        assert sum(stages[:-1]) == stages[-1]
    assert set(row["code"]["changed"]) == set(FILES)
    assert row["order"] == (DEV.index(row["uid"]) + row["block"] + VERSIONS.index(row["arm"])) % 2
    assert len(bytes.fromhex(row["code"]["fixed"])) == 32


def verify(rows, receipts):
    assert len(rows) == len(DEV) * len(VERSIONS) * 3
    changes = {}
    seen = set()
    for row in rows:
        uid, arm, block = row["uid"], row["arm"], row["block"]
        assert uid in DEV and arm in VERSIONS and block in (0, 1, 2)
        audit(row)
        assert row["publication"] == fingerprint(receipts[str(uid)])
        assert row["code"]["fixed"] == rows[0]["code"]["fixed"]
        assert changes.setdefault(arm, row["code"]["changed"]) == row["code"]["changed"]
        seen.add((uid, arm, block))
    assert len(rows) == len(seen)
    for f in FILES:
        left, right = [changes[v][f] for v in VERSIONS]
        assert left != right and all(len(bytes.fromhex(s)) == 32 for s in (left, right))


def comparison(name, axis, stage, base, updated):
    return dict(
        project=name,
        clock=axis,
        stage=stage,
        original_s=round(base / 1e9, 6),
        snapshot_s=round(updated / 1e9, 6),
        saved_s=round((base - updated) / 1e9, 6),
        speedup=round(base / updated, 5),
        saved_pct=round(100 * (1 - updated / base), 5),
    )


def summarize(rows, axis, stage):
    key = f"{axis}_{stage}_ns"
    baseline, improved = [], []
    result = []
    for uid in DEV:
        original, snapshot = [
            median(r[key] for r in rows if r["uid"] == uid and r["arm"] == label)
            for label in VERSIONS
        ]
        baseline.append(original)
        improved.append(snapshot)
        result.append(comparison(NAMES[uid], axis, stage, original, snapshot))
    result.append(comparison("Dev-6", axis, stage, sum(baseline), sum(improved)))
    if axis == "cpu":
        print(stage, result[-1]["original_s"], result[-1]["snapshot_s"], result[-1]["saved_pct"])
        if stage == "builder":
            print(
                "Project medians", paired([b - a for a, b in zip(improved, baseline, strict=True)])
            )
    return result


def run(source=None):
    if source:
        records = [
            json.loads((source / f"{uid}.{block}.{arm}.json").read_text())
            for uid in DEV
            for block in range(3)
            for arm in VERSIONS
        ]
    else:
        records = json.loads(OBS.read_text())
    verify(records, json.loads(REPORT.read_text()))
    if source:
        write(OBS, records)
    rows = [r for a in AXES for k in STAGES for r in summarize(records, a, k)]
    verify_file(RESULT, rows, bool(source))


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Enable assertions, optional path to trial files")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
