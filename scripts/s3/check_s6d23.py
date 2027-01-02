"""Check S6D23 registration, allocation commitments and calibration without private data."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PUB = ROOT / "artifacts/v31/public"
PREFIX = "scale3_s6d23_"
SEAL = "505b1770b2472f31f9f7e33455c23eaa6c184ddebcbf635dfb9415579824365f"
PROJECTS = (6, 39, 40, 15, 17, 23, 28, 41, 46)
MODES = ("full", "library")
PANEL = (
    "B",
    "P0",
    "NoV",
    "-V",
    "Allocate",
    "L",
    "ProofScan",
    "OpenScan",
    "Scan",
    "StaticScan",
    "C0",
    "CL",
)
ARMS = ("L", "Allocate", "Scan")
SHARED = [
    "D04",
    "D06",
    "D07",
    "D11",
    "D16",
    "D17",
    "D18",
    "D19",
    "D20",
    "D21",
    "D22",
    "D23",
    "D25",
    "D29",
    "D32",
    "D33",
    "D34",
]
INDEPENDENT = ["E31", "E24", "E05", "E09", "E10", "E11", "E12", "E14", "E15"]


def sha(contents):
    return hashlib.sha256(contents).hexdigest()


def compact(data, *, sort=False):
    return json.dumps(data, sort_keys=sort, separators=(",", ":"), allow_nan=False).encode()


def table(label):
    path = PUB / f"{PREFIX}{label}.csv"
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f, strict=True))


def source_check(seal):
    roots = ("pythonstan", "stubs", "scripts/s3/coupled9")
    files = {
        str(p.relative_to(ROOT)): sha(p.read_bytes())
        for k in roots
        for p in (ROOT / k).rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
    }
    assert sha(compact(files, sort=True)) == seal["engine"], (
        "engine files differ from sealed snapshot"
    )
    manifest = json.loads((ROOT / roots[-1] / "adapters.json").read_bytes())
    assert sha(compact(manifest, sort=True)) == seal["adapters"]
    assert all(
        k.startswith(("scripts/v31/", "scripts/v3/"))
        and (ROOT / k).resolve().is_relative_to(ROOT)
        and sha((ROOT / k).read_bytes()) == v
        for k, v in manifest.items()
    )
    assert sha((ROOT / roots[-1] / "PROTOCOL.md").read_bytes()) == seal["registration"]
    reporting = ROOT / "scripts/s3/coupled_report"
    files = sorted(
        [
            reporting / p
            for p in ("__init__.py", "evaluate.py", "execute.py", "meter.py", "pairs.py")
        ]
    )
    checks = "".join(f"{sha(p.read_bytes())}  {p.relative_to(ROOT)}\n" for p in files)
    assert (
        sha(checks.encode()) == "5704b000a6982bc621d4a7fb1b7c8bd3bd172525b8303e9a95cea28e5057f330"
    )


def _roles(arm, plan):
    assert plan["uses_ballots"] == (
        arm in ("L", "CL", "NoV", "-V", "ProofScan", "OpenScan", "Scan")
    )
    for k in ("plan", "seeds", "roles", "queries", "extra"):
        assert len(bytes.fromhex(plan[k])) == 32


def lock():
    payload = (PUB / f"{PREFIX}seal.json").read_bytes()
    assert sha(payload) == SEAL
    seal = json.loads(payload)
    assert seal["calls"] == seal["holdout"] == 0
    assert seal["purpose"] == "All-9 pre-blind convergence"
    assert seal["cells"] == [[u, m, a] for u in PROJECTS for m in MODES for a in PANEL]
    data = json.loads((PUB / f"{PREFIX}presolve.json").read_bytes())
    assert list(map(int, data)) == list(PROJECTS)
    for uid, builds in data.items():
        assert tuple(builds) == MODES
        for mode, r in builds.items():
            assert r["uid"] == int(uid) and r["mode"] == mode
            assert sha(compact(r)) == seal["plan_locks"][uid][mode]
            assert r["source"] == seal["sources"][uid][mode]
            assert r["links"] == seal["links"][uid]
            assert all(r[k] == seal[k] for k in ("engine", "adapters"))
            m = r["plans"]
            assert tuple(m) == PANEL
            for a, p in m.items():
                _roles(a, p)
                assert p["expansion"] == (m["Scan"]["auxiliary"] if a == "OpenScan" else 0)
            for a, b in (("L", "CL"), ("P0", "C0"), ("L", "OpenScan")):
                assert all(
                    m[a][k] == m[b][k] for k in ("seeds", "roles", "queries", "quota", "auxiliary")
                )
            for a in ("NoV", "-V", "ProofScan", "Scan"):
                assert all(m[a][k] == m["L"][k] for k in ("seeds", "roles"))
            assert m["P0"]["auxiliary"] == m["-V"]["auxiliary"]
            assert m["StaticScan"]["auxiliary"] == m["Scan"]["auxiliary"]
            assert m["StaticScan"]["seeds"] == m["Allocate"]["seeds"]
            assert m["ProofScan"]["auxiliary"] == m["L"]["auxiliary"]
    return seal, data


def budgets(seal, data):
    rows = table("offers")
    cases = table("ordinary")
    assert len(rows) == 234 and len(cases) == 18
    assert {(int(r["project"]), r["family"]) for r in rows} == {
        (p, f) for p in PROJECTS for f in SHARED + INDEPENDENT
    }
    assert {(int(r["project"]), r["mode"].lower()) for r in cases} == {
        (p, m) for p in PROJECTS for m in MODES
    }
    for r in rows:
        k = int(r["Allocate_units"])
        assert (
            int(r["L_units"]) == k <= int(r["ranked"]) <= int(r["universe"]) == int(r["Scan_units"])
        )
        assert r["source_hash"] == r["scan_hash"] and r["prefix_hash"] == r["selected_hash"]
        if r["family"] in SHARED:
            assert r["Allocate_hash"] == r["L_hash"] == r["Scan_hash"]
        if k == int(r["ranked"]):
            assert r["prefix_hash"] == r["order_hash"]
        for arm in ARMS:
            units, q, members = [int(r[arm + "_" + n]) for n in ("units", "queries", "members")]
            cap = {"E24": 48, "E05": 16}.get(r["family"], 1)
            assert q <= units <= cap * q
            assert members == units * (1 if cap > 1 else 2 if r["family"] == "D07" else 3)
    for r in cases:
        uid = r["project"]
        plans = data[uid][r["mode"].lower()]["plans"]
        assert r["seed_prefix_hash"] == r["seed_selected_hash"]
        assert r["menu_pick_hash"] == r["menu_selected_hash"]
        assert plans["L"]["quota"] == plans["Allocate"]["quota"]
        for arm in ARMS:
            sel = sum(int(t[arm + "_units"]) for t in rows if t["project"] == uid)
            assert sel == plans[arm]["auxiliary"]
        for arm in ("L", "Allocate"):
            assert [int(r[arm + "_" + t]) for t in ("seeds", "queries", "members")] == plans[arm][
                "quota"
            ]
        for metric in ("queries", "members"):
            assert int(r["Scan_" + metric]) + int(r["L_property_" + metric]) == int(
                r["L_" + metric]
            )
    changes = table("additions")
    assert len(changes) == 18
    for group, label, amount in (("sketch24", "Add", 59), ("sketch31", "Model", 74)):
        subset = [r for r in changes if r["family"] == group]
        assert {int(r["project"]) for r in subset} == set(PROJECTS)
        assert sum(int(r["added"]) for r in subset) == amount
        for r in subset:
            assert r["inputs"] == seal["locks"][group + "/directions"] and r["chosen"] == label
            assert int(r["dropped"]) == 0 and int(r["base"]) + int(r["added"]) == int(
                r["total"]
            ) == int(r["allocated"])
    for a in ARMS:
        print(
            a,
            "units, groups, members",
            *(sum(int(r[a + "_" + k]) for r in rows) for k in ("units", "queries", "members")),
        )


def pilots():
    cohort = table("origin")
    assert len(cohort) == 27
    for label, n in (("pairs", 599), ("events", 763), ("directed_events", 762)):
        cases = [r for r in cohort if r["level"] == label]
        assert {int(r["uid"]) for r in cases} == set(PROJECTS)
        assert sum(int(r["any"]) for r in cases) == n
        assert all(r["grounded"] == r["direct"] == "0" for r in cases)
    rows = table("calibration")
    assert len(rows) == len({(r["family"], r["recipe"], r["reachable"]) for r in rows}) == 80
    assert Counter(r["reachable"] for r in rows) == {"1": 40, "0": 40}
    assert all(r["expanded"] == r["reachable"] for r in rows)
    assert sum(int(r["strict"]) for r in rows) == 12
    assert not any(int(r["strict"]) for r in rows if r["reachable"] == "0")
    panels = table("pilots")
    assert len(panels) == len({r["receipt"] for r in panels}) == 16
    for r in panels:
        j, x, h, g, e = [
            int(r[k]) for k in ("joint_hits", "exact_hits", "exported_hits", "labels", "exported")
        ]
        assert 0 <= j <= x <= h <= min(g, e) and j <= int(r["raw_hits"])
        assert int(r["residual"]) == int(r["dead"]) == int(r["false_silences"]) == 0
    for name in ("pilot40x", "pilot41x", "pilot42x", "pilot43x", "pilot44x"):
        group = [r for r in panels if r["pilot"] == name]
        assert (
            len({tuple(r[k] for k in ("source", "inventory", "engine", "seal")) for r in group})
            == 1
        )
    for name in ("pilot40x", "pilot41x"):
        cells = {r["arm"]: r for r in panels if r["pilot"] == name}
        assert all(
            int(cells["L"][k]) - int(cells["-V"][k]) == n
            for k, n in (("exported_hits", 14), ("exact_hits", 1), ("joint_hits", 1))
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", action="store_true", help="also check source files at the registered revision"
    )
    cmd = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Enable assertions")
    seal, plans = lock()
    budgets(seal, plans)
    pilots()
    if cmd.source:
        source_check(seal)
    print("Verified", len(seal["cells"]), "registered cells", SEAL)


if __name__ == "__main__":
    main()
