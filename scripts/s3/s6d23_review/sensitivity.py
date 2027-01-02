"""Exact project-paired sensitivity diagnostics. Counts only. No model selection.

Whole-project swaps perturb the numerator and denominator on each side.
The enumeration is descriptive on reused development projects. It does not
imply randomized allocation or support a held-out significance claim.
"""

from __future__ import annotations

from fractions import Fraction
from itertools import product
from statistics import median
from typing import NamedTuple

from scripts.s3.s6d23_review.common import MODES, UIDS, review_key

DENOMINATORS = {"recall": "labels", "witnessed_share": "exported"}
CONTROLS = ("-V", "P0", "Allocate")
DRAWS = 1 << len(UIDS)


class Count(NamedTuple):
    hits: int
    total: int

    @property
    def rate(self):
        return Fraction(100 * self.hits, self.total) if self.total else None


def pack(a, b):
    if a is None or b is None:
        return None
    return a - b


def coerce(row, name):
    value = row[name]
    assert type(value) in (int, str) and str(int(value)) == str(value) and int(value) >= 0
    return int(value)


def lookup(cells):
    data = {}
    for row in cells:
        key = review_key(row)
        assert key not in data
        h, g, e = (coerce(row, k) for k in ("exported_hits", "labels", "exported"))
        assert 0 <= h <= min(g, e)
        data[key] = {"exported_hits": h, "labels": g, "exported": e}
    for mode, uid in product(MODES, UIDS):
        labels = {data[mode, uid, arm]["labels"] for arm in ("L", *CONTROLS)}
        assert len(labels) == 1
    return data


def mean(seq):
    return sum(seq, Fraction()) / len(seq) if seq else None


def totals(pairs):
    return tuple(
        Count(sum(x.hits for x in group), sum(x.total for x in group))
        for group in zip(*pairs, strict=True)
    )


def contrast(pairs):
    left, c = totals(pairs)
    return pack(left.rate, c.rate)


def deltas(pairs):
    return [pack(left.rate, c.rate) for left, c in pairs if left.total and c.total]


def project_stats(pairs):
    guide, control = totals(pairs)
    rates = deltas(pairs)
    return dict(
        paired=len(rates),
        guided_hits=guide.hits,
        control_hits=control.hits,
        guided_denom=guide.total,
        control_denom=control.total,
        guided_pct=guide.rate,
        control_pct=control.rate,
        micro_pp=pack(guide.rate, control.rate),
        macro_pp=mean(rates) if len(rates) == len(pairs) else None,
        paired_macro_pp=mean(rates),
        wins=sum(x > 0 for x in rates),
        ties=rates.count(0),
        losses=sum(x < 0 for x in rates),
        median_pp=median(rates) if rates else None,
        min_pp=min(rates, default=None),
        max_pp=max(rates, default=None),
    )


def swapped(pairs):
    observed = contrast(pairs)
    assert len(pairs) == len(UIDS)
    values = []
    for mask in range(DRAWS):
        new_pairs = [pair[::-1] if mask & (1 << j) else pair for j, pair in enumerate(pairs)]
        values.append(contrast(new_pairs))
    assert values[0] == observed
    if None in values:
        return dict(
            strict_count=None,
            equal_count=None,
            tail_count=None,
            draws=DRAWS,
            defined_masks=DRAWS - values.count(None),
        )
    assert all(a == -b for a, b in zip(values, reversed(values), strict=True))
    equal = sum(abs(x) == abs(observed) for x in values)
    strict = sum(abs(x) > abs(observed) for x in values)
    assert 2 <= equal <= strict + equal <= DRAWS
    assert not equal % 2 and not strict % 2
    return dict(
        strict_count=strict,
        equal_count=equal,
        tail_count=strict + equal,
        draws=DRAWS,
        defined_masks=DRAWS,
    )


def adjusted(counts):
    """Withhold the entire Holm adjustment if any required tail is undefined."""
    result = [None] * len(counts)
    if None in counts:
        return result
    ordered = sorted((n, i) for i, n in enumerate(counts))
    bound = 0
    for rank, (n, i) in enumerate(ordered):
        bound = max(bound, min(DRAWS, (len(counts) - rank) * n))
        result[i] = bound
    return result


def midpoint(pair, pooled):
    left, right = pair
    group_l, group_r = pooled
    if not left.total or not right.total:
        return None, None
    wl, wr = Fraction(left.total, group_l.total), Fraction(right.total, group_r.total)
    inside = (left.rate - right.rate) * (wl + wr) / 2
    mix = (wl - wr) * (left.rate + right.rate) / 2
    assert inside + mix == wl * left.rate - wr * right.rate
    return inside, mix


def breakdown(meta, pairs):
    result = []
    for j, (uid, pair) in enumerate(zip(UIDS, pairs, strict=True)):
        removed = pairs[:j] + pairs[j + 1 :]
        a, b = pair
        within, mix = midpoint(pair, totals(pairs))
        row = dict(
            **meta,
            uid=uid,
            guided_pct=a.rate,
            control_pct=b.rate,
            delta_pp=pack(a.rate, b.rate),
            within_pp=within,
            mix_pp=mix,
            omit_micro_pp=contrast(removed),
            omit_macro_pp=project_stats(removed)["macro_pp"],
        )
        result.append(row)
    return result


def one(data, mode, control, endpoint):
    pairs = []
    for uid in UIDS:
        matched = []
        for arm in ("L", control):
            row = data[mode, uid, arm]
            matched.append(Count(row["exported_hits"], row[DENOMINATORS[endpoint]]))
        pairs.append(tuple(matched))
    meta = dict(mode=mode, control=control, endpoint=endpoint)
    group = dict(**meta, **project_stats(pairs), **swapped(pairs))
    details = breakdown(meta, pairs)
    for k in ("within_pp", "mix_pp"):
        group[k] = (
            sum((r[k] for r in details), Fraction()) if group["paired"] == len(UIDS) else None
        )
    if group["within_pp"] is not None:
        assert group["within_pp"] + group["mix_pp"] == group["micro_pp"]
        if endpoint == "recall":
            assert group["mix_pp"] == 0
    for kind in ("micro", "macro"):
        xs = [r[f"omit_{kind}_pp"] for r in details if r[f"omit_{kind}_pp"] is not None]
        group[f"loo_{kind}_min_pp"] = min(xs, default=None)
        group[f"loo_{kind}_max_pp"] = max(xs, default=None)
        group[f"loo_{kind}_wins"] = sum(x > 0 for x in xs)
    return group, details


def compute(cells):
    data = lookup(cells)
    summaries, projects = [], []
    for parts in product(MODES, CONTROLS, DENOMINATORS):
        group, details = one(data, *parts)
        summaries.append(group)
        projects.extend(details)
    assert len(summaries) == 12 and len(projects) == 108
    corrected = adjusted([r["tail_count"] for r in summaries])
    for r, x in zip(summaries, corrected, strict=True):
        r["holm_count"] = x
    return summaries, projects


def exact_table(rows):
    def convert(value):
        if isinstance(value, Fraction):
            return f"{value.numerator}/{value.denominator}"
        if value is None:
            return ""
        return value

    return [{k: convert(v) for k, v in row.items()} for row in rows]
