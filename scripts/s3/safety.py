"""Stratify negative retention by roots and give every observed counterexample.

This report is downstream of classification. It does not modify client verdicts.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from scripts.s3 import negative_segments as segments
from scripts.v31.fp_domain import digest
from scripts.v31.native import canonical, write
from scripts.v31.native_report import PUB
from scripts.v31.s3_graph import included
from scripts.v31.s3_tables import collect, emit

ROOTS = ("closed", "convention", "inclusive")
PATH = PUB / "scale3_library_negative_names.json"


def signed(base, tag, r):
    p = base / tag / "library" / str(r["uid"]) / (r["label"] + "_" + str(r["k"]) + ".json")
    raw = json.loads(p.read_bytes())
    assert digest(raw) == r["receipt"]
    tables = raw["projection"]["policies"]
    assert tables["closed"].keys() == tables["convention"].keys() == tables["inclusive"].keys()
    groups = {}
    for policy in ROOTS:
        names = {canonical(q) for q, v in tables[policy].items() if included(r["uid"], "Production", q)
                 and v == "CERTIFIED_UNREACHABLE"}
        groups[policy] = sorted(names)
    groups["withdrawal"] = dict(withdrawal(raw), classes=segments.partition(raw))
    return groups


def withdrawal(raw):
    reach = raw["reach"]
    prior = {q for q, result in reach["before"].items() if result == "CERTIFIED_UNREACHABLE"
             and included(raw["uid"], "Production", q)}
    final = {q for q, result in reach["after"].items() if result == "CERTIFIED_UNREACHABLE"
             and included(raw["uid"], "Production", q)}
    reasons = Counter(reach["withdrawn"][q] for q in prior - final)
    assert final <= prior
    assert sum(reasons.values()) + len(final) == len(prior)
    return dict(raw=len(prior), protected=len(final), removed=len(prior-final),
                selected="after" if raw["verify_negatives"] else "before", reasons=dict(reasons))


def causes(rows, ledger):
    for r in rows:
        if r["roots"] != "convention":
            continue
        item = ledger[r["treatment"]]["withdrawal"]
        assert item["raw"] - item["protected"] == item["removed"] == sum(item["reasons"].values())
        assert item["selected"] == ("before" if r["arm"] in ("C0", "CL") else "after")
        yield dict(uid=r["uid"], arm=r["arm"], k=r["k"], raw_native=item["raw"],
                   protected_native=item["protected"], removed=item["removed"], scored_stage=item["selected"],
                   convention=r["retained"], inclusive=len(ledger[r["treatment"]]["inclusive"]),
                   reasons=json.dumps(item["reasons"], sort_keys=True), receipt=r["treatment"])


def roster(groups, base, tag):
    out = {}
    for g in groups:
        if g["mode"] != "library":
            continue
        for r in g["arms"]:
            out[r["receipt"]] = signed(base, tag, r)
    return out


def surfaces(groups, witnesses):
    used = set()
    for g in groups:
        if g["mode"] != "library":
            continue
        for r in g["arms"]:
            by = witnesses[r["receipt"]]
            assert set(by["inclusive"]) <= set(by["convention"])
            used.add(r["receipt"])
            for policy in ROOTS:
                yield validate(r, policy, by)
    assert used == set(witnesses)


def validate(r, policy, by):
    data = r["views"]["Production"]
    native = data["negatives"]["native"]["combined"]
    outcome = data["negatives"][policy + "_policy"]
    names = by[policy]
    assert names == sorted(set(names)) and digest(names) == outcome["digest"]
    assert outcome["retained"] == len(names)
    assert outcome["false_silence_count"] == len(outcome["missed"])
    assert set(outcome["missed"]) <= set(names)
    nested = {q for q in names if ".<locals>." in q}
    private = {q for q in set(names)-nested if q.split(".")[-1].startswith("_")
               and not q.split(".")[-1].startswith("__")}
    assert len(private) == outcome["private"] and len(nested) == outcome["nested"]
    exposure = r["execution"]["exposure"]
    return dict(uid=r["uid"], arm=r["label"], k=r["k"], roots=policy,
                externally_opened=exposure.get("declared_external", 0),
                private_omitted=exposure.get("private_omitted", 0),
                retained=len(names), private=len(private), nested=len(nested),
                other=len(names)-len(private)-len(nested), checked=outcome["checked"],
                false_silence_count=len(outcome["missed"]), omitted_native=native["omitted"],
                checked_native=native["checked"], false_silences_native=native["false_silences"],
                missed=json.dumps(outcome["missed"], separators=(",", ":")),
                treatment=r["receipt"], named_set=outcome["digest"])


def summary(rows):
    for arm in sorted({r["arm"] for r in rows if r["k"] == 200}):
        for policy in ROOTS:
            batch = [r for r in rows if r["arm"] == arm and r["roots"] == policy and r["k"] == 200]
            counts = Counter()
            for r in batch:
                counts.update({k: r[k] for k in ("retained", "private", "nested", "other", "checked",
                                                "false_silence_count", "false_silences_native")})
            yield dict(arm=arm, roots=policy, projects=len(batch),
                       projects_retaining=sum(r["retained"] > 0 for r in batch), **counts)


def exceptions(groups):
    for g in groups:
        for r in g["arms"]:
            for view, panel in r["views"].items():
                base = dict(uid=g["uid"], mode=g["mode"], arm=r["label"], k=r["k"], view=view)
                vals = panel["values"]
                assert len(panel["resolved"]) == vals["external"]
                assert vals["residual"] + vals["external"] == vals["closed_violations"]
                for field in ("flags", "resolved"):
                    for data in panel[field]:
                        if field == "resolved":
                            category = "ancestry"
                        else:
                            category = "exit" if data["dead"] else "type"
                        yield dict(**base, category=category, evidence=data)
                for method in (*ROOTS, "native", "all_functions"):
                    if method in ROOTS:
                        missed = panel["negatives"][method + "_policy"]["missed"]
                    else:
                        missed = panel["negatives"][method]["combined"]["failures"]
                    for name in missed:
                        yield dict(**base, category=method + "_silence", evidence=name)


def release(groups, base=None, tag="s2r"):
    build = base is not None
    if build:
        write(PATH, roster(groups, base, tag))
    ledger = json.loads(PATH.read_bytes())
    rows = list(surfaces(groups, ledger))
    assert len(rows) == 423
    emit("library_retention", rows, build)
    emit("library_withdrawals", causes(rows, ledger), build)
    emit("negative_segments", segments.report(rows, ledger), build)
    emit("library_retention_summary", summary(rows), build)
    out = PUB / "scale3_flags.json"
    findings = list(exceptions(groups))
    if build:
        write(out, findings)
    assert json.loads(out.read_bytes()) == findings
    print("flag records, including alternative policies and ancestry resolutions", len(findings))


if __name__ == "__main__":
    if not __debug__ or (sys.argv[1:] and (len(sys.argv) != 4 or sys.argv[1] != "--build")):
        raise ValueError("Use --build STAGING TAG or no arguments")
    args = (Path(sys.argv[2]), sys.argv[3]) if sys.argv[1:] else ()
    release(collect(), *args)
