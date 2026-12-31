"""Read verified per-project receipts once and publish additive, disjoint summaries."""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path
import sys

from scripts.v31.fp_domain import digest
from scripts.v31.fp_joint_config import METERS, CLOCKS
from scripts.v31.fp_matrix import MAIN
from scripts.v31.native import DEV, write
from scripts.v31.native_report import PUB
from scripts.v31.s3_contrasts import COMPARISONS
from scripts.v31.s3_design import manifest
from scripts.v31.s3_freeze import MATRIX
from scripts.v31.s3_results import paired, performance, percent, runtime, verify_group
from scripts.v31.s3_sources import PANEL

UIDS = (*PANEL, *DEV)
MODES = ("full", "library")
MAIN_TREATMENTS = (*MAIN, "NoV")
TIERS = ("NoV", "-V", "L", "Scan")
WORK = (*METERS, *CLOCKS, "property_unique_candidates", "property_unique_admitted",
        "solver_cpu", "cpu_with_clients", "total_cpu", "local_ms", "eligible", "oversize",
        "scheduled", "visited", "outside", "deadline", "truncated", "watchdog", "selections",
        "attempts", "admissions", "contracts", "proof_writes", "supported_sites", "published", "proof_omitted",
        "properties_ever", "properties_withdrawn", "property_last", "guards", "branch_checks",
        "inductive_checks", "inductive_accepts", "branch_refinements", "mixed_frames", "active_speculative")
LINKS = ("linked_statements", "published_links", "property_links")


def read(path):
    return json.loads(path.read_bytes())


def emit(name, records, build):
    path = PUB / f"scale3_{name}.csv"
    data = list(records)
    assert data and all(r.keys() == data[0].keys() for r in data)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, list(data[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(data)
    if build:
        path.write_text(buf.getvalue())
    assert buf.getvalue().encode() == path.read_bytes(), path
    print(name, len(data), digest(data), flush=True)


def release(base, tag, uid, mode):
    return base / (tag + "_pairs") / mode / f"{uid}.json"


def receipt(uid, mode):
    return PUB / f"scale3_{mode}_{uid}.json"


def check(group):
    verify_group(group)
    uid, mode = group["uid"], group["mode"]
    assert uid in UIDS and mode in MODES
    views = {"All", "Production"} if mode == "full" else {"Production"}
    assert all(set(r["views"]) == views for r in group["arms"])
    assert ("critical" in group) == (uid in PANEL)
    _coverage(uid, mode, group)


def _coverage(uid, mode, group):
    keys = [(uid, mode, r["label"], r["k"]) for r in group["arms"]]
    expected = [row for row in manifest().values() if row[:2] == (uid, mode)]
    assert keys == expected
    present = {arm for _, _, arm, k in keys if k == 200}
    required = [(a, b) for a, b in COMPARISONS if {a, b} <= present]
    assert required == [(c["left"], c["right"]) for c in group["contrasts"]]
    assert len({r["receipt"] for r in group["arms"]}) == len(keys)


def collect(base=None, tag="s2r"):
    assert digest(manifest()) == MATRIX
    groups = []
    for uid in UIDS:
        for mode in MODES:
            dest = receipt(uid, mode)
            group = read(release(base, tag, uid, mode) if base else dest)
            assert (group["uid"], group["mode"]) == (uid, mode)
            check(group)
            if base:
                write(dest, group)
                assert read(dest) == group
            groups.append(group)
    assert sum(len(g["arms"]) for g in groups if g["mode"] == "library") == 141
    return groups


def divide(a, b):
    return round(a / b, 8) if b else ""


def quality(v):
    tp = v["exported_hits"]
    return dict(fraction_observed=percent(tp, v["exported"]), recall_pct=percent(tp, v["labels"]),
                joint_recall_pct=percent(v["joint_hits"], v["labels"]),
                archive_pct=percent(v["exported_old"], v["archived"]),
                unwitnessed=v["exported"]-tp, exports_per_hit=divide(v["exported"], tp),
                net_redundancy=divide(v["exported"]-tp, tp),
                mono_pct=percent(v["singleton"], v["calls"]),
                closed_pct=percent(v["closed"], v["sites"]),
                observed_f1=percent(2*tp, v["exported"]+v["labels"]))


def one_view(row, view, value):
    metrics = performance(row, view, value)
    det = runtime(row)
    return {**metrics, **quality(value["values"]), **{k: det[k] for k in WORK}}


def grouped(groups, mode, view, uid_set):
    return [r for g in groups if g["mode"] == mode and g["uid"] in uid_set
            for r in g["arms"] if view in r["views"] and r["k"] == 200 and r["label"] in MAIN_TREATMENTS]


def sum_group(rows, view):
    metrics = [one_view(r, view, r["views"][view]) for r in rows]
    fields = [*sorted(rows[0]["views"][view]["values"]), *LINKS, *WORK]
    assert len(fields) == len(set(fields))
    total = {key: sum(v[key] for v in metrics) for key in fields}
    total.update(quality(total))
    return total


def summaries(groups):
    for panel, ids in (("Dev6", DEV), ("Scale3", PANEL), ("Dev9", UIDS)):
        for mode, view in (("full", "Production"), ("full", "All"), ("library", "Production")):
            rows = grouped(groups, mode, view, ids)
            for arm in MAIN_TREATMENTS:
                hits = [r for r in rows if r["label"] == arm]
                assert len(hits) == len(ids) and {r["uid"] for r in hits} == set(ids)
                yield dict(panel=panel, mode=mode, view=view, projects=len(ids), arm=arm, **sum_group(hits, view))


def tables(groups, build):
    arms = [r for g in groups for r in g["arms"]]
    main = [r for r in arms if r["label"] in MAIN_TREATMENTS and r["k"] == 200]
    assert len(main) == 180
    emit("runtime", map(runtime, arms), build)
    per_view = [one_view(r, name, v) for r in arms for name, v in sorted(r["views"].items())]
    emit("views", per_view, build)
    _outputs(groups, per_view, build)


def _outputs(groups, per_view, build):
    emit("primary", (v for v in per_view if v["arm"] in MAIN and v["k"] == 200), build)
    emit("summary", summaries(groups), build)
    contrasts = [v for g in groups for v in paired(g)]
    emit("paired", contrasts, build)
    emit("ladder", (v for v in per_view if v["arm"] in TIERS and v["k"] == 200), build)
    emit("resolutions", (dict(uid=g["uid"], mode=g["mode"], sha256=digest(g),
                               solves=len(g["arms"]), comparisons=len(g["contrasts"])) for g in groups), build)


if __name__ == "__main__":
    if not __debug__ or (sys.argv[1:] and (len(sys.argv) != 4 or sys.argv[1] != "--build")):
        raise ValueError("Use --build STAGING TAG or no arguments")
    new = bool(sys.argv[1:])
    source = collect(Path(sys.argv[2]), sys.argv[3]) if new else collect()
    tables(source, new)
