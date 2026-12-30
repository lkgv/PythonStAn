"""Replay both source controls and the independent lookup observations without network access."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.native_report import PUB
from scripts.v31.order_report import verify_file
from scripts.v31.registry_counts import tables
from scripts.v31.registry_lock import check
from scripts.v31.registry_witness import FUNCTION, compare, read
from scripts.v31.trial_tables import store


def load(name):
    return json.loads((PUB / ("registry_" + name + ".json")).read_text())


def outcomes(record=False, answers=None):
    plan = load("schedule")
    labels, _ = check(plan)
    proofs = load("proofs")
    summary, detail = tables(plan, proofs, load("cost_ns"), answers)
    assert len(detail) == len(labels)
    stem = "registry_static" if answers is None else "registry_model"
    verify_file(PUB / (stem + ".csv"), summary, record)
    verify_file(PUB / (stem + "_bodies.csv"), detail, record)
    totals = summary[-1]
    print(
        stem,
        totals["complete"],
        "of",
        totals["functions"],
        "functions",
        totals["present"],
        "fixed keys",
        totals["varies"],
        "branch-sensitive",
        totals["open"],
        "unknown",
    )
    return totals


def run(directory=None, record=False):
    outcomes(record)
    observations = read(directory) if directory is not None else load("witness")
    data = compare(observations, load("proofs")["15"][FUNCTION])
    if record:
        store("registry_witness", observations)
    assert load("witness") == observations
    verify_file(PUB / "registry_observations.csv", data, record)
    print(
        "Observed initializer identity for",
        sum(r["identified"] for r in data),
        "of",
        sum(r["keys"] for r in data),
        "entries across four independent runs",
    )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 3 or sys.argv[2:] not in ([], ["record"]):
        raise SystemExit(
            "Use assertions, optional isolated observation directory, optionally record"
        )
    run(Path(sys.argv[1]) if len(sys.argv) > 1 else None, len(sys.argv) == 3)
