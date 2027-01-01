"""Post-hoc S2R production headroom for the fixed property questions.

The public nominations salt each target by request. The scored arms index
pairs by the full-build label order. The small frozen crosswalk connects those
two namespaces. It cannot recover source names and supplies no solver input.
Assume, optimistically, that every witnessed nominee could be recovered with
no losses. Indirect downstream gains are outside this direct-pair ceiling.

A known statement has some native exact or heuristic candidate in -V. It need
not support the nominee. Reached means the L direction was checked. An
accepted check is not evidence of a surviving edge. One pair may occur in
several strata or at several veto locations. Totals always deduplicate by
(project, pair) and never sum stratum counts.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
import re
import sys

from scripts.s3 import claim_evidence, claim_summary
from scripts.s3.report_primary import index, load
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_results import compact
from scripts.v31.s3_tables import DEV, PANEL, UIDS, emit, read, receipt

FILE = PUB / "scale3_demand_headroom.json"
# Commit to the association itself, including all misses and empty projects.
# Keys are integer project IDs in the canonical digest.
LINKS = "49a0f687ec544ab53da39199fd90619d207ad27060d620a368ec9db14d405295"
PANELS = (("All9", UIDS), ("Scale3", PANEL), ("Dev6", DEV)) + tuple((f"p{u}", (u,)) for u in UIDS)


def crosswalk(raw):
    """Copy only request digests and ordinals. Recompute all other fields."""
    rows = []
    for r in raw:
        assert set(r) == {"key", "index", "stmts", "slots", "export", "joint", "reached"}
        assert all(type(r[k]) is int and r[k] in (0, 1) for k in ("export", "joint", "reached"))
        assert type(r["slots"]) is int and 1 <= r["slots"] <= 4
        assert all(type(i) is int for i in r["stmts"])
        rows.append([r["key"], r["index"]])
    return sorted(rows)


def align(rows, links, full_labels):
    """A question can witness more than one distinct caller–callee pair."""
    assert links == sorted(links)
    out = defaultdict(set)
    for key, pair in links:
        assert re.fullmatch("[0-9a-f]{64}", key) and key in rows
        assert type(pair) is int and 0 <= pair < full_labels
        assert pair not in out[key]
        out[key].add(pair)
    expected = {k: len(set(r["members"]) & set(r["seen"])) for k, r in rows.items()}
    assert {k: len(v) for k, v in out.items()} == {k: n for k, n in expected.items() if n}
    return out


def directions(arm):
    by_site = defaultdict(Counter)
    for site, status, why, n in arm["execution"]["directions"]:
        assert type(n) is int and n > 0 and status in ("verified", "refused")
        if status == "refused":
            assert re.fullmatch(r"\w+@\d+", why)
        by_site[site][status, why] += n
    return by_site


def classify(row, calls, known):
    sites = row["sites"]
    counts = sum((calls.get(i, Counter()) for i in sites), Counter())
    rejected = {reason: n for (status, reason), n in counts.items() if status == "refused"}
    if any(status == "verified" for status, _ in counts):
        state = "verified"
    elif rejected:
        state = "refused"
    else:
        state = "unvisited" if sites else "no_direct"
    anchor = ("known" if known.intersection(sites) else "empty") if sites else "no_direct"
    return dict(anchor=anchor, state=state, attempts=counts.total(), reasons=rejected)


def observations(uid, questions, links, control, guided):
    assert control["label_order"] == guided["label_order"]
    assert control["inputs"] == guided["inputs"]
    full = control["views"]["All"]["values"]["labels"]
    view = control["views"]["Production"]
    assert full == guided["views"]["All"]["values"]["labels"]
    assert view["values"]["labels"] == guided["views"]["Production"]["values"]["labels"]
    assert view["sites"]["layout"] == guided["views"]["Production"]["sites"]["layout"]
    known = set(view["sites"]["known"])
    calls = directions(guided)
    by_key = align(questions, links, full)
    for key, row in sorted(questions.items()):
        if not row["members"]:
            continue
        yield dict(uid=uid, request=key, sites=row["sites"], slots=len(row["members"]),
                   witnessed=bool(row["seen"]), pairs=by_key.get(key, set()),
                   **classify(row, calls, known))


def annotated(records, baseline, guided):
    for r in records:
        for pair in sorted(r["pairs"]):
            yield dict(uid=r["uid"], request=r["request"], pair=pair, sites=compact(r["sites"]),
                       slots=r["slots"], state=r["state"], anchor=r["anchor"],
                       attempts=r["attempts"], refusals=compact(sorted(r["reasons"].items())),
                       baseline_export=int(pair in baseline["exported"]), baseline_joint=int(pair in baseline["joint"]),
                       guided_export=int(pair in guided["exported"]), guided_joint=int(pair in guided["joint"]))


def verify_extract(raw, rows):
    old = {(r["key"], r["index"]): r for r in raw}
    assert len(old) == len(raw) == len(rows)
    for r in rows:
        supplied = old[r["request"], r["pair"]]
        assert (r["baseline_export"], r["baseline_joint"]) == (supplied["export"], supplied["joint"])
        assert supplied["reached"] == int(r["attempts"] > 0)
        assert supplied["slots"] == r["slots"] and compact(supplied["stmts"]) == r["sites"]


def summarize(records, missing):
    def unique(predicate):
        return {(r["uid"], p) for r in records if predicate(r) for p in r["pairs"]}

    pairs = unique(lambda r: True)
    visited = unique(lambda r: r["attempts"])
    verified = unique(lambda r: r["state"] == "verified")
    known = unique(lambda r: r["anchor"] == "known")
    empty = unique(lambda r: r["anchor"] == "empty")
    assert verified <= visited <= pairs
    out = dict(nominated=len(records), witnessed=sum(r["witnessed"] for r in records),
               matched=sum(bool(r["pairs"]) for r in records),
               reached=sum(bool(r["attempts"]) and bool(r["pairs"]) for r in records),
               matched_instances=sum(len(r["pairs"]) for r in records), pairs=len(pairs))
    for kind in ("export", "joint"):
        gap = pairs & missing[kind]
        parts = dict(reached=gap & visited, unreached=gap - visited, refused_only=gap & (visited - verified),
                     verified=gap & verified, known_only=gap & (known - empty), empty_only=gap & (empty - known),
                     mixed=gap & known & empty, no_direct=gap - known - empty)
        out[kind + "_missing"] = len(gap)
        out.update({kind + "_" + name: len(values) for name, values in parts.items()})
    return out


def breakdown(records, missing):
    strata, vetoes = defaultdict(list), defaultdict(list)
    for row in records:
        width = "multi" if row["slots"] > 1 else "single"
        strata[row["state"], row["anchor"], width].append(row)
        # A refusal followed by success is a verification, not a veto.
        if row["state"] == "refused" and row["pairs"]:
            for reason in row["reasons"]:
                vetoes[reason].append(row)
    groups = [dict(state=k[0], anchor=k[1], width=k[2], **summarize(v, missing))
              for k, v in sorted(strata.items())]
    stops = [dict(reason=k, checks=sum(r["reasons"][k] for r in v), **summarize(v, missing))
             for k, v in sorted(vetoes.items())]
    return groups, stops


def panel_rows(records, matches, counts):
    missing = {name: {(r["uid"], r["pair"]) for r in matches if not r["baseline_" + name]}
               for name in ("export", "joint")}
    assert missing["export"] <= missing["joint"]
    totals, strata, vetoes = [], [], []
    for panel, uids in PANELS:
        cases = [r for r in records if r["uid"] in uids]
        ids = dict(panel=panel, mode="full", view="Production")
        values = summarize(cases, missing)
        n = {f: sum(counts[u][f] for u in uids) for f in ("labels", "questions", "exported_hits", "joint_hits")}
        assert values["export_missing"] <= n["labels"] - n["exported_hits"]
        assert values["joint_missing"] <= n["labels"] - n["joint_hits"]
        totals.append(dict(**ids, **n, **values))
        groups, stops = breakdown(cases, missing)
        strata.extend(dict(**ids, **r) for r in groups)
        vetoes.extend(dict(**ids, **r) for r in stops)
    return totals, strata, vetoes


def project(uid, group, sheet, links, locked, operations):
    assert (sheet["uid"], group["uid"], sheet["mode"], group["mode"]) == (uid, uid, "full", "full")
    arms = {r["label"]: r for r in group["arms"] if r["k"] == 200}
    left, right = arms["-V"], arms["L"]
    proposal = claim_summary.rollup(sheet, right, operations)
    assert all(locked[k] == str(v) for k, v in proposal.items())
    records = list(observations(uid, sheet["rows"], links, left, right))
    values = left["views"]["Production"]["values"]
    rows = list(annotated(records, left["views"]["Production"]["hits"], right["views"]["Production"]["hits"]))
    assert len(rows) == proposal["matched_pairs"]
    assert sum(bool(r["pairs"]) for r in records) == proposal["matched"]
    assert sum(bool(r["pairs"] and r["attempts"]) for r in records) == proposal["matched_visited"]
    assert len(records) == proposal["nominated"]
    return records, rows, dict(questions=proposal["questions"], **{f: values[f] for f in
                              ("labels", "exported_hits", "joint_hits")})


def materialize(directory=None):
    source = read(claim_evidence.EVIDENCE)
    sheets = {r["uid"]: r for r in source if r["mode"] == "full"}
    signed = claim_evidence.inputs()
    assert sheets.keys() == signed.keys() == set(UIDS)
    checks = index(load("nomination_checks"), "uid", mode="full")
    locks = index(load("resolutions"), "uid", mode="full")
    raw = {u: read(directory / f"{u}.json") for u in UIDS} if directory else {}
    links = ({u: crosswalk(raw[u]) for u in UIDS} if raw else
             {int(k): v for k, v in read(FILE)["links"].items()})
    assert links.keys() == set(UIDS) and digest(links) == LINKS
    evidence = dict(study="s2r", mode="full", view="Production", project_labels={},
                    nominations=digest(source), sha256=LINKS, links={str(u): links[u] for u in UIDS})
    records, matches, counts = [], [], {}
    for uid in UIDS:
        group = read(receipt(uid, "full"))
        key = (str(uid),)
        assert digest(group) == locks[key]["sha256"]
        evidence["project_labels"][str(uid)] = group["arms"][0]["label_order"]
        assert all(r["label_order"] == group["arms"][0]["label_order"] for r in group["arms"])
        cases, rows, counts[uid] = project(uid, group, sheets[uid], links[uid], checks[key], signed[uid][2])
        if raw:
            verify_extract(raw[uid], rows)
        records.extend(cases)
        matches.extend(rows)
    totals, strata, vetoes = panel_rows(records, matches, counts)
    ids = {r["panel"]: r for r in totals}
    for panel, gap in (("p6", (9, 12)), ("p39", (14, 30)), ("p40", (61, 82)),
                       ("Scale3", (84, 124)), ("All9", (91, 184))):
        assert (ids[panel]["export_missing"], ids[panel]["joint_missing"]) == gap
    assert (ids["Scale3"]["labels"], ids["All9"]["labels"], ids["All9"]["questions"]) == (5301, 6716, 1070)
    return evidence, dict(demand_matches=matches, demand_headroom=totals, demand_strata=strata, demand_vetoes=vetoes)


def release(directory=None):
    evidence, tables = materialize(directory)
    if directory:
        use(FILE, evidence)
    assert read(FILE) == evidence
    for name, rows in tables.items():
        emit(name, rows, bool(directory))
    print("S2R direct opportunity ceiling", LINKS)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or args and (len(args) != 2 or args[0] != "--build"):
        raise ValueError("Use --build CROSSWALK_DIRECTORY or no arguments")
    release(Path(args[1]) if args else None)
