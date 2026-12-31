"""Fresh non-test-only solve. Freeze all three library verdicts before any scoring."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from scripts.v31 import anchor_trial
from scripts.v31.isolate_decisions import BASE, key
from scripts.v31.isolate_trial import execute
from scripts.v31.isolated_source import verify
from scripts.v31.matched_eval import _verified_publication
from scripts.v31.native import DEV, write
from scripts.v31.native_report import fingerprint
from scripts.v31.replay_receiver import receipts

from pythonstan.clients_and_eval.library_reachability_v31 import library_views


def tables(output, raw):
    graph, _ = _verified_publication(output, raw)
    saved = output.pt_solver.settled_publication()
    assert saved is not None
    answers, sites = library_views(output, graph)
    assert saved is output.pt_solver.settled_publication()
    results = {label: {q: v.name for q, v in table.items()} for label, table in answers.items()}
    return dict(views=results, surface={k: sorted(v) for k, v in sites.items()})


def run(source, destination, uid, table, label):
    trial = key(table, label)
    target = destination / str(uid) / (trial + ".json")
    if target.exists():
        raise FileExistsError(target)
    raw, out = execute(source, table, label)
    compiled = tables(out, raw)
    row = dict(
        uid=uid,
        trial=trial,
        arm=raw["arm"],
        lock=raw["lock"],
        signatures=receipts(raw),
        published=anchor_trial.signature(raw),
        **compiled,
    )
    row["seal"] = fingerprint(row)
    write(target, row)
    print(
        uid,
        label,
        [sum(v == "CERTIFIED_UNREACHABLE" for v in d.values()) for d in compiled["views"].values()],
        flush=True,
    )


def project(base, dest, uid):
    if uid not in DEV:
        raise ValueError("Unknown project")
    folder = base / str(uid)
    source = folder / "source"
    _, record = verify(source, uid)
    lock = json.loads((folder / "lock.json").read_text())
    plan = json.loads((folder / "treatments.json").read_text())
    table = plan["choices"]
    assert table["uid"] == uid and lock["inventory"] == record
    assert table["lock"] == fingerprint(lock)
    assert plan["design"] == {a: key(table, a) for a in BASE}
    for label in BASE:
        target = dest / str(uid) / (plan["design"][label] + ".json")
        if target.exists():
            row = json.loads(target.read_text())
            seal = row.pop("seal")
            assert seal == fingerprint(row) and row["trial"] == plan["design"][label]
        else:
            run(source, dest, uid, table, label)


if __name__ == "__main__":
    if not __debug__ or os.environ.get("PYTHONHASHSEED") != "0" or len(sys.argv) < 4:
        raise SystemExit("Use hash seed 0, isolated inputs, new result folder and IDs")
    for u in map(int, sys.argv[3:]):
        project(Path(sys.argv[1]), Path(sys.argv[2]), u)
