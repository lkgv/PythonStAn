"""Reconcile the independent constructor experiments.

Checks the paired synthetic results, caller-line trace subset and six *separate*
development pilots. This module never imports the analyzer or the locked cells.
"""

from __future__ import annotations

import argparse
import math
import re
from collections import Counter
from itertools import product

from scripts.s3.s6d23_review import provenance
from scripts.s3.s6d23_review.common import BASE, checked, index, read_csv, sha

MANIFEST = "176b4701540425aae0edce15574df7c23c7d8d9510f43c5523a8bba7362ef630"
DATA = BASE / "scale3_s6d23_examples"
ENGINES = ("registered", "lexical", "completion", "candidate", "refined")
HELPERS = ("literal_only", "literal_helpers", "signed_helpers", "slot_layout")
LAST = ENGINES[-3:]
GROUPS = {"guards": (48, 56), "private": (37, 42), "normal": (21, 27), "helpers": (44, 37)}


def load_data(path=DATA):
    checked()
    manifest = path / "SHA256SUMS"
    assert sha(manifest) == MANIFEST
    rows = {}
    for token in manifest.read_text().splitlines():
        digest, name = token.split("  ")
        assert sha(path / name) == digest
        rows[name.removesuffix(".csv")] = read_csv(path / name)
    assert set(rows) == {
        "cases",
        "helpers",
        "client",
        "stores",
        "stress",
        "revocation",
        "expressions",
        "pyjwt_full",
        "pilot_states",
    }
    return rows


def credits(records, version):
    out = Counter()
    for r in records:
        n, c, j = (r[f"{version}_{f}"] for f in ("native", "client", "joint"))
        assert {n, c, j, r["reachable"]} <= {"0", "1"} and int(n) * int(c) == int(j)
        out["joint", int(r["reachable"])] += int(j)
        out["client", int(r["reachable"])] += int(c)
    return tuple(out[layer, label] for layer in ("joint", "client") for label in (1, 0))


def examples(rows):
    cases = rows["cases"]
    assert len(index(cases, ("group", "route", "case"))) == 312
    assert [int(r["id"]) for r in cases] == list(range(1, 313))
    for group, (good, bad) in GROUPS.items():
        assert Counter(r["reachable"] for r in cases if r["group"] == group) == {
            "1": good,
            "0": bad,
        }
    results = {v: credits(cases, v) for v in ENGINES}
    assert results == {
        "registered": (112, 63, 130, 110),
        "lexical": (145, 50, 147, 103),
        **{v: (150, 0, 150, 69) for v in LAST},
    }
    # This must hold case by case, even if cancellations preserved the totals.
    for r in cases:
        correct = [r[f"{v}_joint"] == r["reachable"] for v in ENGINES]
        assert correct == sorted(correct)
    refs = {r["id"]: r for r in cases if r["group"] == "helpers"}
    controls = index(rows["helpers"], ("id",))
    assert {k[0] for k in controls} == refs.keys()
    for (k,), r in controls.items():
        assert all(r[f] == refs[k][f] for f in ("group", "route", "case", "reachable"))
    assert [credits(rows["helpers"], v)[:2] for v in HELPERS] == [(6, 0), (39, 0), (36, 0), (41, 0)]
    return results


