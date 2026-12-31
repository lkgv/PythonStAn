"""Release all predeclared P0 and L anchor pairs and their fixed input diagnostics.

Each anchor is an unchanged scored row of the registered matrix. Publication of
the full matrix requires byte-equivalent data for every anchor released here.
"""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import sys

from scripts.s3 import claim_summary, seeds
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native import DEV
from scripts.v31.native_report import PUB
from scripts.v31.s3_design import manifest
from scripts.v31.s3_freeze import frozen
from scripts.v31.s3_results import percent, verify_group
from scripts.v31.s3_solve import filename
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_tables import MODES, UIDS, emit

FILE = PUB / "scale3_paired_anchors.json"
PUBLISHED = "e9b4aac8a6b32477d119c704c350f2ae5fcf59dcf157fa493d8e2f8f2762f13a"
POLICIES = ("P0", "L")
PANEL_GROUPS = (("Scale3", PANEL), ("Dev6", DEV), ("Dev9", UIDS))
SCOPES = (("full", "Production"), ("full", "All"), ("library", "Production"))
GRAPH = ("labels", "exported_hits", "exported", "exact_hits", "joint_hits", "linked_hits", "archived",
         "exported_old", "joint_old", "wrong1", "wrong5", "singleton", "closed", "exits", "closed_violations",
         "external", "residual", "dead", "false_silences", "inclusive_false_silence_count",
         "convention_false_silence_count")
MEASURES = ("scheduled", "visited", "deadline", "outside", "admissions", "attempts", "proof_writes")


def narrow(groups):
    chosen = []
    for g in groups:
        by_label = {r["label"]: r for r in g["arms"] if r["k"] == 200 and r["label"] in POLICIES}
        selected = [by_label[k] for k in POLICIES]
        chosen.append(dict(uid=g["uid"], mode=g["mode"], arms=selected))
    return chosen


def materialize(base):
    groups = []
    for uid in UIDS:
        for mode in MODES:
            items = [json.loads(filename(base, "s2r_proof", mode, uid, a, 200).read_bytes()) for a in POLICIES]
            groups.append(dict(uid=uid, mode=mode, arms=items))
    return groups


def mandatory_arms():
    return {tuple(x) for x in manifest().values() if x[2] in POLICIES and x[3] == 200}


def paired_flags(a, b):
    assert a["views"].keys() == b["views"].keys()
    for view, first in a["views"].items():
        second = b["views"][view]
        assert first["flags"] == second["flags"] and first["resolved"] == second["resolved"]


def verify(groups):
    mandatory = mandatory_arms()
    selected = set()
    receipts = set()
    assert [(g["uid"], g["mode"]) for g in groups] == [(u, m) for u in UIDS for m in MODES]
    for g in groups:
        assert tuple(r["label"] for r in g["arms"]) == POLICIES
        verify_group(g)
        paired_flags(*g["arms"])
        for r in g["arms"]:
            assert r["execution"]["split"] and r["execution"]["stage_one"]
            assert r["k"] == 200 and not r["execution"]["scan"]
            receipts.add(r["receipt"])
            selected.add((r["uid"], r["mode"], r["label"], r["k"]))
    assert selected == mandatory and len(receipts) == len(selected) == 36
    assert digest(groups) == PUBLISHED


def compare_complete(groups):
    registered = json.loads(FILE.read_bytes())
    verify(registered)
    assert narrow(groups) == registered
    print("All 36 published anchors agree with the entire matrix", digest(registered), flush=True)


def core(arm, view):
    x = arm["views"][view]["values"]
    data = {k: x[k] for k in GRAPH}
    for k in MEASURES:
        data[k] = arm["measures"][k]
    data["solver_ns"] = round(arm["measures"]["solver"]*10**9)
    data["treatment_ns"] = round(arm["measures"]["total"]*10**9)
    return data


def effect(a, b, view):
    before = a["views"][view]
    after = b["views"][view]
    delta = {}
    for k in ("exported", "exact", "joint", "linked"):
        left, right = set(before["hits"][k]), set(after["hits"][k])
        delta[k+"_gained"] = len(right-left)
        delta[k+"_lost"] = len(left-right)
    new = set(after["hits"]["joint"]) - set(before["hits"]["joint"])
    delta["new_joint_linked"] = len(new & set(after["hits"]["linked"]))
    return delta


def scores(d):
    return dict(recall=percent(d["exported_hits"], d["labels"]), share=percent(d["exported_hits"], d["exported"]),
                historic_recall=percent(d["exported_old"], d["archived"]), solver_cpu=d["solver_ns"]/1e9,
                treatment_cpu=d["treatment_ns"]/1e9)


def pooled(groups):
    cohorts = tuple((str(u), (u,)) for u in UIDS) + PANEL_GROUPS
    for m, v in SCOPES:
        for name, ids in cohorts:
            pairs = [g["arms"] for g in groups if g["mode"] == m and g["uid"] in ids]
            assert len(pairs) == len(ids)
            row = combine(pairs, v)
            yield dict(panel=name, mode=m, view=v, n=len(ids), **row)


def combine(pairs, view):
    left, right, deltas = Counter(), Counter(), Counter()
    for a, b in pairs:
        left.update(core(a, view))
        right.update(core(b, view))
        deltas.update(effect(a, b, view))
    assert left["labels"] == right["labels"] and left["archived"] == right["archived"]
    for k in ("exported", "exact", "joint", "linked"):
        assert left[k+"_hits"] + deltas[k+"_gained"] == right[k+"_hits"] + deltas[k+"_lost"]
    counts = {"P0_"+k: n for k, n in dict(left, **scores(left)).items()}
    counts.update({"L_"+k: n for k, n in dict(right, **scores(right)).items()})
    return dict(**counts, **deltas, source=digest([[a["receipt"], b["receipt"]] for a, b in pairs]))


def release(args):
    frozen()
    if args:
        use(FILE, materialize(args[0]))
    groups = json.loads(FILE.read_bytes())
    verify(groups)
    print("Sealed P0 and L treatments", len(groups)*2, digest(groups), flush=True)
    emit("anchor_results", pooled(groups), bool(args))
    emit("selection", seeds.aggregate(seeds.load(*args[:1])), bool(args))
    claim_summary.release(groups, args)


if __name__ == "__main__":
    if not __debug__ or (sys.argv[1:] and (len(sys.argv) != 4 or sys.argv[1] != "--build")):
        raise SystemExit("Use --build PRIVATE_DIRECTORY TYPE_DIRECTORY or no arguments")
    release(tuple(map(Path, sys.argv[2:])))
