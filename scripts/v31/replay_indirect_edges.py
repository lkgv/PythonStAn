"""Reconcile edge perturbations with endpoint, caller and direct change totals."""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from itertools import product

from scripts.v31.check_public import load
from scripts.v31.indirect import VIEWS
from scripts.v31.indirect_edges import DIRECTIONS, pattern, record
from scripts.v31.native import NAMES
from scripts.v31.native_report import PUB, fingerprint, valid
from scripts.v31.order_report import verify_file


def index_edges(items, view):
    by = {}
    for item in items:
        edge = item["edge"]
        assert len(bytes.fromhex(edge)) == 32
        assert edge not in by and item["proposal"] in ("source", "other", "none")
        assert type(item["exact"]) is bool
        if view == "Production":
            assert len(item["scope"]) == 2 and valid(view, item["scope"])
            assert fingerprint(item["scope"]) == edge
        else:
            assert not item["scope"]
        by[edge] = (set(), set())
    return by


def validate_edge(item, entry):
    suffices, needed = entry
    assert len(suffices) == item["sufficient"] and len(needed) == item["necessary"]
    assert len(suffices & needed) == item["both"]
    assert len({s for s, t in suffices}) == item["sufficient_origins"]
    assert len({s for s, t in needed}) == item["necessary_origins"]


def recount(data):
    changes = index_edges(data["edges"], data["view"])
    endpoints = set()
    for row in data["queries"]:
        q = row["origin"], row["pair"]
        assert q not in endpoints
        assert all(len(bytes.fromhex(x)) == 32 for x in q)
        if data["view"] == "Production":
            assert row["caller"] and fingerprint(row["caller"]) == q[0]
        else:
            assert not row["caller"]
        endpoints.add(q)
        for index, key in enumerate(("sufficient", "necessary")):
            assert len(row[key]) == len(set(row[key]))
            for e in row[key]:
                changes[e][index].add(q)
    for entry in data["edges"]:
        validate_edge(entry, changes[entry["edge"]])
    values = pattern(endpoints, changes)
    assert values == data["counts"]
    return values


def direct_account(row, totals, observed, transitive):
    name, view, direction = [row[k] for k in ("project", "view", "direction")]
    ref = observed[name, view]
    client = transitive[name, view]
    gain = direction == "gain"
    assert totals["direct_changes"] == int(ref["new_hits" if gain else "lost_hits"])
    suffix = "gained" if gain else "lost"
    assert totals["endpoints"] == int(client["supported_" + suffix])
    assert totals["origins"] == int(client["origins_" + suffix])


def pool(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["view"], row["direction"]].append(row)
    for (view, direction), values in grouped.items():
        summary = dict(project="Dev-6", view=view, direction=direction)
        for k in values[0]:
            if k not in summary:
                fn = max if k.startswith("largest_") else sum
                summary[k] = fn(r[k] for r in values)
        yield summary


def check_separation(data):
    groups = {}
    for row in data:
        k = (row["project"], row["view"], row["direction"])
        assert k not in groups
        groups[k] = row
    assert set(groups) == set(product(NAMES.values(), VIEWS, [s for s, a, b in DIRECTIONS]))
    for name, view in product(NAMES.values(), VIEWS):
        gain, loss = (groups[name, view, t] for t in ("gain", "loss"))
        for section, field in (("edges", "edge"), ("queries", "pair")):
            assert not {r[field] for r in gain[section]} & {r[field] for r in loss[section]}


def compare(experiment, create):
    if create:
        record(experiment)
    data = json.loads((PUB / f"indirect_edges_{experiment}.json").read_text())
    check_separation(data)
    observed = {
        (r["project"], r["view"]): r for r in load(f"{experiment}_dev6.csv") if r["arm"] == "AO2"
    }
    endpoints = {
        (r["project"], r["view"]): r
        for r in load(f"indirect_{experiment}.csv")
        if r["arm"] == "AO2" and r["hops"] == "5"
    }
    rows = []
    for row in data:
        counts = recount(row)
        direct_account(row, counts, observed, endpoints)
        keys = {k: row[k] for k in ("project", "view", "direction")}
        rows.append(dict(**keys, **counts))
    totals = list(pool(rows))
    verify_file(PUB / f"edge_effect_{experiment}.csv", rows + totals, create)
    for r in totals:
        print(
            experiment,
            r["view"],
            r["direction"],
            r["endpoints"],
            "endpoints",
            r["one_sufficient"],
            "with one sufficient edge",
            r["largest_single"],
            "maximum one-edge effect",
        )


if __name__ == "__main__":
    if (
        not __debug__
        or len(sys.argv) not in (2, 3)
        or sys.argv[1] not in ("native", "matched")
        or sys.argv[2:] not in ([], ["record"])
    ):
        raise SystemExit("Expected study name, optionally record")
    compare(sys.argv[1], len(sys.argv) == 3)
