"""Validate a new joint solve panel against fixed inputs, then report paired outcomes."""
from __future__ import annotations

import sys

from scripts.v31.fp_body_inference import estimate
from scripts.v31.fp_body_panel import MAIN, VIEWS, pairs, table
from scripts.v31.fp_body_tables import edges, emit, kind, numbers, safe_rows
from scripts.v31.paired_stats import holm


def compare_samples(before, after, arm):
    assert len(before) == len(after) == 160
    for (tag, old), (label, new) in zip(kind(before, arm), kind(after, arm), strict=True):
        assert tag == label
        for r, t, x, y in zip(before, after, old, new, strict=True):
            assert (r["uid"], r["source"], r["truth"], r["query"]) == (
                t["uid"], t["source"], t["truth"], t["query"])
            for k in ("source", "selection", "roles", "queries"):
                assert x["policy"][k] == y["policy"][k]
        yield tag, old, new


def changed(before, after):
    for arm in MAIN:
        for policy, left, right in compare_samples(before, after, arm):
            for old, new, r in zip(left, right, before, strict=True):
                yield from edges(r, (old, new, f"{arm} {policy}"))


def audit(before, after):
    for arm in MAIN:
        for policy, left, right in compare_samples(before, after, arm):
            for r, old, new in zip(before, left, right, strict=True):
                diff = {field: int(old[field] != new[field]) for field in (
                    "raw", "published", "count", "attempted", "calibrated", "states",
                    "evidence", "types", "negative", "task", "linked", "rules"
                )}
                for v in VIEWS:
                    diff["pairs_" + v] = int(pairs(old["graph"][v]) != pairs(new["graph"][v]))
                if any(diff.values()):
                    yield dict(case=r["uid"], arm=arm, policy=policy, **diff)


def uncertainty(before, after):
    values = []
    for arm in MAIN:
        for policy, left, right in compare_samples(before, after, arm):
            for view in VIEWS:
                values.append(estimate(arm + " " + policy, before, left, right, view))
    p = holm([v["p"] for v in values])
    for record, adjusted in zip(values, p, strict=True):
        yield dict(record, adjusted=round(adjusted, 10))


def evidence(before, after, tag, record):
    panel = {tag: after}
    emit(tag + "_graphs", numbers(panel), record)
    emit(tag + "_safety", safe_rows(panel), record)
    audit_fields = ("case", "arm", "policy", "raw", "published", "count", "attempted",
                    "calibrated", "states", "evidence", "types", "negative", "task", "linked",
                    "rules", *("pairs_" + v for v in VIEWS))
    edge_fields = ("change", "case", "view", "side", "hit", "caller", "callee")
    emit(tag + "_audit", audit(before, after), record, fields=audit_fields)
    emit(tag + "_changes", changed(before, after), record, fields=edge_fields)
    emit(tag + "_inference", uncertainty(before, after), record)


def compare(reference, experiment, record=False):
    before, after = table(reference), table(experiment, record)
    # Compare the persisted JSON shapes on both paths. In memory, the
    # builder uses tuples for counters and for the per-view task vectors.
    if record:
        after = table(experiment)
    evidence(before, after, experiment, record)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use --build to record the five tables from the paired receipts")
    compare("both", "unified", bool(sys.argv[1:]))
