"""Recompute whole-graph results and paired policy checks from portable case evidence."""
from __future__ import annotations

import json
import sys

from scripts.v31.fp_domain import digest
from scripts.v31.fp_micro_interventions import MAIN, REPAIRED, ROOT
from scripts.v31.fp_micro_scores import RESULT
from scripts.v31.native import write

RECIPES = ("corrected", "both")
VIEWS = ("native", "raw", "exact", "joint", "entry", "events", "bodies")
TARGET = ("tp", "fp", "fn", "decoy_fp", "wild_caller_fp")
POLICY = ("source", "roles", "selection", "queries")
TYPES = ("sites", "covered", "closed", "violations", "checked_exits", "dead_exits")
NEG = ("targets", "checked", "observed", "unknown", "negatives", "false_silences",
       "decoys", "checked_decoys", "retained_decoys")


def pairs(v):
    return {tuple(e) for e in v}


def recover(view, truth):
    absent, extra = pairs(view["missing"]), pairs(view["extra"])
    assert absent <= truth and extra.isdisjoint(truth)
    values = (len(truth - absent), len(extra), len(absent))
    assert values == tuple(view["whole_" + k] for k in TARGET[:3])
    return sorted((truth - absent) | extra)


def compact(value, truth):
    graphs = {k: recover(value["views"][k], truth) for k in VIEWS}
    targets = {k: tuple(value["views"][k][q] for q in TARGET) for k in VIEWS}
    policy, negative = value["policy"], value["negative"]
    assert not negative["missing"] and not negative["conflicts"]
    meta = value["domain"]
    assert policy["before"] == digest(meta["before"])
    assert policy["source"] == value["source"]
    assert not value["timing"]["exhausted"]
    return dict(
        graph=graphs, task=targets, policy=policy, raw=value["raw"], published=value["publication"],
        changes=value["changes"], calibrated=digest([value["operator"], value["received"]]),
        evidence=digest([value["types_hash"], value["reach_hash"], value["proof"]]),
        types=tuple(value["types"][k] for k in TYPES), time=value["timing"],
        negative=tuple(negative[k] for k in NEG), false=negative["failures"],
        count=value["count"], attempted=value["proposed"], removed=value["removed"],
        states=meta["final"], merged=meta["merged"], linked=value["linked"], rules=value["targets"],
    )


def build(original, recipe, folder="body"):
    result = []
    for prior in original:
        row = json.loads((ROOT / recipe / folder / (prior["uid"] + ".json")).read_text())
        assert row["recipe"] == recipe and row["uid"] == prior["uid"]
        gold = pairs(row["truth"])
        groups = {g: {a: compact(v, gold) for a, v in row[g].items()} for g in ("arms", "display")}
        result.append(dict(uid=row["uid"], category=row["category"], tier=prior["tier"],
                           truth=row["truth"], source=row["source"], query=row["query"], **groups))
    return result


def match(row, a, ctrl):
    for k in ("policy", "calibrated", "count", "attempted"):
        assert row[a][k] == row[ctrl][k], (a, k)
    assert not row[a]["merged"] and row[ctrl]["merged"]


def check_graph(case, state):
    graph = {k: pairs(v) for k, v in state["graph"].items()}
    assert set(graph) == set(VIEWS) == set(state["task"])
    assert graph["joint"] <= graph["exact"] <= graph["native"]
    assert graph["joint"] <= graph["raw"]
    assert graph["entry"] <= graph["events"]
    assert state["policy"]["source"] == case["source"]
    assert len(state["false"]) == state["negative"][NEG.index("false_silences")]
    assert not state["time"]["exhausted"]
    assert state["attempted"] >= state["count"]
    if state["merged"]:
        assert not state["states"]["heuristic"] and not state["states"]["unresolved"]
    for k in graph:
        assert len(graph[k]) == len(state["graph"][k])
        assert all(t >= 0 for t in state["task"][k])


def check_plans(cell, prior, variants):
    assert set(cell["arms"]) == set(variants)
    for arm in variants:
        state = cell["arms"][arm]
        for k in POLICY:
            assert state["policy"][k] == prior["arms"][arm]["work"]["pair"][k]
        check_graph(cell, state)
    for arm, state in cell["display"].items():
        for k in ("source", "roles", "queries"):
            assert state["policy"][k] == cell["arms"][arm]["policy"][k]
        check_graph(cell, state)
    if variants != MAIN:
        return
    match(cell["arms"], "P0", "C0")
    match(cell["arms"], "L", "CL")
    if cell["display"]:
        match(cell["display"], "L", "CL")
        tags = {r["policy"]["selection"] for r in cell["display"].values()}
        assert len(tags) == 1


def verify(original, panel, variants=MAIN):
    assert len(panel) == len(original) == 160
    assert len({k["uid"] for k in panel}) == 160
    assert sum(len(k["truth"]) for k in panel) == 504
    assert sum(bool(k["display"]) for k in panel) == 14
    for old, r in zip(original, panel, strict=True):
        assert all(old[k] == r[k] for k in ("uid", "tier", "category"))
        assert old["reference"] == len(pairs(r["truth"]))
        assert bool(r["display"]) == ("signature" in old["arms"])
        if r["display"]:
            assert set(r["display"]) == set(variants) & set(REPAIRED)
        check_plans(r, old, variants)
    return panel


def table(recipe, record=False):
    old = json.loads(RESULT.read_text())
    path = RESULT.with_name(f"body_{recipe}.json")
    data = build(old, recipe) if record else json.loads(path.read_text())
    verify(old, data)
    if record:
        write(path, data)
    print(recipe, len(data), digest(data))
    return data


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build", "both"], ["--build", "corrected"]):
        raise SystemExit("Use --build and one recipe only when rebuilding from private receipts")
    if sys.argv[1:]:
        table(sys.argv[2], True)
    else:
        for variant in RECIPES:
            table(variant)
