"""Follow every initial library negative from the raw search to final withdrawal.

Nested denotes a lexical path containing '<locals>', which can include methods
of function-local classes. The synthetic bucket avoids conflating compiler
temporaries with named nested functions. These are visibility descriptors only.
"""
from __future__ import annotations

from collections import Counter
import json

from scripts.s3.report_inference import NAMES, read, table
from scripts.v31.s3_graph import included

PARTS = ("nested_named", "nested_generated", "top_private_name", "other")
NO = "CERTIFIED_UNREACHABLE"
MAY = "OPEN_GUARDED_UNKNOWN"
YES = "REACHABLE"


def stratum(q):
    name = q.rsplit(".", 1)[-1]
    if ".<locals>." in q:
        return "nested_named" if name.isidentifier() else "nested_generated"
    if name.startswith("_") and not name.startswith("__"):
        return "top_private_name"
    return "other"


def partition(raw):
    reach = raw["reach"]
    assert reach["before"].keys() == reach["after"].keys()
    parts = {name: Counter() for name in PARTS}
    reasons = {key: Counter() for key in parts}
    for q, v in reach["before"].items():
        if not included(raw["uid"], "Production", q):
            continue
        assert v in (NO, MAY, YES)
        key = stratum(q)
        parts[key][v] += 1
        if v == reach["after"][q]:
            assert q not in reach["withdrawn"]
        else:
            assert v == NO and reach["after"][q] == MAY
            reasons[key][reach["withdrawn"][q]] += 1
    return {k: dict(before=dict(parts[k]), reasons=dict(reasons[k])) for k in parts}


def breakdown(by):
    tally = Counter()
    counts = Counter()
    assert set(by["classes"]) == set(PARTS)
    for segment, data in by["classes"].items():
        n = Counter(data["before"])
        reasons = Counter(data["reasons"])
        assert set(n) <= {NO, MAY, YES} and all(x > 0 for x in (*n.values(), *reasons.values()))
        assert reasons.total() <= n[NO]
        tally.update(reasons)
        counts.update(n)
        main = Counter()
        for key, value in reasons.items():
            main["predecessor" if key.startswith("possible predecessor ") else key] += value
        yield dict(segment=segment, definitions=n.total(), reachable=n[YES], open=n[MAY], raw=n[NO],
                   withheld=reasons.total(), retained=n[NO]-reasons.total(),
                   reads=main["function value read"], protocol=main["implicit Python protocol"],
                   alternatives=main["alternative receiver has a referenced method"],
                   external=main["external library caller"], predecessor=main["predecessor"],
                   reasons=json.dumps(reasons, sort_keys=True))
    assert dict(tally) == by["reasons"]
    assert counts[NO] == by["raw"] == tally.total() + by["protected"]


def report(rows, ledger):
    for r in rows:
        if r["roots"] == "convention":
            record = ledger[r["treatment"]]["withdrawal"]
            for part in breakdown(record):
                yield dict(uid=r["uid"], arm=r["arm"], k=r["k"], **part, receipt=r["treatment"])


def narrative():
    records = read("scale3_negative_segments")
    segments = [r for r in records if r["arm"] == "L" and r["k"] == "200"]
    assert len(segments) == 9*len(PARTS)
    columns = ("Project", "Definitions", "Reached", "Open", "Initial", "Read", "Method", "Protocol",
               "External", "Predecessor", "Retained")
    fields = ("definitions", "reachable", "open", "raw", "reads", "alternatives", "protocol",
              "external", "predecessor", "retained")
    rows = [(NAMES[r["uid"]], *(r[k] for k in fields)) for r in segments if r["segment"] == "nested_named"]
    return """### Named nested functions in the guided library build

Each row partitions the native search into reached, open and initially negative definitions. The five withdrawal columns show the recorded reason when an initial negative becomes unknown. Method means a referenced alternative receiver and predecessor means possible reachability from another withdrawn definition. The recorded reason can cover a case where several hazards apply.

Names include methods of function-local classes. Synthetic child scopes are separated in the [complete inventory](scale3_negative_segments.csv). An initial negative supplies no independent evidence of dead code. The public convention and inclusive columns above are later safety checks on the same published graph.

""" + table(columns, rows)
