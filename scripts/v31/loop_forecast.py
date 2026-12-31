"""Seal both event-view transfers on the complete probe list before gathering outcomes."""

from __future__ import annotations

import ast
import sys
from dataclasses import asdict
from pathlib import Path

from scripts.v31.loop_fixtures import panels
from scripts.v31.loop_native import save
from scripts.v31.profile_snapshot import digest
from scripts.v31.runtime_checks import seal

from pythonstan.clients_and_eval.asyncio_events_v31 import loop_events

ROOT_CALLER = "app.start"
MAIN = "app.coordinate"


def fallback(src):
    helpers = {
        "work." + f.name
        for f in ast.parse(src["work"]).body
        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    return {(ROOT_CALLER, MAIN)} | {(MAIN, h) for h in helpers}


def estimate(sources, prior):
    view = loop_events(sources, prior)
    assert view.original == frozenset(prior) and view.pairs == view.original | view.added
    assert view.original.isdisjoint(view.added)
    for item in view.events:
        assert item.target not in (item.caller, item.coordinator)
        assert (item.caller, item.coordinator) in prior and (item.coordinator, item.target) in prior
        assert item.run_line > 0 and item.schedule_line > 0
    return dict(
        events=[asdict(e) for e in view.events],
        additions=[list(p) for p in sorted(view.added)],
        original=digest(sorted(view.original)),
        combined=digest(sorted(view.pairs)),
    )


def predict(samples):
    out = {}
    for label, program in panels():
        prior = samples[label]
        assert prior["inputs"] == digest(program)
        pairs = set(map(tuple, prior["pairs"]))
        assert sorted(map(list, pairs)) == prior["pairs"]
        out[label] = dict(
            native=estimate(program, pairs), broad=estimate(program, fallback(program))
        )
    assert len(out) == 70 and set(out) == set(samples)
    return out


def run(folder):
    a, b = (seal(folder / f"native-{i}.json") for i in (1, 2))
    assert a == b
    predictions = predict(a)
    data = dict(base=a, repeat=digest(b), predictions=predictions)
    save(folder / "forecasts.json", data)
    print("Predicted", len(a), digest(data))


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "record" or not __debug__:
        raise SystemExit("Use record and a folder with both native repetitions")
    run(Path(sys.argv[2]))
