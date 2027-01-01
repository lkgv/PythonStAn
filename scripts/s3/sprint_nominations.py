"""Follow fixed witnessed nominations through verification and native support."""
from __future__ import annotations

from collections import Counter, defaultdict
import sys

from scripts.s3 import bridge, claim_evidence as ev, sprint_records, sprint_search, study_results
from scripts.s3.report_primary import load
from scripts.v31.s3_results import compact, percent
from scripts.v31.s3_tables import collect, emit, read


def events(row, search):
    if search is not None:
        for phase, site, verdict, why, n in search["events"]:
            if phase == "directed":
                yield site, verdict, why, n
    else:
        yield from row["execution"]["directions"]


def one_site(data, span, key, witnesses, linked, stages):
    targets = set(ev.opaque(key, (q for i in span for q in linked[i])))
    counts = Counter()
    reasons = Counter()
    for i in span:
        for verdict, reason, n in data[i]:
            counts[verdict] += n
            if verdict == "refused":
                reasons[reason] += n
    live = int(bool(witnesses & targets))
    structural = {q for i in span for q in stages[i]}
    first = bool(witnesses & set(ev.opaque(key, structural)))
    reached = bool(counts.total() or first)
    approved = bool(counts["verified"] or first)
    assert not first or live
    assert not live or approved
    if live:
        state = "published"
    elif approved:
        state = "verified_unpublished"
    elif reached:
        state = "refused"
    else:
        state = "unvisited" if span else "no_direct"
    return dict(state=state, reached=int(reached), verified=int(approved), published=live,
                direct=int(bool(counts)), first_support=int(first), refused_only=int(state == "refused"),
                attempts=counts.total(), failed_checks=counts["refused"],
                reasons=compact(sorted(reasons.items())))


def examine(tag, arm, control, info, search):
    linked = ev.supports(arm)
    earlier = ev.supports(control)
    stages, by = defaultdict(set), defaultdict(list)
    for family, stmt, _, target, _ in arm["execution"]["proof"]["linked"]:
        if family.endswith(bridge.KINDS) and family.startswith("Structural"):
            stages[stmt].add(target)
    for stmt, status, reason, n in events(arm, search):
        by[stmt].append((status, reason, n))
    for key, item in sorted(info["rows"].items()):
        shared = set(item["members"]) & set(item["seen"])
        if not shared:
            continue
        ids = item["sites"]
        old = set(ev.opaque(key, (q for i in ids for q in earlier[i])))
        yield dict(study=tag, uid=arm["uid"], mode=arm["mode"], request=key, sites=compact(ids),
                   matched_targets=len(shared), baseline_support=int(bool(shared & old)),
                   **one_site(by, ids, key, shared, linked, stages))


def matched(tag):
    corpus = collect() if tag == "s2r" else sprint_records.groups(tag)
    rows = study_results.cells(corpus)
    table = read(sprint_search.FILE) if tag == "s6c" else {}
    for item in read(ev.EVIDENCE):
        uid, build = item["uid"], item["mode"]
        stem = f"{uid}:{build}:"
        key = stem + "L:200"
        yield from examine(tag, rows[key], rows[stem + "-V:200"], item, table.get(key))


def totals(tag, samples):
    source = load(("" if tag == "s2r" else tag + "_") + "nomination_checks")
    columns = ("reached", "verified", "published", "direct", "first_support", "refused_only",
               "attempts", "failed_checks", "baseline_support")
    for scope, panel in (*sprint_records.PANELS, *((f"p{u}", (u,)) for u in sprint_records.UIDS)):
        for build in ("full", "library"):
            rows = [r for r in samples if r["uid"] in panel and r["mode"] == build]
            total = {k: sum(r[k] for r in rows) for k in columns}
            omitted = sum(r["state"] in ("unvisited", "no_direct") for r in rows)
            prior = [r for r in source if int(r["uid"]) in panel and r["mode"] == build]
            assert len(prior) == len(panel)
            assert sum(int(r["matched"]) for r in prior) == len(rows)
            assert sum(int(r["matched_visited"]) for r in prior) == total["direct"]
            assert sum(int(r["matched_published"]) for r in prior) == total["published"]
            assert total["reached"] == total["verified"] + total["refused_only"] == len(rows)-omitted
            yield dict(study=tag, panel=scope, mode=build, matched=len(rows), no_visit=omitted, **total,
                       refusal_pct=percent(total["refused_only"], total["reached"]),
                       publication_pct=percent(total["published"], len(rows)))


def release(build):
    left, right, detail = {}, [], []
    for tag in ("s2r", "s6b", "s6c"):
        batch = list(matched(tag))
        keys = {(r["uid"], r["mode"], r["request"]): r["sites"] for r in batch}
        assert len(keys) == len(batch)
        if left:
            assert left == keys
        left = keys
        right.extend(totals(tag, batch))
        detail.extend(batch)
    emit("sprint_matched", detail, build)
    emit("sprint_vetoes", right, build)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use --build or no arguments")
    release(len(sys.argv) == 2)
