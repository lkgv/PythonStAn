"""Run the fixed complete selector pair after sealing the supplementary batch."""

from __future__ import annotations

import json
import os
import sys
from hashlib import sha256
from pathlib import Path

from scripts.v31 import anchor_trial
from scripts.v31.isolate_decisions import batch, key, resolve
from scripts.v31.isolate_trial import execute
from scripts.v31.isolated_source import verify
from scripts.v31.library_trial import tables
from scripts.v31.native import DEV, write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.provider import MODEL, canonical
from scripts.v31.supplement_lock import check, prior

ARMS = ("S2", "O2")


def replies(folder, plan):
    expected, missing = check(plan, prior())
    old = batch(folder)
    jobs = json.loads((folder / "supplement.json").read_text())
    fresh = json.loads((folder / "supplement.responses.json").read_text())
    assert fingerprint(jobs) == plan["jobs"] and len(missing) == len(jobs)
    for j, r in zip(jobs, fresh, strict=True):
        h = sha256((MODEL + canonical(j)).encode()).hexdigest()
        assert h == r["request_sha256"] and r["from_real_api"] == 1
        assert j["label"] == missing.pop(h) and h not in old
        old[h] = r
    assert not missing and expected.keys() <= old.keys()
    return {h: old[h] for h in expected}


def offer_table(base, uid, request_rows, cache):
    offers = resolve(base, uid, cache)
    assert request_rows["source"] == offers["source"]
    assert request_rows["lock"] == offers["lock"]
    for r, t in zip(offers["offers"], request_rows["items"], strict=True):
        assert r["key"] == t["key"] and r["request"] == t["request"] and r["available"]
        assert len(r["candidates"]) == t["alternatives"] and r["protected"] == t["protected"]
        assert r["model"] is None or r["model"] in r["allowed"]
    return offers


def trial(root, outdir, score, table, arm):
    uid = table["uid"]
    target = outdir / "scored" / f"{arm}.json"
    before = outdir / "unscored" / target.name
    if target.exists() or before.exists():
        raise FileExistsError(target)
    verify(root, uid)
    raw, out = execute(root, table, arm)
    raw["published"] = anchor_trial.signature(raw)
    raw["library"] = tables(out, raw)
    raw["unscored_hash"] = fingerprint(raw)
    write(before, raw)
    anchor_trial.score(raw, out, score)
    write(target, raw)
    checks = raw["inclusion"]
    print(
        uid,
        arm,
        "exports",
        len(raw["edges"]),
        "negative errors",
        len(raw["r10"]["after"]["false_silences"]),
        "exit",
        checks["normal_exit_dead_violations"],
        "closed",
        checks["certified_closed_violations"],
        flush=True,
    )


def run(folder, private, score, dest, ids):
    plan = json.loads((PUB / "complete_schedule.json").read_text())
    cache = replies(private, plan)
    assert set(ids) <= set(DEV) and len(ids) == len(set(ids))
    for uid in ids:
        root = folder / str(uid)
        table = offer_table(root, uid, plan["projects"][str(uid)], cache)
        out = dest / str(uid)
        lock = out / "conditions.json"
        data = dict(choices=table, design={a: key(table, a) for a in ARMS})
        if lock.exists() and json.loads(lock.read_text()) != data:
            raise ValueError("Fixed condition changed")
        write(lock, data)
        for arm in ARMS:
            trial(root / "source", out, score, table, arm)


if __name__ == "__main__":
    if not __debug__ or os.getenv("PYTHONHASHSEED") != "0" or len(sys.argv) < 6:
        raise SystemExit(
            "Use hash seed zero, isolated, private, scoring and output folders and project IDs"
        )
    run(*map(Path, sys.argv[1:5]), list(map(int, sys.argv[5:])))
