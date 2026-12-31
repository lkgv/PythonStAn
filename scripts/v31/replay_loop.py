"""Recalculate the scheduling experiment with no new execution of targets."""

from __future__ import annotations

import sys
from pathlib import Path

from scripts.v31.extended_trials import ARMS
from scripts.v31.finite_trials import summarize
from scripts.v31.loop_panel import study
from scripts.v31.loop_scores import checks, read_all, totals
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.replay_micro import read
from scripts.v31.trial_tables import store

STEM = "loop_events"


def micro_totals(data):
    before = read("descriptor_entry")
    assert data["controls"] == fingerprint(before)
    for arm in ARMS:
        totals = summarize([x[arm]["score"] for x in data["results"].values()])
        rows = [x[arm] for x in data["results"].values()]
        old = summarize([x["arms"][arm]["score"] for x in before["results"].values()])
        added = sum(len(x["added"]) for x in rows)
        hits = sum(len(x["gained"]) for x in rows)
        extra = sum(len(x["new_extra"]) for x in rows)
        assert totals["whole_tp"] == old["whole_tp"] + hits
        assert totals["whole_fn"] == old["whole_fn"] - hits
        assert totals["whole_fp"] == old["whole_fp"] + extra
        yield dict(
            arm=arm,
            changed=sum(bool(x["added"]) for x in rows),
            added=added,
            gained=hits,
            extra=extra,
            prior_tp=old["whole_tp"],
            prior_fp=old["whole_fp"],
            prior_fn=old["whole_fn"],
            prior_f1=old["whole_f1"],
            **totals,
        )


def evidence(data):
    for name, cells in sorted(data["results"].items()):
        assert set(cells) == set(ARMS)
        for arm in ARMS:
            armdata = cells[arm]
            for r in armdata["events"]:
                pair = (r["caller"], r["target"])
                yield dict(
                    case=name,
                    arm=arm,
                    **r,
                    added=int(pair in armdata["added"]),
                    gained=int(pair in armdata["gained"]),
                    extra=int(pair in armdata["new_extra"]),
                )


def run(folder=None):
    baseline = read_all(folder) if folder else read(STEM + "_probes")
    scores, agreement = checks(baseline)
    summary = list(totals(scores))
    data = study()
    table = list(micro_totals(data))
    if folder:
        store(STEM + "_probes", baseline)
        store(STEM, data)
    assert fingerprint(read(STEM)) == fingerprint(data)
    for suffix, rows in (
        ("", table),
        ("_detail", list(evidence(data))),
        ("_tests", scores),
        ("_versions", agreement),
        ("_summary", summary),
    ):
        verify_file(PUB / (STEM + suffix + ".csv"), rows, bool(folder))
    for r in summary:
        print(
            r["version"],
            r["background"],
            r["hits"],
            "of",
            r["observed"],
            "new unmatched",
            r["over"],
        )
    for r in table:
        print(r["arm"], "target", r["f1"], "whole", r["prior_f1"], "to", r["whole_f1"])


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Replay with no arguments or supply the folder of recorded observations")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
