"""Replay the fixed production calls and both independent source-position collectors."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.native import DEV
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.position_evidence import project, tickets, validate
from scripts.v31.position_study import paired, statistics
from scripts.v31.trial_tables import store


def compare_sites(raw, saved):
    """Use the same serialized coordinates on both sides of a fresh comparison."""
    assert raw["mapping"] == saved["mapping"]
    assert raw["sites"].keys() == saved["sites"].keys()
    differing = 0
    for key, reference in saved["sites"].items():
        row = raw["sites"][key]
        assert fingerprint(row["bounds"]) == fingerprint(reference["bounds"])
        assert row["single"] == reference["single"]
        differing += fingerprint(row) != fingerprint(reference)
    same = fingerprint(raw["captures"]) == fingerprint(saved["captures"])
    assert not same or differing == 0
    return differing, same


def read_panel(folder, source, treatments, record, staged=None):
    if record:
        data = [project(uid, folder, treatments[uid]) for uid in DEV]
        for uid, r in zip(DEV, data, strict=True):
            validate(uid, treatments[uid], r)
        store("position_evidence", data)
    data = json.loads(source.read_text())
    assert [r["uid"] for r in data] == list(DEV)
    proofs = {}
    for uid, r in zip(DEV, data, strict=True):
        validate(uid, treatments[uid], r)
        if folder and not record:
            other = project(uid, folder, treatments[uid], staged)
            validate(uid, treatments[uid], other)
            diff, same = compare_sites(other, r)
            print(
                uid,
                "changed ticket observations",
                diff,
                "of",
                len(treatments[uid]),
                "same capture metadata",
                same,
            )
        proofs[uid] = r
    return proofs


def summarize(evidence):
    data = json.loads((PUB / "runtime_witness.json").read_text())
    rows = []
    for previous in data:
        uid = previous["uid"]
        points = evidence[uid]
        for old, new in zip(previous["captures"], points["captures"], strict=True):
            assert new["kind"] == old["kind"] and new["uid"] == uid
            assert all(new[k] == old[k] for k in ("collected", "revision", "pytest"))
            rows.append(
                dict(
                    uid=uid,
                    backend=new["kind"],
                    collected=new["collected"],
                    passed=new["outcomes"]["call.passed"],
                    failed=new["outcomes"].get("call.failed", 0),
                    skipped=new["outcomes"].get("call.skipped", 0),
                    status=new["status"],
                    same_counts=new["outcomes"] == old["outcomes"],
                    same_exceptions=new["extras"] == old["extras"],
                    distinct_passed_events=new["events"]["passed"],
                )
            )
    assert len(rows) == 2 * len(DEV)
    return rows


def materialize(folder=None, record=False, staged=None):
    treatment = tickets()
    source = PUB / "position_evidence.json"
    evidence = read_panel(folder, source, treatment, record, staged)
    all_rows = [r for u in DEV for r in treatment[u]]
    scores = list(statistics(all_rows, evidence))
    contrasts = list(paired(all_rows, evidence))
    verify_file(PUB / "position_scores.csv", scores, record)
    verify_file(PUB / "position_comparisons.csv", contrasts, record)
    verify_file(PUB / "position_outcomes.csv", summarize(evidence), record)
    for r in scores:
        if (r["cohort"], r["phase"], r["project"], r["mode"]) == (
            "multi",
            "passed",
            "Dev-6",
            "both",
        ):
            print(
                r["arm"],
                "old",
                r["old_pair"],
                "of which",
                r["old_exact"],
                "confirmed",
                "new exact evidence",
                r["exact"],
                "recovered",
                r["rescued"],
                "of",
                r["rank1_wrong"],
            )


def main(args):
    if not __debug__:
        raise SystemExit("Require assertions")
    if not args:
        materialize()
    elif len(args) == 3 and args[0] == "--capture":
        materialize(Path(args[1]), False, Path(args[2]))
    elif len(args) == 2 and args[0] in ("record", "--capture"):
        materialize(Path(args[1]), args[0] == "record")
    else:
        raise SystemExit(
            "Use no arguments to replay or --capture folder to compare fresh observations"
        )


if __name__ == "__main__":
    main(sys.argv[1:])
