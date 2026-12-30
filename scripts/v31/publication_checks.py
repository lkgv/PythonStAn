"""Publish before/after counts from a single immutable native view per treatment."""

import json
import sys
from collections import Counter

from scripts.v31.native import ART, DEV, NAMES, is_test, write
from scripts.v31.native_report import PUB
from scripts.v31.profile import csv_rows


def populations(log):
    for label in ("Production", "All"):
        prod = label == "Production"
        changed = [d for d in log["changes"] if not prod or not is_test(d["site"][0])]
        groups = ["production"] if prod else ["production", "test"]
        count = Counter()
        for key in groups:
            count.update(log["counts"][key])
        reasons = Counter((x["heuristic"], x["formal"]) for x in changed)
        assert count["old_closed"] - count["guarded_closed"] == len(changed)
        assert reasons[False, False] == 0
        yield dict(
            project=log["project"],
            arm=log["arm"],
            view=label,
            **count,
            heuristic_only=reasons[True, False],
            open_callers_only=reasons[False, True],
            both=reasons[True, True],
        )


def report(log):
    before, after = log["before"]["inclusion"], log["after"]["inclusion"]
    for field in (
        "total_sites",
        "covered_sites",
        "covered_inclusion_hits",
        "normal_exit_checked_funcs",
    ):
        assert before[field] == after[field]
    return dict(
        project=log["project"],
        arm=log["arm"],
        width=before["mean_type_width"],
        checked=before["covered_sites"],
        covered_hits=before["covered_inclusion_hits"],
        closed_before=before["certified_closed_sites"],
        closed_after=after["certified_closed_sites"],
        missed_before=before["certified_closed_violations"],
        missed_after=after["certified_closed_violations"],
        exit_checks=after["normal_exit_checked_funcs"],
        exit_flags=after["normal_exit_dead_violations"],
    )


def export(full):
    uids = DEV if full else (17, 28)
    arms = ("B", "H", "AO2", "U") if full else ("B", "H")
    counts, summary = [], []
    for uid in uids:
        for arm in arms:
            row = json.loads((ART / f"stage3/typecheck0/{arm}/{uid}.json").read_text())
            counts.extend(populations(row))
            summary.append(report(row))
    part = "dev6" if full else "pilot"
    csv_rows(PUB / f"types_{part}.csv", counts)
    csv_rows(PUB / f"inclusion_{part}.csv", summary)
    print(part, len(summary), "comparisons")


def interventions():
    out = []
    for uid in (17, 28):
        for rule in ("all", "none", "omit", "focus"):
            row = json.loads((ART / f"stage3/interventions/{uid}-{rule}.json").read_text())
            assert row["project"] == NAMES[uid]
            row["anchors"] = [dict(caller=r[0], line=r[1], stmt=r[2]) for r in row.pop("matched")]
            out.append(row)
    write(PUB / "seed_interventions.json", out)


if __name__ == "__main__":
    if sys.argv[1:] not in (["pilot"], ["dev6"]):
        raise SystemExit("pilot or dev6")
    export(sys.argv[1] == "dev6")
    interventions()
