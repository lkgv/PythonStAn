"""Replace one Furl test-side fallback proposal, keeping every other index fixed."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

from scripts.v31 import anchor_trial, matched
from scripts.v31.fallback_breadth import rank, read
from scripts.v31.native import canonical, is_test, write
from scripts.v31.native_report import fingerprint

from pythonstan.untrusted_llm import routed_seed as router

TASK = 41
COUNT = (("O2", 6), ("S2", 7))


def indices(items, cap):
    priority = rank(items, cap)
    prefix = set(range(min(len(items), cap)))
    selected = set(priority[:cap])
    return list(zip(sorted(prefix - selected), sorted(selected - prefix), strict=True))


def selection(plan, index):
    if index == "all":
        return plan
    if type(index) is not int or not 0 <= index < len(plan):
        raise ValueError("Unknown exchange")
    return [plan[index]]


def swap(pool, ordered, cap, arm, index, log):
    items = [x for _, x in ordered]
    plan = indices(items, cap)
    assert len(plan) == dict(COUNT)[arm]
    assert all(is_test(canonical(items[i][0])) for pair in plan for i in pair)
    swap_in = selection(plan, index)
    bare = [i for i, _ in ordered]
    after = list(pool)
    for i, j in swap_in:
        p, q = bare[i], bare[j]
        after[p], after[q] = pool[q], pool[p]
    log.update(window=fingerprint(items), admissions=cap, plan=plan, index=index, changes=swap_in)
    return after


def wrap(arm, index, log, original):
    def inject(injector, ports, symbols, intern, norm):
        assert not log and injector.choices is None
        routes = router.route_rows

        def exchanged(table, records, clues):
            stream = iter(routes(table, records, clues))
            pool, ordered = read(stream, matched.LIMIT)
            assert len(ordered) == matched.LIMIT
            yield from swap(pool, ordered, injector.limit, arm, index, log)
            yield from stream

        with patch.object(router, "route_rows", exchanged):
            return original(injector, ports, symbols, intern, norm)

    return inject


def case(base, dest, scoring, arm, index):
    path = Path(arm) / f"{index}.json"
    if (dest / path).exists() or (dest / "unscored" / path).exists():
        raise FileExistsError(path)
    log = {}
    method = router.RoutedSeed.propose_verified_seeds
    with patch.object(router.RoutedSeed, "propose_verified_seeds", wrap(arm, index, log, method)):
        raw, out = anchor_trial.execute(base / str(TASK), TASK, arm, "global")
    assert log and len(raw["accepted"]) == matched.LIMIT and all(row[5] for row in raw["accepted"])
    raw["intervention"]["exchange"] = log
    raw["published"] = anchor_trial.signature(raw)
    raw["unscored_hash"] = fingerprint(raw)
    write(dest / "unscored" / path, raw)
    anchor_trial.score(raw, out, scoring)
    write(dest / path, raw)
    print(
        arm,
        index,
        len(log["changes"]),
        len(raw["edges"]),
        len(raw["r10"]["after"]["false_silences"]),
        flush=True,
    )


if __name__ == "__main__":
    if not __debug__ or os.environ.get("PYTHONHASHSEED") != "0" or len(sys.argv) != 4:
        raise SystemExit("Use hash seed 0, all masked trees, new folder, scoring folder")
    for name, num in COUNT:
        for k in (*range(num), "all"):
            case(*map(Path, sys.argv[1:]), name, k)
