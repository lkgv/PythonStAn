"""Cost of reopening and coverage among predictions that remain positive.

Keep the original membership test (including witnessed identity evidence).
A match for an open prediction means the named members cover every observed
concrete type. It is never counted as a closed prediction.
"""
from __future__ import annotations

from scripts.v31.fp_domain import digest
from scripts.v31.s3_results import compact


def snapshot(audit, numbers, tracked):
    names = {}
    misses = []
    for row in audit:
        site = tuple(row["site"])
        i = numbers[site]
        if row["missed"] and row["state"] != "absent":
            misses.append(i)
        if i in tracked:
            names[str(i)] = row
    assert len(names) == len(tracked)
    return dict(positive_misses=sorted(misses), rechecks=names)


def verify(data, row, view, codes, sets):
    out = data["outputs"][row["label"]]
    summary = row["views"][view]["values"]
    ids = out["positive_misses"]
    assert ids == sorted(set(ids)) and all(out["states"][i] for i in ids)
    missed = set(ids) & codes.keys()
    assert sum(codes[i] > 0 for i in missed) == summary["closed_violations"]
    assert sum(codes[i] < 0 for i in missed) == summary["open_misses"]
    for key, evidence in out["rechecks"].items():
        i = int(key)
        c = out["states"][i]
        assert evidence["state"] == ("closed" if c > 0 else ("open" if c < 0 else "absent"))
        assert {digest(t) for t in evidence["predicted"]} == sets[abs(c)]
        assert bool(c and evidence["missed"]) == (i in ids)
        assert evidence["production"] == (i in data["production"])
    return missed


def costs(before, after, old, new, missed, errors, external):
    closed = {i for i, c in before.items() if c > 0}
    assert errors | external <= closed and not errors & external
    opened = {i for i in closed if after[i] < 0}
    absent = {i for i in closed if not after[i]}
    kept = {i for i in closed if after[i] > 0}
    assert len(closed) == len(kept) + len(opened) + len(absent)
    same = {i for i in opened if old[before[i]] == new[-after[i]]}
    missing = {i for i in opened if not old[before[i]] <= new[-after[i]]}
    clean = closed - errors - external
    return dict(prior_clean=len(clean), prior_errors=len(errors), prior_external=len(external),
                reopened_clean=len(opened & clean), reopened_errors=len(opened & errors),
                reopened_external=len(opened & external), removed_clean=len(absent & clean),
                removed_errors=len(absent & errors), removed_external=len(absent & external),
                reopened_observed_subset=len(opened - missed), reopened_missing=len(opened & missed),
                reopened_identical=len(same), reopened_wider=len(opened - same - missing),
                reopened_lost_members=len(missing), retained_clean=len(kept & clean),
                retained_errors=len(kept & errors), retained_external=len(kept & external))


def detail(cases, old, new, data, view):
    previous = {tuple(r["site"]): r for r in old["views"][view]["flags"]}
    current = {tuple(r["site"]): r for r in new["views"][view]["flags"]}
    lookup = data["outputs"][new["label"]]["rechecks"]
    for record in cases:
        i = record["ordinal"]
        site = record["coordinate"]
        before = next((r for k, r in previous.items() if compact(k) == site), None)
        after = lookup.get(str(i))
        if not after:
            after = next(r for k, r in current.items() if compact(k) == site)
        assert compact(after["site"]) == site and after["state"] == record["after"]
        assert len(after["predicted"]) == record["width_after"]
        if before:
            assert before["seen"] == after["seen"] and len(before["predicted"]) == record["width_before"]
        yield dict(record, prediction_before=compact(before["predicted"]) if before else "",
                   missed_before=compact(before["missed"]) if before else "",
                   prediction_after=compact(after["predicted"]), missed_after=compact(after["missed"]),
                   observed=compact(after["seen"]), evidence=compact(after["proof"]))
