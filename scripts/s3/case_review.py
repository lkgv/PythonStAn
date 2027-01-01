"""Recompute local contrasts over the 18 precommitted case studies."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import sys

from scripts.s3 import examples as ex
from scripts.v31.fp_domain import digest
from scripts.v31.native import canonical
from scripts.v31.s3_results import compact
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_tables import emit, receipt, MODES


def site_checks(case, arm, value):
    calls = value["sites"]
    ids = {s["stmt"] for s in calls}
    assert len(ids) == len(calls)
    if "physical" in case["location"]:
        assert set(case["location"]["physical"]) == ids
    production = arm["views"]["Production"]["sites"]
    for row in calls:
        assert row["span"] == case["location"]["span"][1:]
        assert set(row["joint"]) <= set(row["exact"]) & set(row["exported"])
        assert set(row["exported"]) <= (set(row["exact"]) | set(row["speculative"]))
        assert row["closed"] == (row["stmt"] in production["closed"])
        assert row["mono"] == (row["stmt"] in production["mono"])
        assert all(name in row["exact"] for _, name in row["owners"])
    return calls, ids


def matches(arm, calls, ids):
    admission = Counter()
    for site, decision, reason, n in arm["execution"]["directions"]:
        if site in ids:
            admission[decision + " " + reason] += n
    owners = arm["execution"]["proof"]["linked"]
    active = {(stmt, q) for _, stmt, _, q, _ in owners if stmt in ids}
    assert active <= {(s["stmt"], name) for s in calls for _, name in s["owners"]}
    return admission, active


def policy(case, arm, tag):
    value = case["arms"][tag]
    assert arm["receipt"] == value["receipt"]
    assert len(set(map(tuple, value["scope_exports"]))) == len(value["scope_exports"])
    assert set(map(tuple, value["scope_joint"])) <= set(map(tuple, value["scope_exports"]))
    for method in ("scope_exports", "scope_joint"):
        assert all(u in case["location"]["scopes"] for u, _, _ in value[method])
    calls, ids = site_checks(case, arm, value)
    if not case["query"] or tag in ("P0", "-V", "NoV"):
        assert not value["requested"]
    eligible = set(case["eligible"])
    schedule = arm["execution"]["schedule"]
    assert len(eligible) == len(case["eligible"]) and all(0 <= i < schedule["eligible"] for i in eligible)
    admission, active = matches(arm, calls, ids)
    unique_targets = {field: sorted({q for r in calls for q in r[field]})
                      for field in ("exact", "speculative", "exported", "joint")}
    return dict(requested=int(value["requested"]), selected=compact(value["selection"]),
                physical=len(ids), eligible=len(eligible),
                scheduled=len(eligible & set(schedule["plan"])), visited=len(eligible & set(schedule["visits"])),
                interpreted=len(eligible & set(schedule["interpreted"])), verdicts=compact(dict(sorted(admission.items()))),
                active=len(active), mono=sum(r["mono"] for r in calls),
                **{k: compact(v) for k, v in unique_targets.items()},
                ordinary_matches=len(set(unique_targets["exported"]) & set(case["observed"])),
                joint_matches=len(set(unique_targets["joint"]) & set(case["observed"])))


def solver_effect(case, arm, ref):
    delta = {}
    for key in ("scope_exports", "scope_joint"):
        # The lines are retained for audit. Count de-duplicated caller/callee pairs.
        a, b = ({(u, q) for u, q, _ in case["arms"][t][key]} for t in (ref, arm))
        delta[key + "_add"] = len(b - a)
        delta[key + "_drop"] = len(a - b)
    return delta


def verify_modes(uid, sample):
    _, ops = ex.planned(uid)
    assert len(sample) == len(ops) == 6
    for i, (row, op) in enumerate(zip(sample, ops, strict=True)):
        ex.validate(row, op, i)
        assert set(row["modes"]) == set(MODES)
        a, b = (row["modes"][mode] for mode in MODES)
        assert a["query"] == b["query"]
        for key in ("scopes", "span", "key", "first", "menu"):
            assert a["location"].get(key) == b["location"].get(key)
        if row["category"] == "role":
            assert a["location"]["scopes"] == sorted(map(canonical, row["where"]["scopes"]))
        elif row["category"] == "composite":
            assert a["location"]["span"] == [canonical(row["where"]["scope"]),
                                              *map(int, row["where"]["subject"].split("."))]
        elif row["category"] == "other":
            assert a["location"]["scopes"] == [canonical(row["where"]["scope"])]


def projection(uid, mode, sample, group):
    arms = {r["label"]: r for r in group["arms"] if r["k"] == 200}
    for case in sample:
        r = case["modes"][mode]
        assert set(r["arms"]) == set(ex.ARMS)
        assert r["observed"] == sorted(set(r["observed"]))
        if case["category"] == "seed":
            assert r["arms"]["P0"]["selection"][0] == [r["location"]["first"]]
            assert r["arms"]["L"]["selection"][0] == list(map(canonical, case["decoded"]["targets"]))
        for tag in ex.ARMS:
            assert arms[tag]["uid"] == uid and arms[tag]["mode"] == mode
            assert arms[tag]["label"] == tag
            yield dict(uid=uid, mode=mode, example=case["ordinal"], category=case["category"],
                       family=case["family"], request=case["key"], reason=case["reason"], arm=tag,
                       observed=compact(r["observed"]), **policy(r, arms[tag], tag),
                       **solver_effect(r, tag, "P0"), receipt=arms[tag]["receipt"])


def release(base=None):
    if base:
        material = [{"uid": uid, "examples": ex.read(base / f"transcript/evaluation-{uid}.json")}
                    for uid in PANEL]
        ex.use(ex.SAMPLE, material)
    data = ex.read(ex.SAMPLE)
    assert tuple(project["uid"] for project in data) == PANEL
    output = []
    for project in data:
        uid, sample = project["uid"], project["examples"]
        verify_modes(uid, sample)
        for mode in MODES:
            output.extend(projection(uid, mode, sample, ex.read(receipt(uid, mode))))
    assert len(output) == 18 * len(MODES) * len(ex.ARMS)
    emit("case_contrasts", output, base is not None)
    print("Locked examples", len(data) * 6, digest(data), flush=True)


if __name__ == "__main__":
    if not __debug__ or (sys.argv[1:] and (sys.argv[1] != "--build" or len(sys.argv) != 3)):
        raise SystemExit("Use --build PRIVATE_DIRECTORY or no arguments")
    release(Path(sys.argv[2]) if sys.argv[1:] else None)
