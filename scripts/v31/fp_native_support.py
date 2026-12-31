"""Separate exported, native and jointly supported call edges.

A line witness does not distinguish nested calls. Exact statement attribution
requires the corresponding native receipt, including its specific IR index.
"""
from __future__ import annotations

from scripts.v31.native import canonical, pairs
from scripts.v31.native_report import valid


def lines(rows, view="All", tag="Exact"):
    return {
        (canonical(u), canonical(v), n) for u, v, n, status in rows
        if (tag is None or status == tag) and valid(view, (canonical(u), canonical(v)))
    }


def bridge(row, view):
    raw = lines(row["raw"], view)
    current = lines(row["edges"], view)
    all_raw, all_current = pairs(raw), pairs(current)
    jointly = pairs(raw & current)
    linked = {
        (canonical(u), canonical(v), n)
        for _, _, u, v, n, ok in row["dispatch"]["supported"]
        if ok and valid(view, (canonical(u), canonical(v)))
    }
    assert linked <= raw & current, linked - (raw & current)
    return dict(
        exported=pairs(lines(row["edges"], view, None)),
        exact=all_current, raw=all_raw, joint=jointly, linked=pairs(linked),
        raw_only=all_raw - all_current, client_only=all_current - all_raw,
        divergent=(all_current & all_raw) - jointly,
        dual=pairs(raw & lines(row["raw"], view, "HeuristicSeed")),
    )


def support_counts(panel, observed):
    return {label: dict(pairs=len(bag), hits=len(bag & observed)) for label, bag in panel.items()}


def signed(left, right, observed):
    assert left.keys() == right.keys()
    result = {}
    for name, old in left.items():
        new = right[name]
        win, loss = new - old, old - new
        result[name] = dict(
            gain=len(win & observed), loss=len(loss & observed), extra=len(win - observed),
            removed=len(loss - observed), common=len(old & new & observed),
        )
    return result
