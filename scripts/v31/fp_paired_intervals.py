"""Paired program bootstrap for F1 and exact sign test over per-program errors."""
from __future__ import annotations

import json
import math
import random
import sys

from collections import Counter
from statistics import quantiles

from scripts.v31.fp_micro_scores import RESULT, choose
from scripts.v31.native import write
from scripts.v31.native_report import PUB

DEST = PUB / "coupled_micro_paired.json"


def sign_test(positive, negative):
    n = positive + negative
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(min(positive, negative) + 1)) / (1 << n))


def f1(tp, err):
    return 100 * 2 * tp / (2 * tp + err)


def counts(row, arm, view):
    r = choose(row, arm)["views"][view]
    return r["whole_tp"], r["whole_fp"] + r["whole_fn"]


def interval(rows, reference, treatment, view, samples=20000, seed=314159):
    # Same resampled program indices in both arms, including repeated appearances.
    observations = [(*counts(r, reference, view), *counts(r, treatment, view)) for r in rows]
    differences = Counter((e > d) - (e < d) for _, e, _, d in observations)
    generator = random.Random(seed)
    deltas = []
    for _ in range(samples):
        a = b = c = d = 0
        for lhs, lhs_err, rhs, rhs_err in generator.choices(observations, k=len(rows)):
            a += lhs
            b += lhs_err
            c += rhs
            d += rhs_err
        deltas.append(f1(c, d) - f1(a, b))
    pts = quantiles(deltas, n=40, method="inclusive")
    a, b, c, d = map(sum, zip(*observations, strict=True))
    return dict(reference=reference, treatment=treatment, view=view, samples=samples, seed=seed,
                points=round(f1(c, d) - f1(a, b), 6), lo=round(pts[0], 6), hi=round(pts[-1], 6),
                fewer=differences[1], equal=differences[0], more=differences[-1],
                p_value=sign_test(differences[1], differences[-1]))


def main(record):
    cases = json.loads(RESULT.read_text())
    stats = [interval(cases, a, b, view) for a, b in (("P0", "L"), ("L", "signature"))
             for view in ("native", "entry", "events")]
    if record:
        write(DEST, stats)
    assert stats == json.loads(DEST.read_text())
    for stat in stats:
        print(*stat.values())


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    main(sys.argv[1:] == ["--record"])
