"""Reconcile source receipts, direct and indirect effects, runtime coverage and costs."""

from __future__ import annotations

import json
from itertools import product

from scripts.v31.check_public import load
from scripts.v31.indirect import DEPTHS, VIEWS, ratios
from scripts.v31.inheritance_metrics import ARMS, CONTROL
from scripts.v31.method_effect import derive
from scripts.v31.native import DEV, NAMES, is_test
from scripts.v31.native_report import PUB, fingerprint, pooled
from scripts.v31.paired_stats import family, paired
from scripts.v31.replay_indirect import reconcile
from scripts.v31.replay_type_witness import SCORES, expand
from scripts.v31.witness_checks import check_audit


def validate_run(uid, r, receipt):
    assert r["receipt"] == receipt
    assert set(receipt) == {"accepted", "raw", "edges", "types", "receiver"}
    assert all(len(bytes.fromhex(v)) == 32 for v in receipt.values())
    assert r["unsettled"] == r["global_exhausted"] == 0
    assert r["requests"] >= r["accepted"] >= r["source_accepted"] >= 0
    assert sum(r[k] for k in ("coarse", "plain", "refused")) == r["source_accepted"]
    if r["reuse"]:
        assert r["arm"] == "inheritance" and all(
            r[k] is None for k in ("wall_s", "solver_s", "cpu_ns")
        )
    else:
        assert r["wall_s"] >= r["solver_s"] > 0
        if r["arm"] == "inheritance":
            assert r["cpu_ns"] > 0
    return dict(project=NAMES[uid], **{k: v for k, v in r.items() if k != "receipt"})


def runs(uid, entry, archive, changed):
    base = archive[f"{uid}.S2.coarse"]
    for arm, r in zip(ARMS, entry["runs"], strict=True):
        assert arm == r["arm"]
        assert r["reuse"] is (not changed and arm == "inheritance")
        if arm == "inheritance":
            expected = r["receipt"] if changed else base
        else:
            expected = archive[f"{uid}.{arm}.coarse"]
        yield validate_run(uid, r, expected)


def failures(prior, arm, view):
    for r in expand(prior["errors"]):
        if (r["family"], r["arm"], r["phase"], r["source"]) != (CONTROL, arm, "passed", "both"):
            continue
        if view == "Production" and not r["production"]:
            continue
        yield {
            k: v
            for k, v in r.items()
            if k
            not in (
                "uid",
                "family",
                "arm",
                "phase",
                "source",
                "view",
                "production",
                "controls",
                "kind",
            )
        }


def check_new(entry, old, prior):
    view = entry["view"]
    assert not entry["dead"] and not entry["dead_exits"]
    assert len(entry["errors"]) == entry["violations"]
    assert all(view == "All" or not is_test(v["site"][0]) for v in entry["errors"])
    (condition,) = [
        r
        for r in prior["counts"]
        if (r["phase"], r["source"], r["view"]) == ("passed", "both", view)
    ]
    check_audit(entry, condition)
    check_audit(old, condition)
    known = {fingerprint(d) for d in failures(prior, "S2", view)}
    current = {fingerprint(d) for d in entry["errors"]}
    assert len(current) == entry["violations"]
    return len(current - known), len(known - current)


def originals(prior):
    return {
        (q["arm"], q["view"]): q
        for q in prior["audit"]
        if q["family"] == CONTROL and q["phase"] == "passed" and q["source"] == "both"
    }


def inclusion(uid, entry, prior, changed):
    original = originals(prior)
    added = {row["view"]: row for row in entry["audit"]}
    assert len(added) == len(entry["audit"]) and set(added) == (set(VIEWS) if changed else set())
    for arm, view in product(ARMS, VIEWS):
        base = original["S2", view]
        if arm == "inheritance" and changed:
            row = added[view]
            assert check_new(row, base, prior) == (0, 0), "Changed set of raw flags"
        elif arm == "inheritance":
            row = base
        else:
            row = original[arm, view]
        yield dict(project=NAMES[uid], arm=arm, view=view, **{k: row[k] for k in SCORES})


