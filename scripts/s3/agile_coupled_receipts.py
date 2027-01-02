"""Offline audit of sealed coupled native runs on the nine development projects.

Collect reads *finished* private receipts. Verify consumes the resulting
public CSVs alone. No model client, solver, benchmark tree or trace is opened
by the public verifier. A cell that is missing stays missing.
"""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path

PUB = Path(__file__).resolve().parents[2] / "artifacts/v31/public"
IDS = (6, 15, 17, 23, 28, 39, 40, 41, 46)
# Historical pilot controls remove exactly one source family, or replace
# its selection while leaving the base roster and treatment fixed.
VARIANTS = (
    "Pre11",
    "Static11",
    "Pre13",
    "Expand13",
    "Pre14",
    "Pre15",
    "Pre16",
    "Pre17",
    "Pre18",
    "Pre19",
    "Pre20",
    "Pre21",
    "Pre22",
    "Pre23",
    "Pre24",
    "Add24",
    "Veto24",
    "Pre25",
    "Pre29",
    "Pre31",
    "Static31",
    "All31",
)
ARMS = ("B", "U", "P0", "C0", "NoV", "-V", "L", "CL", "Allocate", "Scan", *VARIANTS)
COMPARE = (
    ("L", "Allocate"),
    ("L", "P0"),
    ("L", "-V"),
    ("L", "NoV"),
    ("L", "Scan"),
    ("L", "CL"),
    ("P0", "C0"),
    ("-V", "NoV"),
    ("P0", "U"),
    ("L", "B"),
    ("CL", "C0"),
    ("Allocate", "Scan"),
    *(("L", control) for control in VARIANTS),
)
CHANNELS = ("exported", "exact", "joint", "raw")
ARTIFACTS = ("cells", "pairs", "strata")
FIELDS = (
    "labels",
    "exported",
    "exported_hits",
    "exact_hits",
    "joint_hits",
    "raw_hits",
    "client_only_hits",
    "closed",
    "raw_flags",
    "residual",
    "dead",
    "checked",
    "omitted",
    "negatives",
    "false_silences",
    "external",
)
DURATIONS = (
    "contracts_cpu_ns",
    "property_cpu_ns",
    "commit_cpu_ns",
    "propagate_cpu_ns",
    "local_cpu_ns",
)
COSTS = (
    "eligible",
    "scheduled",
    "visited",
    "interpreted",
    "oversize",
    "deadline",
    "watchdog",
    "truncated",
    "mixed",
    "active",
    "attempts",
    "admissions",
    "property_sites_examined",
    "property_shape_refused",
    "property_candidates_attempted",
    "property_candidates_refused",
    "property_candidates_admitted",
    "property_directed_attempts",
    "choices",
    "proof_writes",
)


def read(p):
    return json.loads(p.read_bytes())


def sha(p):
    return sha256(p.read_bytes()).hexdigest()


def digest(data):
    return sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def table(stem, k):
    assert stem.isalnum() and stem.startswith("s6") and k in ARTIFACTS
    return PUB / f"scale3_agile_{stem}_{k}.csv"


