"""Post-decision evaluation only. These identifiers are never available at inference."""

from __future__ import annotations

import csv
import sys
from collections import Counter
from pathlib import Path

from scripts.s3 import agile_queries as q, agile_votes as audit
from scripts.s3.agile_menu import stable
from scripts.v31.fp_domain import digest
from scripts.v31.native import canonical
from scripts.v31.s3_extract import identities
from scripts.v31.s3_graph import filtered, panels
from scripts.v31.s3_tables import emit, read
from scripts.v31.s3_type_scores import reference

PUB = q.meter.PUB
NAMED = PUB / "scale3_agile_origin_candidates.json"
PLAN = PUB / "scale3_agile_origin.json"
COST = PUB / "scale3_agile_origin_cost.csv"
DECISIONS = PUB / "scale3_agile_origin_decisions.csv"
RECORD = PUB / "scale3_agile_origin_record.json"
ARMS = (
    "Menu",
    "Static",
    "FirstPosition",
    "Matched",
    "Primary",
    "Mirror",
    "Agree",
    "Flow",
    "Context",
)


def reference_ids(base, uid, folder):
    proof = read(base / f"s6c_proof/full/{uid}/L_200.json")
    row = read(base / f"s6c/full/{uid}/L_200.json")
    shape = read(base / f"s6c/full/{uid}/B_200.json")["projection"]["shape"]
    observed = reference(base, uid, "full", shape["mro"], folder)
    ids = identities(observed["trace"]["both"])
    assert digest(sorted(ids)) == proof["label_order"] and digest(row) == proof["receipt"]
    gold = filtered(uid, "Production", ids)
    expr = filtered(uid, "Production", observed["expression"])
    prior = panels(row, uid, "Production")
    for name in ("joint", "exported"):
        assert (
            sorted(ids[i] for i in prior[name] & gold) == proof["views"]["Production"]["hits"][name]
        )
    return gold, expr, prior, proof["label_order"]


def support(uid, row, branch, truth):
    gold, expr, prior, _ = truth
    host = canonical(row["host"])
    names = {}
    for use, name in q.getter_uses(branch):
        pair = host, canonical(name)
        identity = stable(["candidate", uid, *pair])[:24]
        matches = (host, *use["position"], pair[1]) in expr
        info = names.setdefault(
            identity,
            dict(
                observed=pair in gold,
                exported=pair in prior["exported"],
                joint=pair in prior["joint"],
                aligned=False,
            ),
        )
        info["aligned"] |= matches
    assert names
    return names


def build(base, folder):
    _, requests, _, rows = audit.panel()
    data = {}
    labels = {}
    for uid in sorted({r["uid"] for r in requests}):
        truth = reference_ids(base, uid, folder)
        labels[uid] = truth[-1]
        for info in requests:
            if info["uid"] != uid or info["reverse"]:
                continue
            key = info["group"]
            row = rows[key]
            shown = q.sorted_choices(row)
            choices = []
            for b in q.candidates(row):
                tag = stable(["lexeme", uid, row["token"], b["owner"]])[:24]
                choices.append(
                    dict(
                        position=shown.index(b) + 1, cluster=tag, pairs=support(uid, row, b, truth)
                    )
                )
            data[key] = dict(uid=uid, choices=choices)
        print("matched", uid, flush=True)
    document = dict(labels=labels, groups=data, panel=read(PLAN)["menus"])
    q.immutable(NAMED, (q.p.canonical(document) + "\n").encode())


def receipt():
    with COST.open(encoding="utf8") as f:
        cost = {r["request"]: r for r in csv.DictReader(f)}
    plan = read(PLAN)
    assert {t["request"] for t in plan["requests"]} == set(cost)
    usage = [cost[r["request"]] for r in plan["requests"]]
    with DECISIONS.open(encoding="utf8") as f:
        votes = list(csv.DictReader(f))
    for vote, r, c in zip(votes, plan["requests"], usage, strict=True):
        for k in ("uid", "rank", "position", "route", "owners", "reverse"):
            vote[k] = int(vote[k])
        assert all(
            vote[k] == r[k] for k in ("uid", "group", "shape", "reverse", "owners", "request")
        )
        assert vote["status"] == c["status"] and r["hold"] == int(c["held"])
        assert 0 <= vote["rank"] <= vote["owners"] and 0 <= vote["route"] <= r["routes"]
    expected = read(RECORD)
    assert expected["decisions"] == stable(votes) and expected["usage"] == stable(usage)
    assert expected["comparison"] == audit.compare(votes) and expected["cost"] == audit.cost(usage)
    assert expected["strength"] == dict(Counter(v["strength"] for v in votes))
    return {(r["group"], r["reverse"]): r for r in votes}


