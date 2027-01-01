"""Distinguish marginal effects from overlapping changed call-pair membership.

An ablation changes one treatment input for a whole program. Membership in a
difference does not prove dependence on any single question. Comparisons keep
gross losses even when aggregate scores tie.
"""
from __future__ import annotations

from collections import defaultdict
import sys

from scripts.v31.fp_domain import digest
from scripts.v31.s3_tables import collect, emit

SWITCHES = ("A", "V", "O")
REQUIRED = ("B", "U", "L", "P0", "NoV", "-A", "-V", "-O", "C0", "CL")
MEASURES = ("exported", "exact", "joint")


def cohort(arms, view, field):
    selected = [r for r in arms if r["k"] == 200]
    labels = {r["label"] for r in selected}
    assert len(labels) == len(selected) and set(REQUIRED) <= labels
    assert len({r["label_order"] for r in selected}) == 1
    assert len({r["inputs"] for r in selected}) == 1
    assert len({r["views"][view]["values"]["labels"] for r in selected}) == 1
    index = {}
    for r in selected:
        panel = r["views"][view]
        hits = panel["hits"][field]
        assert len(set(hits)) == len(hits) == panel["values"][field + "_hits"]
        assert set(panel["hits"]["linked"]) <= set(panel["hits"]["joint"])
        index[r["label"]] = set(hits)
    return index


def differences(index, sign):
    model, static = index["L"], index["P0"]
    assert sign in ("gain", "loss")
    items = model-static if sign == "gain" else static-model
    ablations = {letter: index["-"+letter] for letter in SWITCHES}
    strata = defaultdict(set)
    for i in items:
        # Gain absent in ablation, or loss restored by ablation.
        mask = "".join(k for k, data in ablations.items() if (i in data) == (sign == "loss"))
        strata[mask or "none"].add(i)
    assert sum(map(len, strata.values())) == len(items)
    changed = {k: items - values if sign == "gain" else items & values for k, values in ablations.items()}
    for k, records in changed.items():
        assert sum(len(x) for code, x in strata.items() if k in code) == len(records)
    return items, strata, changed


def check_intersections(index):
    gains, losses = index["L"] - index["P0"], index["P0"] - index["L"]
    stable = index["L"] & index["P0"]
    assert len(stable) + len(gains) == len(index["L"])
    assert len(stable) + len(losses) == len(index["P0"])
    for letter in SWITCHES:
        alt = index["-"+letter]
        assert index["L"] - alt == (gains - alt) | (stable - alt)
        assert alt - index["L"] == (losses & alt) | (alt - (index["P0"] | index["L"]))


def membership(index, field, sign, supported):
    items, strata, changed = differences(index, sign)
    result = dict(direction=sign, count=len(items), supported=len(items & supported),
                  affected=len(set().union(*changed.values())), multiple=sum(
                      len(s) for k, s in strata.items() if len(k) > 1 and k != "none"))
    for mask in ("none", "A", "V", "O", "AV", "AO", "VO", "AVO"):
        result["only_"+mask] = len(strata.get(mask, ()))
    for letter in SWITCHES:
        result["any_"+letter] = len(changed[letter])
    for tag in ("B", "U", "NoV", "C0", "CL", "Scan", "Uniform", "Shared"):
        result["also_in_"+tag] = len(items & index[tag]) if tag in index else ""
    assert result["affected"] + result["only_none"] == len(items)
    if field == "joint" and sign == "loss":
        assert result["supported"] == 0
    return dict(**result, ids=digest(sorted(items)))


def rows(groups):
    for group in groups:
        model, = [r for r in group["arms"] if r["k"] == 200 and r["label"] == "L"]
        for view, data in model["views"].items():
            for field in MEASURES:
                index = cohort(group["arms"], view, field)
                check_intersections(index)
                for direction in ("gain", "loss"):
                    counts = membership(index, field, direction, set(data["hits"]["linked"]))
                    yield dict(uid=group["uid"], mode=group["mode"], view=view, metric=field, **counts)


def additional(groups):
    """Include effects outside the set where P0 and L differ."""
    for group in groups:
        for view in group["arms"][0]["views"]:
            for field in MEASURES:
                index = cohort(group["arms"], view, field)
                both, either = index["L"] & index["P0"], index["L"] | index["P0"]
                for letter in SWITCHES:
                    other = index["-"+letter]
                    gained, lost = index["L"] - other, other - index["L"]
                    yield dict(uid=group["uid"], mode=group["mode"], view=view, metric=field,
                               removed=letter, gained=len(gained), lost=len(lost), net=len(gained)-len(lost),
                               gained_over_both=len(gained-index["P0"]), also_in_static=len(both-other),
                               lost_from_both=len(lost & index["P0"]), only_in_ablated=len(other-either))


def release(groups, build):
    data, changes = list(rows(groups)), list(additional(groups))
    assert len(data) == 27 * len(MEASURES) * 2 and len(changes) == 27 * len(MEASURES) * 3
    assert all(r["gained"] == r["gained_over_both"] + r["also_in_static"] and
               r["lost"] == r["lost_from_both"] + r["only_in_ablated"] for r in changes)
    emit("contrast_overlap", data, build)
    emit("contrast_margins", changes, build)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use --build once, or no arguments for replay")
    release(collect(), bool(sys.argv[1:]))
