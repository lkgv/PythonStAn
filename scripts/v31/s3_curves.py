"""Pair the three schedules on shared inputs, eligibility and K. Report actual CPU."""
from __future__ import annotations

from collections import Counter
import sys

from scripts.v31.s3_results import compact, percent
from scripts.v31.s3_schedule import CAPS
from scripts.v31.s3_solve import SCHEDULERS
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_tables import collect, divide, emit, one_view

VIEWS = ("Production", "All")
METRICS = ("solver_cpu", "local_ms", "deadline", "watchdog", "truncated", "outside",
           "selections", "admissions", "proof_writes", "guards", "mixed_frames",
           "labels", "exported", "exported_hits", "exact_hits", "joint_hits", "linked_hits",
           "calls", "singleton", "closed", "residual", "dead", "false_silences", "wrong1", "wrong5",
           "recall_pct", "fraction_observed", "mono_pct")


def dominates(left, right):
    """Non-dominance in solver CPU, observed share and recall. No rounding or extrapolation."""
    assert left["labels"] == right["labels"] and left["exported"] and right["exported"]
    comparisons = (right["solver_cpu"] - left["solver_cpu"],
                   left["exported_hits"] - right["exported_hits"],
                   left["exported_hits"]*right["exported"] - right["exported_hits"]*left["exported"])
    return min(comparisons) >= 0 and max(comparisons) > 0


def prefix(groups):
    previous = {}
    for k in CAPS:
        for name in SCHEDULERS:
            row = groups[name, k]
            plan = row["execution"]["schedule"]
            assert plan["plan"][:len(previous.get(name, ()))] == previous.get(name, [])
            assert all(row["signatures"][field] == groups["L", 200]["signatures"][field]
                       for field in ("queries_plan", "selection_plan"))
            assert plan["ordered"] == groups["L", 200]["execution"]["schedule"]["ordered"]
            previous[name] = plan["plan"]
            yield row


def critical(spec, row):
    refs = {side: set(spec["profiles"][side]["critical"]) for side in ("-A", "L")}
    inter = refs["-A"] & refs["L"]
    union = refs["-A"] | refs["L"]
    plan = row["execution"]["schedule"]
    seen = set(plan["visits"])
    paid = set(plan["interpreted"])
    out = {}
    for label, pool in (("intersection", inter), ("union", union)):
        scopes = {spec["scopes"][i] for i in pool}
        active = {spec["scopes"][i] for i in pool & seen}
        out.update({label+"_available": len(pool), label+"_seen": len(seen & pool),
                    label+"_interpreted": len(paid & pool), label+"_deferred": len(pool - seen),
                    label+"_scopes": len(scopes), label+"_unvisited_scopes": len(scopes - active)})
    assert Counter(spec["profiles"][row["label"]]["roles"][i] for i in seen) == plan["visited_roles"]
    return dict(out, visited_roles=compact(plan["visited_roles"]))


def schedule(g, view):
    index = {(r["label"], r["k"]): r for r in g["arms"] if r["label"] in SCHEDULERS}
    assert len(index) == len(SCHEDULERS)*len(CAPS)
    data = {}
    for row in prefix(index):
        arm, k = row["label"], row["k"]
        metrics = one_view(row, view, row["views"][view])
        info = dict(panel="Scale3", uid=row["uid"], mode=g["mode"], view=view, arm=arm, k=k,
                    eligible=metrics["eligible"], oversize=metrics["oversize"], visited=metrics["visited"],
                    interpreted=metrics["interpreted"], scheduled=metrics["scheduled"],
                    percent_visited=percent(metrics["visited"], metrics["eligible"]))
        info.update({name: metrics[name] for name in METRICS})
        info.update(g["priority"][arm][str(k)])
        info.update(critical(g["critical"], row))
        info.update(hits_per_cpu=divide(info["exported_hits"], info["solver_cpu"]),
                    joint_per_cpu=divide(info["joint_hits"], info["solver_cpu"]))
        data[arm, k] = info
    for (arm, k), point in data.items():
        dominators = [f"{a}@{cap}" for (a, cap), proposal in data.items() if dominates(proposal, point)]
        peers = [a for (a, cap), proposal in data.items() if k == cap and dominates(proposal, point)]
        point.update(frontier=int(not dominators), same_cap_frontier=int(not peers),
                     dominators=compact(dominators), peer_dominators=compact(peers))
    return index, data


def overlap(left, right):
    one, two = (r["execution"]["schedule"] for r in (left, right))
    return dict(same_attempts=left["signatures"]["attempts"] == right["signatures"]["attempts"],
                same_admissions=left["signatures"]["admissions"] == right["signatures"]["admissions"],
                same_plan=one["plan"] == two["plan"],
                common_selected=len(set(one["plan"]) & set(two["plan"])),
                common_visited=len(set(one["visits"]) & set(two["visits"])),
                common_interpreted=len(set(one["interpreted"]) & set(two["interpreted"])))


def pairs(index, data):
    for k in CAPS:
        for a, b in (("Uniform", "-A"), ("Uniform", "L"), ("-A", "L")):
            before, after = data[a, k], data[b, k]
            uid, view = after["uid"], after["view"]
            out = dict(uid=uid, mode=after["mode"], view=view, k=k, left=a, right=b,
                       dominates=dominates(after, before), dominated=dominates(before, after))
            left, right = index[a, k], index[b, k]
            out.update(overlap(left, right))
            for candidate in ("exported", "joint", "linked"):
                x, y = (set(r["views"][view]["hits"][candidate]) for r in (left, right))
                out[candidate+"_gained"] = len(y-x)
                out[candidate+"_lost"] = len(x-y)
            for m in (*METRICS, "intersection_seen", "union_seen", "model_seen", "static_seen"):
                out[m+"_delta"] = round(after[m]-before[m], 9)
            yield out


def compare(groups, build):
    points, rows = [], []
    for g in groups:
        if g["uid"] in PANEL:
            for view in (VIEWS if g["mode"] == "full" else ("Production",)):
                index, data = schedule(g, view)
                points.extend(data.values())
                rows.extend(pairs(index, data))
    assert len(points) == len(rows) == 162
    emit("curves", points, build)
    emit("scheduling_effects", rows, build)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use --build or no arguments")
    compare(collect(), bool(sys.argv[1:]))