def client_bridge(rows):
    refs = {r["id"]: r for r in rows["cases"] if r["route"].startswith("initializer")}
    assert len(refs) == 133
    paired = index(rows["client"], ("id", "version", "enabled"))
    assert set(paired) == set(product(refs, ("registered", "refined"), ("1", "0")))
    counts = Counter()
    outcomes = Counter()
    for k, ref in refs.items():
        canonical = paired[k, "registered", "1"]
        reached = ref["reachable"] == "1"
        assert reached == (canonical["outcome"] == "Failure")
        outcomes[
            canonical["outcome"] if canonical["outcome"] in ("Failure", "returned") else "raised"
        ] += 1
        for v, s in product(("registered", "refined"), ("1", "0")):
            r = paired[k, v, s]
            assert 0 < int(r["line"]) == int(canonical["line"])
            assert r["outcome"] == canonical["outcome"]
            assert all(
                r[x] == "1"
                for x in (
                    "client",
                    "no_lexical",
                    "num_candidates",
                    "class_candidate",
                    "implicit_projected",
                    "implicit_same_line",
                )
            )
            assert all(r[x] == "0" for x in ("speculative", "active", "clean", "base_at_statement"))
            assert r["native"] == r["entry_demand"] == r["effective_at_statement"] == r["joint"]
            if s == "1":
                for x in ("native", "client", "joint"):
                    assert ref[v + "_" + x] == r[x]
                counts[v, reached] += int(r["joint"])
            else:
                assert r["joint"] == "0"
    assert outcomes == {"Failure": 64, "returned": 44, "raised": 25}
    assert [counts[k] for k in product(("registered", "refined"), (True, False))] == [46, 22, 64, 0]


def challenge(rows):
    stress = rows["stress"]
    assert len(index(stress, ("group", "case"))) == 86
    assert sum(r["result"] == "OK" for r in stress) == 26
    for r in stress:
        hits = [r[v] for v in LAST]
        assert set(hits) <= {"0", "1"} and hits == sorted(hits)
        if r["result"] != "OK":
            assert hits == ["0"] * 3
    assert [sum(int(r[v]) for r in stress) for v in LAST] == [16, 17, 21]
    routes = ("source", "driver", "initializer")
    revocations = index(rows["revocation"], ("route", "mutation"))
    faults = {r["mutation"] for r in rows["revocation"]}
    assert len(faults) == 6 and set(revocations) == set(product(routes, faults))
    for (_, op), r in revocations.items():
        assert r["completion"] == str(int(op not in ("lost clean route", "lost local slot")))
        assert r["candidate"] == r["refined"] == "0"
    stores = index(rows["stores"], ("family", "test", "read"))
    families = ("alias_driver", "alias_producer", "initializer_driver")
    names = {t for _, t, _ in stores}
    assert len(names) == 12 and set(stores) == set(product(families, names, ("1", "0")))
    for (_, name, read), r in stores.items():
        literal = name not in ("opaque", "call", "descriptor", "lambda")
        assert r["literal"] == str(int(literal)) and r["completion"] == "0"
        assert r["candidate"] == r["refined"] == str(int(literal and read == "0"))
    expr = index(rows["expressions"], ("version", "suite"))
    assert set(expr) == set(product(ENGINES, ("finite", "nested")))
    for (v, s), r in expr.items():
        good, bad, miss = {"finite": (3416, 5452, 2378), "nested": (13636, 12764, 11425)}[s]
        assert int(r["correct"]) + int(r["valid_refused"]) == good
        assert int(r["invalid_refused"]) == bad
        assert int(r["valid_refused"]) == (miss if v == "registered" else 0)


