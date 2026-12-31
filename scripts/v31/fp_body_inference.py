"""Program-paired F1 checks. Preserve the number of truth pairs on every swap."""
from __future__ import annotations

import sys
from collections import Counter
from fractions import Fraction
from random import Random

from scripts.v31.fp_body_panel import VIEWS, pairs, table
from scripts.v31.fp_body_tables import emit, states
from scripts.v31.paired_stats import holm

DRAWS = 10000
SEED = 31_077


def point(predicted, gold):
    return len(predicted & gold), len(predicted) + len(gold)


def gap(a, b, c, d):
    """F1 in percentage points, second treatment minus first."""
    return 200 * (c / d - a / b)


def exact(rows):
    """Two-sided swaps of full program predictions, using integer arithmetic."""
    a, b, c, d = (sum(k) for k in zip(*rows, strict=True))
    obs, divisor = abs(b * c - a * d), b * d
    if not obs:
        return 1.0
    mass = {(0, 0): 1}
    for left, x, right, y in rows:
        if (left, x) != (right, y):
            nxt = mass.copy()
            for (i, j), w in mass.items():
                slot = i + right - left, j + y - x
                nxt[slot] = nxt.get(slot, 0) + w
            mass = nxt
    tail = 0
    for (i, j), w in mass.items():
        diff = abs((b + j) * (c - i) - (d - j) * (a + i))
        if diff * divisor >= obs * (b + j) * (d - j):
            tail += w
    return float(Fraction(tail, sum(mass.values())))


def interval(data):
    if all((a, b) == (c, d) for a, b, c, d in data):
        return 0, 0
    prng = Random(SEED)
    draws = []
    n = len(data)
    for _ in range(DRAWS):
        sample = prng.choices(data, k=n)
        draws.append(gap(*(sum(k) for k in zip(*sample, strict=True))))
    draws.sort()
    return draws[DRAWS // 40 - 1], draws[39 * DRAWS // 40 - 1]


def estimate(label, data, left, right, view, *, ci=True):
    changes = Counter()
    metrics = []
    for r, x, y in zip(data, left, right, strict=True):
        gold = pairs(r["truth"])
        a, b = (pairs(k["graph"][view]) for k in (x, y))
        l, p = point(a, gold), point(b, gold)
        assert l[1] and p[1]
        sign = p[0] * l[1] - l[0] * p[1]
        changes.update(wins=int(sign > 0), ties=int(not sign), losses=int(sign < 0),
                       changed=int(a != b), hits_added=len((b - a) & gold), hits_lost=len((a - b) & gold),
                       extras_added=len(b - a - gold), extras_lost=len(a - b - gold))
        metrics.append((*l, *p))
    delta = gap(*(sum(k) for k in zip(*metrics, strict=True)))
    low, high = interval(metrics) if ci else (0, 0)
    return dict(contrast=label, view=view, cases=len(metrics), **changes, pp=round(delta, 7),
                low=round(low, 7), high=round(high, 7), p=round(exact(metrics), 12))


def cases(after, earlier):
    assert [r["uid"] for r in after] == [r["uid"] for r in earlier]
    assert [r["truth"] for r in after] == [r["truth"] for r in earlier]
    static, model = (states(after, k, False) for k in ("P0", "L"))
    for name, l, r in (
        ("P0 to L", static, model), ("L decoder", model, states(after, "L", True)),
        ("L implementation", states(earlier, "L", False), model),
    ):
        for view in VIEWS:
            yield estimate(name, after, l, r, view)


def report(after, earlier):
    data = list(cases(after, earlier))
    return [dict(item, adjusted=round(p, 10)) for item, p in zip(
        data, holm([d["p"] for d in data]), strict=True
    )]


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use assertions and --build only to record intervals")
    emit("inference", report(table("both"), table("corrected")), bool(sys.argv[1:]))
