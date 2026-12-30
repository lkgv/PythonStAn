"""How often a frozen caller-pair hit is witnessed at the original call expression.

This post-solver diagnostic never replaces the scoring labels. It only subdivides
the original hits according to additional direct project-to-project profile events.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from scripts.v31.native import NAMES, ROOT, canonical, mask, write
from scripts.v31.native_report import PUB
from scripts.v31.order_report import gather, verify_file
from scripts.v31.site_alignment import span_map

PILOTS = (15, 17, 28)
EVIDENCE = PUB / "pilot_sites.json"
TABLE = PUB / "pilot_sites.csv"


def tickets():
    source = json.loads((PUB / "selector_receipts.json").read_text())
    extra = {(r["uid"], r["key"]): r["decision"] for r in gather()}
    by_uid = defaultdict(list)
    for row in source:
        uid = row["uid"]
        if uid in PILOTS and row["scheduled"]:
            default = {a: row[a] for a in ("static", "model")}
            arms = extra.get((uid, row["key"]), default)
            assert all(arms[a] == v for a, v in default.items())
            by_uid[uid].append(dict(row, arms=arms))
    assert sum(map(len, by_uid.values())) == 153
    return by_uid


def observations(data):
    lines, spans = defaultdict(set), defaultdict(set)
    pairs = set()
    for source, line, start, end, col, last, target, n in data["events"]:
        assert type(n) is int and n > 0
        pairs.add((source, target))
        key, value = canonical(source), canonical(target)
        lines[key, line].add(value)
        if start == line:
            spans[key, (start, end, col, last)].add(value)
    return lines, spans, pairs


def source(uid, rows, folder):
    data = json.loads((folder / str(uid) / "evidence.json").read_text())
    assert data["uid"] == uid and data["exit"] == 0
    assert not any(k.endswith("_failed") for k in data["outcomes"])
    mask(uid)
    coords, stats = span_map(uid)
    lines, spans, pairs = observations(data)
    result = {}
    for row in rows:
        site = f"{row['scope']}@{row['line']}.{row['column']}"
        if site not in coords:
            result[row["key"]] = None
            continue
        loc, one = coords[site]
        near = lines.get((row["scope"], loc[0]), set())
        same = spans.get((row["scope"], loc), set())
        assert same <= near
        valid = set(row["verified_menu"])
        result[row["key"]] = dict(
            single_start=one,
            witness=bool(near),
            span_witness=bool(same),
            line=sorted(near & valid),
            span=sorted(same & valid),
        )
    stats.update(version=data["revision"], outcomes=data["outcomes"], collected=data["collected"])
    return dict(stats=stats, events=result), pairs


def observe(uid, rows, folder, record):
    proof, pairs = source(uid, rows, folder)
    if record:
        original = json.loads((ROOT / f"inputs/pilot/p{uid}_tdyn.json").read_text())
        previous = set(map(tuple, original["edges"]))
        proof["comparison"] = dict(
            earlier_tests=original["tests"],
            earlier_pairs=len(previous),
            observed_pairs=len(pairs),
            reobserved=len(pairs & previous),
        )
    return proof


def diagnostics(row, proof, arm):
    event = proof["events"][row["key"]]
    choice = row["arms"][arm]
    valid = set(row["verified_menu"])
    counts = Counter(tickets=1, picks=int(choice is not None), hits=int(choice in valid))
    if event is not None:
        assert set(event["span"]) <= set(event["line"]) <= valid
        assert not event["span_witness"] or event["witness"]
        assert not event["span"] or event["span_witness"]
        assert not event["line"] or event["witness"]
        counts.update(
            mapped=1,
            line_seen=int(event["witness"]),
            span_seen=int(event["span_witness"]),
            line_hits=int(choice in event["line"]),
            span_hits=int(choice in event["span"]),
            span_available=int(bool(event["span"])),
            retrievable=int(bool(set(row["candidates"]) & set(event["span"]))),
        )
        counts["rank1_wrong"] += int(
            bool(counts["retrievable"]) and row["static"] not in event["span"]
        )
        counts["rescued"] += counts["rank1_wrong"] * counts["span_hits"]
        counts["lost"] += int(row["static"] in event["span"] and not counts["span_hits"])
    return counts


def aggregate(groups, proofs, cohort, arm):
    total = Counter()
    for uid, rows in groups.items():
        proof = proofs[str(uid)]
        assert {r["key"] for r in rows} == proof["events"].keys()
        current = Counter()
        for r in rows:
            if cohort == "multi" and len(r["candidates"]) == 1:
                continue
            current.update(diagnostics(r, proof, arm))
        assert current["span_hits"] <= current["line_hits"] <= current["hits"]
        yield dict(cohort=cohort, arm=arm, project=NAMES[uid], **current)
        total.update(current)
    print(
        cohort, arm, total["hits"], total["line_hits"], total["span_hits"], "of", total["tickets"]
    )
    yield dict(cohort=cohort, arm=arm, project="Pilot-3", **total)


def regenerate(groups, folder, record):
    found = {str(u): observe(u, rows, folder, record) for u, rows in groups.items()}
    if record:
        write(EVIDENCE, found)
    else:
        locked = json.loads(EVIDENCE.read_text())
        for key, observed in found.items():
            checks = locked[key]
            assert observed["stats"]["collected"] == checks["stats"]["collected"]
            assert observed["stats"]["outcomes"] == checks["stats"]["outcomes"]
            assert observed["events"] == checks["events"]
        print("All scheduled site witnesses reproduced on isolated project tests")


def run(folder=None, record=False):
    groups = tickets()
    if folder is not None:
        regenerate(groups, folder, record)
    proofs = json.loads(EVIDENCE.read_text())
    summary = []
    for cohort, arms in (
        ("all", ("static", "model")),
        ("multi", ("static", "model", "forward", "reverse", "no_tools")),
    ):
        for arm in arms:
            summary.extend(aggregate(groups, proofs, cohort, arm))
    verify_file(TABLE, summary, record)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--events", type=Path)
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    if not __debug__ or (args.record and args.events is None):
        parser.error("Require assertions and explicit events when recording")
    run(args.events, args.record)
