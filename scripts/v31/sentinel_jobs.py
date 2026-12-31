"""Freeze every prior refusal on a model-selected pair before one proposed repair."""

from __future__ import annotations

import json
import sys
from hashlib import sha256
from pathlib import Path

from scripts.v31.cost_audit import parse
from scripts.v31.native import write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.provider import LEDGER, MODEL, PRIVATE, canonical, cost, money
from scripts.v31.replay_micro import read
from scripts.v31.replay_tuple import PLAN, STEM, prepare
from scripts.v31.replay_tuple_model import scores
from scripts.v31.trial_tables import store
from scripts.v31.tuple_inventory import identifier, inputs

from pythonstan.untrusted_llm.fallback_proposals_v31 import repair

ATTEMPTS = 1496
PREFIX = "db82f0a4cd28e22872b16df3f66d6f8bc79c1381b77f8e4e0a6cde3eaaedd0e5"
DESIGN = "51971d43998e261bec972d0bca4d2e0450662660f237778f6ccb5fc1283a8e28"
NAME = "sentinel_schedule"


def cells():
    plan = read(PLAN)
    decisions = read("tuple_model")
    _, cases = scores(plan, decisions, list(prepare(plan, read(STEM))), parse())
    for row in cases:
        if row["width"] is not None:
            continue
        name = "Cache." + row["name"]
        [meta] = [m for m in plan["inventory"] if m["request"] and m["body"]["name"] == name]
        flags = [[row["first"], bool(row["a"])], [row["second"], bool(row["b"])]]
        label = "sentinel." + fingerprint([meta["request"], flags])[:18]
        yield dict(
            label=label,
            subject=meta["label"],
            when=flags,
            guess=row["guess"],
            parameters=meta["parameters"],
        )


def schedule(folder):
    sources = {identifier(17, b): f for b, f, prod, _ in inputs(folder, 17) if prod}
    jobs = []
    requests = {}
    for item in cells():
        label = item["label"]
        q = repair(sources[item["subject"]], label, tuple(map(tuple, item["when"])), item["guess"])
        jobs.append(q)
        digest = sha256((MODEL + canonical(q)).encode()).hexdigest()
        assert digest not in requests
        requests[digest] = dict(cell=item, bytes=len(canonical(q["messages"]).encode()))
    return dict(
        design=DESIGN,
        model=MODEL,
        thinking=False,
        limit=1024,
        requests=requests,
        jobs=fingerprint(jobs),
    ), jobs


def check(plan):
    prefix = b"".join(LEDGER.read_bytes().splitlines(keepends=True)[: ATTEMPTS + 2])
    assert sha256(prefix).hexdigest() == PREFIX
    assert sha256((PUB / "sentinel_plan.md").read_bytes()).hexdigest() == plan["design"] == DESIGN
    assert plan["model"] == MODEL and plan["thinking"] is False and plan["limit"] == 1024
    expected = {k["label"]: k for k in cells()}
    actual = {}
    reserved = 0
    for digest, r in plan["requests"].items():
        assert len(bytes.fromhex(digest)) == 32 and 0 < r["bytes"] <= 32000
        label = r["cell"]["label"]
        assert label not in actual
        actual[label] = r["cell"]
        reserved += cost(0, r["bytes"] + 4096, plan["limit"])
    assert actual == expected
    return reserved


def run(folder=None):
    if folder:
        data, jobs = schedule(folder)
        check(data)
        store(NAME, data)
        path = PRIVATE / "sentinel.json"
        if path.exists():
            assert json.loads(path.read_text()) == jobs
        else:
            write(path, jobs)
    plan = read(NAME)
    print("Sentinel repairs", len(plan["requests"]), "reserved", money(check(plan)))


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use assertions and optional masked root")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
