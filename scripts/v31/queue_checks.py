"""Require matched receipts, exact case counts and internally consistent queue trajectories."""

from __future__ import annotations

import json

from scripts.v31.budget_cases import witnesses
from scripts.v31.check_public import load
from scripts.v31.native import NAMES
from scripts.v31.native_report import PUB, valid
from scripts.v31.queue_completion import LIMITS
from scripts.v31.replay_budget import lookup


def originals(seconds):
    base = f"cpu{seconds}"
    metrics = lookup(load(base + "_dev6.csv"), True)
    perf = lookup(load(base + "_runs.csv"), False)
    blocks = json.loads((PUB / (base + "_audits.json")).read_text())
    return metrics, perf, {(r["uid"], r["arm"]): r for r in blocks}


def check_timing(uid, arm, runs, previous):
    first, middle, last = runs
    assert first["limit"] == 60 and middle["limit"] == 300
    if middle["perf"]["deferred"]:
        assert last["limit"] == 3600
    else:
        assert last == middle
    assert len({r["accepted"] for r in runs}) == 1
    for r in runs:
        assert all(len(bytes.fromhex(r[k])) == 32 for k in ("accepted", "edges", "raw", "types"))
        p = r["perf"]
        assert p["scheduled"] == p["visited"] + p["deferred"] == first["perf"]["scheduled"]
        assert not p["global_exhausted"] and not p["unsettled"]
        assert p["timed"] == 1 and p["cutoffs"] == int(bool(p["deferred"]))
        assert p["closed_violations"] == len(r["exceptions"])
    assert first["perf"]["deferred"] >= middle["perf"]["deferred"] >= last["perf"]["deferred"] >= 0
    for record, (_, perf, audits) in zip((first, middle), previous, strict=True):
        audit = audits[uid, arm]
        assert record["edges"] == audit["edges"] and record["types"] == audit["types"]
        assert (
            record["exceptions"] == audit["closed_failures"]
            and record["accepted"] == audit["seeds"]
        )
        log = perf[NAMES[uid], arm, ""]
        assert all(str(value) == log[k] for k, value in record["perf"].items())


def validate_paths(uid, paths):
    pairs = set()
    for path in paths:
        pair = path["caller"], path["callee"]
        assert pair not in pairs and path["sites"]
        pairs.add(pair)
        for site in path["sites"]:
            assert site["short_pending"] >= site["mid_pending"] >= site["long_pending"] >= 0
            expected = witnesses().get((uid, *pair, site["line"]), [])
            assert site["candidates"] == expected
        assert len(path["states"]) == 3
        for outcome in path["states"]:
            assert all(
                type(outcome[k]) is bool for k in ("export", "exact", "heuristic", "policy", "raw")
            )
            assert set(outcome["at"]) <= {s["line"] for s in path["sites"]}
            assert outcome["export"] or not (outcome["at"] or outcome["exact"])


def changed(paths, i):
    return [
        path for path in paths if not path["states"][i]["export"] and path["states"][2]["export"]
    ]


def pending(path, index):
    return any(s[index] for s in path["sites"])


def touched(path, index):
    return any(s[index] > s["long_pending"] for s in path["sites"])


def line_supported(path):
    return any(
        s["line"] in path["states"][2]["at"] and any(y for _, y in s["candidates"])
        for s in path["sites"]
    )


def recovery(gain, field, i, use_a):
    return dict(
        recovered_advanced=sum(touched(p, field) for p in gain),
        recovered_at_line=sum(bool(p["states"][2]["at"]) for p in gain),
        recovered_exact=sum(p["states"][2]["exact"] for p in gain),
        recovered_in_short_raw=sum(p["states"][i]["raw"] for p in gain),
        recovered_in_long_raw=sum(p["states"][2]["raw"] for p in gain),
        recovered_in_H=sum(p["states"][2]["heuristic"] for p in gain),
        recovered_in_policy_control=sum(
            p["states"][2]["policy" if use_a else "heuristic"] for p in gain
        ),
    )


def source_counts(paths, i, use_a):
    gain = changed(paths, i)
    missing = [p for p in paths if not p["states"][2]["export"]]
    field = ("short_pending", "mid_pending")[i]
    left = sum(p["states"][i]["export"] for p in paths)
    right = len(paths) - len(missing)
    return dict(
        source_observed=len(paths),
        source_short=left,
        source_long=right,
        source_deferred=sum(pending(p, field) for p in paths),
        source_advanced=sum(touched(p, field) for p in paths),
        source_recovered=len(gain),
        source_lost=left + len(gain) - right,
        **recovery(gain, field, i, use_a),
        source_still_missing=len(missing),
        missing_still_deferred=sum(pending(p, "long_pending") for p in missing),
    )


def explain(paths, i):
    gains = changed(paths, i)
    missed = [p for p in paths if not p["states"][2]["export"]]
    return dict(
        recovered_supported_line=sum(map(line_supported, gains)),
        recovered_ambiguous=sum(any(len(q["candidates"]) > 1 for q in p["sites"]) for p in gains),
        missing_on_raw=sum(p["states"][2]["raw"] for p in missed),
        missing_in_H=sum(p["states"][2]["heuristic"] for p in missed),
        missing_in_A=sum(p["states"][2]["policy"] for p in missed),
        recovered_in_A=sum(p["states"][2]["policy"] for p in gains),
    )


def measurement(uid, arm, d, view, i, metrics):
    original = metrics[NAMES[uid], arm, view]
    entry = d["results"][view]
    delta = entry["deltas"][i]
    final = entry["ends"]
    paths = [p for p in d["paths"] if valid(view, (p["caller"], p["callee"]))]
    details = source_counts(paths, i, arm in ("A", "AO2"))
    assert all(delta[k] == v for k, v in details.items())
    assert delta["source_short"] == int(original["source_witnessed_exported"])
    assert len(paths) == int(original["source_witnessed"])
    assert delta["proposals_observed"] == int(original["admitted_observed"])
    before = d["runs"][i]["perf"]
    after = d["runs"][-1]["perf"]
    assert before["deferred"] == delta["short_deferred"]
    assert after["deferred"] == delta["long_deferred"]
    assert delta["advanced"] == after["visited"] - before["visited"]
    assert delta["new_hits"] + delta["new_unwitnessed"] == delta["added"]
    assert delta["lost_hits"] + delta["removed_unwitnessed"] == delta["removed"]
    assert delta["short_hits"] == int(original["hits"])
    assert (
        delta["long_hits"]
        == final["hits"]
        == delta["short_hits"] + delta["new_hits"] - delta["lost_hits"]
    )
    assert final["exports"] == int(original["exports"]) + delta["added"] - delta["removed"]
    assert final["exact_hits"] <= final["hits"] <= final["exports"]
    assert final["hits"] <= final["observed"] == int(original["observed"])
    return dict(
        project=NAMES[uid],
        arm=arm,
        view=view,
        from_s=LIMITS[i],
        **delta,
        **explain(paths, i),
        final_exports=final["exports"],
        final_exact_hits=final["exact_hits"],
        final_closed_typed=final["closed_typed"],
    )
