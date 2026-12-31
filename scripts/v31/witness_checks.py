"""Consistency checks on inference digests, set algebra and every named failure."""

from __future__ import annotations

import json
from collections import Counter
from itertools import product

from scripts.v31.native import DEV, is_test
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.runtime_inclusion import GROUPS, LATER
from scripts.v31.runtime_witness import BACKENDS, MODES, PHASES, VIEWS, check_outcomes


def source_index(matched):
    rows = json.loads(
        (PUB / ("matched_audits.json" if matched else "native_audits.json")).read_text()
    )
    index = {(r["uid"], "matched" if matched else "native", r["arm"]): r["types"] for r in rows}
    if not matched:
        table = json.loads((PUB / "method_replay.json").read_text())
        for uid, arm in product(DEV, ("S2", "O2")):
            index[uid, "method_coarse_0", arm] = table[f"{uid}.{arm}.coarse"]["types"]
    return index


def canonical(row, keys):
    return tuple(row[k] for k in keys)


def validate_set(table):
    a, b, c, d = (table[k] for k in MODES)
    for k in ("labels", "shared_labels", "pairs", "shared_pairs"):
        assert a[k] + b[k] == c[k] + d[k]
        assert 0 <= c[k] <= min(a[k], b[k]) <= max(a[k], b[k]) <= d[k]
    for k in ("sites", "returns"):
        assert 0 <= c[k] <= min(a[k], b[k]) <= max(a[k], b[k]) <= d[k]
    for k in ("old_labels", "old_pairs"):
        assert len({row[k] for row in table.values()}) == 1
    for key, digest in (("labels", "label_sha"), ("pairs", "pair_sha")):
        if c[key] == d[key]:
            assert len({r[digest] for r in table.values()}) == 1


def evidence(uid, counts):
    keys = ("phase", "view", "source")
    table = {canonical(r, keys): r for r in counts}
    assert set(table) == set(product(PHASES, VIEWS, MODES)) and len(counts) == len(table)
    for phase, view in product(PHASES, VIEWS):
        validate_set({k: table[phase, view, k] for k in MODES})
    for (phase, view, mode), row in table.items():
        assert row["uid"] == uid
        assert 0 <= row["returns"] <= row["sites"] <= row["labels"]
        assert row["shared_pairs"] <= min(row["pairs"], row["old_pairs"])
        assert row["shared_labels"] <= min(row["labels"], row["old_labels"])
        for k in ("returns", "sites", "labels", "pairs", "shared_pairs", "shared_labels"):
            assert row[k] <= table[phase, "All", mode][k]
            assert row[k] <= table["all", view, mode][k]
    return table


def check_audit(row, entry):
    n, c, f = row["covered"], row["closed"], row["violations"]
    assert 0 <= f <= c <= n <= row["sites"] == entry["sites"]
    assert 0 <= row["dead_exits"] <= row["checked_exits"] <= entry["returns"]
    assert 0 <= row["open_misses"] <= n - c
    assert n == row["hits"] + f + row["open_misses"]


def validate_event(item):
    assert item["view"] == "All" and item["kind"] in ("inclusion", "exit")
    assert item["production"] == (not is_test(item["site"][0]))
    own = item["controls"][item["family"] + "." + item["arm"]]
    assert item["truth"]
    if item["kind"] == "inclusion":
        assert own["status"] == "closed" and own["pred"] == item["closed_pred"]
        assert item["missed"] and set(item["missed"]) <= set(item["truth"])
    else:
        assert item["site"][2] == "<return>"
        assert not item["cfg_reachable"] or (not item["open"] and not item["pred"])


def verify_failures(rows, errors, arms):
    expected = Counter()
    seen = set()
    keys = ("family", "arm", "phase", "source")
    index = {family + "." + arm for family, arm in arms}
    for r in errors:
        validate_event(r)
        assert set(r["controls"]) == index
        key = canonical(r, keys)
        assert key[:2] in arms and key[2] in PHASES and key[3] in MODES
        unique = (*key, r["kind"], tuple(r["site"]))
        assert unique not in seen
        seen.add(unique)
        for view in VIEWS:
            if view == "All" or r["production"]:
                expected[key, view, r["kind"]] += 1
    for row in rows:
        k = canonical(row, keys)
        assert row["violations"] == expected[k, row["view"], "inclusion"]
        assert row["dead_exits"] == expected[k, row["view"], "exit"]


def check_previous(uid, prior, index, arms):
    assert len(prior) == len(arms) == len({(r["family"], r["arm"]) for r in prior})
    for row in prior:
        assert (row["family"], row["arm"]) in arms
        assert index[uid, row["family"], row["arm"]] == row["types"]
        old = row["inclusion"]
        assert old["certified_closed_violations"] == len(row["closed_failures"])
        assert bool(old["total_sites"]) == (uid in (15, 17, 28))
        assert old["normal_exit_checked_funcs"] <= old["total_sites"]


def validate(data, index, matched=False):
    uid = data["uid"]
    assert uid in DEV and data["matched"] is matched
    assert tuple(r["kind"] for r in data["captures"]) == BACKENDS
    for cs in data["captures"]:
        assert cs["uid"] == uid and cs["events"]["passed"] > 0
        check_outcomes(cs)
    arms = {(f, a) for f, lst in (LATER if matched else GROUPS) for a in lst}
    for key in ("counts", "prior", "audit", "errors"):
        assert all(row["uid"] == uid for row in data[key])
    check_previous(uid, data["prior"], index, arms)
    table = evidence(uid, data["counts"])
    consistency(data, arms, table)


def consistency(data, arms, table):
    rows = data["audit"]
    keys = ("family", "arm", "phase", "view", "source")
    tested = {canonical(r, keys) for r in rows}
    assert len(tested) == len(rows) and tested == {(*arm, *cond) for arm in arms for cond in table}
    seen = {}
    for r in rows:
        entry = table[canonical(r, keys[2:])]
        check_audit(r, entry)
        key = r["family"], r["arm"], entry["label_sha"]
        digest = fingerprint({k: v for k, v in r.items() if k not in keys})
        assert seen.setdefault(key, digest) == digest
    verify_failures(rows, data["errors"], arms)
