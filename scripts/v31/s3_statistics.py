"""Descriptive project sensitivity and exact paired swaps of micro-averaged endpoints."""
from __future__ import annotations

from fractions import Fraction
from itertools import product
import sys
from types import MappingProxyType

from scripts.v31.native import DEV
from scripts.v31.paired_stats import holm
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_tables import UIDS, collect, emit

CONTRASTS = (
    ("P0", "L", ("recall", "share", "joint", "wrong1", "wrong5")),
    ("-O", "L", ("recall", "share", "joint")),
    ("-A", "L", ("recall", "share", "joint")),
    ("NoV", "-V", ("joint", "mono_pct", "closed")),
    ("-V", "L", ("joint", "mono_pct", "closed")),
    ("P0", "C0", ("closed_violations", "false_silences", "dead")),
    ("L", "CL", ("closed_violations", "false_silences", "dead")),
)
FIELDS = MappingProxyType({
    "recall": ("exported_hits", "labels"), "share": ("exported_hits", "exported"),
    "mono_pct": ("singleton", "calls"), "joint": ("joint_hits", None),
})


def values(g, view):
    return {r["label"]: r["views"][view]["values"] for r in g["arms"] if r["k"] == 200}


def endpoint(rows, measure):
    numerator, denominator = FIELDS.get(measure, (measure, None))
    count = sum(r[numerator] for r in rows)
    if denominator is None:
        return Fraction(count)
    return Fraction(100*count, sum(r[denominator] for r in rows))


def effect(sample, measure):
    a, b = zip(*sample, strict=True)
    return endpoint(b, measure) - endpoint(a, measure)


def analyze(sample, measure):
    n = len(sample)
    assert 1 < n <= 9
    delta = effect(sample, measure)
    by_project = [effect([pair], measure) for pair in sample]
    deletion = [effect(sample[:i]+sample[i+1:], measure) for i in range(n)]
    tail = 0
    for flips in product((False, True), repeat=n):
        pairs = [pair[::-1] if flip else pair for pair, flip in zip(sample, flips, strict=True)]
        tail += abs(effect(pairs, measure)) >= abs(delta)
    return dict(n=n, delta=float(delta), project_positive=sum(v > 0 for v in by_project),
                project_tied=by_project.count(0), project_negative=sum(v < 0 for v in by_project),
                leave_one_low=float(min(deletion)), leave_one_high=float(max(deletion)),
                swaps=2**n, extreme=tail, p=tail / 2**n)


def effects(groups):
    for panel, ids in (("Scale3", PANEL), ("Dev6", DEV), ("Dev9", UIDS)):
        for mode, view in (("full", "Production"), ("full", "All"), ("library", "Production")):
            subset = [values(g, view) for g in groups if g["mode"] == mode and g["uid"] in ids]
            assert len(subset) == len(ids)
            for left, right, metrics in CONTRASTS:
                sample = [(r[left], r[right]) for r in subset]
                for metric in metrics:
                    unit = "points" if FIELDS.get(metric, (metric, None))[1] else "count"
                    yield dict(panel=panel, mode=mode, view=view, left=left, right=right, metric=metric,
                               unit=unit, **analyze(sample, metric))


def adjusted(groups):
    rows = list(effects(groups))
    for row, value in zip(rows, holm([r["p"] for r in rows]), strict=True):
        yield dict(row, p_holm=value, family_size=len(rows))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use --build or no arguments")
    emit("inference", adjusted(collect()), bool(sys.argv[1:]))
