"""Additional Track A evidence from public receipts, with project-disjoint counts.

The bundle points apply the same K separately to each project. They are not a
single schedule that can spend unused visits on a different project.
"""
from __future__ import annotations

from collections import defaultdict
import sys

from scripts.v31.s3_curves import dominates, overlap, prefix, critical
from scripts.v31.s3_results import compact, percent
from scripts.v31.s3_schedule import CAPS
from scripts.v31.s3_solve import SCHEDULERS
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_tables import collect, emit, divide, sum_group

SCOPES = (("full", "Production"), ("full", "All"), ("library", "Production"))
FRAMES = ("eligible_frames", "mixed_frames", "active_speculative", "active_exact", "provenance_routes")
GRAPH = ("origins", "direct", "matched1", "wrong1", "truth5", "predictions5",
         "matches5", "supported5", "exact5", "shortcut5", "wrong5", "exports_elsewhere")
SIZE = ("eligible", "outside", "visited", "scheduled", "deadline", "solver_cpu", "local_ms",
        "truncated", "watchdog", "exported", "exported_hits", "labels", "joint_hits",
        "linked_hits", "singleton", "closed", "guards", "residual", "dead", "false_silences")
INTERPRET = ("intersection_available", "intersection_seen", "intersection_interpreted",
             "intersection_unvisited_scopes", "intersection_scopes", "union_seen", "union_interpreted")


def coverage(groups, mode):
    buckets = defaultdict(list)
    for g in groups:
        if g["mode"] != mode or g["uid"] not in PANEL:
            continue
        idx = {(r["label"], r["k"]): r for r in g["arms"] if r["label"] in SCHEDULERS}
        for row in prefix(idx):
            profile = critical(g["critical"], row)
            buckets[row["label"], row["k"]].append((row, profile))
    return buckets


def points(groups, mode, view):
    """Use pooled denominators, never average precision percentages across projects."""
    result = {}
    for (name, k), bundle in coverage(groups, mode).items():
        rows, profiles = zip(*bundle, strict=True)
        assert len(rows) == len(PANEL) and {r["uid"] for r in rows} == set(PANEL)
        v = sum_group(rows, view)
        cols = {key: v[key] for key in (*SIZE, *GRAPH, "recall_pct", "fraction_observed")}
        costs = {key: sum(p[key] for p in profiles) for key in INTERPRET}
        result[name, k] = dict(mode=mode, view=view, arm=name, k=k,
                               interpreted=sum(r["measures"]["interpreted"] for r in rows),
                               **cols, **costs, hits_per_solver_s=divide(v["exported_hits"], v["solver_cpu"]),
                               joint_per_solver_s=divide(v["joint_hits"], v["solver_cpu"]))
    assert len(result) == len(SCHEDULERS) * len(CAPS)
    return result


def frontier(bundle):
    for (name, k), row in bundle.items():
        rivals = [(a, cap) for (a, cap), other in bundle.items() if dominates(other, row)]
        peers = [a for a, cap in rivals if cap == k]
        beats = [a for (a, cap), other in bundle.items() if cap == k and dominates(row, other)]
        yield dict(**row, frontier=int(not rivals), same_cap_frontier=int(not peers),
                   dominated_by=compact(rivals), same_cap_dominated_by=compact(peers),
                   same_cap_dominates=compact(beats))


def differences(old, new, view):
    assert old["inputs"] == new["inputs"] and old["label_order"] == new["label_order"]
    assert old["coordinate_order"] == new["coordinate_order"]
    prev, curr = old["views"][view], new["views"][view]
    assert prev["sites"]["layout"] == curr["sites"]["layout"]
    for field in ("exported", "joint", "linked"):
        a, b = [set(v["hits"][field]) for v in (prev, curr)]
        yield field + "_gained", len(b-a)
        yield field + "_lost", len(a-b)
    for field, getter in (("singleton", lambda x: x["sites"]["mono"]), ("type", lambda x: x["closed"])):
        a, b = [set(getter(v)) for v in (prev, curr)]
        yield field + "_gained", len(b-a)
        yield field + "_lost", len(a-b)


