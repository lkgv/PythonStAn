"""Repeatability and failure locations of the post-solve source-independent read."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import sys

from scripts.s3.origin_capture import ARMS, TAG
from scripts.s3.origin_join import failures
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_results import compact
from scripts.v31.s3_solve import filename
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_tables import collect, emit, read

FILE = PUB / "scale3_origin_evidence.json"


def category(stored, projected):
    if not projected["closed"] or projected["empty"]:
        return "incomplete"
    if stored["empty"]:
        return "empty_to_closed"
    if not stored["closed"]:
        return "open_to_closed"
    if stored["exact"] != projected["exact"]:
        return "changed_closed"
    return "same_closed"


def assess(value):
    assert not (value["closed"] and value["ports"])
    assert value["ports"] >= 0
    assert value["empty"] == (not any((value["ports"], value["exact"], value["speculative"])))
    assert all(value[k] == sorted(set(value[k])) for k in ("exact", "speculative"))


def chain(item):
    stored, projected = item["stored"], item["projected"]
    assess(stored)
    assess(projected)
    inputs = Counter()
    for st in item["writers"]:
        for operand in st["operands"]:
            if not operand["present"]:
                inputs["unindexed"] += 1
                continue
            for tag in ("stored", "projected"):
                assess(operand[tag])
            next_value = operand["projected"]
            kind = "empty" if next_value["empty"] else ("closed" if next_value["closed"] else "open")
            inputs[kind] += 1
    return dict(origin=category(stored, projected), writers=len(item["writers"]), inputs=compact(inputs),
                stored_exact=compact(stored["exact"]), stored_ports=stored["ports"],
                projected_exact=compact(projected["exact"]), bindings=compact(item["bindings"]),
                statements=compact([[st["line"], st["kind"]] for st in item["writers"]]))


def explain(case, matches):
    if matches and len(case["traces"]) == len(case["records"]) == 1:
        return chain(case["traces"][0])
    reason = "different_types" if not matches else "ambiguous_or_missing"
    return dict(origin=reason, writers="", inputs="", stored_exact="", stored_ports="",
                projected_exact="", bindings="", statements="")


def comparisons(proof, record):
    uid, mode, arm = (proof[k] for k in ("uid", "mode", "label"))
    identity = dict(uid=uid, mode=mode, arm=arm)
    assert record["label"] == f"{uid}:{mode}:{arm}:200"
    assert record["source"] == proof["inputs"] and record["comparison"] == proof["receipt"]
    expected = proof["signatures"]
    assert record["signature_set"].keys() == expected.keys()
    equal = {k: int(record["signature_set"][k] == v) for k, v in sorted(expected.items())}
    stats = record["costs"]
    assert 0 < stats["solver_cpu_ns"] <= stats["cpu_ns"] <= stats["process_ns"] and record["cpu_ns"] > 0
    summary = dict(**identity, **equal, equal=all(equal.values()), scopes=record["scopes"],
                   values=record["distinct_values"], solver_cpu=stats["solver_cpu_ns"]/1e9,
                   treatment_cpu=stats["process_ns"]/1e9, read_cpu=record["cpu_ns"]/1e9,
                   inputs=record["source"], original=proof["receipt"], reproduction=record["artifact"],
                   sample=digest(record))
    failures_by_site = failures(proof)
    assert [tuple(item["site"]) for item in record["cases"]] == sorted(failures_by_site)
    details = []
    for item in record["cases"]:
        mod, scope, name = key = tuple(item["site"])
        f = failures_by_site[key]
        details.append(dict(**identity, module=mod, scope=scope, name=name, production=int(f["production"]),
                            predicted=compact(f["predicted"]), missing=compact(f["missed"]),
                            **explain(item, equal["types"]), trace=digest(item)))
    return summary, details


def release(base=None):
    selected = [r for group in collect() if group["uid"] in PANEL
                for r in group["arms"] if r["k"] == 200 and r["label"] in ARMS]
    assert len(selected) == 18
    if base:
        use(FILE, [read(filename(base, TAG+"_sample", r["mode"], r["uid"], r["label"], 200)) for r in selected])
    records = read(FILE)
    runs, details = [], []
    for proof, evidence in zip(selected, records, strict=True):
        row, cases = comparisons(proof, evidence)
        runs.append(row)
        details.extend(cases)
    assert len(set(r["reproduction"] for r in runs)) == len(runs)
    emit("reproducibility", runs, base is not None)
    emit("origin_locations", details, base is not None)


if __name__ == "__main__":
    if not __debug__ or (sys.argv[1:] and (len(sys.argv) != 3 or sys.argv[1] != "--build")):
        raise ValueError("Use --build STAGING or no arguments")
    release(Path(sys.argv[2]) if sys.argv[1:] else None)
