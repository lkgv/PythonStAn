"""Compare a native anchor check with the original source shield, off the main solver."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from scripts.v31 import matched, native
from scripts.v31.anchor_guard import configure
from scripts.v31.matched_eval import _verified_publication
from scripts.v31.native import DEV, NAMES, audit, solve, write
from scripts.v31.native_report import fingerprint
from scripts.v31.reach import audited
from scripts.v31.receiver_trials import evidence
from scripts.v31.replay_receiver import DECISIONS, receipts

from pythonstan.clients_and_eval.three_valued_reachability_client import (
    discover_unified_entry_roots,
)
from pythonstan.tcb_core import orchestrator as core

GLOBAL = ("S2", "O2")
LOCAL = ("S2", "O2", "AS2", "AO2")


def plain(uid, root, arm, plan):
    cfg, _, adapter, rule = matched.adapters(uid, root, arm, plan)
    cfg = replace(
        cfg,
        enable_local_refine=False,
        enable_smt=False,
        enable_backfill=False,
        max_refinement_queries=0,
    )
    raw, out, _, _ = solve(root, arm, (adapter, None, None), cfg)
    raw.update(
        uid=uid,
        arm=arm,
        receiver=evidence(out, adapter, rule),
        accepted=adapter.decisions,
        seeds=dict(adapter.stats),
        local_budget=None,
    )
    return raw, out


def execute(root, uid, arm, mode):
    roles = matched.prepare(uid, root)
    original = json.loads(DECISIONS.read_text())[str(uid)]
    advisor = configure(root, arm.removeprefix("A"), "coarse", original)
    collect = core.routing.collect_prioritized_seed_sites

    def build(u, folder, selection, rule):
        assert (
            u == uid and folder == root and selection == arm.removeprefix("A") and rule == "coarse"
        )
        return advisor

    engine = plain if mode == "global" else matched.calculate
    with (
        patch.object(matched, "build", build),
        patch.object(core.routing, "collect_prioritized_seed_sites", advisor.inspect(collect)),
    ):
        raw, out = engine(uid, root, arm, roles)
    if mode == "local":
        matched.check(raw)
    raw.update(intervention=advisor.report(), mode=mode, offers=fingerprint(original))
    assert raw["settled"] and not raw["exhausted"]
    return raw, out


def signature(raw):
    return fingerprint(
        dict(
            receipts=receipts(raw),
            intervention=raw["intervention"],
            offers=raw["offers"],
            arm=raw["arm"],
            mode=raw["mode"],
            seeds=raw["seeds"],
            activation=raw["activation"],
        )
    )


def score(raw, out, root):
    edges, records = _verified_publication(out, raw)
    roots = discover_unified_entry_roots(out)
    with patch.object(native, "ROOT", root):
        observed, truth = native.truth_for(raw["uid"])
    audit(raw, out, edges, records, truth, NAMES[raw["uid"]], None, None, None)
    raw["r10"] = audited(out, edges, roots, {q for pair in observed for q in pair})
    assert signature(raw) == raw["published"]


def trial(base, dest, root, uid, arm, mode):
    assert uid in DEV and mode in ("global", "local")
    assert arm in (LOCAL if mode == "local" else GLOBAL)
    target = dest / mode / arm / f"{uid}.json"
    if target.exists():
        raise FileExistsError(target)
    raw, out = execute(base / str(uid), uid, arm, mode)
    raw["published"] = signature(raw)
    write(dest / "unscored" / mode / arm / f"{uid}.json", raw)
    score(raw, out, root)
    write(target, raw)
    checked = raw["inclusion"]
    blocked = raw["intervention"]["items"]
    print(
        mode,
        uid,
        arm,
        len(blocked),
        sum(x["reason"] == "open" for x in blocked.values()),
        len(raw["edges"]),
        len(raw["r10"]["after"]["false_silences"]),
        checked["normal_exit_dead_violations"],
        checked["certified_closed_violations"],
        flush=True,
    )


if __name__ == "__main__":
    if not __debug__ or os.environ.get("PYTHONHASHSEED") != "0" or len(sys.argv) < 7:
        raise SystemExit(
            "Use hash seed 0, masked sources, destination, scoring folder, mode, arm and IDs"
        )
    for project in map(int, sys.argv[6:]):
        trial(*map(Path, sys.argv[1:4]), project, sys.argv[5], sys.argv[4])
