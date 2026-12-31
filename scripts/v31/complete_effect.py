"""Score stripped-tree selection on fixed, full and restricted schedules."""

from __future__ import annotations

import json

from scripts.v31.anchor_measure import record_pair, verify_seal
from scripts.v31.complete_trial import ARMS
from scripts.v31.indirect import VIEWS
from scripts.v31.isolate_decisions import key, options
from scripts.v31.isolate_measure import manifest, outcomes
from scripts.v31.library_effect import describe
from scripts.v31.native import DEV, NAMES, truth_for
from scripts.v31.native_report import fingerprint, valid
from scripts.v31.profile import site_widths
from scripts.v31.replay_receiver import receipts

PAIRINGS = (("limited_S2", "limited_O2"), ("S2", "O2"), ("limited_S2", "S2"), ("limited_O2", "O2"))


def read_trial(path, table, arm):
    assert arm in ARMS
    name = arm + ".json"
    data = json.loads((path / "scored" / name).read_text())
    verify_seal(data, json.loads((path / "unscored" / name).read_text()))
    assert data["arm"] == arm and data["mode"] == "global"
    assert data["settled"] and not data["exhausted"] and data["local_budget"] is None
    assert all(table[k] == data[k] for k in ("lock", "uid", "source"))
    assert data["treatment"] == key(table, arm)
    assert data["offers"] == fingerprint(options(table, arm))
    return data


def describe_library(raw, obs):
    """Read only the two withdrawals computed before trace ingestion."""
    row = dict(
        **raw["library"],
        published=raw["published"],
        signatures=receipts(raw),
        seal=raw["unscored_hash"],
    )
    evidence = describe(row, {q for e in obs for q in e})
    answer = {k: evidence[k] for k in ("universe", "checked", "unknown")}
    answer["negatives"] = len(evidence["events"])
    answer["false_silences"] = [e["symbol"] for e in evidence["events"] if e["seen"]]
    assert answer == raw["r10"]["after"]
    return dict(**evidence, as_closed=fingerprint(answer))


def site_counts(raw, view, obs):
    def keep(pair):
        return valid(view, pair)

    counts = site_widths(raw, keep)
    return dict(
        observed=sum(map(keep, obs)), sites=len(counts), width_sum=sum(map(len, counts.values()))
    )


def compare(trials, observed, pairs):
    results = {}
    for left, right in pairs:
        pair = trials[left], trials[right]
        results[left + "." + right] = record_pair(pair, observed)
    return results


def project(directory, uid):
    old = directory / "isolated" / str(uid)
    prev = json.loads((old / "treatments.json").read_text())["choices"]
    root = directory / "complete" / "treatments" / str(uid)
    plan = json.loads((root / "conditions.json").read_text())
    trials = {a: read_trial(root, plan["choices"], a) for a in ARMS}
    control = outcomes(old, prev, "full")
    for k in (
        "accepted",
        "edges",
        "raw",
        "types",
        "receiver",
        "seeds",
        "intervention",
        "r10",
        "inclusion",
    ):
        assert trials["S2"][k] == control[k], (uid, k)
    trials.update({"limited_" + a: outcomes(old, prev, a) for a in ARMS})
    obs, _ = truth_for(uid)
    return dict(
        plan=plan,
        effects=compare(trials, obs, PAIRINGS),
        reports={a: manifest(r, obs) for a, r in trials.items()},
        library={a: describe_library(trials[a], obs) for a in ARMS},
        sites={a: {v: site_counts(r, v, obs) for v in VIEWS} for a, r in trials.items()},
        repeat={
            k: [fingerprint(r[k]) for r in (control, trials["S2"])]
            for k in ("seeds", "r10", "inclusion")
        },
    )


def gather(directory):
    results = {}
    for uid in DEV:
        results[str(uid)] = project(directory, uid)
        print(NAMES[uid], "complete selection checked", flush=True)
    return results
