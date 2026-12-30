"""Check endpoint counts, exact path bounds and the two development controls."""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from itertools import product

from scripts.v31.check_public import load
from scripts.v31.indirect import DEPTHS, GROUP, RELATIVE, VIEWS, ratios, record
from scripts.v31.matched import ARMS
from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, STANDARD, fingerprint, pooled
from scripts.v31.order_report import verify_file


def numberize(row):
    derived = set(
        (
            "endpoint_recall_pct",
            "supported_recall_pct",
            "exact_recall_pct",
            "endpoint_share_pct",
            "unsupported_per_match",
        )
    )
    result = {
        k: r if k in ("project", "arm", "view") else int(r)
        for k, r in row.items()
        if k not in derived
    }
    assert all(v >= 0 for v in result.values() if type(v) is int)
    return result


def validate(row, ref):
    assert row["reference"] == ref["reference"]
    assert row["starts"] == ref["starts"]
    assert row["indirect_starts"] == ref["indirect_starts"] <= row["starts"]
    assert row["predictions"] == row["matched_endpoints"] + row["unsupported"]
    assert row["supported"] + row["shortcut_only"] == row["matched_endpoints"] <= row["reference"]
    assert row["exact_supported"] <= row["supported"]
    assert row["origins_ahead"] <= row["origins_gained"] <= row["origins_different"]
    assert row["origins_behind"] <= row["origins_lost"] <= row["origins_different"]
    assert row["origins_ahead"] + row["origins_behind"] <= row["origins_different"]
    assert row["origins_different"] <= min(
        row["origins_lost"] + row["origins_gained"], row["starts"]
    )
    for k in RELATIVE:
        gained, lost = row[k + "_gained"], row[k + "_lost"]
        assert row[k] == ref[k] + gained - lost and min(row[k] - gained, ref[k] - lost) >= 0
        if row["arm"] == "H":
            assert gained == lost == 0
    assert row["origins_lost"] <= row["supported_lost"]
    assert row["origins_gained"] <= row["supported_gained"]


def reconcile(rows, arms):
    expected = set(product(NAMES.values(), arms, VIEWS, DEPTHS))
    by = {(r["project"], r["arm"], r["view"], r["hops"]): r for r in rows}
    assert set(by) == expected and len(rows) == len(expected)
    for (name, arm, view, k), row in by.items():
        validate(row, by[name, "H", view, k])
        shorter = by[name, arm, view, DEPTHS[0]]
        wider = by[name, arm, "All", k]
        for col in (
            "reference",
            "matched_endpoints",
            "predictions",
            "supported",
            "exact_supported",
            "indirect_starts",
        ):
            assert shorter[col] <= row[col] <= wider[col]


def audit_hashes(label, rows, arms):
    graph = {
        (v["uid"], v["arm"]): v["edges"]
        for v in json.loads((PUB / f"{label}_audits.json").read_text())
    }
    recorded = json.loads((PUB / f"indirect_{label}.json").read_text())
    assert set(recorded) == set(map(str, DEV))
    groups = defaultdict(list)
    for r in rows:
        groups[r["project"]].append(r)
    for uid in DEV:
        saved = recorded[str(uid)]
        assert saved["counts"] == fingerprint(groups[NAMES[uid]])
        assert saved["graphs"] == {a: graph[uid, a] for a in arms}
        assert len(bytes.fromhex(saved["observation_digest"])) == 32
    return [recorded[str(uid)]["observation_digest"] for uid in DEV]


def replay(label):
    name = f"indirect_{label}.csv"
    published = load(name)
    arms = STANDARD if label == "native" else ARMS
    rows = [numberize(r) for r in published if r["project"] != "Dev-6"]
    reconcile(rows, arms)
    obs = audit_hashes(label, rows, arms)
    table = pooled(rows, GROUP, ratios)
    verify_file(PUB / name, table, False)
    for row in table:
        if row["project"] == "Dev-6" and row["arm"] in ("H", "AO2"):
            print(
                label,
                row["arm"],
                row["view"],
                row["hops"],
                row["supported"],
                "of",
                row["reference"],
                "via observed edges",
                row["matched_endpoints"],
                "overlap",
                row["unsupported"],
                "unmatched",
            )
    return obs


def run(args):
    if args and args[0] == "record":
        if len(args) != 2 or args[1] not in ("matched", "native"):
            raise ValueError("Expected study")
        record(args[1])
        args = args[1:]
    if args not in (["native"], ["matched"], []):
        raise ValueError("Optional study name")
    result = [replay(t) for t in args or ("native", "matched")]
    assert result[0] == result[-1]


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    run(sys.argv[1:])
