"""Small paired studies with the project as unit. Use exact randomization over signs."""

from __future__ import annotations

from fractions import Fraction
from itertools import product


def rank_twice(values):
    """Assign doubled average ranks to absolute changes, excluding exact ties at zero."""
    mag = [abs(x) for x in values if x]
    return [
        (1 if x > 0 else -1) * (2 * sum(t < abs(x) for t in mag) + mag.count(abs(x)) + 1)
        for x in values
        if x
    ]


def sign_probability(values):
    deltas = [Fraction(str(x)) for x in values if x]
    if len(deltas) > 16:
        raise ValueError("Use a small project panel for exact sign enumeration")
    observed = abs(sum(deltas))
    hits = sum(
        abs(sum(s * x for s, x in zip(signs, deltas, strict=True))) >= observed
        for signs in product((-1, 1), repeat=len(deltas))
    )
    return hits / (2 ** len(deltas))


def paired(changes):
    if not changes:
        raise ValueError("Cannot infer from an empty panel")
    ranked = rank_twice(changes)
    return dict(
        projects=len(changes),
        positive=sum(x > 0 for x in changes),
        negative=sum(x < 0 for x in changes),
        ties=changes.count(0),
        w_plus=sum(v for v in ranked if v > 0) / 2,
        w_minus=-sum(v for v in ranked if v < 0) / 2,
        p_signed_rank=sign_probability(ranked),
        p_signed_sum=sign_probability(changes),
    )


def holm(values):
    """Holm-adjust the full given family including tests with no nonzero differences."""
    if any(not 0 <= p <= 1 for p in values):
        raise ValueError("Invalid probability")
    adjusted = [0.0] * len(values)
    prev = 0.0
    for rank, index in enumerate(sorted(range(len(values)), key=values.__getitem__)):
        prev = max(prev, min(1.0, values[index] * (len(values) - rank)))
        adjusted[index] = prev
    return adjusted


def family(records):
    result = []
    adjusted = holm([r["p_signed_rank"] for r in records])
    for row, p in zip(records, adjusted, strict=True):
        result.append(dict(row, p_holm=p))
    return result
