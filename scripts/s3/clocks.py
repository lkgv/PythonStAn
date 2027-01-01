"""Keep solver, export, classification and process clocks separate.

The optional Linux wait4 observations include interpreter startup, input
alignment, validation, serialization and interpreter teardown. Older direct
launches have no OS meter. Preserve nulls instead of imputing a process cost.
"""
from __future__ import annotations

import json
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import sys

from scripts.v31.native import write
from scripts.v31.native_report import PUB
from scripts.v31.s3_design import manifest
from scripts.v31.s3_results import identifies
from scripts.v31.s3_tables import collect, emit

PATH = PUB / "scale3_clocks.json"


def name(r):
    return f"{r['uid']}:{r['mode']}:{r['label']}:{r['k']}"


def attempts(folder, legal):
    by = defaultdict(list)
    for f in sorted(folder.glob("*.json")):
        r = json.loads(f.read_bytes())
        assert set(r) == {"start", "finish", "wall_s", "label", "status", "user", "system",
                          "max_rss_kb", "sha256"}
        assert r["label"] in legal
        by[r["label"]].append(r)
    return by


def build(arms, base, tag):
    runs = attempts(base / (tag + "_execution"), {name(r) for r in arms})
    table = {}
    for r in arms:
        folder = base / tag / r["mode"] / str(r["uid"])
        blob = (folder / f"{r['label']}_{r['k']}.json").read_bytes()
        assert blob.endswith(b"\n") and sha256(blob[:-1]).hexdigest() == r["receipt"]
        row = json.loads(blob)
        assert name(row) == name(r)
        table[name(r)] = dict(file_sha256=sha256(blob).hexdigest(), attempts=runs[name(r)],
                              wall_s=[row[k] for k in ("solver_s", "elapsed_s", "total_s")],
                              cpu_ns=[row[k] for k in ("solver_cpu_ns", "cpu_ns", "process_ns")])
    return table


def process(row, item):
    success = None
    for rec in item["attempts"]:
        assert rec["label"] == name(row)
        assert rec["user"] > 0 and rec["system"] >= 0 and rec["max_rss_kb"] > 0
        assert rec["finish"] - rec["start"] == rec["wall_s"] > 0
        assert success is None
        if rec["status"] == 0:
            assert rec["sha256"] == item["file_sha256"]
            success = rec
        else:
            assert rec["sha256"] is None
    if not item["attempts"]:
        return None
    assert success and success["wall_s"] >= item["wall_s"][-1]
    assert success["user"] + success["system"] + 0.01 >= row["measures"]["total"]
    return success


def breakdown(r, meter):
    m = r["measures"]
    solver, export, complete = meter["wall_s"]
    assert m["elapsed"] == solver and 0 < solver <= export <= complete
    native, clients, end = meter["cpu_ns"]
    assert 0 < native <= clients <= end
    assert [native/1e9, clients/1e9, end/1e9] == [m[k] for k in ("solver", "cpu", "total")]
    launch = process(r, meter) or {}
    aborted = [z for z in meter["attempts"] if z["status"]]
    return dict(**identifies(r), receipt=r["receipt"], solver_wall_s=solver, to_export_wall_s=export,
                calculate_wall_s=complete, solver_cpu_ns=native, to_export_cpu_ns=clients,
                treatment_cpu_ns=end, solver_external_cpu_ns=end-native, export_overhead_cpu_ns=clients-native,
                other_cpu_ns=end-clients, os_wall_s=launch.get("wall_s"), os_user_s=launch.get("user"),
                os_system_s=launch.get("system"), peak_rss_kib=launch.get("max_rss_kb"),
                aborted_launches=len(aborted),
                aborted_cpu_s=round(sum(x["user"] + x["system"] for x in aborted), 6))


def release(groups, base=None, tag="s2r"):
    rows = [r for g in groups for r in g["arms"]]
    if base:
        write(PATH, build(rows, base, tag))
    receipt = json.loads(PATH.read_bytes())
    assert set(manifest()) == set(receipt) == {name(r) for r in rows}
    records = [breakdown(r, receipt[name(r)]) for r in rows]
    emit("clocks", records, bool(base))
    print("OS meters", sum(row["os_user_s"] is not None for row in records), "of", len(records))


if __name__ == "__main__":
    if not __debug__ or (sys.argv[1:] and (len(sys.argv) != 4 or sys.argv[1] != "--build")):
        raise ValueError("Use --build STAGING TAG or no arguments")
    args = (Path(sys.argv[2]), sys.argv[3]) if sys.argv[1:] else ()
    release(collect(), *args)
