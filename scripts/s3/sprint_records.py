"""Reconstruct the two six-arm ladders and account for all 120 new jobs.

The 96 controls in B are already metered in the primary Study B release.
Attach exactly twelve extra Scan solves. Charge each build once and never
sum clocks or trace denominators across overlapping reporting views.
"""
from __future__ import annotations

from pathlib import Path
import sys

from scripts.s3 import bridge, clocks, cluster_review, sprint_matrix as plan, sprint_pairs, study_links
from scripts.s3 import study_raw, study_results as results, support
from scripts.v31 import s3_tables as tables
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_tables import DEV, MODES, PANEL, UIDS, emit, read

ARMS = study_raw.LADDER
SCOPES = (("full", "Production"), ("full", "All"), ("library", "Production"))
PANELS = (("All9", UIDS), ("Scale3", PANEL), ("Dev6", DEV))
CONTRASTS = (("NoV", "-V"), ("-V", "L"), ("NoV", "L"), ("Scan", "L"), ("P0", "L"), ("B", "L"))


def select(data):
    groups = {(g["uid"], g["mode"]): g for g in data}
    assert len(groups) == len(data) == 18
    for u in UIDS:
        for m in MODES:
            group = groups[u, m]
            arms = {r["label"]: r for r in group["arms"] if r["k"] == 200}
            assert set(ARMS) <= set(arms)
            assert all((arms[k]["uid"], arms[k]["mode"]) == (u, m) for k in ARMS)
            yield dict(uid=u, mode=m, arms=[arms[k] for k in ARMS])


def groups(tag):
    if tag == "s6b":
        originals = [g for g in results.collect(tag) if g["uid"] in PANEL]
        extra = list(sprint_pairs.collect("s6bx"))
        return list(select(originals + extra))
    assert tag == "s6c"
    return list(select(list(sprint_pairs.collect(tag))))


def supplemental(tag, data):
    assert tag in ("s6b", "s6c")
    actual = "s6bx" if tag == "s6b" else tag
    legal = plan.selected(actual)
    for group in data:
        arms = [r for r in group["arms"] if clocks.name(r) in legal]
        if arms:
            yield dict(group, arms=arms)


def costs(tag, data, base):
    jobs = list(supplemental(tag, data))
    actual = "s6bx" if tag == "s6b" else tag
    cells = results.cells(jobs)
    assert cells.keys() == plan.selected(actual).keys()
    rows = list(results.meters(base, actual, cells))
    assert len(rows) == (12 if tag == "s6b" else 108)
    emit(actual + "_clocks", rows, bool(base))


def ledger(tag, data, base, folder):
    """Reconcile raw, native and exported links, including source-span hit checks."""
    dest = PUB / f"scale3_{tag}_ladder_dispatch.json"
    if base:
        result = {}
        if tag == "s6b":
            prior = read(PUB / "scale3_s6b_dispatch_sites.json")
            active = {r["receipt"] for g in data for r in g["arms"]}
            result.update({k: v for k, v in prior.items() if k in active})
        actual = "s6bx" if tag == "s6b" else tag
        for group in supplemental(tag, data):
            fresh = support.acquire(group, base, actual, folder)
            assert not fresh.keys() & result.keys()
            result.update(fresh)
        use(dest, result)
    bundle = read(dest)
    checks = list(support.effects(data, bundle))
    assert len(checks) == 27 * 3 * 5
    if bundle:
        emit(tag + "_ladder_sites", support.flatten(data, bundle), bool(base))
    return bundle


def relative(left, right, view, sites):
    assert left["label_order"] == right["label_order"] and left["coordinate_order"] == right["coordinate_order"]
    if left["label"] in ("NoV", "-V", "Scan"):
        assert len(list(bridge.matched(left, right))) == len(left["views"])
    visible = support.viewable(right, view, sites.get(right["receipt"], []))
    owned = study_links.proof_data("two_hop", view, visible, left, right)
    directed = study_links.proof_data("Requested", view, visible, left, right)
    old = set(left["views"][view]["hits"]["exported"])
    new = set(right["views"][view]["hits"]["exported"])
    assert len(old) == left["views"][view]["values"]["exported_hits"]
    assert len(new) == right["views"][view]["values"]["exported_hits"]
    gains = new - old

    def credit(family):
        pairs = {q["pair"] for q in visible if study_links.included(q["owner"], family)}
        return len(gains & pairs)

    return dict(owned, export_gain_owned=credit("two_hop"), export_gain_requested=credit("Requested"),
                requested_joint=directed["gained_from_family"],
                requested_matched=directed["witnessed"], export_gain=len(new - old),
                export_loss=len(old - new), export_net=len(new) - len(old))


def deltas(groups, claims):
    for g in groups:
        index = {r["label"]: r for r in g["arms"]}
        for a, b in CONTRASTS:
            for view in sorted(index[b]["views"]):
                yield relative(index[a], index[b], view, claims)


def metrics(groups):
    for g in groups:
        for row in g["arms"]:
            if row["label"] != "B":
                counts = cluster_review.totals(row)
                assert counts["selected"] <= 200 and counts["withheld"] == 0
                assert counts["cpu_deferred"] == row["measures"]["deadline"]
            for view, scores in sorted(row["views"].items()):
                yield tables.one_view(row, view, scores)


def identities(tag, records):
    by = results.cells(records)
    assert set(by) == set(plan.selected("s6c"))
    if tag == "s6b":
        parent = results.cells(results.collect("s6b"))
        assert parent.keys() & by.keys() == by.keys() - plan.selected("s6bx").keys()
        assert all(parent[k] == by[k] for k in parent.keys() & by.keys())
    else:
        baseline = results.cells(groups("s6b"))
        yield from results.comparison(baseline, by, "s6b")


def release(tag, base=None, folder=None):
    build = base is not None
    data = groups(tag)
    costs(tag, data, base)
    matched = list(identities(tag, data))
    if tag == "s6c":
        assert len(matched) == 162
        emit(tag + "_deltas", matched, build)
    records = ledger(tag, data, base, folder)
    profiles = list(metrics(data))
    delta = list(deltas(data, records))
    assert len(profiles) == len(delta) == 27 * 6
    emit(tag + "_ladder_views", profiles, build)
    emit(tag + "_ladder_contrasts", delta, build)
    emit(tag + "_ladder_costs", bridge.costs(data), build)
    print(tag, len(data), "groups", digest(records))


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or not args or args[0] not in ("s6b", "s6c"):
        raise ValueError("Use TAG [--build STAGING TYPES]")
    if len(args) > 1:
        assert len(args) == 4 and args[1] == "--build"
    release(args[0], *map(Path, args[2:]))
