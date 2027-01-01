"""Reconcile the two offline studies against the unmodified 286-arm reference."""
from __future__ import annotations

from pathlib import Path
import sys

from scripts.s3 import bridge, clocks, risks, scheduling, study_measure, study_pairs, study_plan
from scripts.s3.study_launch import selected, STUDIES
from scripts.v31 import s3_results as result, s3_tables as tables
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_freeze import frozen
from scripts.v31.s3_tables import emit, read, UIDS, MODES, PANEL, DEV


def cells(groups):
    index = {clocks.name(row): row for g in groups for row in g["arms"]}
    assert len(index) == sum(len(g["arms"]) for g in groups)
    return index


def path(tag, uid, mode):
    assert tag in STUDIES and uid in UIDS and mode in MODES
    return PUB / f"scale3_{tag}_{mode}_{uid}.json"


def collect(tag, base=None):
    assert tag in STUDIES
    groups = []
    for uid in UIDS:
        for mode in MODES:
            dest = path(tag, uid, mode)
            g = read(tables.release(base, tag, uid, mode) if base else dest)
            assert g["mode"] == mode and g["uid"] == uid
            study_pairs.check(tag, g)
            if base:
                use(dest, g)
            groups.append(g)
    assert cells(groups).keys() == selected(tag).keys()
    return groups


def matched(left, right):
    for key in ("label", "uid", "mode", "k", "inputs", "dataset", "label_order", "coordinate_order"):
        assert left[key] == right[key], key
    assert left["receipt"] != right["receipt"]
    assert left["views"].keys() == right["views"].keys()
    signatures = left["signatures"]
    assert signatures.keys() == right["signatures"].keys()
    same = {"same_" + k: int(signatures[k] == right["signatures"][k]) for k in sorted(signatures)}
    assert all(same[k] for k in ("same_roles_plan", "same_queries_plan", "same_selection_plan"))
    for key in ("split", "stage_one", "scan", "queries"):
        assert left["execution"][key] == right["execution"][key]
    assert left["measures"]["ir"] == right["measures"]["ir"]
    l, r = (row["execution"]["schedule"] for row in (left, right))
    assert l.get("ordered") == r.get("ordered")
    assert l.get("plan") == r.get("plan")
    return dict(same, same_visits=int(l.get("visits") == r.get("visits")),
                same_interpreted=int(l.get("interpreted") == r.get("interpreted")))


def exceptions(obj):
    return risks.defects(obj)["type"]


def changes(left, right, view):
    old, new = left["views"][view], right["views"][view]
    a, b = old["values"], new["values"]
    for key in ("labels", "archived", "expression_labels", "sites", "exits", "calls"):
        assert a[key] == b[key]
    delta = dict(scheduling.differences(left, right, view))
    fields = ("exported", "exported_hits", "exact_hits", "joint_hits", "linked_hits",
              "singleton", "closed", "residual", "external", "dead", "wrong1", "wrong5", "false_silences")
    for field in fields:
        delta[field + "_net"] = b[field] - a[field]
    for pref, field in (("type", "closed"), ("singleton", "singleton"), ("exported", "exported_hits"),
                        ("joint", "joint_hits"), ("linked", "linked_hits")):
        assert delta[pref + "_gained"] - delta[pref + "_lost"] == delta[field + "_net"]
    before, after = exceptions(old), exceptions(new)
    delta.update(flags_added=len(after-before), flags_removed=len(before-after),
                 flags_persistent=len(after & before))
    return delta


def comparison(anchor, target, source):
    for name, right in target.items():
        if name not in anchor:
            continue
        left = anchor[name]
        common = matched(left, right)
        for view in sorted(left["views"]):
            yield dict(source=source, **result.identifies(right), view=view, **common,
                       **changes(left, right, view), left=left["receipt"], right=right["receipt"])


def summary(groups):
    for panel, projects in (("Dev6", DEV), ("Scale3", PANEL), ("Dev9", UIDS)):
        for mode, view in (("full", "Production"), ("full", "All"), ("library", "Production")):
            choices = tables.grouped(groups, mode, view, projects)
            for label in tables.MAIN_TREATMENTS:
                rows = [r for r in choices if r["label"] == label]
                if len(rows) < len(projects):
                    continue
                assert len(rows) == len(projects) and {r["uid"] for r in rows} == set(projects)
                yield dict(panel=panel, mode=mode, view=view, projects=len(projects), arm=label,
                           **tables.sum_group(rows, view))


def meters(base, tag, data):
    dest = PUB / f"scale3_{tag}_clocks.json"
    if base:
        use(dest, clocks.build(list(data.values()), base, tag))
    records = read(dest)
    assert records.keys() == data.keys()
    for key, row in data.items():
        report = clocks.breakdown(row, records[key])
        assert report["os_user_s"] is not None
        yield report


def release(tag, primary, base=None):
    signed = study_plan.check(tag)
    study_measure.lock(tag)
    groups = collect(tag, base)
    index = cells(groups)
    assert index.keys() == signed["treatments"].keys()
    build = bool(base)
    emit(tag + "_runtime", map(result.runtime, index.values()), build)
    views = [tables.one_view(r, v, r["views"][v]) for r in index.values() for v in sorted(r["views"])]
    emit(tag + "_views", views, build)
    emit(tag + "_summary", summary(groups), build)
    emit(tag + "_paired", (row for g in groups for row in result.paired(g)), build)
    emit(tag + "_property_costs", bridge.costs(groups), build)
    diff = list(comparison(primary, index, "s2r"))
    assert len(diff) == len(views)
    if tag == "s6b":
        direct = list(comparison(cells(collect("s6a")), index, "s6a"))
        assert len(direct) == 99
        diff.extend(direct)
        emit(tag + "_property_contrasts", bridge.effects(groups), build)
        emit(tag + "_scan_equality", bridge.scan_equality(groups), build)
    emit(tag + "_deltas", diff, build)
    emit(tag + "_clocks", meters(base, tag, index), build)
    print(tag, "verified group digests", digest([digest(g) for g in groups]))


def run(args):
    frozen()
    if len(args) == 3 and args[0] == "--build" and args[2] in STUDIES:
        release(args[2], cells(tables.collect()), Path(args[1]))
    elif args and all(item in STUDIES for item in args):
        data = cells(tables.collect())
        for tag in args:
            release(tag, data)
    else:
        raise ValueError("Use --build STAGING STUDY or one or more study names")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    run(sys.argv[1:])
