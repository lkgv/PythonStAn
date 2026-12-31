"""Post hoc global control. Fix the source policy and optionally the entire fallback menu.

No benchmark names or observations participate in seeding. Historical fallbacks still
have to clear the current anchor, format, symbol and native admission checks.
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace

from scripts.v3.arms import configuration
from scripts.v31.fp_directory import MASK, WORK
from scripts.v31.input_audit import require_tree
from scripts.v31.native import DEV, solve, write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.replay_receiver import build

from pythonstan.tcb_core.options import FixpointPlan


def menu(rows):
    return {(q, line, s): t for q, line, s, _, t, accepted, *tag in rows if accepted and not tag}


def historical(uid, tag):
    # Input-only source choices, kept separate from all score and observation data.
    record = WORK / tag / "O2" / f"{uid}.json"
    locked = PUB / "fallback_requests.json"
    if record.is_file():
        selected = menu(json.loads(record.read_text())["accepted"])
        if locked.is_file():
            assert selected == menu(json.loads(locked.read_text())[str(uid)][tag])
        return selected
    return menu(json.loads(locked.read_text())[str(uid)][tag])


def _make_seed(uid, path, mode):
    seed = build(uid, path, "O2", "coarse")
    if mode.endswith("_ready"):
        seed.skip_unbound = True
    elif mode in {"shared_added", "split_added", "split_removed", "split_first", "split_second"}:
        old, last = historical(uid, "native-b"), historical(uid, "p57")
        # Controlled post hoc interventions, independent of hit labels.
        missing = sorted(k for k in old if k not in last and "." not in old[k].split(":")[-1])
        overlap = dict(old.items() & last.items())
        interventions = {
            "split_added": missing, "shared_added": missing, "split_removed": [],
            "split_first": missing[:len(missing) // 2],
            "split_second": missing[len(missing) // 2:],
        }
        seed.choices = {**overlap, **{k: old[k] for k in interventions[mode]}}
        seed.fallback = False
    elif "_" in mode:
        prior = "native-b" if mode.endswith("old") else "p57"
        seed.choices = historical(uid, prior)
        seed.fallback = False
    return seed


def test(uid, mode, *, destination="frame-controls"):
    if uid not in DEV or mode not in (
        "shared",
        "split",
        "shared_old",
        "split_old",
        "split_last",
        "shared_last",
        "split_ready",
        "shared_ready",
        "split_added",
        "shared_added",
        "split_removed",
        "split_first",
        "split_second",
    ):
        raise ValueError("Outside this control")
    path = MASK / str(uid)
    require_tree(uid, path)
    seed = _make_seed(uid, path, mode)
    cfg = configuration("H", 200)
    cfg = replace(
        cfg,
        enable_local_refine=False,
        enable_smt=False,
        enable_backfill=False,
        max_refinement_queries=0,
        pointer=replace(
            cfg.pointer, fixpoint=FixpointPlan(split_provenance=mode.startswith("split"))
        ),
    )
    raw, out, _, _ = solve(path, mode, (seed, None, None), cfg)
    assert raw["settled"] and not raw["exhausted"]
    fallbacks = menu(seed.decisions)
    if seed.choices is not None:
        assert fallbacks.items() <= seed.choices.items()
    raw.update(
        uid=uid,
        arm=mode,
        accepted=seed.decisions,
        stats=dict(seed.stats),
        frames=out.pt_solver._frames.stats(),
        proposals=fingerprint(
            sorted((q, line, s, t) for q, line, s, _, t, a, *_tag in seed.decisions if a)
        ),
        unplaced=len(seed.choices.keys() - fallbacks.keys()) if seed.choices is not None else 0,
    )
    write(WORK / f"{destination}/{mode}/{uid}.json", raw)
    print(
        uid,
        mode,
        len(seed.decisions),
        raw["unplaced"],
        len(raw["edges"]),
        raw["proposals"][:14],
        flush=True,
    )


if __name__ == "__main__":
    for mode in sys.argv[2:]:
        test(int(sys.argv[1]), mode)
