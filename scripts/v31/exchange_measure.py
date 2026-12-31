"""Post-solve effect of replacing one test-side admission at a fixed index in Furl."""

from __future__ import annotations

import json

from scripts.v31.anchor_measure import publication, record_pair
from scripts.v31.anchor_trial import signature
from scripts.v31.breadth_measure import revised
from scripts.v31.indirect import VIEWS
from scripts.v31.matched import LIMIT
from scripts.v31.native import canonical, is_test, pairs, truth_for
from scripts.v31.native_report import fingerprint, valid
from scripts.v31.site_exchange import COUNT, TASK, selection


def swap_plan(before, stable):
    base = before["accepted"]
    new = stable["accepted"]
    assert all(len(items) == LIMIT == len(set(map(tuple, items))) for items in (base, new))
    assert all(r[5] for r in base + new)
    lost = [(i, row) for i, row in enumerate(base) if row not in new]
    incoming = [r for r in new if r not in base]
    result = []
    for (i, old), other in zip(lost, incoming, strict=True):
        assert all(len(t) == 6 and is_test(canonical(t[0])) for t in (old, other))
        result.append(dict(position=i, removed=old, added=other))
    return result


def proposals(base, plan, index):
    expected = list(base)
    for swap in selection(plan, index):
        i = swap["position"]
        assert expected[i] == swap["removed"]
        expected[i] = swap["added"]
    return expected


def validate_raw(raw, before, original, spec, plan, index):
    check = dict(raw["intervention"])
    event = check.pop("exchange")
    assert check == original["intervention"] and event["index"] == index
    assert event["window"] == spec["before"] and event["admissions"] == spec["cap"]
    assert [i + LIMIT - event["admissions"] for i, j in event["plan"]] == [
        p["position"] for p in plan
    ]
    assert event["changes"] == selection(event["plan"], index)
    assert raw["offers"] == original["offers"] and raw["arm"] == original["arm"]
    assert raw["uid"] == TASK and raw["mode"] == "global"
    assert raw["local_budget"] is None and raw["settled"] and not raw["exhausted"]
    assert raw["accepted"] == proposals(original["accepted"], plan, index)
    assert all(raw[k] == v for k, v in before.items())
    assert "r10" not in before and "inclusion" not in before
    assert raw["published"] == signature(raw) == signature(before)
    unscored = dict(before)
    digest = unscored.pop("unscored_hash")
    assert fingerprint(unscored) == digest


def read(folder, arm, index, base, spec, plan):
    name = f"{arm}/{index}.json"
    raw = json.loads((folder / name).read_text())
    before = json.loads((folder / "unscored" / name).read_text())
    validate_raw(raw, before, base, spec, plan, index)
    return raw


def side(raw, observed, view):
    return {p for p in pairs(raw["edges"]) & observed if valid(view, p)}


def shifts(x, y):
    return dict(plus=sorted(map(fingerprint, y - x)), minus=sorted(map(fingerprint, x - y)))


def outcome(before, after, obs):
    changes = record_pair((before, after), obs)
    actions = {v: shifts(side(before, obs, v), side(after, obs, v)) for v in VIEWS}
    return dict(report=changes, delta=actions)


def swapped(runs, arm, n, obs):
    line, base = publication(runs / "anchor-guard", "global", arm, TASK)
    stable = revised(runs / "breadth", TASK, arm, "anchor", base)
    spec = stable["intervention"]["breadth"]
    plan = swap_plan(base, stable)
    assert len(plan) == spec["substitutions"] == n
    trials = {}
    for index in (*range(n), "all"):
        raw = read(runs / "site-exchange", arm, index, base, spec, plan)
        trials[str(index)] = outcome(base, raw, obs)
    assert sorted(raw["accepted"]) == sorted(stable["accepted"])
    target = {
        v: sorted(
            map(fingerprint, (side(line, obs, v) - side(base, obs, v)) & side(stable, obs, v))
        )
        for v in VIEWS
    }
    return dict(
        plan=plan,
        trials=trials,
        restored=target,
        stable=outcome(base, stable, obs),
        reordering=outcome(raw, stable, obs),
    )


def gather(runs):
    obs, _ = truth_for(TASK)
    return {a: swapped(runs, a, n, obs) for a, n in COUNT}
