"""Join expression-span witnesses *after* signed source-cap reconstruction.

Placement, admission and a matching export can describe different mechanisms.
Report each stage independently. A cap exclusion does not establish additional
counterfactual recall, even if the proposed symbol is dynamically observed.
"""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import sys
from types import MappingProxyType

from scripts.s3 import seeds
from scripts.s3.seed_ports import prove, reason
from scripts.v31.native import write
from scripts.v31.native_report import PUB
from scripts.v31.s3_solve import filename
from scripts.v31.s3_tables import collect, emit

PORTS = PUB / "scale3_placement.json"
POLICIES = MappingProxyType({"P0": "static", "L": "model"})
CAUSES = ("empty", "no_ir", "source_veto", "no_unique_open", "cap", "native_group", "placed")


def selection(groups):
    return [r for g in groups for r in g["arms"] if r["k"] == 200 and r["label"] in POLICIES]


def build_ports(path, tag, arms):
    data = {}
    for item in arms:
        p = filename(path, tag + "_ports", item["mode"], item["uid"], item["label"], 200)
        evidence = json.loads(p.read_bytes())
        assert evidence["receipt"] == item["receipt"]
        data[item["receipt"]] = evidence
    write(PORTS, data)


def verify(proof, arm):
    assert proof["receipt"] == arm["receipt"]
    for key in ("uid", "mode", "label", "k"):
        assert arm[key] == proof[key]
    assert proof["refused"] <= proof["candidates"] and proof["contracts_ns"] <= proof["cpu_ns"]
    assert proof["replayed"] == bool(proof["stats"].get("cap_reached") or
                                     proof["stats"].get("incomplete native group"))
    prove(proof["rows"], proof["stats"], proof["replayed"])
    used = 0
    for row in proof["rows"]:
        assert proof["replayed"] == (row["eligible"] is not None)
        assert row["earlier_atoms"] == used and row["route"] == reason(row, used, 200)
        assert 0 <= row["placed"] <= row["size"] <= 3
        used += row["placed"]


def count(proof, choices):
    items = proof["rows"]
    kind = POLICIES[proof["label"]]
    assert {row["ticket"] for row in items} == choices.keys()
    counters = Counter()
    for row in items:
        choice = choices[row["ticket"]]
        candidate = choice[kind]
        assert choice["positions"] == row["physical"] and row["size"] == candidate["n"]
        if row["route"] == "cap":
            assert row["size"] + row["earlier_atoms"] > 200 and row["eligible"] == 1
        update(counters, row, candidate)
    matched = counters["selected"]
    assert sum(counters["matched_"+k] for k in CAUSES) == matched
    assert sum(counters["offered_"+k] for k in CAUSES) == len(items)
    return {k: counters[k] for k in sorted(fields())}


def update(c, row, candidate):
    c["offered_"+row["route"]] += 1
    c["targets"] += row["size"]
    c["atoms_placed"] += row["placed"]
    if not candidate["selected"]:
        return
    c["selected"] += 1
    c["matched_"+row["route"]] += 1
    c["observed_admission"] += int(candidate["accepted"])
    c["observed_export"] += int(candidate["recovered"])
    if row["route"] == "cap":
        c["cap_already_recovered"] += int(candidate["recovered"])
        c["cap_without_matching_export"] += int(not candidate["recovered"])
    if row["route"] == "placed":
        if candidate["accepted"]:
            c["placed_admitted"] += 1
            c["placed_admitted_and_exported"] += int(candidate["recovered"])
        else:
            c["placed_no_admission"] += 1


def fields():
    cols = ["selected", "targets", "atoms_placed", "observed_admission", "observed_export",
            "cap_already_recovered", "cap_without_matching_export", "placed_no_admission",
            "placed_admitted", "placed_admitted_and_exported"]
    return [*cols, *(prefix+k for k in CAUSES for prefix in ("offered_", "matched_"))]


def metrics(arms, data, projects):
    assert {a["receipt"] for a in arms} == data.keys()
    for arm in arms:
        proof = data[arm["receipt"]]
        verify(proof, arm)
        count_by = count(proof, projects[arm["uid"], arm["mode"]])
        yield dict(uid=arm["uid"], mode=arm["mode"], arm=arm["label"], tickets=len(proof["rows"]),
                   **count_by, fallback_stop=proof["stats"].get("cap_reached", 0) - count_by["offered_cap"],
                   prefix_replayed=int(proof["replayed"]), diagnostic_cpu_ns=proof["cpu_ns"],
                   diagnostic_wall_s=proof["elapsed"], candidate_checks=proof["candidates"],
                   refused=proof["refused"], contracts_cpu_ns=proof["contracts_ns"])


def release(groups, base=None, tag="s2r"):
    arms = selection(groups)
    if base:
        build_ports(base, tag, arms)
    rows = list(metrics(arms, json.loads(PORTS.read_bytes()), seeds.load()))
    assert len(rows) == 36
    assert sum(r["tickets"] for r in rows) == 4*(3937+630)
    emit("placement", rows, bool(base))


if __name__ == "__main__":
    if not __debug__ or (sys.argv[1:] and (len(sys.argv) != 4 or sys.argv[1] != "--build")):
        raise ValueError("Use --build STAGING TAG or no arguments to verify the released evidence")
    args = (Path(sys.argv[2]), sys.argv[3]) if sys.argv[1:] else ()
    release(collect(), *args)
