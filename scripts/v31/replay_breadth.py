"""Replay admission, contrast arithmetic and displacement counts for the fallback trial."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.anchor_trial import GLOBAL
from scripts.v31.breadth_measure import gather
from scripts.v31.breadth_trial import GUARDS
from scripts.v31.indirect import VIEWS
from scripts.v31.matched import LIMIT
from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, pooled
from scripts.v31.order_report import verify_file
from scripts.v31.trial_tables import safe_counts, store, tables, transitions

STEM = "fallback_order"


def validate_window(row, pair):
    rank = row["pre"]
    assert rank["window"] == LIMIT and rank["cap"] == LIMIT - pair["source"]["before"]
    assert 0 <= rank["qualified"] <= min(LIMIT, rank["scanned"])
    assert rank["substitutions"] == rank["preferred_unique"] - rank["original_unique"] >= 0
    assert rank["preferred_unique"] <= min(rank["cap"], rank["qualified"])
    assert row["offers"][0] == row["offers"][1]
    assert len(set(pair["source"].values())) == 1
    for current, label in (("old", "original_unique"), ("new", "preferred_unique")):
        if not row[current]["rejected"]:
            assert row[current]["distinct"] == rank[label]
    if rank["substitutions"] == 0:
        assert rank["before"] == rank["after"]
        assert pair["emissions"][0] == pair["emissions"][1]


def price(project, name, row, pair):
    validate_window(row, pair)
    rank = row["pre"]
    additional = max(rank["scanned"], row["new"]["routed"]) - row["old"]["routed"]
    return dict(
        project=project,
        arm=name,
        **{k: v for k, v in rank.items() if k not in ("before", "after")},
        **{"old_" + k: v for k, v in row["old"].items()},
        **row["new"],
        extra_routes_read=additional,
        accepted_changes=pair["fallback"]["before"] - pair["fallback"]["unchanged"],
    )


def verify_rescue(row, old, both, *, local=False):
    assert row["lost"] == old["lost_hits"] == row["restored"] + row["absent"]
    assert row["new"] == old["new_hits"] == row["retained"] + row["sacrificed"]
    assert row["combined_new"] == both["new_hits"] == row["retained"] + row["additional"]
    assert row["combined_missing"] == both["lost_hits"] == row["absent"] + row["collateral"]
    if local:
        assert "also_missing_at_reordered_line" not in row
    else:
        assert 0 <= row["also_missing_at_reordered_line"] <= row["lost"]
    assert len(bytes.fromhex(row["changed_digest"])) == 32
    assert all(type(v) is int and v >= 0 for k, v in row.items() if k != "changed_digest")


def check_cells(row, previous):
    old = previous["changes"]
    reg = row["order"]["line"]
    exp = row["order"]["anchor"]
    joint = row["both"]
    assert [reg["emissions"][0], exp["emissions"][0]] == previous["emissions"]
    assert [reg["emissions"][0], exp["emissions"][1]] == joint["emissions"]
    for view in VIEWS:
        a, b = (old[view][q] for q in ("before", "after"))
        x, y = (item["changes"][view] for item in (reg, exp))
        mix = joint["changes"][view]
        assert a == x["before"] == mix["before"] and b == y["before"]
        assert mix["after"] == y["after"] == row["switch"][view]["after"]
        assert row["switch"][view]["before"] == x["after"]
        verify_rescue(row["recovered"][view], old[view]["direct"], mix["direct"])


def contrast(arms, name, data):
    for arm, when in (("S2", "before"), ("O2", "after")):
        changed = arms[arm]["order"][name]["changes"]
        for view in VIEWS:
            assert changed[view]["after"] == data[view][when]


def collect(data, reference):
    assert data.keys() == reference.keys() == set(map(str, DEV))
    changes, checks, work, restored = [], [], [], []
    for uid in DEV:
        project = NAMES[uid]
        d = data[str(uid)]
        assert d["project"] == project and set(d["arms"]) == set(GLOBAL)
        for arm in GLOBAL:
            row = d["arms"][arm]
            check_cells(row, reference[str(uid)]["arms"][arm])
            for label, r in (("both", row["both"]), ("guard_at_reorder", row["switch"])):
                changes.extend(
                    transitions(project, label + "." + arm, r["changes"] if label == "both" else r)
                )
            checks.append(safe_counts(project, "both." + arm, row["both"], "global"))
            for rule in GUARDS:
                name = rule + "." + arm
                pair = row["order"][rule]
                changes.extend(transitions(project, name, pair["changes"]))
                work.append(price(project, name, row["counts"][rule], pair))
                checks.append(safe_counts(project, name, pair, "global"))
            for view in VIEWS:
                counts = {k: v for k, v in row["recovered"][view].items() if k != "changed_digest"}
                restored.append(dict(project=project, arm=arm, view=view, **counts))
        for rule in GUARDS:
            effect = d["contrasts"][rule]
            contrast(d["arms"], rule, effect)
            changes.extend(transitions(project, rule + ".S2-to-O2", effect))
    return (
        changes,
        checks,
        pooled(work, ("arm",), lambda r: {}),
        pooled(restored, ("arm", "view"), lambda r: {}),
    )


def run(directory=None):
    previous = json.loads((PUB / "anchor_global.json").read_text())
    data = gather(directory) if directory else json.loads((PUB / (STEM + ".json")).read_text())
    changes, checks, work, rescue = collect(data, previous)
    if directory:
        store(STEM, data)
    tables(STEM, changes, checks, directory is not None)
    verify_file(PUB / "fallback_work.csv", work, directory is not None)
    verify_file(PUB / "fallback_recovery.csv", rescue, directory is not None)
    for r in rescue:
        if r["project"] == "Dev-6":
            print(
                r["arm"],
                r["view"],
                "restored",
                r["restored"],
                "of",
                r["lost"],
                "new losses",
                r["collateral"],
            )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Optional path to global treatments and breadth experiment")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
