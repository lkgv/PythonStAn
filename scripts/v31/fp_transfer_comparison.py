"""Paired measurements for an optional solver rule on the same policy and the same program.

The offline verifier recomputes counts and deltas from compact data. It neither
loads a cache of provider calls nor executes the analyzed programs.
"""
from __future__ import annotations

import json
from collections import Counter

from scripts.v31.fp_dev_receipts import (
    VIEWS, compress, consistency, verify_arm,
)
from scripts.v31.fp_directory import WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_native_support import bridge, lines
from scripts.v31.fp_pairs import read
from scripts.v31.native import canonical, truth_for
from scripts.v31.native_report import valid

ARMS = ("P0", "L")
KEYS = ("source_sha256", "selection_sha256", "queries_sha256", "roles_sha256")
VIEWS_OF_PROOF = ("exported", "raw", "exact", "joint", "linked")


def links(row):
    """Every owned link must have exact native support on that statement."""
    storage = lines(row["raw"], "All")
    published = lines(row["edges"], "All")
    for family, site, host, callee, line, ok in row["dispatch"]["supported"]:
        triple = canonical(host), canonical(callee), line
        assert triple in storage
        assert ok == (triple in published)
        yield [family, site, *triple, ok]


def evidence(row):
    projection = row["projection"]
    assert digest(projection["claims"]) == row["claims_sha256"]
    return dict(
        identity=[row[k] for k in KEYS], ownership=row["dispatch"]["owned"],
        supports=list(links(row)), omitted=row["dispatch"]["omitted"],
        claims=projection["claims"], uses=projection["uses"],
        phases=row.get("direction_settlements", []), requests=row.get("proof_direction", []),
        request_digest=row.get("direction_sha256"), request_mode=row.get("verify_all"),
        state=digest([row[k] for k in ("raw", "edges", "types", "reach")]),
        attempts=digest(row["attempts"]), acceptances=digest(row["accepted"]),
    )


def transitions(a, b, gold):
    for key in VIEWS_OF_PROOF:
        for side, edges in (("gain", b[key] - a[key]), ("loss", a[key] - b[key])):
            for src, dst in sorted(edges):
                yield [key, src, dst, side, (src, dst) in gold]


def gather(uid, treatments, comparisons, arms=ARMS):
    """Build only in a private run after independent scoring of both arms."""
    scores, receipts, moves = {}, {}, {}
    gold = truth_for(uid)[0]
    tables = {}
    for name in treatments:
        folder = "export_" + name
        scores[name] = r = compress(json.loads((WORK / "scores" / folder / "full" / f"{uid}.json").read_text()))
        rows = read(WORK / folder / "full", uid, arms=arms)
        assert uid == r["uid"]
        receipts[name] = {k: evidence(v) for k, v in rows.items()}
        tables[name] = {}
        for arm, row in rows.items():
            assert row["intervention"] == name
            for key in ("raw", "edges"):
                label = "graph" if key == "edges" else "raw"
                assert digest(row[key]) == r["arms"][arm][label]
            tables[name][arm] = {v: bridge(row, v) for v in VIEWS["full"]}
    for left, right in comparisons:
        x, y = left + "-" + right, {}
        moves[x] = y
        for arm in arms:
            y[arm] = {v: list(transitions(tables[left][arm][v], tables[right][arm][v], gold))
                      for v in VIEWS["full"]}
    return dict(scores=scores, receipts=receipts, moves=moves)


def _verify_changes(rows, view):
    assert len({tuple(r[:3]) for r in rows}) == len(rows)
    assert all(key in VIEWS_OF_PROOF and side in ("gain", "loss") and type(hit) is bool
               and valid(view, (u, v)) for key, u, v, side, hit in rows)


def check_transitions(old, new, rows, view):
    _verify_changes(rows, view)
    for key in VIEWS_OF_PROOF:
        a, b = old["support"][key], new["support"][key]
        gain = Counter(side for k, _, _, side, _ in rows if k == key)
        hit = Counter(side for k, _, _, side, ok in rows if k == key and ok)
        assert a["hits"] + hit["gain"] - hit["loss"] == b["hits"]
        assert a["pairs"] + gain["gain"] - gain["loss"] == b["pairs"]
        assert hit["loss"] <= a["hits"] and hit["gain"] <= b["hits"]
        assert gain["loss"] - hit["loss"] <= a["pairs"] - a["hits"]
        assert gain["gain"] - hit["gain"] <= b["pairs"] - b["hits"]


def verify_claims(receipt, result):
    """Positive package facts and call certificates have separate identities."""
    claims = receipt["claims"]
    assert len(claims) == receipt["ownership"].get("PackageClass", 0)
    assert len({int(k) for k in claims}) == len(claims)
    assert all(isinstance(n, int) and n >= 2 and type(remaining) is bool
               for _, n, remaining in claims.values())
    assert set(receipt["uses"]) == {name for name, _, _ in claims.values()}
    support = receipt["supports"]
    assert len(support) == len(set(map(tuple, support)))
    assert sum(not r[-1] for r in support) == receipt["omitted"]
    for view, table in result.items():
        links_ = {(u, v) for _, _, u, v, _, ok in support if ok and valid(view, (u, v))}
        assert len(links_) == table["support"]["linked"]["pairs"]
        assert table["support"]["linked"]["hits"] <= table["support"]["joint"]["hits"]


def _verify_movements(scores, comparisons, moves, arms):
    assert set(moves) == {a + "-" + b for a, b in comparisons}
    for a, b in comparisons:
        step = moves[a + "-" + b]
        for arm in arms:
            for v in VIEWS["full"]:
                old, new = [scores[name]["direct"][v][arm] for name in (a, b)]
                assert old["digests"][:2] == new["digests"][:2]
                check_transitions(old, new, step[arm][v], v)


def verify(data, uid, treatments, comparisons, arms=ARMS):
    scores, receipts, moves = (data[k] for k in ("scores", "receipts", "moves"))
    assert set(scores) == set(receipts) == set(treatments)
    assert {r["uid"] for r in scores.values()} == {uid}
    for key in ("source", "universe", "captures", "trace_counts", "execution_counts"):
        assert len({digest(r[key]) for r in scores.values()}) == 1
    for arm in arms:
        assert len({tuple(t[arm]["identity"]) for t in receipts.values()}) == 1
    for name, r in scores.items():
        assert set(r["arms"]) == set(receipts[name]) == set(arms)
        assert r["mode"] == "full" and set(r["direct"]) == set(VIEWS["full"])
        for v, table in r["direct"].items():
            consistency(table, r["changed"][v])
        for arm in arms:
            verify_arm(r, arm)
            assert receipts[name][arm]["identity"][0] == r["source"]
            verify_claims(receipts[name][arm], {v: d[arm] for v, d in r["direct"].items()})
    _verify_movements(scores, comparisons, moves, arms)
