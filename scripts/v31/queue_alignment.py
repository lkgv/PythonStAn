"""Reconcile native admissions and the two production pairs still missing in Arrow."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.indirect import VIEWS
from scripts.v31.matched import check, digests
from scripts.v31.native import write
from scripts.v31.native_report import PUB, fingerprint, load
from scripts.v31.order_report import verify_file
from scripts.v31.queue_cost import read
from scripts.v31.queue_effect import TREATMENTS, UID

NAMES = ("H", "S2", "AO2", "AO2_hmenu")
ROWS = ("base", "source_only", "base", "exchange")


def gather(folder):
    entries = {k: read(folder / k, "output") for k in TREATMENTS}
    entries["S2"] = load("blinded", "S2", UID)
    data = {}
    for arm, record in entries.items():
        check(record)
        data[arm] = dict(
            receipts=digests(record),
            receiver=record["receiver"],
            approved=sum(r[5] for r in record["accepted"]),
            applied=record["activation"]["open_seed_accepted"],
            budget=record["local_budget"],
            cpu_s=record["cpu_s"],
        )
    return data


def counts(schedule, data):
    for key, name in zip(NAMES, ROWS, strict=True):
        row = data[key]
        info = row["budget"]
        assert 0 <= row["applied"] <= row["approved"] == 200
        assert info["deferred"] == 0 and info["scheduled"] == info["visited"] == 200
        assert fingerprint(row["receiver"]) == row["receipts"]["receiver"]
        if key in TREATMENTS:
            original = schedule["counterfactual"][key]
            assert row["receipts"] == original["snapshots"]
            assert row["cpu_s"] == original["cpu_s"] and info == original["local"]
        else:
            assert row["receipts"]["accepted"] == schedule["global_controls"]["S2"]["accepted"]
        for view in VIEWS:
            trial = schedule["studies"][name][view]
            scores = trial["before" if key == "H" else "after"]
            yield dict(
                arm=key,
                view=view,
                approved=row["approved"],
                applied=row["applied"],
                local_cpu_ms=info["cpu_used_ms"],
                solver_cpu_s=row["cpu_s"],
                **scores,
            )


def missing(schedule, data):
    remaining = [
        e
        for e in schedule["cases"]
        if e["direction"] == "lost" and e["production"] and not e["stages"]["AO2_hmenu"]["present"]
    ]
    for e in remaining:
        src, dest = e["call"]
        for name in NAMES[1:]:
            matches = [
                r
                for r in data[name]["receiver"]["items"]
                if (r["scope"], r["callee"]) == (src, dest)
            ]
            for r in matches:
                yield dict(
                    arm=name,
                    caller=src,
                    candidate=dest,
                    line=r["line"],
                    statement=r["stmt"],
                    action=r["action"],
                    ports=r["ports"],
                    anchor_closed=int(r["anchor_closed"]),
                    tags="+".join(r["raw"]),
                    raw_in_h=int(e["stages"]["H"]["raw"]),
                    prelocal_in_h=int(e["reference"]["global_raw"]),
                )


def run(folder=None):
    dest = PUB / "arrow_admissions.json"
    source = json.loads((PUB / "arrow_schedule.json").read_text())
    data = gather(folder) if folder else json.loads(dest.read_text())
    scores = list(counts(source, data))
    rows = list(missing(source, data))
    if folder:
        if dest.exists() and data != json.loads(dest.read_text()):
            raise ValueError("Changed admissions")
        write(dest, data)
    verify_file(PUB / "arrow_scores.csv", scores, folder is not None)
    verify_file(PUB / "arrow_unrecovered.csv", rows, folder is not None)
    print("Arrow", len(scores), "score rows and", len(rows), "proposal statuses reviewed")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use optional instrument folder")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
