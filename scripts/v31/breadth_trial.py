"""Counterfactual global trials of distinct-pair fallback under both source guards."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

from scripts.v31 import anchor_trial, matched
from scripts.v31.fallback_breadth import Adjust
from scripts.v31.native import DEV, write
from scripts.v31.native_report import fingerprint
from scripts.v31.replay_receiver import DECISIONS

from pythonstan.untrusted_llm import routed_seed as router

GUARDS = ("anchor", "line")


def assess(root, uid, arm, rule):
    if rule == "anchor":
        return anchor_trial.execute(root, uid, arm, "global")
    if rule != "line":
        raise ValueError(rule)
    raw, out = anchor_trial.plain(uid, root, arm, matched.prepare(uid, root))
    raw.update(
        intervention={},
        mode="global",
        offers=fingerprint(json.loads(DECISIONS.read_text())[str(uid)]),
    )
    return raw, out


def case(base, dest, scoring, uid, arm, rule):
    assert arm in anchor_trial.GLOBAL and uid in DEV and rule in GUARDS
    relative = Path(rule) / arm / f"{uid}.json"
    if (dest / relative).exists():
        raise FileExistsError(relative)
    adjust = Adjust(matched.LIMIT)
    original = router.RoutedSeed.propose_verified_seeds
    with patch.object(router.RoutedSeed, "propose_verified_seeds", adjust.adapt(original)):
        raw, out = assess(base / str(uid), uid, arm, rule)
    assert raw["settled"] and not raw["exhausted"] and adjust.log
    assert sum(int(row[5]) for row in raw["accepted"]) <= matched.LIMIT
    raw["intervention"]["breadth"] = adjust.log
    raw["published"] = anchor_trial.signature(raw)
    write(dest / "unscored" / relative, raw)
    anchor_trial.score(raw, out, scoring)
    write(dest / relative, raw)
    print(
        uid,
        arm,
        rule,
        adjust.log["substitutions"],
        adjust.log["cap"],
        len(raw["edges"]),
        len(raw["r10"]["after"]["false_silences"]),
        flush=True,
    )


if __name__ == "__main__":
    if not __debug__ or os.environ.get("PYTHONHASHSEED") != "0" or len(sys.argv) < 6:
        raise SystemExit(
            "Use hash seed 0, masked sources, destination, scoring folder, arm and IDs"
        )
    for project in map(int, sys.argv[5:]):
        for check in GUARDS:
            case(*map(Path, sys.argv[1:4]), project, sys.argv[4], check)
