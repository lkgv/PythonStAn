"""Check orphaned outputs against their uniquely completed replacement.

Exclude only named clock fields. Scheduler decisions, watchdogs, truncation
bits, native facts, proof owners, calls, exports and all type predictions
must match, including order and duplicates.
"""

from __future__ import annotations

import sys
from pathlib import Path

from scripts.s3 import trial_interruptions
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_freeze import checksum
from scripts.v31.s3_solve import filename
from scripts.v31.s3_tables import read

FILE = PUB / "scale3_recovered_outputs.json"
PHASE = {"commit_cpu_ns", "contracts_cpu_ns", "propagate_cpu_ns", "property_cpu_ns"}
TIMER = PHASE | {"cpu_ns", "solver_cpu_ns", "elapsed_s", "process_ns", "solver_s", "total_s"}


def normalize(doc):
    for key in TIMER:
        assert doc.pop(key) >= 0
    for phase in doc["phases"]:
        for key in PHASE:
            if key in phase:
                assert phase.pop(key) >= 0
    assert doc["local_budget"].pop("cpu_used_ms") >= 0
    schedule = doc["schedule"]
    assert schedule.pop("planning_ns") >= 0
    for values in schedule["costs"]:
        assert len(values) == 4 and values[0] >= 0
        values[0] = None
    for label, body in doc["projection"]["telemetry"]:
        if label == "refinement_budget":
            for pair in body:
                if pair[0] == "cpu_used_ms":
                    assert pair[1] >= 0
                    pair[1] = None
    return doc


def replacement(item, base, directory):
    tag, name = item["tag"], item["label"]
    uid, mode, arm, k = name.split(":")
    p = filename(base, tag, mode, int(uid), arm, int(k))
    old = directory / p.relative_to(base)
    assert checksum(old) == item["incomplete"]
    logs = (base / (tag + "_execution")).glob(name.replace(":", "_") + ".*.json")
    (record,) = [r for r in map(read, logs) if r["status"] == 0]
    assert record["sha256"] == checksum(p) and record["start"] > item["start_ns"] / 1e9
    a, b = read(old), read(p)
    seconds = [r["process_ns"] / 1e9 for r in (a, b)]
    assert normalize(a) == normalize(b)
    return dict(
        tag=tag,
        label=name,
        old=item["incomplete"],
        new=record["sha256"],
        result=digest(a),
        orphan_cpu_s=seconds[0],
        reported_cpu_s=seconds[1],
    )


def validate(summary):
    items = [
        r for batch in read(trial_interruptions.FILE) for r in batch["launches"] if r["incomplete"]
    ]
    assert len(summary) == len(items)
    for item, record in zip(items, summary, strict=True):
        assert item["tag"] == record["tag"] and item["label"] == record["label"]
        assert (
            item["incomplete"] == record["old"]
            and min(record["orphan_cpu_s"], record["reported_cpu_s"]) > 0
        )
        assert len(record["result"]) == len(record["new"]) == 64
    return round(sum(r["orphan_cpu_s"] for r in summary), 9)


def build(base, folders):
    sources = {checksum(f / "interrupted.json"): f for f in folders}
    results = []
    for group in read(trial_interruptions.FILE):
        for item in group["launches"]:
            if item["incomplete"]:
                results.append(replacement(item, base, sources[group["archive"]]))
    validate(results)
    use(FILE, results)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or (args and not (len(args) >= 3 and args[0] == "--build")):
        raise ValueError("Use --build STAGING INTERRUPT_DIR... or no arguments")
    if args:
        build(Path(args[1]), list(map(Path, args[2:])))
    result = read(FILE)
    print(
        "Confirmed replacements",
        len(result),
        "incomplete CPU lower bound",
        validate(result),
        digest(result),
    )
