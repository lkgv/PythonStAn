"""Describe fixed full-build C opportunities before the signed D evaluation.

The four-way site partition is diagnostic. A raw exact incoming edge is not
a proof of a usable frame. An existing method atom at an expression is not
necessarily part of a production export. The pair calculation uses separate,
deduplicated project IDs and the actual original C hit sets.
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from scripts.s3 import trial_opportunity as opp, trial_trigger
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native import canonical
from scripts.v31.native_report import PUB
from scripts.v31.s3_tables import PANEL, UIDS, read

FILE = PUB / "scale3_d_preflight.json"
SPLIT = ("neither", "incoming", "existing", "both")


def partition(group, raw, search):
    sites = {s["stmt"]: s for s in raw["projection"]["sites"]}
    incoming = {canonical(q) for s in sites.values() for q in s["exact"]}
    reached = {site for tier, site, *rest in search["events"] if tier == "directed"}
    states = {}
    for key, record in group["rows"].items():
        common = set(record["members"]) & set(record["seen"])
        visited = reached.intersection(record["sites"])
        if not common or not visited:
            continue
        (statement,) = visited
        s = sites[statement]
        entry = canonical(s["scope"]) in incoming
        target = bool(set(opp.ev.opaque(key, s["exact"])) & common)
        states[key] = SPLIT[int(entry) + 2 * int(target)]
    counts = Counter(states.values())
    return dict(assignments=digest(states), **{k: counts[k] for k in SPLIT})


def opportunities(uid, row, data):
    links, records, sheets = data
    result = {}
    for method in opp.METHODS:
        _, groups = opp.project(
            uid, sheets[uid, "full"], records, links[uid, "full"], row, method, "all"
        )
        result[method] = {key: len(group) for key, group in groups.items()}
    return result


def build(base):
    data = opp.selections()
    rows = []
    for uid in UIDS:
        score, search = trial_trigger.local(base, uid)
        raw = read(base / "s6c/full" / str(uid) / "L_200.json")
        assert digest(raw) == score["receipt"]
        sheet = data[2][uid, "full"]
        rows.append(
            dict(
                uid=uid,
                scored=digest(score),
                search=digest(search),
                cases=partition(sheet, raw, search),
                pairs=opportunities(uid, score, data),
            )
        )
    return rows


def validate(rows, public=False):
    sealed = trial_trigger.validate()
    refs = {r["uid"]: r for r in sealed["results"]}
    assert [r["uid"] for r in rows] == list(UIDS)
    data = opp.selections() if public else None
    for r in rows:
        u = r["uid"]
        if u in PANEL:
            ref = refs[u]
            assert ref["scored"] == r["scored"] and ref["search"] == r["search"]
            assert ref["reached"] == sum(r["cases"][k] for k in SPLIT)
        for key in ("distinct", "missing_export", "missing_joint"):
            v = {p: r["pairs"][p][key] for p in opp.METHODS}
            assert all(0 <= a <= v["Observed"] for a in v.values())
            assert v["Dialogue"] <= v["Available"]
            assert v["Bind1"] <= v["Bind4"] <= v["Available"]
        if public:
            arm, log = trial_trigger.public(u)
            assert digest(arm) == r["scored"] and digest(log) == r["search"]
            assert opportunities(u, arm, data) == r["pairs"]
    stats = {k: sum(r["cases"][k] for r in rows if r["uid"] in PANEL) for k in SPLIT}
    missing = {k: sum(r["pairs"][k]["missing_export"] for r in rows) for k in opp.METHODS}
    return stats, missing


if __name__ == "__main__":
    if not __debug__:
        raise ValueError("Use assertions")
    args = sys.argv[1:]
    if args and args[0] == "--build":
        rows = build(Path(args[1]))
        validate(rows)
        use(FILE, rows)
    else:
        assert args in ([], ["--public"])
    rows = read(FILE)
    print(digest(rows), *validate(rows, args == ["--public"]))
