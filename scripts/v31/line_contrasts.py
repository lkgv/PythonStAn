"""Reconcile six-project line checks and paired differences using only public receipts."""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict

from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB
from scripts.v31.order_report import gather, verify_file
from scripts.v31.paired_stats import family, paired
from scripts.v31.pilot_sites import EVIDENCE as EXTRA
from scripts.v31.site_alignment import EVIDENCE as ANCHORS

BY_PROJECT = PUB / "line_contrasts.csv"
EFFECTS = PUB / "line_sensitivity.csv"


def observations(r, event, anchor):
    assert event is not None
    supported = set(event["corroborated"] if anchor else event["line"])
    seen = bool(event["line_observed"] if anchor else event["witness"])
    truth = set(r["verified_menu"])
    assert supported <= truth and (seen or not supported)
    return supported, seen, truth


def cohorts():
    anchors = json.loads(ANCHORS.read_text())
    pilots = json.loads(EXTRA.read_text())
    assert set(pilots).isdisjoint(anchors) and set(pilots) | set(anchors) == set(map(str, DEV))
    proofs = anchors | pilots
    multi = {(x["uid"], x["key"]): x["decision"] for x in gather()}
    rows = json.loads((PUB / "selector_receipts.json").read_text())
    count = 0
    for r in rows:
        if not r["scheduled"]:
            continue
        uid, k = r["uid"], r["key"]
        supported, seen, truth = observations(
            r, proofs[str(uid)]["events"].pop(k), str(uid) in anchors
        )
        decisions = multi.pop((uid, k), {a: r[a] for a in ("static", "model")})
        assert all(decisions[a] == r[a] for a in ("static", "model"))
        meta = dict(uid=uid, multi=len(r["candidates"]) > 1, seen=seen, decisions=decisions)
        yield dict(**meta, truth=truth, supported=supported, menu=set(r["candidates"]))
        count += 1
    assert count == 366 and not multi and all(not p["events"] for p in proofs.values())


def stats(row, a, b):
    choices = row["decisions"]
    x, y = choices[a], choices[b]
    vx, vy = (v in row["supported"] for v in (x, y))
    return Counter(
        tickets=1,
        witnessed=int(row["seen"]),
        reachable=int(bool(row["supported"] & row["menu"])),
        left_picks=int(x is not None),
        right_picks=int(y is not None),
        left_pairs=int(x in row["truth"]),
        right_pairs=int(y in row["truth"]),
        left_lines=int(vx),
        right_lines=int(vy),
        won=int(vx and not vy),
        lost=int(vy and not vx),
        joint=int(vx and vy),
        neither=int(not vx and not vy),
        delta=int(vx) - int(vy),
    )


def contrast(rows, population, a, b):
    by_uid = defaultdict(Counter)
    total = Counter()
    for r in rows:
        if population == "all" or r["multi"]:
            entry = stats(r, a, b)
            by_uid[r["uid"]].update(entry)
            total.update(entry)
    assert set(by_uid) == set(DEV)
    base = dict(cohort=population, left=a, right=b)
    lines = []
    for title, record in [*((NAMES[u], by_uid[u]) for u in DEV), ("Dev-6", total)]:
        assert (
            record["won"] + record["lost"] + record["neither"] + record["joint"]
            == record["tickets"]
        )
        assert record["won"] - record["lost"] == record["delta"]
        lines.append(dict(**base, project=title, **record))
    change = [by_uid[u]["delta"] for u in DEV]
    print(
        population,
        a,
        b,
        "line hits",
        total["left_lines"],
        total["right_lines"],
        "delta",
        sum(change),
        change,
    )
    return lines, dict(**base, net=sum(change), **paired(change))


def report(record=False):
    rows = list(cohorts())
    listings = []
    tests = []
    for c, a, b in (
        ("all", "model", "static"),
        ("multi", "forward", "reverse"),
        ("multi", "model", "no_tools"),
    ):
        table, delta = contrast(rows, c, a, b)
        listings.extend(table)
        tests.append(delta)
    verify_file(BY_PROJECT, listings, record)
    verify_file(EFFECTS, family(tests), record)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["record"]):
        raise SystemExit("Require assertions, optional record")
    report(bool(sys.argv[1:]))
