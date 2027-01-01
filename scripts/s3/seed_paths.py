"""Disjoint observed-site outcomes. A missed witnessed symbol is not a lost pair.

A recorded export can be supplied independently of a seed. Classify the
observable outcome first, then the first unmet condition in a remaining miss.
Keep legitimate historical selections beyond the initial menu separate.
"""
from __future__ import annotations

from collections import Counter
import json
import sys
from typing import Iterator

from scripts.s3 import placement, seeds
from scripts.v31.native import DEV
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_tables import MODES, UIDS, emit

OUTCOMES = ("unobserved", "matching_export", "other_export", "menu", "abstained", "wrong",
            "no_ir", "source_veto", "no_unique_open", "cap", "native_group", "not_admitted",
            "admitted_no_export")
DIAGNOSTICS = ("offers", "observed", "uncovered", "selected", "outside_answers", "beyond_menu",
               "selected_gaps", "other_hit_despite_match", "lost_to_miss", "new_coverage",
               "choice_and_export_gain", "choice_and_export_loss")


def bucket(item, selection, route):
    assert route in placement.CAUSES and (route == "empty") == (selection["n"] == 0)
    if not item["labels"]:
        assert not (selection["ordinary"] or selection["selected"])
        return "unobserved"
    if selection["ordinary"]:
        return "matching_export" if selection["recovered"] else "other_export"
    assert not selection["recovered"]
    if not selection["selected"]:
        if not item["included"]:
            return "menu"
        return "wrong" if selection["n"] else "abstained"
    assert selection["n"] > 0
    if route == "placed":
        return "admitted_no_export" if selection["accepted"] else "not_admitted"
    return route


def contrast(c, selection, previous):
    hit, prior = selection["ordinary"], previous["ordinary"]
    new, lost = hit and not prior, prior and not hit
    matched, old = selection["selected"], previous["selected"]
    c.update(lost_to_miss=lost, new_coverage=new,
             choice_and_export_gain=new and matched and not old,
             choice_and_export_loss=lost and old and not matched)


def add(c, item, field, route):
    selected = item[field]
    result = bucket(item, selected, route)
    match = selected["selected"]
    opposite = item["model" if field == "static" else "static"]
    assert item["one"] == item["static"]["selected"]
    off = field == "model" and item["outside"] > 0
    if match and not item["included"]:
        assert off
    hit = selected["ordinary"]
    contrast(c, selected, opposite)
    c[result] += 1
    c.update(offers=1, observed=item["labels"] > 0, uncovered=bool(item["labels"]) and not hit,
             selected=match, outside_answers=off, beyond_menu=bool(match and not item["included"]),
             selected_gaps=match and not hit, other_hit_despite_match=match and hit and not selected["recovered"])


def check(c):
    assert c["offers"] == sum(c[k] for k in OUTCOMES)
    assert c["observed"] == c["offers"] - c["unobserved"]
    assert c["uncovered"] == sum(c[k] for k in OUTCOMES[3:])
    assert c["selected_gaps"] == sum(c[k] for k in OUTCOMES[6:])
    assert c["selected"] == c["matching_export"] + c["other_hit_despite_match"] + c["selected_gaps"]
    assert c["beyond_menu"] <= c["outside_answers"]
    return {k: c[k] for k in DIAGNOSTICS + OUTCOMES}


def checks(choices, proof):
    entries = {r["ticket"]: r["route"] for r in proof["rows"]}
    assert entries.keys() == choices.keys() and len(entries) == len(proof["rows"])
    field = placement.POLICIES[proof["label"]]
    c = Counter()
    for key, item in choices.items():
        add(c, item, field, entries[key])
    check(c)
    return c


def paths(projects, records) -> Iterator[dict]:
    ledger = {(r["uid"], r["mode"], r["label"]): r for r in records.values()}
    assert len(ledger) == len(records) == 36
    pools = [(str(uid), (uid,)) for uid in UIDS] + [("Dev6", DEV), ("Scale3", PANEL), ("Dev9", UIDS)]
    for mode in MODES:
        counts = {(u, a): checks(projects[u, mode], ledger[u, mode, a]) for u in UIDS for a in placement.POLICIES}
        for panel, ids in pools:
            totals = [sum((counts[u, a] for u in ids), Counter()) for a in placement.POLICIES]
            p0, guided = totals
            assert p0["new_coverage"] == guided["lost_to_miss"]
            assert p0["lost_to_miss"] == guided["new_coverage"]
            assert p0["uncovered"] - guided["uncovered"] == guided["new_coverage"] - guided["lost_to_miss"]
            for arm, result in zip(placement.POLICIES, totals, strict=True):
                yield dict(panel=panel, mode=mode, arm=arm, **check(result))


def change(item, prior_route, current_route):
    old, new = item["static"], item["model"]
    if old["ordinary"] == new["ordinary"]:
        return None
    assert item["labels"] and item["positions"] == 1
    direction = "gain" if new["ordinary"] else "loss"
    if old["ordinary"]:
        prior_route, current_route = current_route, prior_route
        old, new = new, old
    # Orient records so the arm with a recovered expression is always new.
    same = old["signature"] == new["signature"]
    if same:
        assert (old["n"], old["selected"]) == (new["n"], new["selected"])
    if not new["recovered"]:
        kind = "other_export"
    elif not old["selected"]:
        kind = "match_change"
    elif not same:
        kind = "both_match_different"
    elif prior_route == "cap" and current_route == "placed":
        kind = "same_cap_to_placed"
    else:
        kind = "same_other"
    return direction, kind


def changes(projects, records):
    routes = {(r["uid"], r["mode"], r["label"]): {x["ticket"]: x["route"] for x in r["rows"]}
              for r in records.values()}
    keys = ("other_export", "match_change", "both_match_different", "same_cap_to_placed", "same_other")
    for mode in MODES:
        for uid in UIDS:
            pairs = Counter(change(item, routes[uid, mode, "P0"][k], routes[uid, mode, "L"][k])
                            for k, item in projects[uid, mode].items())
            for direction in ("gain", "loss"):
                parts = {k: pairs[direction, k] for k in keys}
                yield dict(uid=uid, mode=mode, direction=direction, changes=sum(parts.values()), **parts)
            assert sum(n for k, n in pairs.items() if k) == sum(
                pairs[d, k] for d in ("gain", "loss") for k in keys)


def release(build=False):
    records = json.loads(placement.PORTS.read_bytes())
    projects = seeds.load()
    emit("seed_paths", paths(projects, records), build)
    emit("seed_changes", changes(projects, records), build)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use --build once, or no arguments for replay")
    release(bool(sys.argv[1:]))
