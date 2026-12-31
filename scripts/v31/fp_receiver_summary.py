"""Preserve original six-project positives and the targeted two-library retest."""
from __future__ import annotations

import json
import sys
from collections import Counter

from scripts.v31.fp_directory import WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_native_support import bridge, signed, support_counts
from scripts.v31.fp_pairs import check_plans, read
from scripts.v31.native import DEV, NAMES, ROOT, truth_for, write
from scripts.v31.native_report import valid

OUTPUT = ROOT / "artifacts/v31/public/receiver_comparison.json"
TAGS = ("P0", "L")


def pair(uid, mode, view, corrected):
    assert not corrected or mode == "library" and uid in (28, 41)
    truth = {e for e in truth_for(uid)[0] if valid(view, e)}
    groups = [("matrix", "original")]
    if corrected:
        groups.append(("invocation_p73_original", "grounded"))
    buckets = {}
    meta = {}
    for folder, version in groups:
        data = read(WORK / folder / mode, uid, TAGS)
        check_plans(data)
        for a, r in data.items():
            key = (version, a)
            assert r["settled"] and not r["exhausted"]
            buckets[key] = bridge(r, view)
            meta[key] = dict(
                source=r["source_sha256"],
                queries=r["queries_sha256"], selectors=r["selection_sha256"], roles=r["roles_sha256"],
                admission_digest=digest(r["admissions"]), proposals=len(r["received"]),
                budget=r["local_budget"]["visited"], cpu_ns=r["cpu_ns"],
                published=digest(r["edges"]), raw=digest(r["raw"]),
            )
            for k in ("source", "queries", "selectors", "roles"):
                assert meta[key][k] == meta["original", a][k], k
    results = []
    for (v, a), graphs in buckets.items():
        baseline = buckets["original", a]
        other = buckets[v, "P0"]
        positive = signed(other, graphs, truth)
        lost = baseline["exported"] - graphs["exported"]
        extra = graphs["exported"] - baseline["exported"]
        results.append(dict(
            uid=uid, project=NAMES[uid], mode=mode, view=view, reference=len(truth),
            engine=v, arm=a, measures=support_counts(graphs, truth), vs_static=positive,
            incremental_exact=sorted((graphs["exact"] - other["exact"]) & truth),
            incremental_joint=sorted((graphs["joint"] - other["joint"]) & truth),
            lost_joint=sorted((other["joint"] - graphs["joint"]) & truth),
            lost_exact=sorted((other["exact"] - graphs["exact"]) & truth),
            vs_original=signed(baseline, graphs, truth),
            lost=sorted(lost & truth), added=sorted(extra & truth),
            demoted=sorted((baseline["exact"] - graphs["exact"]) & truth & graphs["exported"]),
            info=meta[v, a],
        ))
    return results


def build():
    rows = []
    for uid in DEV:
        rows.extend(pair(uid, "full", "Production", False))
        rows.extend(pair(uid, "full", "All", False))
        rows.extend(pair(uid, "library", "Production", uid in (28, 41)))
    return rows


def validate(rows):
    assert len(rows) == 40
    table = {(r["uid"], r["mode"], r["view"], r["engine"], r["arm"]): r for r in rows}
    assert len(rows) == len(table)
    for (uid, mode, view, engine, arm), r in table.items():
        base = table[uid, mode, view, "original", arm]
        s = table[uid, mode, view, engine, "P0"]
        for key in ("source", "roles", "queries", "selectors"):
            assert r["info"][key] == base["info"][key]
        assert r["info"]["budget"] <= 200
        for graph in ("exact", "joint"):
            assert len(r["incremental_" + graph]) == r["vs_static"][graph]["gain"]
            assert len(r["lost_" + graph]) == r["vs_static"][graph]["loss"]
        assert len(r["lost"]) == r["vs_original"]["exported"]["loss"]
        assert len(r["added"]) == r["vs_original"]["exported"]["gain"]
        for g, n in r["measures"].items():
            assert 0 <= n["hits"] <= min(n["pairs"], r["reference"])
            for other, label in ((base, "vs_original"), (s, "vs_static")):
                orig = other["measures"][g]
                d = r[label][g]
                assert orig["hits"] == d["common"] + d["loss"]
                assert n["hits"] == d["common"] + d["gain"]
                assert n["pairs"] - n["hits"] == orig["pairs"] - orig["hits"] + d["extra"] - d["removed"]
        for metric in ("hits", "pairs"):
            m = {k: v[metric] for k, v in r["measures"].items()}
            assert m["exact"] == m["joint"] + m["divergent"] + m["client_only"]
            assert m["joint"] <= m["exact"] <= m["exported"]


def overview(data):
    totals = {}
    for r in data:
        scope = (r["mode"], r["view"], r["engine"], r["arm"])
        measures = r["measures"]
        total = totals.setdefault(scope, Counter())
        total.update(dict(labels=r["reference"], count=1, exports=measures["exported"]["pairs"],
                          hits=measures["exported"]["hits"], exact=measures["exact"]["hits"],
                          joint=measures["joint"]["hits"], dual=measures["dual"]["hits"]))
    for k, v in sorted(totals.items()):
        print(*k, dict(v))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use --build to regenerate from signed solve records")
    data = build() if sys.argv[1:] else json.loads(OUTPUT.read_text())
    validate(data)
    if sys.argv[1:]:
        write(OUTPUT, data)
    overview(data)
