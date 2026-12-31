"""Global coarse-binding rerun on changed tie choices, with no observation inputs."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path
from time import process_time_ns

from scripts.v3.arms import configuration
from scripts.v31.inheritance_votes import proposals, receipt
from scripts.v31.native import DEV, solve, write
from scripts.v31.receiver_trials import evidence
from scripts.v31.replay_receiver import receipts

from pythonstan.untrusted_llm.native_links_v31 import LinkedSeed


def solve_one(root, record, locked):
    lens, decisions, answers = proposals(root, record)
    assert receipt(record, answers) == locked and locked["changes"]
    cfg = replace(
        configuration("H", 200),
        enable_local_refine=False,
        enable_smt=False,
        enable_backfill=False,
        max_refinement_queries=0,
    )
    injector = LinkedSeed(lens, decisions, binding="coarse")
    start = process_time_ns()
    state, out, _, _ = solve(root, "S2", (injector, None, None), cfg)
    elapsed = process_time_ns() - start
    assert not state["exhausted"] and state["settled"]
    state.update(
        uid=record["uid"],
        arm="inheritance",
        cpu_ns=elapsed,
        receiver=evidence(out, injector, "coarse"),
        accepted=injector.decisions,
    )
    return state


def run(source, inputs, choices, dest):
    a, b = map(lambda path: json.loads(path.read_text()), (inputs, choices))
    for uid, item, order in zip(DEV, a, b, strict=True):
        assert uid == item["uid"] == order["uid"]
        if not order["changes"]:
            assert all(v["rank"] == 1 for v in order["answers"])
            print(uid, "reuse static", flush=True)
            continue
        dst = dest / f"{uid}.json"
        if dst.exists():
            raise FileExistsError(dst)
        state = solve_one(source / str(uid), item, order)
        write(dst, state)
        print(
            uid,
            "changed",
            order["changes"],
            "CPU ns",
            state["cpu_ns"],
            "publication",
            receipts(state)["edges"],
            flush=True,
        )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 5:
        raise SystemExit("Pass source, compact input, choice file and fresh output directory")
    run(*map(Path, sys.argv[1:]))
