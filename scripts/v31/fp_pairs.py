"""Check measured pairing and treatment fidelity before joining to labels."""
from __future__ import annotations

import json
from pathlib import Path

from scripts.v31.fp_domain import compare, digest
from scripts.v31.fp_matrix import BUDGET, COLLAPSED, LIMIT, MAIN, SENSITIVITY


def check(row):
    arm = row["arm"]
    exp = row["domain"]
    assert exp["merged"] == (arm in COLLAPSED)
    assert exp["merged"] != row["verify_negatives"]
    assert row["settled"] and not row["exhausted"]
    cap = row.get("refinement_cap", LIMIT)
    assert cap == row.get("k", LIMIT)
    assert row["max_queries"] == (0 if arm == "B" else cap)
    budget = row["local_budget"]
    if budget:
        assert budget["scheduled"] == budget["visited"] + budget["deferred"] <= cap
        assert len(budget["deferred_stmt"]) == budget["deferred"]
        assert budget["cpu_limit_ms"] == BUDGET and arm != "B"
    if arm in ("B", "U"):
        assert not row["accepted"] and not exp["attempts"] and not row["advisor"]
        assert not row["dispatch"]["owned"]
        return
    assert row["stage_one"] and row["split"] == (arm != "shared")
    assert digest(row["selection"]) == row["selection_sha256"]
    assert digest(row["queries"]) == row["queries_sha256"]
    assert exp["attempts"] == len(row["attempts"]) <= LIMIT
    assert exp["inserted"] == len(row["admissions"]) <= exp["attempts"]
    assert exp["support"] == digest(row["admissions"])
    assert exp["incoming"] == digest(row["attempts"])
    if exp["merged"]:
        assert not any(exp["final"][k] for k in ("heuristic", "unresolved", "speculative"))


def match(left, right):
    compare(left, right)
    for k in ("uid", "source_sha256", "received", "accepted", "admissions", "attempts",
              "selection", "queries", "changed", "native_roles", "ballots", "stage_one", "split"):
        assert left[k] == right[k], (left["uid"], left["arm"], k)


def fidelity(p):
    assert len({r["source_sha256"] for r in p.values()}) == 1
    for arm, row in p.items():
        assert row["arm"] == arm
        check(row)
    for ctrl, collapsed in (("P0", "C0"), ("L", "CL")):
        if {ctrl, collapsed} <= p.keys():
            match(p[ctrl], p[collapsed])
    if not set(MAIN) <= p.keys():
        return
    # Compare plans here. Re-routing can still alter the downstream eligible anchors.
    check_plans(p)


def check_plans(p):
    for arm in p.keys() - {"B", "U"}:
        a = "P0" if arm in ("P0", "C0", "-A", "first") else "L"
        v = "P0" if arm in ("P0", "C0", "-V", "first") else "L"
        o = "P0" if arm in ("P0", "C0", "-O") else "L"
        for k, ref in (("roles", a), ("selection", o), ("queries", v)):
            if k == "selection" and arm in ("first", "refill"):
                continue
            assert p[arm][k + "_sha256"] == p[ref][k + "_sha256"], (arm, ref, k)


def read(folder: Path, uid, arms=MAIN):
    rows = {}
    for arm in arms:
        assert arm in MAIN + SENSITIVITY
        row = json.loads((folder / arm / f"{uid}.json").read_text())
        assert row["uid"] == uid
        rows[arm] = row
    fidelity(rows)
    return rows
