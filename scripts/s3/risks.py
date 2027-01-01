"""Pair safety exceptions on frozen coordinates, including the zero-model baseline.

A new failing coordinate is a paired difference. It does not locate the cause
inside the proposal generator. The detailed release retains predictions,
witnesses and ancestry resolutions, even if coordinate counts tie.
"""
from __future__ import annotations

import sys
from collections import defaultdict

from scripts.v31.s3_results import compact
from scripts.v31.s3_tables import collect, emit

POLICIES = ("native", "convention", "inclusive", "all_functions")
CONTRASTS = (("B", "P0"), ("B", "L"), ("U", "P0"), ("P0", "L"), ("P0", "C0"), ("L", "CL"),
             ("NoV", "-V"), ("-V", "L"), ("-O", "L"), ("-A", "L"), ("Shared", "L"), ("L", "Scan"))
COLLAPSED = ("C0", "CL")


def defects(view):
    values = view["values"]
    exceptions = {tuple(v["site"]) for v in view["resolved"]}
    exits = {tuple(f["site"]) for f in view["flags"] if f["dead"]}
    flags = {tuple(f["site"]) for f in view["flags"] if f["state"] == "closed" and f["missed"]}
    types = flags - exceptions
    assert len(types) == values["residual"]
    assert len(exits) == values["dead"]
    assert len(exceptions) == values["external"]
    result = dict(type=types, exit=exits)
    for name in POLICIES:
        if name in ("native", "all_functions"):
            status = view["negatives"][name]["combined"]
            failures, n = status["failures"], status["false_silences"]
        else:
            status = view["negatives"][name + "_policy"]
            failures, n = status["missed"], status["false_silence_count"]
        result[name] = {(q,) for q in failures}
        assert len(result[name]) == n
    return result


def panels(group, view):
    index = {}
    for arm in group["arms"]:
        if arm["k"] != 200:
            continue
        assert arm["label"] not in index
        index[arm["label"]] = defects(arm["views"][view])
    return index


def deltas(groups):
    for group in groups:
        for view in group["arms"][0]["views"]:
            index = panels(group, view)
            for left, right in CONTRASTS:
                if not {left, right} <= index.keys():
                    continue
                for metric, prior in index[left].items():
                    later = index[right][metric]
                    yield dict(uid=group["uid"], mode=group["mode"], view=view, category=metric,
                               control=left, arm=right, prior=len(prior), later=len(later),
                               retained=len(prior & later), resolved=len(prior - later),
                               introduced=len(later - prior), net=len(later) - len(prior))


def memberships(index):
    seen = defaultdict(set)
    for arm, fields in index.items():
        for category, locations in fields.items():
            for key in locations:
                seen[category, key].add(arm)
    return seen


def failure_details(group, view):
    details = defaultdict(dict)
    for arm in group["arms"]:
        label = arm["label"]
        if arm["k"] != 200 or label in COLLAPSED:
            continue
        for issue in arm["views"][view]["flags"]:
            details[tuple(issue["site"])][label] = [
                issue["predicted"], issue["missed"], issue["dead"], issue["checked"]]
    return details


def protected(groups):
    for g in groups:
        for view in g["arms"][0]["views"]:
            seen = memberships(panels(g, view))
            meta = failure_details(g, view)
            for (kind, loc), arms in sorted(seen.items()):
                independent = sorted(arms - set(COLLAPSED))
                if not independent:
                    continue
                yield dict(uid=g["uid"], mode=g["mode"], view=view, category=kind,
                           coordinate=compact(loc), in_baseline=int("B" in arms),
                           in_static=int("P0" in arms), in_guided=int("L" in arms),
                           noncollapsed=compact(independent), collapsed=compact(sorted(arms & set(COLLAPSED))),
                           details=compact(meta.get(loc, {})))


def release(groups, build):
    totals, incidents = list(deltas(groups)), list(protected(groups))
    assert len(totals) == (27*10+8+9)*6
    emit("risk_deltas", totals, build)
    if incidents:
        emit("protected_incidents", incidents, build)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use --build or no arguments")
    release(collect(), bool(sys.argv[1:]))
