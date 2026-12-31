"""Free replay of the counts in the first milestone using published, normalized receipts."""

import csv
import hashlib
import json
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / "artifacts/v31/public"


def load(name):
    with (ART / name).open(newline="") as f:
        return list(csv.DictReader(f))


def ledger():
    with (ROOT / "artifacts/api_cost_ledger.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    total = Decimal(rows[0]["reserved_usd"])
    approved = {}
    for r in rows[1:]:
        total += Decimal(r["peak_usd"] or r["reserved_usd"])
        assert total == Decimal(r["cumulative_upper_usd_incl_prior_reserve"]) <= 50
        if r["status"] == "ok":
            approved[r["request_sha256"]] = r["experiment"]
    print(len(rows) - 1, "attempts. Cumulative upper bound including prior reservation", total)
    return approved


def receipts(approved):
    rows = json.loads((ART / "selector_receipts.json").read_text())
    names = {
        "model": "canonical.1",
        "forward": "native.1",
        "reverse": "reverse.1",
        "no_tools": "canonical.0",
    }
    assert len(set((x["uid"], x["key"]) for x in rows)) == len(rows)
    for r in rows:
        assert r["static"] == r["candidates"][0]
        assert bool(set(r["candidates"]) & set(r["verified_menu"])) == r["inside"]
        assert all(q in r["allowed"] for q in r["verified_menu"])
        for arm, decision in r["decisions"].items():
            key = decision["request"]
            assert approved[key] == f"lens.{r['uid']}.{r['key']}.{names[arm]}"
            assert r[arm] == decision["target"]
            assert r[arm] is None or r[arm] in r["allowed"]
        for arm in ("static", *r["decisions"]):
            assert int(r[arm] in r["verified_menu"]) == r[arm + "_hit"]
    return rows


def evaluate(rows):
    for item in load("selector.csv"):
        if item["project"] != "Total":
            continue
        sel = [r for r in rows if r[item["cohort"]]]
        arm = item["arm"]
        assert len(sel) == int(item["n"])
        assert sum(r[arm] is not None for r in sel) == int(item["selected"])
        assert sum(r[arm + "_hit"] for r in sel) == int(item["hits"])
        assert sum(r[arm] == r["static"] for r in sel) == int(item["agreement"])
        assert rescued(sel, arm) == int(item["rescued"])
        print(item["cohort"], arm, item["hits"], "/", len(sel))
    overlays()


def rescued(sel, arm):
    difficult = [r for r in sel if r["inside"] and not r["static_hit"]]
    return sum(r[arm + "_hit"] for r in difficult)


def overlays():
    for arm in ("base", "static", "model", "all"):
        sub = [x for x in load("open_overlay.csv") if x["arm"] == arm and x["view"] == "Production"]
        assert len(sub) == 6
        assert sum(int(r["hits"]) - int(r["new_hits"]) for r in sub) == 656
        assert sum(int(r["exports"]) - int(r["unique_new"]) for r in sub) == 2230


def guard():
    totals = json.loads((ART / "guard_totals.json").read_text())
    for section, total in totals.items():
        sub = [r for r in load("guard.csv") if r["cohort"] == section]
        assert len(sub) == {"micro": 160, "macro": 6}[section]
        for col, n in total.items():
            assert sum(int(r[col]) for r in sub) == n
        assert total["false_after"] == 0
        print(
            section,
            "false silences",
            total["false_before"],
            "to",
            total["false_after"],
            "negative decisions",
            total["negative_before"],
            "to",
            total["negative_after"],
        )


def hashes():
    hashes = json.loads((ROOT / "scripts/frozen_manifest.json").read_text())[
        "frozen_readonly_sha256"
    ]
    for rel, digest in hashes.items():
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == digest, rel
    print("Frozen file hashes matched", len(hashes))


def stub_inventory():
    base = ROOT / "stubs/stdlib"
    inventory = {
        path.relative_to(base).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in base.rglob("*.py")
    }
    receipt = hashlib.sha256(json.dumps(inventory, sort_keys=True).encode("ascii")).hexdigest()
    assert len(inventory) == 46 and "secrets.py" in inventory
    assert receipt == "cc27d3ca3d42235f47026ad8d2ade75906f0e5f7507570e613c95eeb3a2754f1"
    print("Standard-library stubs matched", len(inventory))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Please use Python with assertions enabled")
    hashes()
    stub_inventory()
    guard()
    evaluate(receipts(ledger()))
