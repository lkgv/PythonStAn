"""Run the no-test sensitivity controls using an immutable masked snapshot."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

from scripts.v31 import anchor_trial, matched
from scripts.v31.anchor_guard import configure
from scripts.v31.isolate_decisions import BASE, batch, identity, key, options, resolve
from scripts.v31.isolated_source import verify
from scripts.v31.native import write
from scripts.v31.native_report import fingerprint

from pythonstan.tcb_core import orchestrator as core


def execute(root, table, condition):
    uid = table["uid"]
    arm = identity(condition)
    plan = ({}, {}, {})
    subset = options(table, condition)
    if arm == "H":
        raw, out = anchor_trial.plain(uid, root, arm, plan)
        evidence = {}
    else:
        adapter = configure(root, arm, "coarse", subset)
        observe = adapter.inspect(core.routing.collect_prioritized_seed_sites)

        def build(project, path, selector, binding):
            assert (project, path, selector, binding) == (uid, root, arm, "coarse")
            return adapter

        with (
            patch.object(matched, "build", build),
            patch.object(core.routing, "collect_prioritized_seed_sites", observe),
        ):
            raw, out = anchor_trial.plain(uid, root, arm, plan)
        evidence = adapter.report()
    raw.update(
        intervention=evidence,
        mode="global",
        offers=fingerprint(subset),
        treatment=key(table, condition),
        source=table["source"],
        lock=table["lock"],
    )
    assert raw["settled"] and not raw["exhausted"] and raw["local_budget"] is None
    assert sum(k[5] for k in raw["accepted"]) <= matched.LIMIT
    return raw, out


def case(folder, scoring, table, condition):
    signature = key(table, condition)
    target = folder / "scored" / f"{signature}.json"
    unscored = folder / "unscored" / target.name
    if target.exists() or unscored.exists():
        raise FileExistsError(target)
    root = folder / "source"
    verify(root, table["uid"])
    raw, out = execute(root, table, condition)
    raw["published"] = anchor_trial.signature(raw)
    raw["unscored_hash"] = fingerprint(raw)
    write(unscored, raw)
    anchor_trial.score(raw, out, scoring)
    write(target, raw)
    print(
        table["uid"],
        condition,
        len(raw["edges"]),
        len(raw["r10"]["after"]["false_silences"]),
        raw["inclusion"]["normal_exit_dead_violations"],
        raw["inclusion"]["certified_closed_violations"],
        flush=True,
    )


def run(root, uid, cache, scoring):
    folder = root / str(uid)
    table = resolve(folder, uid, cache)
    plan = {a: key(table, a) for a in BASE}
    data = dict(choices=table, design=plan)
    path = folder / "treatments.json"
    if path.exists() and json.loads(path.read_text()) != data:
        raise ValueError("Changed design")
    write(path, data)
    count = sum(r["available"] for r in table["offers"])
    print(
        uid,
        "replayed",
        count,
        "of",
        len(table["offers"]),
        "solves",
        len(set(plan.values())),
        flush=True,
    )
    for name, digest in plan.items():
        if (folder / "scored" / f"{digest}.json").exists():
            print(uid, name, "existing", digest[:10], flush=True)
        else:
            case(folder, scoring, table, name)


if __name__ == "__main__":
    if not __debug__ or os.environ.get("PYTHONHASHSEED") != "0" or len(sys.argv) < 5:
        raise SystemExit(
            "Use hash seed 0, isolated sources, private receipts, scoring path and IDs"
        )
    recorded = batch(Path(sys.argv[2]))
    for project in map(int, sys.argv[4:]):
        run(Path(sys.argv[1]), project, recorded, Path(sys.argv[3]))
