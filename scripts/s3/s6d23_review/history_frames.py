"""Independent redacted-table verification with no access to projects or raw receipts."""

from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from hashlib import sha256


def read_table(root, name, n):
    path = root / f"{name}.csv"
    if not n:
        assert not path.exists()
        return []
    with path.open() as stream:
        data = list(csv.DictReader(stream))
    assert len(data) == n
    return data


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def key(r):
    return r["uid"], r["mode"], r["arm"]


def contrast(r):
    return (*key(r), r["reference"])


def read_bundle(root, pin):
    if not __debug__:
        raise RuntimeError("Assertions required")
    assert pin and root.is_dir() and not root.is_symlink()
    assert all(not f.is_symlink() and f.is_file() for f in root.iterdir())
    index = root / "SHA256SUMS"
    if pin is not None:
        assert digest(index) == pin
    listed = set()
    for row in index.read_text().splitlines():
        sig, name = row.split("  ")
        assert re.fullmatch(r"[A-Za-z0-9_-]+\.(csv|json)", name)
        assert name not in listed and digest(root / name) == sig
        listed.add(name)
    assert listed == {p.name for p in root.iterdir()} - {"SHA256SUMS"}
    info = json.loads((root / "manifest.json").read_text())
    hist = json.loads((root / "historical.json").read_text())
    sites = {str(r["historical_stmt"]): r for r in hist["sites"]}
    assert len(sites) == 9
    assert len({w["site_hash"] for w in sites.values()}) == 9
    assert (
        hist["receipts_sha256"]
        == "5785a76cd7803ffaa66bfcf5eb9c7ea22098002d08f2b217678fc2dafc7d6ae0"
    )
    for w in sites.values():
        assert all(x["joint"] and x["joint_line"] and x["closed"] for x in w["arms"].values())
        assert [w["arms"][a]["mono"] for a in ("C", "Guided", "Matched")] == [
            True,
            False,
            False,
        ]
    for arm, r in hist["arms"].items():
        assert r["mono"] == (2471 if arm == "C" else 2462) and r["closed"] == 2820
    table_names = {
        "signatures",
        "counts",
        "operations",
        "crosswalk",
        "contrasts",
        "singleton_losses",
        "joint_losses",
        "joint_retest",
    }
    assert set(info["rows"]) == table_names
    assert listed == {"manifest.json", "historical.json", "s6d22.json"} | {
        k + ".csv" for k, n in info["rows"].items() if n
    }
    tables = {k: read_table(root, k, n) for k, n in info["rows"].items()}

    return hist, sites, info, tables


def operations(tables, sums, traces, info):
    by_key = defaultdict(list)
    for r in tables["operations"]:
        by_key[key(r)].append(r)
        j, v, d = [int(r[k + "_mono"]) for k in ("journal", "visible", "direct")]
        assert v - j == int(r["duplicate_restored"]) and (v == j or r["duplicate"] == "1")
        assert int(d > v) == int(r["nested_restored"]) and (d == v or r["nested"] == "1")
        if r["duplicate"] == "1":
            assert r["closed"] == r["anchor"] == "1"
        if r["closed"] == "1" and r["ports"]:
            assert int(r["ports"]) == 0
    assert set(by_key) <= set(sums)
    assert len({contrast(r) for r in tables["contrasts"]}) == len(tables["contrasts"])
    for k, r in sums.items():
        data = by_key[k]
        assert len({x["stmt"] for x in data}) == len(data)
        assert sum(int(x["duplicate"]) for x in data) == int(r["duplicate_sites"])
        assert sum(int(x["nested"]) for x in data) == int(r["nested_sites"])
        assert sum(int(x["duplicate_restored"]) for x in data) == int(r["duplicate_restored"])
        assert sum(int(x["nested_restored"]) for x in data) == int(r["nested_restored"])
        assert sum(int(x["visible_mono"] > x["direct_mono"]) for x in data) == int(
            r["nested_removed"]
        )
        assert int(r["journal_mono"]) + int(r["duplicate_restored"]) == int(r["visible_mono"])
        assert int(r["visible_mono"]) + int(r["nested_restored"]) - int(r["nested_removed"]) == int(
            r["direct_mono"]
        )
        schema = r["schema"]
        assert schema in ("coincident", "visible", "direct")
        if schema == "coincident":
            assert r["visible_mono"] == r["direct_mono"]
        assert r["recorded_mono"] == r[("visible" if schema == "coincident" else schema) + "_mono"]
        assert int(r["visible_mono"]) <= int(r["closed"]) <= int(r["calls"])
        assert int(r["joint_hits"]) <= min(int(r["exact_hits"]), int(r["raw_hits"]))
        assert traces[k]["inventory"] == traces[(*k[:2], "B")]["inventory"]
        if not info["pilot"] and k[2] in ("B", "P0", "L", "Allocate", "-V"):
            assert len(traces[k]["frame"]) == 64


