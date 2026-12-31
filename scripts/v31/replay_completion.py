"""Replay 30 final queue states against both shorter CPU windows."""

from __future__ import annotations

import sys
from pathlib import Path

from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import COMMON, PUB, pooled, valid
from scripts.v31.order_report import verify_file
from scripts.v31.queue_checks import (
    check_timing,
    line_supported,
    measurement,
    originals,
    validate_paths,
)
from scripts.v31.queue_completion import LIMITS, VIEWS, gather
from scripts.v31.replay_micro import read
from scripts.v31.trial_tables import store

STEM = "queue_completion"


def paths(uid, arm, entries):
    for q in entries:
        pair = (q["caller"], q["callee"])
        lines = q["sites"]
        status = q["states"]
        yield dict(
            project=NAMES[uid],
            arm=arm,
            caller=pair[0],
            callee=pair[1],
            production=int(valid("Production", pair)),
            sites=len(lines),
            statements=" ".join(str(s["stmt"]) for s in lines),
            lines=" ".join(str(s["line"]) for s in lines),
            ambiguous=int(any(len(s["candidates"]) > 1 for s in lines)),
            trajectory="".join("Y" if s["export"] else "-" for s in status),
            pending="".join(
                "Y" if any(s[k] for s in lines) else "-"
                for k in ("short_pending", "mid_pending", "long_pending")
            ),
            final_on_line=int(bool(status[-1]["at"])),
            final_supported_line=int(line_supported(q)),
            final_exact=int(status[-1]["exact"]),
            final_raw=int(status[-1]["raw"]),
            final_H=int(status[-1]["heuristic"]),
            final_A=int(status[-1]["policy"]),
        )


def reports(data):
    assert set(data) == set(map(str, DEV))
    previous = [originals(n) for n in LIMITS]
    summaries = []
    perf = []
    detail = []
    for uid in DEV:
        assert set(data[str(uid)]) == set(COMMON)
        for arm in COMMON:
            row = data[str(uid)][arm]
            check_timing(uid, arm, row["runs"], previous)
            validate_paths(uid, row["paths"])
            detail.extend(paths(uid, arm, row["paths"]))
            last = row["runs"][-1]
            perf.append(
                dict(
                    project=NAMES[uid], arm=arm, extended=int(last["limit"] == 3600), **last["perf"]
                )
            )
            for view in VIEWS:
                for i, (metrics, _, _) in enumerate(previous):
                    summaries.append(measurement(uid, arm, row, view, i, metrics))
    return {
        "": pooled(summaries, ("arm", "view", "from_s"), lambda _: {}),
        "_runs": pooled(perf, ("arm",), lambda _: {}),
        "_paths": detail,
    }


def run(root=None):
    data = gather(root) if root else read(STEM)
    tables = reports(data)
    if root:
        store(STEM, data)
    for suffix, rows in tables.items():
        verify_file(PUB / (STEM + suffix + ".csv"), rows, bool(root))
    for r in tables[""]:
        if r["project"] == "Dev-6" and r["view"] == "Production":
            print(
                r["arm"],
                r["from_s"],
                r["short_hits"],
                "to",
                r["long_hits"],
                "source",
                r["source_recovered"],
                "gained",
                r["source_lost"],
                "lost",
                r["source_still_missing"],
                "missing",
                r["missing_still_deferred"],
                "deferred",
            )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use assertions with an optional queue extension root")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
