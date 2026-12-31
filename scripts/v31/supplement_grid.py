"""Factor the complete-panel gain into existing and newly available choices.

The two original complete controls are reused. Each mixed run is a new ordinary
global solve. No new token request and no trace-dependent treatment selection.
"""

from __future__ import annotations

import json
import os
import sys
from itertools import product
from pathlib import Path

from scripts.v31.complete_trial import ARMS, offer_table, replies, trial
from scripts.v31.isolate_decisions import key
from scripts.v31.native import DEV, write
from scripts.v31.native_report import PUB, fingerprint


def groups(uid, table, plan):
    selected = []
    for row, r in zip(table["offers"], plan["items"], strict=True):
        assert row["key"] == r["key"] and r["request"] == row["request"]
        assert row["available"]
        if r["fresh"] and row["static"] != row["model"]:
            selected.append(row["key"])
    assert len(set(selected)) == len(selected)
    if uid == 41:
        assert len(selected) == 4
        return [[k] for k in selected]
    return [selected] if selected else []


def baseline(arm, n):
    return ("1" if arm == "O2" else "0") * n


def blends(table, arm, parts, mask):
    if arm not in ARMS or len(mask) != len(parts) or not set(mask) <= set("01"):
        raise ValueError("Unexpected selector or mask")
    columns = {
        k: "model" if bit == "1" else "static"
        for bit, block in zip(mask, parts, strict=True)
        for k in block
    }
    assert len(columns) == sum(map(len, parts))
    target = "model" if arm == "O2" else "static"
    updates = []
    for r in table["offers"]:
        which = columns.pop(r["key"], target)
        choice = r[which]
        assert choice is None or choice in r["allowed"]
        updates.append({**r, target: choice})
    assert not columns
    return dict(table, offers=updates)


def schedule(table, parts):
    rows = []
    for arm in ARMS:
        original = baseline(arm, len(parts))
        for bits in product("01", repeat=len(parts)):
            mask = "".join(bits)
            choice = blends(table, arm, parts, mask)
            code = key(choice, arm)
            if mask == original:
                assert choice == table
            rows.append(dict(arm=arm, mask=mask, reuse=mask == original, identity=code))
    assert len({r["identity"] for r in rows}) == len(rows)
    return rows


def project(base, dest, scoring, uid, cache, plan):
    src = base / str(uid)
    table = offer_table(src, uid, plan, cache)
    parts = groups(uid, table, plan)
    jobs = schedule(table, parts)
    lock = dict(uid=uid, conditions=fingerprint(table), parts=parts, jobs=jobs)
    target = dest / str(uid) / "grid.json"
    if target.exists() and json.loads(target.read_text()) != lock:
        raise ValueError("Changed trial lock")
    write(target, lock)
    print(uid, len(jobs), "combinations", len(jobs) - 2, "new runs", flush=True)
    for r in jobs:
        if not r["reuse"]:
            choice = blends(table, r["arm"], parts, r["mask"])
            assert key(choice, r["arm"]) == r["identity"]
            print(uid, r["arm"], r["mask"], flush=True)
            trial(src / "source", target.parent / r["mask"], scoring, choice, r["arm"])


def run(base, private, score, dest, ids):
    plan = json.loads((PUB / "complete_schedule.json").read_text())
    cache = replies(private, plan)
    assert set(ids) <= set(DEV) and len(ids) == len(set(ids))
    for uid in ids:
        project(base, dest, score, uid, cache, plan["projects"][str(uid)])


if __name__ == "__main__":
    if not __debug__ or os.getenv("PYTHONHASHSEED") != "0" or len(sys.argv) < 6:
        raise SystemExit(
            "Use hash seed zero, isolated, private, scoring and output folders and project IDs"
        )
    run(*map(Path, sys.argv[1:5]), list(map(int, sys.argv[5:])))