def step(old, new, view):
    before, after = old["measures"], new["measures"]
    controls = overlap(old, new)
    assert old["label"] == new["label"] and old["k"] < new["k"]
    assert controls["common_selected"] == before["scheduled"]
    for name in ("selection_plan", "queries_plan", "roles_plan"):
        assert old["signatures"][name] == new["signatures"][name]
    moved = dict(differences(old, new, view))
    d_cpu = after["solver"] - before["solver"]
    d_work = after["visited"] - before["visited"]
    d_hits = moved["exported_gained"] - moved["exported_lost"]
    left, right = [v["views"][view]["values"] for v in (old, new)]
    assert d_hits == right["exported_hits"] - left["exported_hits"]
    return dict(uid=new["uid"], mode=new["mode"], view=view, arm=new["label"], start=old["k"], end=new["k"],
                **controls, **moved, visited_delta=d_work, solver_s_delta=round(d_cpu, 9),
                exports_delta=right["exported"]-left["exported"], hits_delta=d_hits,
                wrong5_delta=right["wrong5"]-left["wrong5"], wrong1_delta=right["wrong1"]-left["wrong1"],
                marginal_hits_per_new_visit=divide(d_hits, d_work) if d_work > 0 else "",
                marginal_hits_per_s=divide(d_hits, d_cpu) if d_cpu > 0 else "")


def stairs(groups):
    for g in groups:
        if g["uid"] not in PANEL:
            continue
        idx = {(r["label"], r["k"]): r for r in g["arms"]}
        for name in SCHEDULERS:
            for prev, nxt in zip(CAPS, CAPS[1:]):
                old, new = idx[name, prev], idx[name, nxt]
                for view in old["views"]:
                    yield step(old, new, view)


def fanning(row, view):
    v = row["views"][view]["values"]
    assert v["wrong5"] + v["matches5"] == v["predictions5"]
    assert v["supported5"] + v["shortcut5"] == v["matches5"]
    assert v["wrong1"] + v["matched1"] == v["direct"]
    assert v["matched1"] == v["exported_hits"]
    assert v["direct"] + v["exports_elsewhere"] == v["exported"]
    out = {field: v[field] for field in (*GRAPH, "exported", "joint_hits", "labels", "singleton")}
    out.update({key: row["execution"]["frames"][key] for key in FRAMES})
    out.update({key: row["measures"][key] for key in ("solver", "total", "admissions")})
    return dict(**out, wrong1_per_origin=divide(v["wrong1"], v["origins"]),
                wrong5_per_origin=divide(v["wrong5"], v["origins"]),
                recall_pct=percent(v["matched1"], v["labels"]),
                share_pct=percent(v["matched1"], v["exported"]))


def frames(groups):
    for g in groups:
        if g["mode"] != "full" or g["uid"] not in (*PANEL, 46):
            continue
        index = {r["label"]: r for r in g["arms"] if r["k"] == 200}
        shared, split = index["Shared"], index["L"]
        assert split["execution"]["split"] and not shared["execution"]["split"]
        for key in ("selection_plan", "roles_plan", "queries_plan"):
            assert shared["signatures"][key] == split["signatures"][key]
        controls = overlap(shared, split)
        assert controls["same_plan"]
        for view in shared["views"]:
            yield frame_delta(shared, split, view, controls)


def frame_delta(shared, split, view, controls):
    a, b = fanning(shared, view), fanning(split, view)
    assert a["origins"] == b["origins"] and a["truth5"] == b["truth5"]
    cols = {f"{k}_shared": val for k, val in a.items()}
    cols.update({f"{k}_split": val for k, val in b.items()})
    cols.update({f"{k}_delta": round(b[k] - v, 9) for k, v in a.items()})
    return dict(uid=split["uid"], view=view, **controls, **dict(differences(shared, split, view)), **cols)


def release(groups, build):
    pooled = [r for scope in SCOPES for r in frontier(points(groups, *scope))]
    marginal = list(stairs(groups))
    paired = list(frames(groups))
    assert len(pooled) == 54 and len(marginal) == 135 and len(paired) == 8
    emit("pooled_schedule", pooled, build)
    emit("schedule_steps", marginal, build)
    emit("quarantine", paired, build)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use --build or no arguments")
    release(collect(), bool(sys.argv[1:]))
