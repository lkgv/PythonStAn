"""Compare actual local CPU windows at identical, pre-solver proposal sets.

All matching is on observed (caller, callee) pairs. A deferred statement is a queue
coordinate, not a causal proof that a particular suggestion was required.
"""

from __future__ import annotations

import sys
from collections import Counter, defaultdict
from dataclasses import dataclass

from scripts.v31.native import DEV, NAMES, canonical, pairs, truth_for
from scripts.v31.native_report import (
    COMMON,
    PUB,
    exact,
    fingerprint,
    load,
    pooled,
    relative,
    valid,
    verified,
)
from scripts.v31.profile import csv_rows


@dataclass(frozen=True)
class Window:
    record: dict
    edges: set
    evidence: set
    deferred: Counter
    raw: set

    @classmethod
    def read(cls, source, arm, uid, view):
        row = load(source, arm, uid)
        q = row["local_budget"]
        assert q["cpu_limit_ms"] == 1000 * int(source.removeprefix("cpu"))
        assert q["scheduled"] == q["visited"] + q["deferred"]
        assert row["settled"] and not row["exhausted"]
        assert "publication_guard" not in row
        graph = {p for p in pairs(row["edges"]) if valid(view, p)}
        return cls(row, graph, exact(row, view), Counter(q["deferred_stmt"]), pairs(row["raw"]))


def _matching(raw, view, source):
    sites = defaultdict(set)
    for pair, stmt in verified(raw, view, source=source):
        sites[pair].add(stmt)
    return sites


def _check(short, long):
    assert fingerprint(short.record["accepted"]) == fingerprint(long.record["accepted"])
    assert short.record["max_queries"] == long.record["max_queries"]
    before, after = (r.record["local_budget"] for r in (short, long))
    assert before["scheduled"] == after["scheduled"]
    assert after["deferred"] <= before["deferred"]
    late = after["deferred_stmt"]
    # Negative synthetic coordinates are absent from both lists. Duplicate IDs are legal.
    assert not late or before["deferred_stmt"][-len(late) :] == late
    return before, after


def _at_line(r, view):
    targets = {(canonical(a), canonical(b), line) for a, b, line, *_ in r["edges"]}
    result = set()
    for caller, line, _, _, callee, ok, *source in r["accepted"]:
        pair = canonical(caller), canonical(callee)
        if ok and source == ["source"] and (*pair, line) in targets and valid(view, pair):
            result.add(pair)
    return result


def quantify(short, long, view, observed, h, policy):
    before, after = _check(short, long)
    sites = _matching(short.record, view, True)
    eligible = set(sites) & observed
    raw_seeds = set(_matching(short.record, view, False))
    exposed = {e for e in eligible if any(k in short.deferred for k in sites[e])}
    touched = {e for e in exposed if any(short.deferred[k] > long.deferred[k] for k in sites[e])}
    recovered = (long.edges - short.edges) & eligible
    lost = (short.edges - long.edges) & eligible
    delta = relative(long.edges, short.edges, observed)
    return dict(
        **delta,
        short_hits=len(short.edges & observed),
        long_hits=len(long.edges & observed),
        short_deferred=before["deferred"],
        long_deferred=after["deferred"],
        advanced=after["visited"] - before["visited"],
        proposals_observed=len(raw_seeds & observed),
        source_observed=len(eligible),
        source_short=len(eligible & short.edges),
        source_long=len(eligible & long.edges),
        source_deferred=len(exposed),
        source_advanced=len(touched),
        source_recovered=len(recovered),
        source_lost=len(lost),
        recovered_advanced=len(recovered & touched),
        recovered_at_line=len(recovered & _at_line(long.record, view)),
        recovered_exact=len(recovered & long.evidence),
        recovered_in_short_raw=len(recovered & short.raw),
        recovered_in_long_raw=len(recovered & long.raw),
        recovered_in_H=len(recovered & h.edges),
        recovered_in_policy_control=len(recovered & policy.edges),
        source_still_missing=len(eligible - long.edges),
        missing_still_deferred=sum(
            any(k in long.deferred for k in sites[e]) for e in eligible - long.edges
        ),
    )


def compare(uid, low="cpu60", high="cpu300"):
    obs, _ = truth_for(uid)
    for view in ("Production", "All"):
        h = Window.read(high, "H", uid, view)
        a = Window.read(high, "A", uid, view)
        for arm in COMMON:
            short = Window.read(low, arm, uid, view)
            long = Window.read(high, arm, uid, view)
            policy = a if arm in ("A", "AO2") else h
            yield dict(
                project=NAMES[uid],
                arm=arm,
                view=view,
                **quantify(short, long, view, obs, h, policy),
            )


def report():
    rows = [row for uid in DEV for row in compare(uid)]
    table = pooled(rows, ("arm", "view"), lambda _: {})
    csv_rows(PUB / "cpu_delta.csv", table)
    for r in table:
        if r["project"] == "Dev-6" and r["view"] == "Production":
            print(
                r["arm"],
                r["short_hits"],
                r["long_hits"],
                r["source_recovered"],
                r["recovered_advanced"],
                r["recovered_in_H"],
            )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    if len(sys.argv) == 1:
        report()
    else:
        for item in sys.argv[1:]:
            for row in compare(int(item)):
                if row["view"] == "Production" and row["arm"] == "AO2":
                    print(row)
