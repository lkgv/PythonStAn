"""Measure solver and planner sensitivity to physically removing test modules."""

from __future__ import annotations

import json

from scripts.v31.anchor_measure import publication, record_pair, verify_seal
from scripts.v31.isolate_decisions import BASE, identity, key, options
from scripts.v31.native import DEV, NAMES, is_test, truth_for
from scripts.v31.native_report import fingerprint
from scripts.v31.replay_receiver import receipts

CONTRASTS = (
    ("H", "S2"),
    ("H", "O2"),
    ("H", "full"),
    ("S2", "O2"),
    ("S2", "full"),
    ("full", "O2"),
    ("original_S2", "fixed_S2"),
    ("original_O2", "fixed_O2"),
    ("fixed_S2", "fixed_O2"),
    ("fixed_S2", "S2"),
    ("fixed_O2", "O2"),
    ("fixed_S2", "full"),
    ("original_S2", "S2"),
    ("original_O2", "O2"),
    ("original_S2", "full"),
)


def outcomes(folder, table, arm):
    treatment = key(table, arm)
    filename = treatment + ".json"
    raw = json.loads((folder / "scored" / filename).read_text())
    unscored = json.loads((folder / "unscored" / filename).read_text())
    verify_seal(raw, unscored)
    assert raw["treatment"] == treatment
    assert raw["uid"] == table["uid"] and raw["source"] == table["source"]
    assert raw["lock"] == table["lock"] and raw["mode"] == "global"
    assert raw["arm"] == identity(arm) and raw["offers"] == fingerprint(options(table, arm))
    assert raw["settled"] and not raw["exhausted"] and raw["local_budget"] is None
    return raw


def negative_cases(raw, obs):
    """The trace ran on a different tree. Classify each contradiction by exposure."""
    result = []
    for name in raw["r10"]["after"]["false_silences"]:
        incoming = {a for a, b in obs if b == name}
        outgoing = {b for a, b in obs if a == name}
        inside = sum(not is_test(a) for a in incoming)
        assert incoming or outgoing
        result.append(
            dict(
                symbol=name,
                test_module=is_test(name),
                incoming_retained=inside,
                incoming_test=len(incoming) - inside,
                outgoing_production=sum(not is_test(b) for b in outgoing),
                outgoing_test=sum(is_test(b) for b in outgoing),
            )
        )
    return result


def manifest(raw, obs):
    return dict(
        published=raw["published"],
        emissions=receipts(raw),
        seal=raw.get("unscored_hash"),
        offers=raw["offers"],
        guard=raw["intervention"],
        negatives=negative_cases(raw, obs),
    )


def one_project(directory, uid):
    folder = directory / "isolated" / str(uid)
    plan = json.loads((folder / "treatments.json").read_text())
    table = plan["choices"]
    lock = json.loads((folder / "lock.json").read_text())
    assert table["uid"] == lock["uid"] == uid
    assert fingerprint(lock) == table["lock"] and table["source"] == lock["inventory"]["source"]
    assert plan["design"] == {a: key(table, a) for a in BASE}
    trials = {a: outcomes(folder, table, a) for a in BASE}
    for a in ("S2", "O2"):
        _, trials["original_" + a] = publication(directory / "anchor-guard", "global", a, uid)
    obs, _ = truth_for(uid)
    effects = {}
    for first, last in CONTRASTS:
        effects[first + "." + last] = record_pair((trials[first], trials[last]), obs)
    inputs = {k: v for k, v in lock.items() if k != "offers"}
    return dict(
        plan=plan,
        inputs=inputs,
        effects=effects,
        reports={k: manifest(r, obs) for k, r in trials.items()},
    )


def gather(directory):
    data = {}
    for uid in DEV:
        data[str(uid)] = one_project(directory, uid)
        print(NAMES[uid], "test module isolation checked", flush=True)
    return data
