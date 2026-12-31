"""Quantify the gap between model proposals and native positive support."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import sys

from scripts.s3 import claim_evidence as ev
from scripts.v31.s3_tables import collect, emit


def analyze(key, row, op, visits, support):
    chosen, seen, ids = (set(row[k]) for k in ("members", "seen", "sites"))
    assert len(chosen) <= op["members"] <= 4 and bool(chosen) == (op["reason"] == "request")
    assert len(ids) == len(row["sites"]) and len(row["span"]) == 64
    assert all(len(h) == 64 and int(h, 16) for h in seen | chosen)
    matched = chosen & seen
    checked = sum((visits.get(i, Counter()) for i in ids), Counter())
    published = set(ev.opaque(key, (q for i in ids for q in support.get(i, ()))))
    if checked:
        assert chosen
    values = coverage(chosen, seen, matched, op)
    values.update(verification(row, ids, checked, published, chosen))
    values.update(links(matched, ids, checked, published))
    return Counter({k: int(v) for k, v in values.items()})


def coverage(chosen, seen, matched, op):
    return dict(questions=1, nominated=bool(chosen), abstained=op["reason"] == "abstain",
                rejected=op["reason"] not in ("request", "abstain"), member_slots=op["members"],
                witnessed=bool(seen), witnessed_nominated=bool(seen and chosen),
                witness_pairs=len(seen), matched_pairs=len(matched), matched=bool(matched),
                observed_subset=bool(seen and seen <= chosen), unmatched_nomination=bool(seen and chosen and not matched),
                unassessed=not seen, unevaluated_nomination=bool(chosen and not seen))


def verification(row, ids, checked, published, chosen):
    return dict(direct_coordinate=bool(ids), unique_coordinate=len(ids) == 1,
                child_only=bool(not ids and row["children"]), visited=bool(checked),
                verified=checked["verified"] > 0, refused_only=bool(checked and not checked["verified"]),
                supported=bool(published), supported_nominee=bool(published & chosen))


def links(matched, ids, checked, published):
    verified = bool(checked["verified"])
    reached = bool(matched & published)
    return dict(matched_visited=bool(matched and checked), matched_verified=bool(matched and verified),
                matched_published=reached, matched_no_direct=bool(matched and not ids),
                matched_not_visited=bool(matched and ids and not checked),
                matched_refused=bool(matched and checked and not verified),
                matched_verified_without_publication=bool(matched and verified and not reached),
                matched_publication_without_visit=reached and not verified)


def consistency(t):
    assert t["questions"] == t["nominated"] + t["abstained"] + t["rejected"]
    assert t["questions"] == t["witnessed"] + t["unassessed"]
    assert t["nominated"] == t["witnessed_nominated"] + t["unevaluated_nomination"]
    assert t["witnessed_nominated"] == t["matched"] + t["unmatched_nomination"]
    assert t["matched"] == t["matched_no_direct"] + t["matched_not_visited"] + t["matched_visited"]
    assert t["matched_visited"] == t["matched_refused"] + t["matched_verified"]
    assert t["matched_verified"] == (
        t["matched_published"] + t["matched_verified_without_publication"] - t["matched_publication_without_visit"])
    assert t["visited"] == t["verified"] + t["refused_only"]
    assert t["observed_subset"] <= t["matched"] <= t["matched_pairs"] <= t["witness_pairs"]


def rollup(r, arm, operations):
    assert (r["uid"], r["mode"], r["receipt"]) == (arm["uid"], arm["mode"], arm["receipt"])
    assert arm["k"] == 200 and arm["label"] == "L" and r["kind"] == arm["dataset"]
    visits, support = ev.directed(arm), ev.supports(arm)
    referenced, counts = Counter(), Counter()
    assert set(r["rows"]) == set(operations)
    for k, row in sorted(r["rows"].items()):
        if row["members"]:
            referenced.update(row["sites"])
        counts.update(analyze(k, row, operations[k], visits, support))
    assert set(visits) <= referenced.keys()
    assert counts["nominated"] == arm["execution"]["queries"].get(ev.KIND, 0)
    consistency(counts)
    return dict(uid=r["uid"], mode=r["mode"], scope=r["kind"], **counts,
                directed_statements=len(visits), aliases=sum(n > 1 for n in referenced.values()))


def summaries(groups, panel):
    registered = ev.inputs()
    known = {(g["uid"], g["mode"]): g for g in groups}
    assert len(panel) == len(known) == 18
    for r in panel:
        group = known.pop((r["uid"], r["mode"]))
        [model] = [row for row in group["arms"] if row["k"] == 200 and row["label"] == "L"]
        yield rollup(r, model, registered[r["uid"]][2])
    assert not known


def matched_locations(row, arm):
    """Restrict each logged visit to nominees with overlapping expression witnesses."""
    matched = {stmt for r in row["rows"].values() if set(r["members"]) & set(r["seen"]) for stmt in r["sites"]}
    tallies = Counter()
    by_reason = {}
    for stmt, outcome, reason, n in arm["execution"]["directions"]:
        if stmt in matched:
            tallies[outcome, reason] += n
            by_reason.setdefault((outcome, reason), set()).add(stmt)
    for (outcome, reason), checks in sorted(tallies.items()):
        yield dict(uid=arm["uid"], mode=arm["mode"], outcome=outcome, reason=reason,
                   checks=checks, sites=len(by_reason[outcome, reason]))


def visits(groups, rows):
    index = {(r["uid"], r["mode"]): r for r in rows}
    for g in groups:
        [arm] = [r for r in g["arms"] if r["label"] == "L" and r["k"] == 200]
        yield from matched_locations(index[g["uid"], g["mode"]], arm)


def release(groups, args):
    if args:
        ev.gather(*args)
    panel = json.loads(ev.EVIDENCE.read_bytes())
    results = list(summaries(groups, panel))
    assert all(sum(r["questions"] for r in results if r["mode"] == mode) == 1070
               for mode in ("full", "library"))
    emit("nomination_checks", results, bool(args))
    emit("nomination_verdicts", visits(groups, panel), bool(args))


if __name__ == "__main__":
    if not __debug__ or (sys.argv[1:] and (len(sys.argv) != 4 or sys.argv[1] != "--build")):
        raise SystemExit("Use --build PRIVATE_DIRECTORY TYPE_DIRECTORY or no arguments")
    release(collect(), tuple(map(Path, sys.argv[2:])))
