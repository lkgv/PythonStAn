"""Measure solver outcomes and direct-pair recovery under reordered fallback.

Only finished, sealed publications can enter this module. We never use the
labels to choose a window, form a distinct pair, or influence verification.
"""

from __future__ import annotations

import json

from scripts.v31 import anchor_measure as anchor
from scripts.v31.anchor_trial import GLOBAL, signature
from scripts.v31.breadth_trial import GUARDS
from scripts.v31.indirect import VIEWS
from scripts.v31.intervention import study
from scripts.v31.native import DEV, NAMES, canonical, pairs, truth_for
from scripts.v31.native_report import fingerprint, valid
from scripts.v31.replay_receiver import DECISIONS


def revised(root, uid, arm, rule, reference):
    path = f"{rule}/{arm}/{uid}.json"
    row = json.loads((root / path).read_text())
    before = json.loads((root / "unscored" / path).read_text())
    assert signature(before) == before["published"] == row["published"] == signature(row)
    assert all(row[k] == v for k, v in before.items())
    assert "r10" not in before and "inclusion" not in before
    assert row["arm"] == arm and row["uid"] == uid and row["mode"] == "global"
    assert row["settled"] and not row["exhausted"] and row["local_budget"] is None
    effect = dict(row["intervention"])
    effect.pop("breadth")
    assert effect == reference.get("intervention", {})
    assert row["offers"] == fingerprint(json.loads(DECISIONS.read_text())[str(uid)])
    assert proposals(row) == proposals(reference)
    return row


def proposals(row):
    return [r for r in row["accepted"] if r[6:] == ["source"]]


def fallback(row):
    return [r for r in row["accepted"] if r[5] and r[6:] == []]


def breadth(row, obs):
    rest = fallback(row)
    labels = {(canonical(r[0]), canonical(r[4])) for r in rest}
    return dict(
        distinct=len({(r[0], r[4]) for r in rest}),
        normalized=len(labels),
        proposed_matches=len(labels & obs),
        published_matches=len(labels & obs & pairs(row["edges"])),
        rejected=row["seeds"].get("rejected", 0),
        routed=row["seeds"].get("routed", 0),
    )


def inventory(before, after, obs):
    audit = after["intervention"]["breadth"]
    return dict(
        pre=audit,
        old=breadth(before, obs),
        new=breadth(after, obs),
        offers=[fingerprint(proposals(r)) for r in (before, after)],
    )


def recovered(base, guard, spread, combined):
    """Track retained support, separating rescues without the new guard."""
    lost = base - guard
    added = guard - base
    return dict(
        **({"also_missing_at_reordered_line": len(lost - spread)} if spread is not None else {}),
        lost=len(lost),
        restored=len(lost & combined),
        absent=len(lost - combined),
        new=len(added),
        retained=len(added & combined),
        sacrificed=len(added - combined),
        collateral=len((base & guard) - combined),
        additional=len(combined - (base | guard)),
        combined_new=len(combined - base),
        combined_missing=len(base - combined),
        changed_digest=fingerprint(
            [
                sorted(lost & combined),
                sorted(added - combined),
                sorted((base & guard) - combined),
                sorted(combined - (base | guard)),
            ]
        ),
    )


def impact(grid, obs, view):
    groups = [pairs(r["edges"]) for r in grid]
    scope = {pair for pair in obs if valid(view, pair)}
    return recovered(*(s & scope for s in groups))


def measure_arm(root, uid, arm, obs):
    line, guard = anchor.publication(root / "anchor-guard", "global", arm, uid)
    old = {"line": line, "anchor": guard}
    new = {k: revised(root / "breadth", uid, arm, k, old[k]) for k in GUARDS}
    checks = {r: anchor.record_pair((old[r], new[r]), obs) for r in GUARDS}
    stats = {r: inventory(old[r], new[r], obs) for r in GUARDS}
    for k in GUARDS:
        assert anchor.sources(old[k]) == anchor.sources(new[k])
    grid = line, guard, new["line"], new["anchor"]
    details = dict(
        order=checks,
        counts=stats,
        both=anchor.record_pair((line, new["anchor"]), obs),
        switch=study(new["line"], new["anchor"], obs),
        recovered={v: impact(grid, obs, v) for v in VIEWS},
    )
    return details, new


def gather(directory):
    data = {}
    for uid in DEV:
        obs, _ = truth_for(uid)
        results = {a: measure_arm(directory, uid, a, obs) for a in GLOBAL}
        changes = {r: study(results["S2"][1][r], results["O2"][1][r], obs) for r in GUARDS}
        data[str(uid)] = dict(
            project=NAMES[uid], arms={a: d[0] for a, d in results.items()}, contrasts=changes
        )
        print(NAMES[uid], "verified both source guards and both orders", flush=True)
    return data
