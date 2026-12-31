"""Account for the complete factorial before interpreting observed differences."""

from __future__ import annotations

import json

from scripts.v31.anchor_measure import record_pair
from scripts.v31.complete_effect import describe_library, read_trial, site_counts
from scripts.v31.complete_trial import ARMS
from scripts.v31.indirect import VIEWS
from scripts.v31.isolate_decisions import options
from scripts.v31.isolate_measure import manifest
from scripts.v31.isolate_receipts import guard
from scripts.v31.native import DEV, NAMES, canonical, truth_for
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.supplement_grid import blends, groups, schedule


def verified_entry(raw, target, ident, lookup):
    check = raw["intervention"]["items"][ident]
    assert target and check["offered"] and check["reason"] == "open"
    stmt, slot = check["stmt"], check["slot"]
    (ticket,) = [r for r in raw["accepted"] if r[2:4] == [stmt, slot]]
    assert ticket[5:] == [True, "source"] and canonical(ticket[4]) == target
    (ev,) = [r for r in raw["receiver"]["items"] if r["stmt"] == stmt]
    assert ev["callee"] == target and ev["scope"] == lookup[ident]["scope"]
    assert ev["line"] == lookup[ident]["line"]
    return dict(key=ident, stmt=stmt, slot=slot, **{k: v for k, v in ev.items() if k != "stmt"})


def intervention(raw, table, arm, parts):
    lookup = {x["key"]: x for x in table["offers"]}
    field = "static" if arm == "S2" else "model"
    items = []
    for group in parts:
        (ident,) = group
        target = lookup[ident][field]
        items.append(verified_entry(raw, target, ident, lookup))
    assert len({e["slot"] for e in items}) == len(parts)
    return items


def record(root, row, table, parts, controls, obs):
    arm, mask = row["arm"], row["mask"]
    choices = blends(table, arm, parts, mask)
    before = controls[arm]
    raw = before if row["reuse"] else read_trial(root / mask, choices, arm)
    assert raw["treatment"] == row["identity"]
    info = manifest(raw, obs)
    guard(arm, info, options(choices, arm))
    # The full guard inventory is unchanged up to the presence of the offer.
    intrinsic = {
        k: {c: v for c, v in r.items() if c != "offered"} for k, r in info["guard"]["items"].items()
    }
    baseline = {
        k: {c: v for c, v in r.items() if c != "offered"}
        for k, r in before["intervention"]["items"].items()
    }
    assert intrinsic == baseline
    assert info["guard"]["initial"] == before["intervention"]["initial"]
    info["guard"] = fingerprint(info["guard"])
    return dict(
        report=info,
        effect=record_pair((before, raw), obs),
        entries=intervention(raw, choices, arm, parts) if table["uid"] == 41 else [],
        sites={v: site_counts(raw, v, obs) for v in VIEWS},
        library=describe_library(raw, obs),
    )


def project(directory, uid, planned):
    source = directory / "complete" / "treatments" / str(uid)
    table = json.loads((source / "conditions.json").read_text())["choices"]
    controls = {a: read_trial(source, table, a) for a in ARMS}
    path = directory / "complete" / "grid" / str(uid)
    lock = json.loads((path / "grid.json").read_text())
    parts = groups(uid, table, planned)
    expected = dict(
        uid=uid, conditions=fingerprint(table), parts=parts, jobs=schedule(table, parts)
    )
    assert lock == expected
    obs, _ = truth_for(uid)
    rows = {
        q["arm"] + "." + q["mask"]: record(path, q, table, parts, controls, obs)
        for q in lock["jobs"]
    }
    return dict(lock=lock, rows=rows)


def gather(directory):
    table = json.loads((PUB / "complete_schedule.json").read_text())["projects"]
    panels = {}
    for uid in DEV:
        panels[str(uid)] = project(directory, uid, table[str(uid)])
        print(NAMES[uid], len(panels[str(uid)]["rows"]), "extension cells", flush=True)
    return panels
