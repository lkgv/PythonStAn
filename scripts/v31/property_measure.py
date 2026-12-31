"""Join sealed conditional reads to their matched native controls and scoring data."""

from __future__ import annotations

import json

from scripts.v31.complete_effect import read_trial, site_counts
from scripts.v31.indirect import VIEWS
from scripts.v31.intervention import study
from scripts.v31.isolate_measure import outcomes
from scripts.v31.native import DEV, NAMES, canonical, pairs, truth_for
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.property_locations import evidence, prepare
from scripts.v31.property_trial import design
from scripts.v31.replay_receiver import receipts

RULES = ("public", "named")
BASE = ("H", "S2", "O2")


def root_name(uid, arm):
    if uid == 41 and arm != "H":
        return arm + (".0000" if arm == "S2" else ".1111")
    return arm


def select(item, rule):
    if rule not in RULES:
        raise ValueError("Unknown exposure policy")
    return [r for r in item["projections"] if rule == "named" or r["public"]]


def extend(raw, rows):
    """Keep all earlier evidence and only append novel caller, target, line triples."""
    lines = {(canonical(x[0]), canonical(x[1]), x[2]) for x in raw["edges"]}
    added = set()
    for q in rows:
        if q["provenance"] != "HeuristicSeed":
            raise ValueError("A conditional getter cannot establish an exact call")
        key = canonical(q["caller"]), canonical(q["callee"]), q["line"]
        if key not in lines:
            added.add(key)
    extra = [[*t, "HeuristicSeed"] for t in sorted(added)]
    return dict(raw, edges=raw["edges"] + extra)


def check_repeat(raw, item):
    assert fingerprint({k: v for k, v in item.items() if k != "seal"}) == item["seal"]
    assert item["uid"] == raw["uid"] and item["arm"] == raw["arm"]
    assert item["treatment"] == raw["treatment"]
    assert item["signature"] == raw["published"] and item["emissions"] == receipts(raw)


def measurements(raw, rows, obs, coordinates):
    graph = pairs(raw["edges"])
    by_line = {(canonical(t[0]), canonical(t[1]), t[2]) for t in raw["edges"]}
    result = []
    for r in rows:
        pair = canonical(r["caller"]), canonical(r["callee"])
        result.append(
            dict(
                stmt=r["stmt"],
                native_pair=pair in graph,
                native_site=(*pair, r["line"]) in by_line,
                witnessed=pair in obs,
                **evidence(r, *coordinates),
            )
        )
    return result


def record(raw, item, obs, coordinates):
    check_repeat(raw, item)
    witnesses = measurements(raw, item["projections"], obs, coordinates)
    data = {}
    versions = {}
    for policy in RULES:
        current = extend(raw, select(item, policy))
        versions[policy] = current
        data[policy] = dict(
            changes=study(raw, current, obs),
            width={v: site_counts(current, v, obs) for v in VIEWS},
            edge_hash=fingerprint(current["edges"]),
        )
    assert receipts(raw) == item["emissions"]
    initial = {v: site_counts(raw, v, obs) for v in VIEWS}
    return dict(item=item, witnesses=witnesses, policies=data, initial=initial), versions


def prior(base, uid, name, arm, trial):
    if arm == "H":
        folder = base / "isolated" / str(uid)
        original = json.loads((folder / "treatments.json").read_text())
        return outcomes(folder, original["choices"], arm)
    directory = base / "complete"
    if name == root_name(uid, arm):
        return read_trial(directory / "treatments" / str(uid), trial, arm)
    assert uid == 41
    return read_trial(directory / "grid" / "41" / name[3:], trial, arm)


def comparisons(versions, obs):
    return {
        a + "." + b + "." + p: study(versions[a][p], versions[b][p], obs)
        for a, b in (("H", "S2"), ("H", "O2"), ("S2", "O2"))
        for p in RULES
    }


def project(base, uid):
    settings = base / "complete" / "treatments" / str(uid) / "conditions.json"
    table = json.loads(settings.read_text())["choices"]
    plan = json.loads((PUB / "complete_schedule.json").read_text())["projects"][str(uid)]
    obs, _ = truth_for(uid)
    coordinates = prepare(uid, base)
    folder = base / "properties" / str(uid)
    cells, versions = {}, {}
    for name, arm, spec in design(table, plan):
        raw = prior(base, uid, name, arm, spec)
        item = json.loads((folder / (name + ".json")).read_text())
        assert item["name"] == name
        cells[name], views = record(raw, item, obs, coordinates)
        if name == root_name(uid, arm):
            versions[arm] = views
    assert set(cells) == {p.stem for p in folder.glob("*.json")}
    assert set(versions) == set(BASE)
    return dict(cells=cells, comparisons=comparisons(versions, obs))


def gather(base):
    result = {}
    for uid in DEV:
        result[str(uid)] = project(base, uid)
        print(NAMES[uid], len(result[str(uid)]["cells"]), "native controls linked", flush=True)
    return result