def positions(arm, a, b, choices):
    if arm == "Menu":
        return range(1, len(choices) + 1)
    static = (a["rank"] or 0) > 0
    first = next(i for i, v in enumerate(choices, 1) if v["position"] == 1)
    which = dict(
        Static=1,
        FirstPosition=first,
        Matched=int(static),
        Primary=a["rank"],
        Mirror=b["rank"],
        Agree=a["rank"] if a["rank"] == b["rank"] else 0,
        Flow=a["rank"] if a["strength"] == "flow" else 0,
        Context=a["rank"] if a["strength"] == "context" else 0,
    )[arm]
    return [which] if which else []


def candidates(arm, data, votes):
    clusters = set()
    choices = 0
    flags = {}
    for group, info in data.items():
        rows = info["choices"]
        left, right = votes[group, 0], votes[group, 1]
        assert left["uid"] == right["uid"] == info["uid"]
        assert sorted(v["position"] for v in rows) == list(range(1, left["owners"] + 1))
        for x in (left, right):
            if x["rank"]:
                pos = rows[x["rank"] - 1]["position"]
                assert x["position"] == (len(rows) + 1 - pos if x["reverse"] else pos)
        for ix in positions(arm, left, right, rows):
            choices += 1
            entry = rows[ix - 1]
            clusters.add(entry["cluster"])
            for key, record in entry["pairs"].items():
                old = flags.setdefault(key, dict(record))
                for name in ("observed", "exported", "joint"):
                    assert record[name] == old[name]
                old["aligned"] |= record["aligned"]
    proposed = {k for k, v in flags.items() if not v["exported"]}
    pending = {k for k, v in flags.items() if not v["joint"]}
    witnessed = {k for k, v in flags.items() if v["observed"]}
    aligned = {k for k, v in flags.items() if v["aligned"]}
    counts = dict(
        choices=choices,
        clusters=len(clusters),
        pairs=len(flags),
        aligned=len(aligned),
        observed=len(witnessed),
        absent=len(proposed),
        new_observed=len(proposed & witnessed),
        new_unobserved=len(proposed - witnessed),
        joint_headroom=len(pending & witnessed),
        new_aligned=len(aligned & proposed & witnessed),
    )
    return counts, proposed & witnessed


def compare(rows, votes):
    arms = {k: candidates(k, rows, votes) for k in ARMS}
    for name, (counts, missing) in arms.items():
        assert missing <= arms["Menu"][1]
        yield dict(
            arm=name,
            groups=len(rows),
            **counts,
            added_vs_static=len(missing - arms["Static"][1]),
            lost_vs_static=len(arms["Static"][1] - missing),
            added_vs_matched=len(missing - arms["Matched"][1]),
            lost_vs_matched=len(arms["Matched"][1] - missing),
        )


def summary(save):
    table = read(NAMED)
    assert table["panel"] == read(PLAN)["menus"]
    votes = receipt()
    rows = table["groups"]
    assert set(rows) == {k for k, _ in votes}
    result = []
    for uid in [0, *sorted({x["uid"] for x in rows.values()})]:
        subset = {k: r for k, r in rows.items() if not uid or r["uid"] == uid}
        result.extend(dict(uid=uid, **r) for r in compare(subset, votes))
    emit("agile_origin_outcomes", result, save)
    for r in result:
        if r["uid"] == 0:
            print(
                *(
                    r[k]
                    for k in (
                        "arm",
                        "choices",
                        "absent",
                        "new_observed",
                        "joint_headroom",
                        "new_aligned",
                        "added_vs_matched",
                        "lost_vs_matched",
                    )
                )
            )


if __name__ == "__main__":
    args = sys.argv[1:]
    if args:
        assert len(args) == 3 and args[0] == "--build"
        build(*map(Path, args[1:]))
    summary(bool(args))
