"""Identify the exact supporting statements behind marginal graph recoveries.

A generic verified edge elsewhere in the output cannot earn two-hop credit.
Compare pair indices only within a project, build and reference order.
"""
from __future__ import annotations

from pathlib import Path
import sys

from scripts.s3 import bridge, study_results, support
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_results import compact, identifies
from scripts.v31.s3_tables import collect, emit, read

TAGS = ("s2r", "s6a", "s6b")
CONTRASTS = (*bridge.PAIRINGS, ("P0", "L"), ("B", "L"))
FAMILIES = ("all", "two_hop", "Requested", "Structural", "Enumerated")


def included(owner, family):
    if family == "all":
        return True
    if not owner.endswith(bridge.KINDS):
        return False
    return family == "two_hop" or owner.startswith(family)


def proof_data(label, view, sites, left, right):
    old, new = left["views"][view], right["views"][view]
    assert left["label_order"] == right["label_order"]
    assert old["sites"]["layout"] == new["sites"]["layout"]
    before, after = set(old["hits"]["joint"]), set(new["hits"]["joint"])
    selected = [q for q in sites if included(q["owner"], label)]
    pairs = {(q["caller"], q["target"]) for q in selected}
    matched = {q["pair"] for q in selected if q["pair"] is not None}
    assert matched <= after and len(matched) <= len(pairs)
    gained = matched - before
    expressions = {(q["caller"], *q["span"], q["target"]) for q in selected if q["expression"]}
    observed = {q["pair"] for q in selected if q["expression"] and q["pair"] is not None}
    mono = {q["stmt"] for q in selected if q["mono"]}
    new_mono = mono - set(old["sites"]["mono"])
    retained = {q["stmt"] for q in selected if q["closed"]}
    assert mono <= retained <= set(new["sites"]["closed"])
    assert mono <= set(new["sites"]["mono"])
    return dict(**identifies(right), view=view, control=left["label"], family=label,
                prior=left["receipt"], current=right["receipt"], support_records=len(selected),
                statements=len({q["stmt"] for q in selected}), pairs=len(pairs),
                witnessed=len(matched), preexisting_hits=len(matched & before),
                gained_from_family=len(gained), gained_with_expression=len(gained & observed),
                gained_total=len(after-before), lost_total=len(before-after),
                joint_net=len(after)-len(before), expression_hits=len(expressions),
                closed_statements=len(retained), mono=len(mono), new_mono=len(new_mono),
                mono_net=len(new["sites"]["mono"])-len(old["sites"]["mono"]),
                indices=compact(sorted(gained)), new_mono_ids=compact(sorted(new_mono)))


def tally(groups, ledger):
    for group in groups:
        arms = {r["label"]: r for r in group["arms"] if r["k"] == 200}
        for l, r in CONTRASTS:
            if l not in arms or r not in arms:
                continue
            left, right = arms[l], arms[r]
            for view in right["views"]:
                data = support.viewable(right, view, ledger.get(right["receipt"], []))
                records = [proof_data(kind, view, data, left, right) for kind in FAMILIES]
                all_sites, two, *origins = records
                assert all_sites["witnessed"] == right["views"][view]["values"]["linked_hits"]
                assert two["support_records"] == sum(r["support_records"] for r in origins)
                assert two["gained_from_family"] <= all_sites["gained_from_family"]
                yield from records


def release(tag, base=None, folder=None):
    assert tag in TAGS
    build = base is not None
    ref = tag == "s2r"
    groups = collect() if ref else study_results.collect(tag)
    dest = support.BUNDLE if ref else PUB / f"scale3_{tag}_dispatch_sites.json"
    if build and not ref:
        material = {}
        for g in groups:
            batch = support.acquire(g, base, tag, folder)
            assert not batch.keys() & material.keys()
            material.update(batch)
        use(dest, material)
    ledger = read(dest)
    changes = list(support.effects(groups, ledger))
    if ref:
        emit("dispatch_deltas", changes, False)
    else:
        emit(tag + "_dispatch_deltas", changes, build)
        if ledger:
            emit(tag + "_dispatch_sites", support.flatten(groups, ledger), build)
    emit(tag + "_owned_gains", tally(groups, ledger), build)


if __name__ == "__main__":
    a = sys.argv[1:]
    if not __debug__ or not a or a[0] not in TAGS or (len(a) != 1 and (len(a) != 4 or a[1] != "--build")):
        raise SystemExit("Use STUDY [--build STAGING TYPE_FOLDER]")
    release(a[0], *map(Path, a[2:]))
