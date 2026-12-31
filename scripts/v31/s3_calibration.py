"""Bounded Furl calibration. Keep pre-filtered visits distinct from interpreted roots."""
from __future__ import annotations

import json
from pathlib import Path
import sys

from scripts.v31.fp_body_tables import emit
from scripts.v31.fp_directory import WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_native_support import bridge
from scripts.v31.native import write
from scripts.v31.native_report import PUB
from scripts.v31.s3_graph import reach

FILE = PUB / "scale3_calibration.json"


def source(base):
    yield "M78", WORK / "export_package/full/L/41.json"
    for k in ("strict91", "bound91"):
        for j in (0, 1):
            yield k + ("-package" if j else "-control"), base / f"{k}_{j}.json"
    yield "eligible", base / "pilot/full/41/L_200.json"


def witness(row):
    panel = bridge(row, "Production")
    return {k: sorted(v) for k, v in panel.items() if k in ("exported", "exact", "raw", "joint", "linked")}


def timing(name, row):
    c = row.get("calibration", {})
    ab = row["local_budget"]
    roster = row.get("schedule") or {}
    costs = roster.get("costs", [])
    status = dict(test=name, packages=c.get("packages", True), ops=c.get("funcs", 2 if roster else 15),
                  stmts=c.get("stmts", 128 if roster else 2500), cpu=row["cpu_ns"]/1e9,
                  solver=row.get("solver_cpu_ns", 0)/1e9 if roster else None,
                  local=ab["cpu_used_ms"]/1e3, wall=row["solver_s"], total=row["total_s"],
                  visited=ab["visited"], deferred=ab["deferred"],
                  oversize=row["events"].get("oversize_root", 0), large=roster.get("oversize"),
                  eligible=roster.get("eligible"), outside=roster.get("outside"),
                  executed=len(costs) if costs else None,
                  truncated=sum(x[1] for x in costs) if costs else None,
                  watchdog=sum(x[-1] for x in costs) if costs else None,
                  admitted=row["domain"]["inserted"], proofs=row["dispatch"]["owned"].get("PackageClass", 0),
                  exact_physical=len(row["dispatch"]["supported"]))
    return status


def build(base):
    labels = json.loads((base/"pilot_scores/full/41/B_200.json").read_bytes())
    assert labels["views"]["Production"]["values"]["labels"] == 251
    from scripts.v31.fp_dev_inclusion import observations
    from scripts.v31.s3_graph import filtered
    obs = observations(Path(sys.argv[2]), 41)
    target = sorted(filtered(41, "Production", obs["trace"]["both"]))
    rows = []
    for name, path in source(base):
        r = json.loads(path.read_bytes())
        assert r["uid"] == 41 and r["arm"] == "L" and r["settled"] and not r["exhausted"]
        ids = [r[k + "_sha256"] for k in ("source", "roles", "selection", "queries")]
        rows.append(dict(ids=ids, timing=timing(name, r), observations=witness(r),
                         digest=digest(r), graph=digest(r["edges"]), native=digest(r["raw"]),
                         types=digest(r["types"]), seeds=digest(r["admissions"])))
    return dict(rows=rows, labels=target)


def verify(data):
    labels = set(map(tuple, data["labels"]))
    rows = data["rows"]
    assert len(labels) == 251 and len(rows) == 6 and len({tuple(r["ids"]) for r in rows}) == 1
    for row in rows:
        record = row["timing"]
        assert record["local"] < record["cpu"] and record["visited"] == 200
        metrics = {}
        relations = {}
        for k in ("exported", "exact", "raw", "joint", "linked"):
            bag = set(map(tuple, row["observations"][k]))
            relations[k] = bag
            metrics.update({k: len(bag), k + "_hits": len(bag & labels)})
        assert relations["joint"] <= relations["raw"] & relations["exact"]
        assert record["proofs"] == (161 if record["packages"] else 0)
        metrics.update(reach(relations["exported"], labels, relations["exact"]))
        if record["test"] == "eligible":
            assert record["solver"] <= record["cpu"] < 240
            assert record["executed"] == record["visited"] and not record["oversize"]
        yield dict(**record, **metrics)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) not in (1, 3):
        raise SystemExit("Use STAGING TYPE_FOLDER or replay with no arguments")
    record = len(sys.argv) == 3
    if record:
        write(FILE, build(Path(sys.argv[1])))
    emit("scale_calibration", verify(json.loads(FILE.read_bytes())), record)