def validate_metrics(r, b):
    assert all(type(v) is int and v >= 0 for v in r.values())
    assert r["exports"] == r["hits"] + r["unwitnessed"] == b["exports"] + r["added"] - r["removed"]
    assert r["observed"] == b["observed"] >= r["hits"] >= r["exact_hits"]
    assert r["hits"] == b["hits"] + r["new_hits"] - r["lost_hits"]
    assert r["added"] == r["new_hits"] + r["new_unwitnessed"]
    assert r["removed"] == r["lost_hits"] + r["removed_unwitnessed"]
    assert r["exact_hits"] == b["exact_hits"] + r["exact_hit_add"] - r["exact_hit_drop"]
    assert r["exact_hit_add"] <= r["exact_add"] and r["exact_hit_drop"] <= r["exact_drop"]
    assert r["width_sum"] >= r["sites"] >= r["narrow_sites"]
    assert r["typed_width_sum"] >= r["typed"] >= r["closed_typed"]


def reference_metrics(summaries, key, r):
    old = summaries[key]
    delta = ("added", "removed", "new_hits", "lost_hits", "new_unwitnessed", "removed_unwitnessed")
    for k, v in r.items():
        if k in ("exact_hit_add", "exact_hit_drop", "exact_add", "exact_drop"):
            continue
        assert v == int(old["vs_static_" + k if k in delta else k]), (key, k, v)


def outcomes(uid, entry, changed, summary):
    views = {(z["arm"], z["view"]): z for z in entry["views"]}
    assert set(views) == set(product(ARMS, VIEWS)) and len(views) == len(entry["views"])
    for (arm, view), data in views.items():
        ref = views["S2", view]
        r = data["direct"]
        validate_metrics(r, ref["direct"])
        if arm != "inheritance":
            reference_metrics(summary, (NAMES[uid], arm, view), r)
        elif not changed:
            assert r == ref["direct"] and data["downstream"] == ref["downstream"]
        assert tuple(x["hops"] for x in data["downstream"]) == DEPTHS
        tags = dict(project=NAMES[uid], arm=arm, view=view)
        yield dict(**tags, **r), [dict(**tags, **x) for x in data["downstream"]]


def confirm_downstream(rows):
    readers = tuple("H" if a == "S2" else a for a in ARMS)
    mapped = [dict(r, arm="H" if r["arm"] == "S2" else r["arm"]) for r in rows]
    reconcile(mapped, readers)


def direct_inference(rows):
    table = {(r["project"], r["view"], r["arm"]): r for r in rows}
    endpoints = ("hits", "unwitnessed", "exact_hits", "closed_typed", "open_records")
    results = []
    for metric, view, (left, right) in product(
        endpoints, VIEWS, (("inheritance", "S2"), ("O2", "inheritance"))
    ):
        values = [
            table[NAMES[u], view, left][metric] - table[NAMES[u], view, right][metric] for u in DEV
        ]
        results.append(
            dict(
                metric=metric, view=view, left=left, right=right, net=sum(values), **paired(values)
            )
        )
    return family(results)


def tables(native, choices):
    archive = json.loads((PUB / "method_replay.json").read_text())
    previous = json.loads((PUB / "runtime_witness.json").read_text())
    summary = {
        (r["project"], r["arm"], r["view"]): r
        for r in load("method_summary.csv")
        if r["receiver"] == "coarse"
    }
    direct, downstream, audit, cost = [], [], [], []
    for uid, entry, order, prior in zip(DEV, native, choices, previous, strict=True):
        assert entry["uid"] == order["uid"] == prior["uid"] == uid
        assert entry["choices"] == fingerprint(order) and entry["witness"] == fingerprint(prior)
        changed = bool(order["changes"])
        cost.extend(runs(uid, entry, archive, changed))
        audit.extend(inclusion(uid, entry, prior, changed))
        for r, additional in outcomes(uid, entry, changed, summary):
            direct.append(r)
            downstream.extend(additional)
    confirm_downstream(downstream)
    return dict(
        direct=pooled(direct, ("arm", "view"), derive),
        indirect=pooled(downstream, ("arm", "view", "hops"), ratios),
        audits=pooled(audit, ("arm", "view"), lambda r: {}),
        runs=cost,
        inference=direct_inference(direct),
    )
