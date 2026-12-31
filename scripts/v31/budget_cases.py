"""Subdivide paired CPU differences at accepted source hints, without inferring causality."""

from __future__ import annotations

import json
from collections import defaultdict
from functools import lru_cache

from scripts.v31.budget_delta import Window, _check, _matching
from scripts.v31.native import DEV, NAMES, canonical, truth_for, write
from scripts.v31.native_report import COMMON, PUB, fingerprint, instrumentation, valid
from scripts.v31.profile import csv_rows


@lru_cache(maxsize=1)
def witnesses():
    by_name = defaultdict(list)
    anchors = json.loads((PUB / "line_alignment.json").read_text())
    pilots = json.loads((PUB / "pilot_sites.json").read_text())
    events = anchors | pilots
    for t in json.loads((PUB / "selector_receipts.json").read_text()):
        if t["scheduled"]:
            uid, key = str(t["uid"]), t["key"]
            checked = events[uid]["events"][key]
            hits = checked["corroborated"] if uid in anchors else checked["line"]
            for target in t["verified_menu"]:
                by_name[t["uid"], t["scope"], target, t["line"]].append([key, target in hits])
    return by_name


def at_coordinates(window, pair, locations):
    return sorted(
        {
            line
            for a, b, line, *_ in window.record["edges"]
            if line in locations and (canonical(a), canonical(b)) == pair
        }
    )


def sites_for(before, after, pair):
    sites = []
    for name, line, stmt, _, target, ok, *origin in before.record["accepted"]:
        if not ok or origin != ["source"] or (canonical(name), canonical(target)) != pair:
            continue
        matches = witnesses().get((before.record["uid"], *pair, line), [])
        sites.append(
            dict(
                line=line,
                stmt=stmt,
                short_pending=before.deferred[stmt],
                long_pending=after.deferred[stmt],
                candidates=matches,
            )
        )
    assert sites
    return sites


def detail(uid, arm, short, long, control, policy, observed):
    _check(short, long)
    eligible = set(_matching(short.record, "All", True)) & observed
    records = []
    for p in sorted((short.edges ^ long.edges) & eligible):
        sites = sites_for(short, long, p)
        after = sorted({q["line"] for q in sites})
        records.append(
            dict(
                uid=uid,
                arm=arm,
                caller=p[0],
                callee=p[1],
                production=valid("Production", p),
                direction="gained" if p in long.edges else "lost",
                sites=sites,
                native_short=at_coordinates(short, p, after),
                native_long=at_coordinates(long, p, after),
                exact_short=p in short.evidence,
                exact_long=p in long.evidence,
                raw_short=p in short.raw,
                raw_long=p in long.raw,
                heuristic_control=p in control.edges,
                policy_control=p in policy.edges,
            )
        )
    return records


def disk_row(window, arm, seconds):
    data = window.record
    assert data["project"] == NAMES[17]
    row = dict(
        arm=arm, limit_s=seconds, decisions=fingerprint(data["accepted"]), **instrumentation(data)
    )
    for view in ("Production", "All"):
        for key in (
            "hits",
            "exports",
            "exact_hits",
            "closed_typed",
            "open_records",
            "observed",
            "mean_width",
        ):
            row[view.lower() + "_" + key] = data["metrics"][view][key]
    return row


def disk():
    result = []
    for arm in (*COMMON, "U"):
        prev = None
        for seconds in (3600,) if arm == "U" else (60, 300, 3600):
            current = Window.read(f"cpu{seconds}", arm, 17, "All")
            if prev:
                _check(prev, current)
            result.append(disk_row(current, arm, seconds))
            prev = current
    return result


def changed(uid):
    observed, _ = truth_for(uid)
    long = {a: Window.read("cpu300", a, uid, "All") for a in COMMON}
    for arm in COMMON:
        short = Window.read("cpu60", arm, uid, "All")
        alt = "A" if arm in ("A", "AO2") else "H"
        yield from detail(uid, arm, short, long[arm], long["H"], long[alt], observed)


def run():
    if not __debug__:
        raise SystemExit("Use Python with assertions enabled")
    found = [item for uid in DEV for item in changed(uid)]
    write(PUB / "budget_recoveries.json", found)
    csv_rows(PUB / "disk_queue.csv", disk())
    print("Changed supported source pairs", len(found))


if __name__ == "__main__":
    run()
