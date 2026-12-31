"""Compare sparse program-pair swaps with brute force enumeration."""
from __future__ import annotations

from fractions import Fraction
from itertools import product
from random import Random

import pytest

from scripts.v31.fp_body_inference import estimate, exact, interval


def slow(rows):
    def diff(sample):
        a, b, c, d = [sum(col) for col in zip(*sample, strict=True)]
        return abs(Fraction(c, d) - Fraction(a, b))

    target = diff(rows)
    assignments = ((r[2:] + r[:2] if swap else r for r, swap in zip(rows, mask, strict=True))
                   for mask in product((False, True), repeat=len(rows)))
    return sum(diff(sample) >= target for sample in assignments) / 2 ** len(rows)


@pytest.mark.parametrize("n", range(1, 10))
def test_paired_swap(n):
    rng = Random(77 + n)
    for _ in range(12):
        def score(total):
            tp = rng.randrange(total + 1)
            return tp, total + tp + rng.randrange(4)
        panel = []
        for i in range(1, n + 1):
            a = score(i)
            panel.append((*a, *(a if i % 3 == 0 else score(i))))
        assert exact(panel) == slow(panel)


def test_ties_with_turnover():
    yes = dict(graph=dict(native=[("p", "a"), ("p", "extra")]))
    no = dict(graph=dict(native=[("p", "b"), ("p", "other")]))
    data = [dict(truth=[("p", "a"), ("p", "b")])]
    result = estimate("trial", data, [yes], [no], "native")
    assert result["pp"] == result["low"] == result["high"] == 0
    assert result["p"] == result["ties"] == result["changed"] == 1
    assert result["hits_added"] == result["hits_lost"] == 1
    assert result["extras_added"] == result["extras_lost"] == 1


def test_pair_keeps_denominators():
    assert exact([(0, 1, 1, 2)] * 5) == 0.0625
    assert interval([(0, 1, 1, 2)] * 5) == (100, 100)
