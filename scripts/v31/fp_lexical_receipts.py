"""Measure a heuristic spare tail separately from exact receiver evidence."""
from __future__ import annotations

import json
import sys

from scripts.v31.fp_dev_receipts import PUBLIC
from scripts.v31.fp_directory import MASK, WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_library import library
from scripts.v31.fp_native_support import bridge, lines
from scripts.v31.fp_pairs import check_plans, read
from scripts.v31.fp_policy import dev_config
from scripts.v31.native import canonical, write

OUT = PUBLIC / "lexical_receipts.json"
SAME = ("roles_sha256", "selection_sha256", "queries_sha256", "source_sha256",
        "ballots", "native_roles", "stage_one", "split", "changed")
PREFIX = ("accepted", "received", "attempts", "admissions")
ARMS = ("P0", "L")
INPUTS = ("invocation_p73_original", "invocation_p75_lexical")


def plans(uid, arm):
    from pythonstan.frontend.semantic_index_v31 import Lens
    from pythonstan.untrusted_llm.lexical_seed_v31 import LexicalTail

    root = library(uid, MASK / str(uid))
    _, seed, _, meta = dev_config(uid, arm, root, "library")
    after = LexicalTail(seed, Lens(root))
    assert not set(seed.plan) & after.extra.plan.keys()
    return meta, sorted(after.extra.plan.items())


def proof_of_prefix(x, y):
    result = {}
    for k in SAME:
        assert x[k] == y[k], k
    for k in PREFIX:
        n = len(x[k])
        first = y[k][:n]
        assert first == x[k]
        result[k] = dict(earlier=n, now=len(y[k]), baseline=digest(x[k]), prefix=digest(first),
                         signature=digest(y[k]))
    return result


def classify(r, target):
    return {key: sorted({status for u, v, n, status in r[key]
                         if (canonical(u), canonical(v), n) == target})
            for key in ("raw", "edges")}


def extra(before, after):
    first = len(before["accepted"])
    occupied = {row[0] for row in before["received"]}
    admitted = {sid for k, sid, _, _ in after["admissions"] if k == "CallTargetAnchor"}
    for caller, n, sid, slot, method, ok, origin in after["accepted"][first:]:
        assert ok and origin == "lexical" and slot not in occupied
        occupied.add(slot)
        loc = (canonical(caller), canonical(method), n)
        yield dict(caller=loc[0], callee=loc[1], line=n, stmt=sid, slot=slot,
                   admitted=sid in admitted, before=classify(before, loc), after=classify(after, loc))


def view(r, a, raw):
    x, d = r["arms"][a], r["direct"]["Production"][a]
    assert x["graph"] == digest(raw["edges"]) and x["raw"] == digest(raw["raw"])
    safety = x["types"]["types"]
    return dict(
        graph=d["graph"], paired=d["cpython"], support=d["support"], paths=d["paths"]["5"],
        timing=x["resources"]["timing"], types=safety["summary"]["Production"],
        type_hash=safety["publication"], reach_hash=digest(raw["reach"]),
        negatives=x["reach"]["combined"]["after"]["failures"],
        exact=digest(sorted(lines(raw["edges"]))), native=digest(sorted(lines(raw["raw"]))),
    )


def compare(uid, arm, rows, scores):
    base, trial = rows
    meta, offers = plans(uid, arm)
    assert meta["selection_sha256"] == base["selection_sha256"]
    prefix = proof_of_prefix(base, trial)
    old, new = [bridge(d, "Production")["exported"] for d in rows]
    assert len(offers) >= trial["stats"]["lexical eligible"]
    prior, current = (view(r, arm, t) for r, t in zip(scores, rows, strict=True))
    return dict(
        uid=uid, arm=arm, input={k: digest(base[k]) for k in SAME}, prefix=prefix,
        plan=digest(offers), eligible=trial["stats"]["lexical eligible"], proposed=trial["stats"]["lexical proposed"],
        extra=list(extra(base, trial)), gained=sorted(new - old), lost=sorted(old - new),
        before=prior, after=current,
    )


def build():
    outputs = []
    for uid in (28, 41):
        rows = [read(WORK / name / "library", uid, ARMS) for name in INPUTS]
        for pair in rows:
            check_plans(pair)
        scores = [json.loads((WORK / "scores" / s / "library" / f"{uid}.json").read_text())
                  for s in ("corr73", "lexical75")]
        outputs.extend(compare(uid, a, [p[a] for p in rows], scores) for a in ARMS)
    return outputs


def check_extra(r):
    extra_rows = r["extra"]
    assert len({e["stmt"] for e in extra_rows}) == len({e["slot"] for e in extra_rows}) == r["proposed"]
    assert r["eligible"] >= len(extra_rows) == r["proposed"]
    for item in extra_rows:
        assert item["admitted"]
        assert item["after"]["raw"] == item["after"]["edges"] == ["HeuristicSeed"]
    assert not r["lost"]
    assert set(map(tuple, r["gained"])) <= {(e["caller"], e["callee"]) for e in extra_rows}
    for p in r["prefix"].values():
        assert p["baseline"] == p["prefix"]
        assert p["earlier"] + r["proposed"] == p["now"] <= 200


def verify(rows):
    assert len(rows) == 4
    assert {(d["uid"], d["arm"]) for d in rows} == {(u, a) for u in (28, 41) for a in ARMS}
    for row in rows:
        check_extra(row)
        x, y = row["before"], row["after"]
        for k in ("native", "exact", "negatives", "reach_hash"):
            assert x[k] == y[k]
        for k in ("closed", "closed_violations", "dead"):
            assert x["types"][k] == y["types"][k]
        for k in ("graph", "paired"):
            assert x[k]["unsupported"] == y[k]["unsupported"]
            assert x[k]["hits"] + len(row["gained"]) == y[k]["hits"]
        for record in (x, y):
            assert record["timing"]["visits"] == 200 and not record["timing"]["exhausted"]


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Run with assertions. Use --build only on archived solver inputs")
    data = build() if sys.argv[1:] else json.loads(OUT.read_text())
    verify(data)
    if sys.argv[1:]:
        write(OUT, data)
    for record in data:
        print(record["uid"], record["arm"], "extra", record["proposed"], "gained", len(record["gained"]))
