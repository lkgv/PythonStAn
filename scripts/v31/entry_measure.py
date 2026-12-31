"""Evaluate entry dependence only after sealing the five omission controls."""

from __future__ import annotations

import json

from scripts.v31.anchor_measure import publication, record_pair, verify_seal
from scripts.v31.entry_contrast import MODES, OLD, OTHER, indices_to_skip
from scripts.v31.exchange_measure import proposals
from scripts.v31.matched import LIMIT
from scripts.v31.native import canonical, is_test, pairs, truth_for
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.site_exchange import TASK

CASES = ("prior", "changed", *MODES)
COMPARISONS = (
    ("omit", "prior"),
    ("omit", "changed"),
    ("prior", "changed"),
    ("00", "10"),
    ("00", "01"),
    ("10", "11"),
    ("01", "11"),
    ("00", "11"),
)
PRODUCTION = "furl.furl.furl.remove"


def inputs(control, swap, arm):
    assert swap[3]["position"] == OLD and swap[0]["position"] == OTHER
    if arm == "changed":
        return proposals(control, swap, 3)
    expected = list(control)
    if arm in ("01", "11"):
        expected[OTHER] = swap[3]["added"]
    return expected


def read(base, name):
    relative = f"{name}.json"
    raw = json.loads((base / relative).read_text())
    verify_seal(raw, json.loads((base / "unscored" / relative).read_text()))
    assert (raw["uid"], raw["arm"], raw["mode"]) == (TASK, "O2", "global")
    assert raw["settled"] and not raw["exhausted"] and raw["local_budget"] is None
    return raw


def admission(rows, swap):
    base = rows["prior"]
    treatment = base["accepted"]
    assert len(treatment) == LIMIT
    assert all(x[5] for x in treatment)
    scheduling = set()
    for name, x in rows.items():
        assert x["accepted"] == inputs(treatment, swap, name)
        assert x["offers"] == base["offers"]
        data = dict(x["intervention"])
        if name in MODES:
            t = data.pop("test_entry")
            assert t["skipped"] == sorted(indices_to_skip(name)) and t["mode"] == name
            assert t["limit"] == 158 and t["forwarded"] == 158 - len(t["skipped"])
            assert all(is_test(canonical(treatment[i][0])) for i in t["skipped"])
            scheduling.add(fingerprint((t["plan"], t["qualified"])))
        elif name == "changed":
            assert data.pop("exchange")["index"] == 3
        assert data == base["intervention"]
    assert len(scheduling) == 1
    return scheduling.pop()


def neighbors(rows):
    additions = pairs(rows["changed"]["edges"]) - pairs(rows["prior"]["edges"])
    return sorted(t for src, t in additions if src == PRODUCTION and not is_test(t))


def supported_at(published, targets):
    return [t for t in targets if (PRODUCTION, t) in published]


def inspect(raw, scope, targets):
    edge = raw["edges"]
    output = pairs(edge)
    raw_output = pairs(raw["raw"])
    present = supported_at(output, targets)
    before = supported_at(raw_output, targets)
    calls = [r for r in raw["raw"] if canonical(r[1]) == PRODUCTION and canonical(r[0]) == scope]
    recovered = [r for r in edge if canonical(r[0]) == PRODUCTION and canonical(r[1]) in targets]
    return dict(
        observed_targets=present,
        direct_raw=before,
        invocations=sorted([r[2], r[3]] for r in calls),
        exported=sorted([canonical(r[1]), r[2], r[3]] for r in recovered),
        accepted=fingerprint(raw["accepted"]),
        published=raw["published"],
        seal=raw.get("unscored_hash"),
    )


def gather(base):
    data = json.loads((PUB / "test_proposals.json").read_text())["O2"]
    prior = publication(base / "anchor-guard", "global", "O2", TASK)[1]
    rows = dict(prior=prior, changed=read(base / "site-exchange", "O2/3"))
    rows.update({n: read(base / "cause", n) for n in MODES})
    schedule = admission(rows, data["plan"])
    targets = neighbors(rows)
    caller = canonical(data["plan"][3]["added"][0])
    obs, _ = truth_for(TASK)
    effects = {a + "." + b: record_pair((rows[a], rows[b]), obs) for a, b in COMPARISONS}
    return dict(
        schedule=schedule,
        caller=caller,
        targets=targets,
        calls={n: inspect(x, caller, targets) for n, x in rows.items()},
        effects=effects,
    )