def pilot(rows):
    dataset = rows["pyjwt_full"]
    arms = ("B", "-V", "L")
    versions = ("lexical", "completion")
    pilots = index(dataset, ("arm", "version"))
    assert set(pilots) == set(product(arms, versions))
    for name, n in {
        "sources": 1,
        "labels_digest": 1,
        "roster": 1,
        "engine": 2,
        "seal": 2,
        "raw_sha256": 6,
        "score_sha256": 6,
    }.items():
        assert len({r[name] for r in dataset}) == n
    for v in versions:
        for field in ("engine", "seal"):
            assert len({pilots[arm, v][field] for arm in arms}) == 1
    for (arm, v), r in pilots.items():
        other = pilots[arm, "lexical"]
        assert r["uid"] == "15" and r["mode"] == "full"
        for f in ("selections", "roster", "queries", "roles"):
            assert other[f] == r[f]
        assert all(
            re.fullmatch("[0-9a-f]{64}", r[x])
            for x in (
                "selections",
                "roster",
                "queries",
                "roles",
                "engine",
                "seal",
                "labels_digest",
                "sources",
                "raw_sha256",
                "score_sha256",
            )
        )
        for x in ("negatives", "false_silences", "dead", "real_errors", "trace_errors"):
            assert r[x] == "0"
        assert r["real_closed"] == r["trace_closed"] == ("51" if arm == "B" else "68")
        assert (r["checked"], r["labels"], r["singleton"]) == ("102", "104", "168")
        metrics = (
            "exported_hits",
            "exported",
            "offered_total",
            "extended_total",
            "proof_checks",
            "alias_checks",
        )
        expected = {
            "B": (84, 206, 0, 0, 0, 0),
            "-V": (88, 220, 134, 209, 36, 0),
            "L": (102, 235, 156, 238, 44, 2),
        }
        assert tuple(int(r[k]) for k in metrics) == expected[arm]
        gain = int(v == "lexical" and arm == "L")
        assert int(r["raw_hits"]) == int(r["joint_hits"]) == 81 + gain
        assert int(r["exact_hits"]) == 84 + gain
        assert all(
            math.isfinite(float(r[k])) and float(r[k]) > 0
            for k in ("solver", "raw_cpu", "process_cpu")
        )


def pilot_states(rows):
    """Each row is one disjoint pattern across all six pilots, including missed labels."""
    cells = {(r["version"], r["arm"].replace("-V", "minusV")): r for r in rows["pyjwt_full"]}
    keys = ("observed", "kind", *("_".join(cell) for cell in cells))
    table = index(rows["pilot_states"], keys)
    assert len(table) == 13
    assert sum(int(r["pairs"]) for r in table.values()) == 237
    counts = Counter()
    change = Counter()
    for r in table.values():
        assert tuple(r) == (*keys, "pairs") and r["observed"] in ("0", "1")
        n = int(r["pairs"])
        assert n > 0 and r["kind"] in provenance.KINDS
        hit = int(r["observed"])
        for cell in cells:
            state = r["_".join(cell)]
            counts[cell, "labels"] += hit * n
            metrics = provenance.STATES[state]
            if "exported" in metrics:
                counts[cell, "exported"] += n
            for field in ("raw", "exact", "joint", "exported"):
                counts[cell, field + "_hits"] += hit * n * (field in metrics)
        assert r["lexical_minusV"] == r["completion_minusV"]
        assert r["lexical_B"] == r["completion_B"]
        a, b, g = r["lexical_minusV"], r["lexical_L"], r["completion_L"]
        if len({a, b, g}) > 1:
            change[hit, r["kind"], a, b, g] += n
        if "client_only" in (a, b, g):
            assert r["kind"] == "__init__"
    for cell, values in cells.items():
        for key in ("labels", "exported", "exported_hits", "raw_hits", "exact_hits", "joint_hits"):
            assert int(values[key]) == counts[cell, key]
    assert change == {
        (1, "ordinary", "absent", "joint", "weak_only"): 1,
        (1, "ordinary", "absent", "weak_only", "weak_only"): 13,
        (0, "ordinary", "absent", "weak_only", "weak_only"): 1,
    }


def verify(rows):
    checked()
    results = examples(rows)
    client_bridge(rows)
    challenge(rows)
    pilot(rows)
    pilot_states(rows)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    results = verify(load_data())
    print("Version          Joint (reached / blocked)     Client Exact (reached / blocked)")
    for version, (a, b, c, d) in results.items():
        print(f"{version:16s} {a:3d}/150 {b:3d}/162              {c:3d}/150 {d:3d}/162")
    print(
        "Verified 312 cases, including 133 profiled examples. "
        "Verified 86 additional challenges and six separate pilots."
    )


if __name__ == "__main__":
    main()
