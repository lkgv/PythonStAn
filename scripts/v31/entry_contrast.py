"""Separate the two constructor admissions in a post-hoc Furl experiment."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

from scripts.v31 import anchor_trial, matched
from scripts.v31.fallback_breadth import read
from scripts.v31.native import canonical, is_test, write
from scripts.v31.native_report import fingerprint
from scripts.v31.site_exchange import TASK, indices

from pythonstan.untrusted_llm import routed_seed as router

MODES = ("omit", "00", "10", "01", "11")
OLD = 196
OTHER = 191


def indices_to_skip(mode):
    if mode not in MODES:
        raise ValueError("Invalid constructor control")
    if mode == "omit":
        return {OLD}
    return {i for i, b in zip((OLD, OTHER), mode, strict=True) if b == "0"}


def ordered_entries(stream, limit, mode, log):
    pool, qualified = read(stream, matched.LIMIT)
    assert len(qualified) == matched.LIMIT
    plan = indices([k for i, k in qualified], limit)
    assert len(plan) == 6 and limit == 158
    offset = matched.LIMIT - limit
    assert plan[0][0] + offset == OTHER and plan[3][0] + offset == OLD
    i, j = plan[0][0], plan[3][1]
    p, q = qualified[i][0], qualified[j][0]
    for k in (i, j, plan[3][0]):
        assert is_test(canonical(qualified[k][1][0]))
    if mode in ("01", "11"):
        pool[p], pool[q] = pool[q], pool[p]
    log.update(plan=plan, qualified=fingerprint(qualified), limit=limit)
    yield from pool
    yield from stream


def withhold(receipts, rows, mode):
    assert len(rows) == len(receipts)
    skip = indices_to_skip(mode)
    start = matched.LIMIT - len(rows)
    assert skip <= set(range(start, matched.LIMIT))
    forwarded = []
    for i, (r, x) in enumerate(zip(receipts, rows, strict=True), start):
        assert x[5] and r.accepted and r.target_slot == x[3]
        if i in skip:
            assert is_test(canonical(x[0]))
        else:
            forwarded.append(r)
    return tuple(forwarded)


def modify(method, mode, log):
    def propose(injector, ports, symbols, intern, norm):
        assert not log and injector.choices is None
        original = router.route_rows

        def routes(index, records, clues):
            stream = iter(original(index, records, clues))
            yield from ordered_entries(stream, injector.limit, mode, log)

        initial = len(injector.decisions)
        with patch.object(router, "route_rows", routes):
            verified = method(injector, ports, symbols, intern, norm)
        rows = injector.decisions[initial:]
        assert len(rows) == injector.limit and len(verified) == len(rows)
        used = withhold(verified, rows, mode)
        log.update(mode=mode, skipped=sorted(indices_to_skip(mode)), forwarded=len(used))
        return used

    return propose


def case(source, dest, scoring, mode):
    name = mode + ".json"
    target = dest / name
    before = dest / "unscored" / name
    if target.exists() or before.exists():
        raise FileExistsError(target)
    log = {}
    method = router.RoutedSeed.propose_verified_seeds
    with patch.object(router.RoutedSeed, "propose_verified_seeds", modify(method, mode, log)):
        raw, out = anchor_trial.execute(source / str(TASK), TASK, "O2", "global")
    assert len(raw["accepted"]) == matched.LIMIT and all(r[5] for r in raw["accepted"])
    assert raw["settled"] and not raw["exhausted"]
    raw["intervention"]["test_entry"] = log
    raw["published"] = anchor_trial.signature(raw)
    raw["unscored_hash"] = fingerprint(raw)
    write(before, raw)
    anchor_trial.score(raw, out, scoring)
    write(target, raw)
    print(mode, log["forwarded"], len(raw["raw"]), len(raw["edges"]), flush=True)


if __name__ == "__main__":
    if not __debug__ or os.environ.get("PYTHONHASHSEED") != "0" or len(sys.argv) != 4:
        raise SystemExit("Set hash seed to 0 and provide masked, output and scoring roots")
    for m in MODES:
        case(*map(Path, sys.argv[1:]), m)
