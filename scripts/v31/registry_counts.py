"""Check the consumer independently against the serialized structural cases."""

from __future__ import annotations

from collections import Counter
from statistics import median

from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import pooled
from scripts.v31.registry_source import ABSENT


def canonical_fields(case):
    assert set(case) == {"when", "fields"} and type(case["when"]) is list
    when = case["when"]
    assert len({v[:-1] for v in when}) == len(when)
    for term in when:
        assert term[-1] in "+-"
        assert len(term[:-1].split(".")) == 4
    fields = dict(case["fields"])
    assert len(fields) == len(case["fields"]) == len(set(fields.values()))
    assert len(fields) <= 64 and ABSENT not in fields
    for site in fields.values():
        a, b, c, d = map(int, site.split("."))
        assert 0 < a <= c and b >= 0 and d >= 0
        assert (a, b) < (c, d)
    return fields


def baseline(item):
    cases = item["cases"]
    assert bool(cases) != bool(item["refused"])
    assert len({tuple(c["when"]) for c in cases}) == len(cases) <= 16
    tables = list(map(canonical_fields, cases))
    choices = {v for t in tables for v in t.values()}
    assert set(item["sites"]) <= choices
    assert len(item["sites"]) == len(set(item["sites"]))
    old = [row[1:] for row in item["earlier"] if row[0] == "keys"]
    if old:
        assert len(old) == len(tables) == 1 and old[0] == sorted(tables[0])
    assert item["control"]["admitted"] == list(range(len(cases)))
    return tables, len(old[0]) if old else 0


def labels(keys, tables, closed):
    rows = []
    for k in sorted(keys | {ABSENT}):
        terms = [x[k] for x in tables if k in x]
        if not closed:
            pair = "unknown", []
        elif not terms:
            pair = "absent", []
        elif len(terms) == len(tables):
            pair = "present", sorted(set(terms))
        else:
            pair = "varies by branch", sorted(set(terms))
        rows.append([k, *pair])
    return rows


def inspect(plain, paths, entries, calls):
    totals = Counter()
    for k, result, terms in plain:
        if k == ABSENT:
            totals["absent_controls"] += int(result == "absent")
            continue
        totals["queries"] += 1
        totals["present"] += int(result == "present")
        totals["varies"] += int(result == "varies by branch")
        totals["open"] += int(result == "unknown")
        if terms:
            totals["positions_before"] += len(entries)
            totals["positions_after"] += len(terms)
            totals["call_origins"] += len(calls.intersection(terms))
    for group in paths:
        for k, result, _ in group:
            if k == ABSENT:
                continue
            totals["case_queries"] += 1
            totals["case_present"] += int(result == "present")
            totals["case_absent"] += int(result == "absent")
            totals["case_open"] += int(result == "unknown")
    return totals


def cell(item, consumer):
    tables, old = baseline(item)
    paths, plain = consumer["per_path"], consumer["plain"]
    actual = consumer["admitted"]
    assert all(type(i) is int for i in actual)
    assert sorted(set(actual)) == actual and set(actual) <= set(range(len(tables)))
    all_keys = {k for t in tables for k in t}
    entries = {v for t in tables for v in t.values()}
    full = len(actual) == len(tables) and bool(tables)
    if tables:
        assert plain == labels(all_keys, tables, full)
    else:
        assert plain == []
    assert len(paths) == len(tables)
    for i, t in enumerate(tables):
        assert paths[i] == labels(all_keys, [t], i in actual)
    totals = inspect(plain, paths, entries, set(item["sites"]))
    totals.update(
        dict(
            functions=1,
            legacy_keys=old,
            legacy_bodies=int(old > 0),
            supported=int(bool(tables)),
            paths=len(paths),
            proved_paths=len(actual),
            complete=int(full),
        )
    )
    return totals


def fields(totals):
    columns = (
        "functions",
        "legacy_keys",
        "legacy_bodies",
        "supported",
        "paths",
        "proved_paths",
        "complete",
        "queries",
        "present",
        "varies",
        "open",
        "absent_controls",
        "positions_before",
        "positions_after",
        "call_origins",
        "case_queries",
        "case_present",
        "case_absent",
        "case_open",
    )
    assert not set(totals) - set(columns)
    assert totals["case_queries"] == sum(
        totals[k] for k in ("case_present", "case_absent", "case_open")
    )
    assert totals["queries"] == sum(totals[k] for k in ("present", "varies", "open"))
    assert totals["positions_before"] >= totals["positions_after"]
    return {k: totals[k] for k in columns}


def tables(plan, proofs, times, results=None):
    data = []
    detail = []
    assert set(plan["projects"]) == set(times) == set(proofs) == set(map(str, DEV))
    if results is not None:
        assert results.keys() == proofs.keys()
    for uid in DEV:
        k = str(uid)
        assert set(proofs[k]) == {r["scope"] for r in plan["projects"][k]["items"]}
        if results is not None:
            assert results[k].keys() == proofs[k].keys()
        total = Counter()
        for q, item in proofs[k].items():
            client = item["control"] if results is None else results[k][q]
            record = cell(item, client)
            total.update(record)
            detail.append(
                dict(project=NAMES[uid], scope=q, refused=item["refused"], **fields(record))
            )
        ts = times[k]
        assert len(ts) == 5 and all(type(n) is int and n >= 0 for n in ts)
        data.append(dict(project=NAMES[uid], static_median_ns=median(ts), **fields(total)))
    return pooled(data, (), lambda r: {}), detail