def crosswalk(tables, sums, traces, hist, sites):
    by_key = defaultdict(dict)
    for r in tables["crosswalk"]:
        old = r["historical_stmt"]
        assert old not in by_key[key(r)]
        by_key[key(r)][old] = r
        w = sites[old]
        for k in ("pair_hash", "site_hash", "coordinate_hash"):
            assert r[k] == w[k]
        if r["mode"] == "full":
            assert traces[key(r)]["source"] == hist["source"]
            assert r["current_stmt"] == old and r["same_exact"] == r["exact_digest_match"]
        if r["visible_mono"] == "1":
            assert r["closed"] == "1"
        if r["same_address_joint"] == "1":
            assert r["joint"] == r["joint_line"] == "1"
    for k in sums:
        if k[0] == "40":
            assert by_key[k].keys() == sites.keys()


def retest(root, tables, sums, traces):
    history = json.loads((root / "s6d22.json").read_text())
    old_pairs = defaultdict(dict)
    for item in history["items"]:
        pair = item["pair_hash"]
        domain = (str(item["uid"]), item["mode"])
        assert pair not in old_pairs[domain]
        old_pairs[domain][pair] = item
    assert {k: len(v) for k, v in old_pairs.items()} == {
        ("39", "full"): 7,
        ("40", "library"): 15,
        ("6", "library"): 2,
    }
    by_key = defaultdict(set)
    for r in tables["joint_retest"]:
        k = key(r)
        assert r["pair"] not in by_key[k]
        by_key[k].add(r["pair"])
        old = old_pairs[k[:2]][r["pair"]]
        assert len(old["records"]) == int(r["prior_panels"])
        assert old["source"] == traces[k]["source"]
        assert old["inventory"] == traces[k]["inventory"]
        assert int(r["prior_exact"]) == old["exact"] and int(r["prior_raw"]) == old["raw"]
        if int(r["joint"]):
            assert int(r["raw"]) and int(r["exact"])
    for k in sums:
        assert old_pairs[k[:2]].keys() == by_key[k]


def losses(tables, sums):
    lost = Counter(contrast(r) for r in tables["joint_losses"])
    old_mono = Counter(
        contrast(r) for r in tables["singleton_losses"] if not int(r["visible_mono"])
    )
    for r in tables["contrasts"]:
        newer = sums[key(r)]
        older = sums[(*key(r)[:2], r["reference"])]
        for name in ("visible", "journal", "direct"):
            assert r[name + "_before"] == older[name + "_mono"]
            assert r[name + "_now"] == newer[name + "_mono"]
        for name, suffix in (
            ("visible", "mono"),
            ("journal", "mono"),
            ("direct", "mono"),
            ("exact", "hits"),
            ("joint", "hits"),
            ("raw", "hits"),
            ("exported", "hits"),
        ):
            assert int(newer[name + "_" + suffix]) - int(older[name + "_" + suffix]) == int(
                r[name + "_gained"]
            ) - int(r[name + "_lost"])
        if r["reference"] in ("B", "P0", "-V", "Allocate"):
            assert lost[contrast(r)] == int(r["joint_lost"])
            assert old_mono[contrast(r)] == int(r["visible_lost"])


def check(root, pin):
    hist, sites, info, tables = read_bundle(root, pin)
    sums = {key(r): r for r in tables["counts"]}
    traces = {key(r): r for r in tables["signatures"]}
    assert sums.keys() == traces.keys()
    assert len(sums) == len(tables["counts"]) == len(tables["signatures"]) == info["inputs"]
    for uid, m, _arm in sums:
        assert int(uid) in {6, 39, 40, 15, 17, 23, 28, 41, 46} and m in {
            "full",
            "library",
        }
    operations(tables, sums, traces, info)
    crosswalk(tables, sums, traces, hist, sites)
    retest(root, tables, sums, traces)
    losses(tables, sums)
    if not info["pilot"]:
        assert set(sums) == {
            (str(uid), mode, arm)
            for uid in (6, 39, 40, 15, 17, 23, 28, 41, 46)
            for mode in ("full", "library")
            for arm in (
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
        }
        assert (
            len(sums) == 216
            and len(tables["contrasts"]) == 198
            and len(tables["crosswalk"]) == 216
            and len(tables["joint_retest"]) == 288
        )
    return info, tables
