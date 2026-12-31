"""After publication compare both directions of a one-query exchange in Arrow."""

from __future__ import annotations

import json

from scripts.v31 import swap_types
from scripts.v31.furl_effect import safety
from scripts.v31.intervention import diff, study
from scripts.v31.matched import LIMIT, digests
from scripts.v31.matched_eval import compare
from scripts.v31.native import pairs, truth_for
from scripts.v31.native_report import PUB, exact, fingerprint, valid
from scripts.v31.queue_attribution import layers
from scripts.v31.queue_cost import read, record
from scripts.v31.queue_effect import TREATMENTS, UID
from scripts.v31.queue_swap import choose, exchange

ARMS = ("H", "AO2")
EXTRA = ("H_swap", "H_drop", "AO2_swap", "AO2_drop", "AO2_repeat")
COMPARISONS = (
    ("H", "H_swap"),
    ("H_drop", "H"),
    ("H_drop", "H_swap"),
    ("AO2", "AO2_swap"),
    ("AO2_drop", "AO2"),
    ("AO2_drop", "AO2_swap"),
    ("H", "AO2_swap"),
    ("AO2_swap", "AO2_hmenu"),
    ("AO2_swap", "AO2_repeat"),
    ("AO2_hmenu", "AO2_repeat"),
)


def original(root, prior):
    data = {}
    for name in TREATMENTS:
        folder = root / name
        raw = read(folder, "output")
        assert digests(raw) == prior["counterfactual"][name]["snapshots"]
        data[name] = raw
    return data


def read_variant(root, name, h, a, prior):
    folder = root / name
    arm, kind = name.split("_")
    raw = read(folder, "output")
    incoming = read(folder, "schedule")
    assert raw["arm"] == arm and raw["uid"] == UID
    global_only, reference = layers(UID, arm)
    expected = LIMIT - int(kind == "drop")
    event = record(folder, incoming, raw, reference, global_only, expected)
    source = prior["counterfactual"][arm]
    assert event["before"] == source["before"]
    assert event["natural"] == source["natural"]
    assert event["snapshots"]["accepted"] == source["snapshots"]["accepted"]
    if kind == "repeat":
        assert arm == "AO2" and incoming["selected"] == h
    else:
        candidates, i, t = choose(h, a, arm)
        assert incoming["natural"] == candidates
        assert incoming["selected"] == exchange(candidates, i, t, kind == "drop")
    return raw, event


def tracked(outputs, obs):
    emitted = {k: pairs(r["edges"]) & obs for k, r in outputs.items()}
    changed = set.union(*emitted.values()) - set.intersection(*emitted.values())
    certified = {k: exact(r, "All") & obs for k, r in outputs.items()}
    raw = {k: pairs(r["raw"]) for k, r in outputs.items()}
    return [membership(p, emitted, certified, raw) for p in sorted(changed)]


def membership(pair, emitted, certified, raw):
    def values(group):
        return sorted(k for k, s in group.items() if pair in s)

    return dict(
        id=fingerprint(pair),
        production=valid("Production", pair),
        published=values(emitted),
        exact=values(certified),
        raw=values(raw),
    )


def changes(outputs, obs):
    data = {}
    for a, b in COMPARISONS:
        left, right = outputs[a], outputs[b]
        data[a + "." + b] = dict(
            effects=study(left, right, obs),
            type_rows=swap_types.rows(left, right),
            fields=compare(left, right),
            differences={k: diff(left, right, k) for k in ("types", "edges", "raw")},
        )
    return data


def generate(root):
    prior = json.loads((PUB / "arrow_schedule.json").read_text())
    outputs = original(root, prior)
    h, a = (read(root / k, "schedule")["natural"] for k in ARMS)
    records = {}
    for name in EXTRA:
        outputs[name], records[name] = read_variant(root, name, h, a, prior)
    obs, _ = truth_for(UID)
    assert fingerprint(sorted(obs)) == prior["observations"]
    checks = {k: safety(read(root / k, "verdicts"), obs) for k in EXTRA}
    return dict(
        original=fingerprint(prior),
        records=records,
        audits=checks,
        membership=tracked(outputs, obs),
        contrasts=changes(outputs, obs),
    )
