"""Evaluate two completed graphs with the fixed edge and indirect clients.

This module never opens project source, proposes a target, or runs the solver.
Ground truth is an explicit post-publication scoring input.
"""

from __future__ import annotations

from collections import Counter

from scripts.v31.indirect import VIEWS, evaluate, single_view
from scripts.v31.native_report import fingerprint, relative
from scripts.v31.profile import metrics

LEVELS = ("exact_supported", "supported", "unsupported")
POINTS = (
    "hits",
    "exports",
    "exact_hits",
    "typed",
    "closed_typed",
    "open_records",
    "sites",
    "mean_width",
)


def rows(raw, key):
    return Counter(fingerprint(row) for row in raw[key])


def diff(before, after, key):
    old, new = (rows(r, key) for r in (before, after))
    return {
        "removed": (old - new).total(),
        "added": (new - old).total(),
        "unchanged": (old & new).total(),
        "change_digest": fingerprint([sorted((old - new).items()), sorted((new - old).items())]),
    }


def projection(raw, observed, view, indirect):
    direct = metrics(raw, observed, view == "Production")
    return {
        **{k: direct[k] for k in POINTS},
        **{k: indirect[k] for k in LEVELS},
    }


def study(before, after, observed):
    """The H argument to evaluate denotes the reference in this comparison."""
    report = {}
    for view in VIEWS:
        truth, graphs = single_view({"H": before, "test": after}, view, observed)
        baseline, reference = graphs["H"]
        changed, exact = graphs["test"]
        counts = evaluate(truth, graphs)
        prior, result = counts["H", 5], counts["test", 5]
        report[view] = {
            "before": projection(before, observed, view, prior),
            "after": projection(after, observed, view, result),
            "direct": relative(changed, baseline, truth),
            "exact": relative(exact, reference, truth),
            "indirect": {k + d: result[k + d] for k in LEVELS for d in ("_gained", "_lost")},
            "hits_delta": fingerprint(
                [sorted((changed - baseline) & truth), sorted((baseline - changed) & truth)]
            ),
        }
    return report


def validate_direct(before, after, direct):
    assert direct["added"] == direct["new_hits"] + direct["new_unwitnessed"]
    assert direct["removed"] == direct["lost_hits"] + direct["removed_unwitnessed"]
    assert after["exports"] - before["exports"] == direct["added"] - direct["removed"]
    assert after["hits"] - before["hits"] == direct["new_hits"] - direct["lost_hits"]


def validate(rows):
    assert set(rows) == set(VIEWS)
    for row in rows.values():
        left, right = row["before"], row["after"]
        for side in (left, right):
            assert side["exact_hits"] <= side["hits"] <= side["exports"]
            assert side["exact_supported"] <= side["supported"]
            assert side["closed_typed"] <= side["typed"]
        validate_direct(left, right, row["direct"])
        exact = row["exact"]
        assert right["exact_hits"] - left["exact_hits"] == exact["new_hits"] - exact["lost_hits"]
        indirect = row["indirect"]
        for k in LEVELS:
            assert right[k] - left[k] == indirect[k + "_gained"] - indirect[k + "_lost"]
        for section in ("direct", "exact", "indirect"):
            assert all(type(x) is int and x >= 0 for x in row[section].values())
