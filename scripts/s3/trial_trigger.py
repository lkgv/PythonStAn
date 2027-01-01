"""Verify the prerequisite for the one offline follow-up from the signed C arm.

This does not substitute for the full C safety, utility or timing analysis.
The threshold depends only on the three complete, matched full-build arms.
The public record commits the scored files, the search events and the
per-nomination verdicts without exposing any source-derived strings.
"""

from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path

from scripts.s3 import bridge, claim_evidence, sprint_nominations, sprint_plan, sprint_search
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_freeze import checksum
from scripts.v31.s3_tables import PANEL, read

FILE = PUB / "scale3_c_quorum.json"


def verdict(ref, row, audit):
    u = ref["uid"]
    assert row["uid"] == u and row["mode"] == ref["mode"] == "full"
    assert row["k"] == 200 and row["label"] == "L"
    assert audit["cell"] == f"{u}:full:L:200"
    measured = sprint_search.checks(row, audit)
    positive = sprint_search.final_uses(row, audit)
    claims, stages = defaultdict(list), defaultdict(set)
    for site, status, reason, attempts in sprint_nominations.events(row, audit):
        claims[site].append((status, reason, attempts))
    linked = claim_evidence.supports(row)
    for family, site, _, target, _ in row["execution"]["proof"]["linked"]:
        if family.endswith(bridge.KINDS) and family.startswith("Structural"):
            stages[site].add(target)
    counts, results = Counter(), {}
    for key, item in ref["rows"].items():
        shared = set(item["seen"]) & set(item["members"])
        if not shared:
            continue
        state = sprint_nominations.one_site(claims, item["sites"], key, shared, linked, stages)
        results[key] = state["state"]
        counts.update(
            {
                k: state[k]
                for k in (
                    "reached",
                    "verified",
                    "published",
                    "refused_only",
                    "attempts",
                    "failed_checks",
                    "first_support",
                )
            }
        )
    assert counts["verified"] + counts["refused_only"] == counts["reached"] <= len(results)
    return dict(
        uid=u,
        receipt=row["receipt"],
        scored=digest(row),
        search=digest(audit),
        total_attempts=measured["directed_attempts"],
        open_uses=positive["open_uses"],
        questions=digest(results),
        matched=len(results),
        **counts,
    )


def local(base, uid):
    row = read(base / "s6c_proof/full" / str(uid) / "L_200.json")
    path = base / "s6c/full" / str(uid) / "L_200.json"
    search = read(base / "s6c_search" / f"{uid}_full_L_200.json")
    assert checksum(path) == search["file"] and digest(read(path)) == row["receipt"]
    return row, search


def public(uid):
    from scripts.s3 import sprint_records

    (group,) = (g for g in sprint_records.groups("s6c") if g["uid"] == uid and g["mode"] == "full")
    (row,) = (a for a in group["arms"] if a["label"] == "L")
    return row, read(sprint_search.FILE)[f"{uid}:full:L:200"]


def decision(group):
    reached = sum(r["reached"] for r in group)
    refused = sum(r["refused_only"] for r in group)
    matched = sum(r["matched"] for r in group)
    assert matched == 184 and 0 <= refused <= reached <= matched
    failed = not reached or 2 * refused > reached
    return dict(
        matched=matched,
        reached=reached,
        refused=refused,
        verified=reached - refused,
        published=sum(r["published"] for r in group),
        missing=matched - reached,
        veto_condition_failed=failed,
    )


def build(base=None):
    spec = read(sprint_plan.DESIGN)
    refs = {r["uid"]: r for r in read(claim_evidence.EVIDENCE) if r["mode"] == "full"}
    rows = []
    for u in PANEL:
        row, search = local(base, u) if base else public(u)
        r = verdict(refs[u], row, search)
        print(
            u,
            r["matched"],
            r["reached"],
            r["refused_only"],
            r["verified"],
            r["published"],
            flush=True,
        )
        rows.append(r)
    return dict(
        study="s6c",
        prior=digest(spec),
        nominations=checksum(claim_evidence.EVIDENCE),
        results=rows,
        **decision(rows),
    )


def validate():
    data = read(FILE)
    assert data["prior"] == digest(read(sprint_plan.DESIGN)) and data["study"] == "s6c"
    assert data["nominations"] == checksum(claim_evidence.EVIDENCE)
    assert [r["uid"] for r in data["results"]] == list(PANEL)
    assert all(data[k] == v for k, v in decision(data["results"]).items())
    return data


def run(base=None):
    record = build(base)
    if base:
        use(FILE, record)
    assert record == validate()
    print(
        "Scale-3 matched",
        record["matched"],
        "refused",
        record["refused"],
        "of",
        record["reached"],
        digest(record),
    )


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or (args and (args[0] != "--build" or len(args) != 2)):
        raise ValueError("Use [--build STAGING] or no args after the complete C audit")
    run(Path(args[1]) if args else None)