def save(path, rows):
    assert rows
    with path.open("x", newline="", encoding="utf8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(path.name, len(rows), sha(path), flush=True)


def records(path):
    with path.open(newline="", encoding="utf8") as f:
        return list(csv.DictReader(f))


def stamp(tag, u, mode, arm):
    assert u in IDS and mode in ("full", "library") and arm in ARMS and tag.isalnum()
    return dict(build=tag, uid=u, mode=mode, arm=arm)


def metrics(view):
    v = view["values"]
    z = view["negative"]["all_functions"]["combined"]
    data = {k: v[k] for k in FIELDS}
    assert len(view["type_audit"]["flags"]) == data["residual"]
    data.update(
        expanded_checked=z["checked"],
        expanded_omitted=z["omitted"],
        expanded_negatives=z["negatives"],
        expanded_false=z["false_silences"],
    )
    return data


def pairs(d, k):
    return set(map(tuple, d["sets"][k]))


def extract(root, snapshot, path, ident):
    d = read(path)
    tag = ident["build"]
    u = ident["uid"]
    mode = ident["mode"]
    arm = ident["arm"]
    assert (d["uid"], d["mode"], d["arm"]) == (u, mode, arm)
    assert (d["engine"], d["seal"], d["source"]) == snapshot
    raw = root / "coupled-results" / tag / mode / path.name
    assert d["record"] == sha(raw)
    obs = set(map(tuple, d["observed"]))
    assert d["inventory"] == digest(sorted(obs))
    views = d["views"]
    assert set(views) == ({"Production", "All"} if mode == "full" else {"Production"})
    report = metrics(views["Production"])
    assert len(obs) == report["labels"]
    for key in CHANNELS:
        exports = pairs(d, key)
        assert len(exports & obs) == report[key + "_hits"]
        if key == "exported":
            assert len(exports) == report[key]
        else:
            report[key + "_total"] = len(exports)
    report.update(stamp(tag, u, mode, arm))
    meter = d["metrics"]
    assert meter["settled"] and not meter["exhausted"]
    signs = d["signatures"]
    quotas = meter["costs"]
    grants = {k: v[1] for k, v in quotas.items()}
    plan = meter["legacy"] or [0, 0, 0]
    assert sum(grants.values()) == meter["choices"]
    z = meter["allchecks"]
    t = meter["test_counts"]
    report.update({k: meter.get(k, 0) for k in (*DURATIONS, *COSTS)})
    report.update(
        settled=1,
        exhausted=0,
        solver_ns=round(meter["solver"] * 1e9),
        cpu_ns=round(meter["cpu"] * 1e9),
        process_ns=round(meter["total"] * 1e9),
        primary=t.get("property_primary_attempts", 0),
        extension=t.get("property_extension_attempts", 0),
        enumeration_ns=t.get("property_enumerated_check_ns", 0),
        extension_ns=t.get("property_extension_check_ns", 0),
        witness_ns=z.get("cpu_ns", 0),
        producer_ns=z.get("producer_cpu_ns", 0),
        producers=z.get("producer_attempts", 0),
        accepted=z.get("producer_accepted", 0),
        covered=z.get("producer_covered", 0),
        refused=z.get("producer_refused", 0),
        groups=sum(v[0] for v in quotas.values()),
        offered_total=meter["attempts"] + meter["property_candidates_attempted"] + meter["choices"],
        base_seeds=plan[0],
        base_questions=plan[1],
        base_members=plan[2],
        independent_certificates=sum(meter["proofs"].values()),
        exact_events=sum(meter["credits"].values()),
        grant_sha=digest([plan, grants]),
        roster_sha=meter["roster"],
        engine_sha=d["engine"],
        seal_sha=d["seal"],
        record_sha=d["record"],
        score_sha=sha(path),
        baseline_sha=d["baseline"],
        source_sha=d["source"],
        labels_sha=d["inventory"],
        roles_sha=signs["roles"],
        query_sha=signs["queries"],
        selection_sha=signs["selection"],
        frame_sha=signs["frames"],
        type_sha=signs["types"],
    )
    line = {**ident, **report}
    strata = [dict(**ident, view=view, **metrics(detail)) for view, detail in views.items()]
    return line, strata, d


def contrast(left, right):
    for field in ("uid", "mode", "seal", "inventory", "observed", "source", "engine", "baseline"):
        assert left[field] == right[field]
    gold = set(map(tuple, left["observed"]))
    result = {}
    for k in CHANNELS:
        a, b = pairs(left, k), pairs(right, k)
        wins = (a - b) & gold
        losses = (b - a) & gold
        result.update(
            {
                k + "_add": len(a - b),
                k + "_drop": len(b - a),
                k + "_gain": len(wins),
                k + "_loss": len(losses),
                k + "_shared": len(a & b & gold),
                k + "_delta_sha": digest([sorted(wins), sorted(losses)]),
            }
        )
    return result


def harvest(root, tag):
    assert tag.isalnum()
    lock = root / "snapshots" / tag / "seal.json"
    pin = sha(lock)
    spec = read(lock)
    approved = set(map(tuple, spec["cells"]))
    assert approved and len(approved) == len(spec["cells"])
    for u, m, a in approved:
        stamp(tag, u, m, a)
    for u, mode in sorted({(p, m) for p, m, _ in approved}):
        records_by_arm = {}
        snapshot = spec["engine"], pin, spec["sources"][str(u)][mode]
        for a in ARMS:
            if (u, mode, a) not in approved:
                continue
            path = root / "coupled-scores" / tag / mode / f"{u}.{a}.json"
            if not path.is_file():
                continue
            ident = stamp(tag, u, mode, a)
            summary, views, record = extract(root, snapshot, path, ident)
            records_by_arm[a] = record
            yield "cells", summary
            for row in views:
                yield "strata", row
        for a, b in COMPARE:
            if {a, b} <= records_by_arm.keys():
                delta = contrast(records_by_arm[a], records_by_arm[b])
                yield "pairs", dict(**stamp(tag, u, mode, a), control=b, **delta)


def collect(root, stem, tags):
    assert tags and len(tags) == len(set(tags))
    assert not any(table(stem, k).exists() for k in ARTIFACTS)
    output = {k: [] for k in ARTIFACTS}
    for tag in tags:
        for k, row in harvest(root, tag):
            output[k].append(row)
    verify_data(output)
    for k, rows in output.items():
        save(table(stem, k), rows)


def key(row):
    return (row["build"], int(row["uid"]), row["mode"], row["arm"])


def check_safety(row):
    for k in (
        "negatives",
        "false_silences",
        "expanded_negatives",
        "expanded_false",
        "closed",
        "raw_flags",
        "residual",
        "dead",
    ):
        assert int(row[k]) >= 0
    assert int(row["false_silences"]) <= int(row["negatives"])
    assert int(row["expanded_false"]) <= int(row["expanded_negatives"])
    assert int(row["residual"]) <= int(row["raw_flags"])


def check_cell(row):
    stamp(*key(row))
    for k, s in row.items():
        if k.endswith("_sha"):
            assert len(s) == 64 and s == s.lower() and int(s, 16) >= 0
    for k in (*FIELDS, *DURATIONS, *COSTS):
        assert int(row[k]) >= 0
    assert int(row["settled"]) == 1 and int(row["exhausted"]) == 0
    for k in CHANNELS:
        total = k if k == "exported" else k + "_total"
        assert 0 <= int(row[k + "_hits"]) <= min(int(row["labels"]), int(row[total]))
    assert int(row["joint_hits"]) <= min(int(row["exact_hits"]), int(row["raw_hits"]))
    assert int(row["scheduled"]) == int(row["visited"]) + int(row["deadline"])
    assert int(row["admissions"]) <= int(row["attempts"])
    assert int(row["property_candidates_attempted"]) == int(row["primary"]) + int(row["extension"])
    assert int(row["property_candidates_attempted"]) == int(
        row["property_candidates_admitted"]
    ) + int(row["property_candidates_refused"])
    assert int(row["groups"]) <= int(row["choices"])
    assert int(row["offered_total"]) == int(row["choices"]) + int(row["attempts"]) + int(
        row["property_candidates_attempted"]
    )
    assert 0 < int(row["solver_ns"]) <= int(row["cpu_ns"]) <= int(row["process_ns"])
    check_safety(row)


def check_pair(r, left, right):
    for k in ("engine_sha", "source_sha", "seal_sha", "baseline_sha", "labels_sha", "roster_sha"):
        assert left[k] == right[k]
    a, b = left["arm"], right["arm"]
    if (a, b) == ("L", "Allocate"):
        assert left["grant_sha"] == right["grant_sha"]
    if b in VARIANTS:
        for col in ("roles_sha", "selection_sha", "base_seeds", "base_questions", "base_members"):
            assert left[col] == right[col]
        if b in ("Static11", "Static31"):
            assert left["grant_sha"] == right["grant_sha"]
    if (a, b) in (("L", "CL"), ("P0", "C0")):
        for col in ("roles_sha", "selection_sha", "query_sha"):
            assert left[col] == right[col]
    for k in CHANNELS:
        total = k if k == "exported" else k + "_total"
        add, drop, gain, loss, overlap = (
            int(r[k + "_" + z]) for z in ("add", "drop", "gain", "loss", "shared")
        )
        assert min(add, drop, gain, loss, overlap) >= 0
        assert gain <= add and loss <= drop
        assert add - drop == int(left[total]) - int(right[total])
        assert (
            int(left[k + "_hits"]) == overlap + gain and int(right[k + "_hits"]) == overlap + loss
        )
        token = r[k + "_delta_sha"]
        assert len(token) == 64 and int(token, 16) >= 0


def verify_data(data):
    cells = {key(x): x for x in data["cells"]}
    assert len(cells) == len(data["cells"]) > 0
    modes = set()
    expected = set()
    strata = {}
    for r in data["strata"]:
        slot = (*key(r), r["view"])
        assert slot not in strata
        check_safety(r)
        strata[slot] = r
    for addr, row in cells.items():
        check_cell(row)
        bkey = (*addr[:3], "B")
        assert bkey in cells and cells[bkey]["record_sha"] == row["baseline_sha"]
        primary = strata[(*addr, "Production")]
        assert all(row[k] == v for k, v in primary.items() if k != "view")
        expected.add((*addr, "Production"))
        if addr[2] == "full":
            expected.add((*addr, "All"))
        modes.add(addr[:3])
    assert set(strata) == expected
    need = {
        (t, u, m, a, b)
        for t, u, m in modes
        for a, b in COMPARE
        if (t, u, m, a) in cells and (t, u, m, b) in cells
    }
    for r in data["pairs"]:
        addr = (*key(r), r["control"])
        need.remove(addr)
        check_pair(r, cells[key(r)], cells[(*addr[:3], addr[-1])])
    assert not need
    print(
        "Verified", len(cells), "cells,", len(data["pairs"]), "comparisons,", len(strata), "views"
    )
    for control in ("P0", "Allocate", "-V", "Scan", "CL"):
        for mode in ("full", "library"):
            picked = [
                r
                for r in data["pairs"]
                if r["arm"] == "L" and r["control"] == control and r["mode"] == mode
            ]
            if not picked:
                continue
            totals = Counter()
            for r in picked:
                for k in (
                    "exported_gain",
                    "exported_loss",
                    "exported_add",
                    "exported_drop",
                    "exact_gain",
                    "exact_loss",
                    "joint_gain",
                    "joint_loss",
                ):
                    totals[k] += int(r[k])
            print(mode, control, len(picked), dict(totals))


def main(args):
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    if len(args) == 2 and args[0] == "verify":
        verify_data({k: records(table(args[1], k)) for k in ARTIFACTS})
    elif len(args) >= 4 and args[0] == "collect":
        collect(Path(args[2]), args[1], args[3:])
    else:
        raise SystemExit("Use verify SNAPSHOT or collect SNAPSHOT RESEARCH_DIRECTORY BUILD ...")


if __name__ == "__main__":
    main(sys.argv[1:])
