"""Reconcile Arrow's menu, query, raw-edge and published client counts."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from scripts.v31.indirect import VIEWS
from scripts.v31.intervention import validate
from scripts.v31.matched import LIMIT
from scripts.v31.native import write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.queue_cost import counts
from scripts.v31.queue_effect import TREATMENTS, UID, generate
from scripts.v31.queue_focus import focus
from scripts.v31.queue_stage import BUDGETS


def check_selection(name, receipt, menus, chosen, expected=LIMIT):
    natural = receipt["natural"]
    pool = {r["key"]: r for r in receipt["pool"]}
    arm = name.split("_")[0]
    assert len(natural) == len(set(natural)) == LIMIT
    assert len(pool) == len(receipt["pool"]) == (LIMIT if name == arm else LIMIT * 2)
    assert [pool[k]["source"] for k in natural] == menus[arm][str(LIMIT)]
    assert [r["source"] for r in pool.values()] == menus[arm][str(len(pool))]
    assert receipt["selected"] == chosen and set(chosen) <= pool.keys()
    assert expected in (LIMIT, LIMIT - 1) and len(chosen) == len(set(chosen)) == expected
    assert receipt["local"]["scheduled"] == receipt["local"]["visited"] == expected
    assert receipt["local"]["deferred"] == 0
    keys = [r["query"] for r in receipt["work"]]
    assert len(keys) == len(set(keys)) and set(keys) <= set(chosen)
    for r in receipt["work"]:
        assert len(r["plus"]) <= r["adds"] and len(r["minus"]) <= r["removes"]


def summaries(data):
    results = data["counterfactual"]
    assert set(results) == set(TREATMENTS)
    h, a, t = (results[n] for n in TREATMENTS)
    assert t["natural"] == a["natural"]
    assert t["before"] == a["before"]
    assert t["snapshots"]["accepted"] == a["snapshots"]["accepted"]
    for k in TREATMENTS:
        r = results[k]
        prior = h if k == "AO2_hmenu" else r
        check_selection(k, r, data["menus"], prior["natural"])
        if k != "AO2_hmenu":
            assert not r["compared"], ("measurement drift", k, r["compared"])
        assert r["snapshots"]["accepted"] == data["global_controls"][k.split("_")[0]]["accepted"]
        yield counts(k, r)


def check_case(c, records):
    uid = c["id"]
    assert len(bytes.fromhex(uid)) == 32
    if c["production"]:
        assert uid == fingerprint(c["call"])
    else:
        assert c["call"] is None
    for k, stage in c["stages"].items():
        visits = records[k]["work"]
        assert stage["first_added"] == [i for i, w in enumerate(visits, 1) if uid in w["plus"]]
        if stage["exact"]:
            assert stage["present"]
    for name, arm in (("reference", "H"), ("counterpart", "AO2")):
        stage = c["stages"][arm]
        assert stage["present"] == c[name]["final_export"]
        assert stage["raw"] == c[name]["final_raw"]
        assert stage["exact"] == c[name]["exact"]
    assert c["direction"] in ("gained", "lost")
    assert c["stages"]["H"]["present"] == (c["direction"] == "lost")
    assert c["stages"]["AO2"]["present"] == (c["direction"] == "gained")


def subset(items, view):
    return [c for c in items if view == "All" or c["production"]]


def changes(cases):
    return Counter(c["direction"] for c in cases)


def check_direct(row, plus, minus):
    assert row["new_hits"] == plus and row["lost_hits"] == minus


def change_row(data, view):
    cases = subset(data["cases"], view)
    added = subset(data["more"], view)
    removed = subset(data["missing"], view)
    by_arm = data["studies"]
    base = changes(cases)
    static = changes(subset(data["source_changes"], view))
    remaining = changes([r for r in cases if r["stages"]["AO2_hmenu"]["present"]])
    recovered = remaining["lost"]
    retained = remaining["gained"]
    still = base["lost"] - recovered
    sacrificed = base["gained"] - retained
    check_direct(by_arm["base"][view]["direct"], base["gained"], base["lost"])
    check_direct(by_arm["source_only"][view]["direct"], static["gained"], static["lost"])
    check_direct(
        by_arm["exchange"][view]["direct"], recovered + len(added), sacrificed + len(removed)
    )
    check_direct(by_arm["residual"][view]["direct"], retained + len(added), still + len(removed))
    return dict(
        view=view,
        original_loss=base["lost"],
        restored=recovered,
        still_missing=still,
        original_gain=base["gained"],
        retained=retained,
        forgone=sacrificed,
        other_gain=len(added),
        other_loss=len(removed),
    )


def overlap(menus):
    required = {"H", "S2", "AO2"}
    assert set(menus) == required
    for size in BUDGETS:
        sets = {k: set(x[str(size)]) for k, x in menus.items()}
        assert all(len(s) == size for s in sets.values())
        for arm, reference in (("AO2", "H"), ("S2", "H"), ("AO2", "S2")):
            yield dict(
                size=size,
                arm=arm,
                reference=reference,
                common=len(sets[arm] & sets[reference]),
                recovered_at_400=len(set(menus[arm]["400"]) & set(menus[reference]["200"])),
            )


def validate_results(data):
    assert data["project"] == UID and data["limit"] == LIMIT
    for trial in data["studies"].values():
        validate(trial)
    codes = [e["id"] for t in ("cases", "more", "missing") for e in data[t]]
    assert len(codes) == len(set(codes))
    for c in data["cases"]:
        check_case(c, data["counterfactual"])
    return list(summaries(data)), list(overlap(data["menus"])), [change_row(data, v) for v in VIEWS]


def run(path=None):
    dest = PUB / "arrow_schedule.json"
    result = generate(path) if path else json.loads(dest.read_text())
    work, menu, effects = validate_results(result)
    if path:
        if dest.exists() and fingerprint(result) != fingerprint(json.loads(dest.read_text())):
            raise ValueError("different schedule results")
        write(dest, result)
    for label, rows in (
        ("effort", work),
        ("overlap", menu),
        ("routing", effects),
        ("focus", focus(result)),
    ):
        verify_file(PUB / f"arrow_{label}.csv", rows, path is not None)
    for row in effects:
        print("Arrow", row)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Enable checks. Optional path to completed Arrow journals")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
