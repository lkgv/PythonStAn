"""Retain changed type rows from the Arrow intervention, including open records."""

from __future__ import annotations

from collections import Counter

from scripts.v31.intervention import diff
from scripts.v31.native import is_test
from scripts.v31.native_report import fingerprint


def rows(before, after):
    def select(left, right):
        used = Counter(fingerprint(t) for t in right)
        changed = []
        for item in left:
            key = fingerprint(item)
            if used[key]:
                used[key] -= 1
            else:
                changed.append(item)
        return sorted(changed, key=fingerprint)

    x, y = before["types"], after["types"]
    return dict(old=select(x, y), new=select(y, x))


def counts(rows, view):
    active = [r for r in rows if view == "All" or not is_test(r[0])]
    assert all(len(r) == 5 and type(r[4]) is bool and type(r[3]) is list for r in rows)
    return dict(
        closed_typed=sum(bool(t[3]) and not t[4] for t in active),
        typed=sum(bool(t[3]) for t in active),
        open_records=sum(t[4] for t in active),
    )


def compare(view, contrast):
    old, new = (contrast["type_rows"][k] for k in ("old", "new"))
    difference = diff({"types": old}, {"types": new}, "types")
    assert not difference["unchanged"]
    assert (
        dict(difference, unchanged=contrast["differences"]["types"]["unchanged"])
        == contrast["differences"]["types"]
    )
    first, last = counts(old, view), counts(new, view)
    result = contrast["effects"][view]
    for k in first:
        assert last[k] - first[k] == result["after"][k] - result["before"][k]
    return {
        **{"lost_" + k: v for k, v in first.items()},
        **{"gained_" + k: v for k, v in last.items()},
    }
