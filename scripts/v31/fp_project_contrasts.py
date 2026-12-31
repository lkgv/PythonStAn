"""Exact finite project resampling for descriptive paired comparisons.

These calculations treat a project as the unit. Six selected projects are
not a random population sample. The reported percentiles are sensitivity
summaries under empirical project resampling, with no site independence.
"""
from __future__ import annotations

from itertools import combinations_with_replacement, product
from math import factorial, fsum, prod

KEYS = ("labels", "hits", "exports", "exact", "joint")
METRICS = ("hits", "exports", "exact", "joint", "recall", "share", "f1")


def empirical(n):
    """Combine ordered resamples with the same project multiplicities."""
    if not 1 <= n <= 8:
        raise ValueError("Use exact project resampling on a small panel")
    for seq in combinations_with_replacement(range(n), n):
        freq = tuple(seq.count(k) for k in range(n))
        yield freq, factorial(n) // prod(factorial(k) for k in freq)


def percentiles(weighted, total):
    ordered = sorted(weighted)
    assert sum(count for _, count in ordered) == total

    def value(n):
        seen = 0
        for v, w in ordered:
            seen += w
            if seen * 1000 >= total * n:
                return v
        raise AssertionError("No percentile")

    return [value(25), value(975)]


def vector(r):
    m = r["measures"]
    v = (r["reference"], m["exported"]["hits"], m["exported"]["pairs"],
         m["exact"]["hits"], m["joint"]["hits"])
    assert 0 <= v[4] <= v[3] <= v[1] <= min(v[0], v[2])
    return v


def metric(vals):
    n, t, e, x, j = vals
    if not n or not e:
        raise ValueError("Undefined share or recall")
    return t, e, x, j, 100 * t / n, 100 * t / e, 200 * t / (n + e)


def merge(rows, weights):
    return tuple(sum(w * v for w, v in zip(weights, vals, strict=True)) for vals in zip(*rows, strict=True))


def gap(left, right):
    assert left[0] == right[0]
    return tuple(b - a for a, b in zip(metric(left), metric(right), strict=True))


def _swaps(names, data, n):
    flips = []
    for bits in product((0, 1), repeat=n):
        x, y = zip(*(data[k][::1 if bit else -1] for k, bit in zip(names, bits, strict=True)), strict=True)
        flips.append(gap(merge(x, (1,) * n), merge(y, (1,) * n)))
    return flips


def _jackknife(names, a, b):
    held = {}
    for k in names:
        w = tuple(int(name != k) for name in names)
        held[k] = gap(merge(a, w), merge(b, w))
    return held


def contrast(data):
    names = sorted(data)
    n = len(names)
    a, b = zip(*(data[k] for k in names), strict=True)
    assert 2 <= n <= 8
    overall = gap(merge(a, (1,) * n), merge(b, (1,) * n))
    single = [gap(x, y) for x, y in zip(a, b, strict=True)]
    held = _jackknife(names, a, b)
    sample = [(gap(merge(a, weights), merge(b, weights)), m) for weights, m in empirical(n)]
    flips = _swaps(names, data, n)
    results = {}
    for j, k in enumerate(METRICS):
        v = [d[j] for d in single]
        exceed = sum(abs(d[j]) + 1e-10 >= abs(overall[j]) for d in flips)
        results[k] = dict(
            delta=overall[j], project_mean=fsum(v) / n,
            plus=sum(i > 0 for i in v), ties=v.count(0), minus=sum(i < 0 for i in v),
            drop_one={key: d[j] for key, d in held.items()},
            percentile=percentiles([(d[j], count) for d, count in sample], n**n),
            p=exceed / 2**n, exceed=exceed, swaps=2**n, resamples=n**n,
        )
    return results


def original(rows, mode, view):
    group = {r["project"]: {} for r in rows if r["engine"] == "original"}
    for r in rows:
        if (r["engine"], r["mode"], r["view"]) == ("original", mode, view):
            group[r["project"]][r["arm"]] = vector(r)
    return contrast({k: (p["P0"], p["L"]) for k, p in group.items()})


if __name__ == "__main__":
    import json
    from scripts.v31.fp_receiver_summary import OUTPUT, validate

    if not __debug__:
        raise RuntimeError("Enable assertions")
    records = json.loads(OUTPUT.read_text())
    validate(records)
    for mode, view in (("full", "Production"), ("full", "All"), ("library", "Production")):
        for name, row in original(records, mode, view).items():
            print(mode, view, name, *(round(x, 6) for x in (
                row["delta"], *row["percentile"], row["p"], row["project_mean"],
                min(row["drop_one"].values()), max(row["drop_one"].values()),
            )))
