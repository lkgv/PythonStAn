"""Replay the five fixed arity selections and a separately labelled default-value stress test."""

from __future__ import annotations

import sys
from pathlib import Path

from scripts.v31.cost_audit import parse
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.replay_micro import read
from scripts.v31.replay_tuple import DYNAMIC, PLAN, STEM, prepare
from scripts.v31.runtime_checks import VERSIONS
from scripts.v31.trial_tables import store
from scripts.v31.tuple_inventory import ATTEMPTS, check
from scripts.v31.tuple_model import capture, collect, compare_selectors, validation
from scripts.v31.tuple_validation import validate


def scores(plan, answers, materials, ledger):
    expected, _ = check(plan)
    assert answers["schedule"] == fingerprint(plan)
    assert set(answers["answers"]) == set(expected.values())
    accounts = ledger[ATTEMPTS : ATTEMPTS + len(expected)]
    by_label = {r["experiment"]: r for r in accounts}
    assert {r["request_sha256"]: r["experiment"] for r in accounts} == expected
    selectors = []
    cases = []
    for meta, table, _ in materials:
        if meta["request"]:
            label = meta["label"]
            info, rows = compare_selectors(meta, table, answers["answers"][label], by_label[label])
            selectors.append(info)
            cases.extend(rows)
    assert len(selectors) == len(expected)
    return selectors, cases


def report(selectors, rows):
    for r in selectors:
        print(
            r["name"], "static", r["static"], "proposed", r["proposed"], "accepted", r["accepted"]
        )
    for version in VERSIONS:
        for mode in ("standard", "explicit"):
            selected = [r for r in rows if r["version"] == version and r["mode"] == mode]
            totals = {
                k: sum(r[k] for r in selected)
                for k in ("normal", "tested", "verified", "contradiction")
            }
            assert not any(r["admitted"] and r["contradiction"] for r in selected)
            print(version, mode, len(selected), totals)


def run(folder=None):
    plan = read(PLAN)
    materials = list(prepare(plan, read(STEM)))
    observations = read(DYNAMIC)
    validate(observations, materials)
    answers = collect(folder, plan) if folder else read("tuple_model")
    extra = capture(folder / "product-dynamic") if folder else read("tuple_defaults")
    selectors, cases = scores(plan, answers, materials, parse())
    rows = list(validation(observations, extra, materials, cases))
    report(selectors, rows)
    if folder:
        store("tuple_model", answers)
        store("tuple_defaults", extra)
    for stem, data in [("tuple_model", selectors), ("tuple_votes", cases), ("tuple_stress", rows)]:
        verify_file(PUB / (stem + ".csv"), data, bool(folder))


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use assertions and optional private experiment directory")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
