"""Pre-score treatment and controls for residual dispatch requests.

Coordinates are local to one sealed menu. This module has no scoring input.
"""

from __future__ import annotations

from collections import defaultdict

from scripts.s3 import agile_frontier as f

CONTROLS = ("static", "original", "hash")
ARMS = ("model", "producer", *CONTROLS, "allocate", "scatter", "first", "all")


def rank(row, name):
    order = f.ordered(row, "hash")
    return [order.index(x) for x in f.ordered(row, name)]


def schedule(rows, votes):
    """Match static controls at each site and independently redistribute the total."""
    assert set(rows) == set(votes)
    total = defaultdict(int)
    local = {}
    budgets = defaultdict(list)
    for key, row in sorted(rows.items()):
        order = f.ordered(row, "hash")
        width = len(order)
        assert row["group"] == key and width >= 1
        answer = votes[key] or ()
        chosen = [i for i, basis in answer]
        assert len(chosen) == len(set(chosen)) <= min(2, width)
        assert all(
            type(i) is int and 0 <= i < width and b in ("producer", "usage") for i, b in answer
        )
        local[key] = dict(
            model=chosen,
            producer=[i for i, b in answer if b == "producer"],
            **{arm: rank(row, arm)[: len(chosen)] for arm in CONTROLS},
            first=rank(row, "static")[:1],
            all=list(range(width)),
            allocate=[],
            scatter=[],
        )
        uid = row["uid"]
        total[uid] += len(chosen)
        for i, c in enumerate(order):
            budgets[uid].append((-c["rank"], c["original"], f.tie(row, c), key, i))
    for uid, entries in budgets.items():
        for arm, priority in (
            ("allocate", sorted(entries)),
            ("scatter", sorted(entries, key=lambda x: x[2])),
        ):
            count = total[uid]
            if not count:
                continue
            for _, _, _, key, i in priority:
                xs = local[key][arm]
                if len(xs) >= 2:
                    continue
                xs.append(i)
                count -= 1
                if count == 0:
                    break
            assert count == 0
    for arm in ("allocate", "scatter", *CONTROLS):
        assert sum(len(t[arm]) for t in local.values()) == sum(total.values())
    return local


def cost_order(group, row):
    """Deterministic scheduling for follow-up replays, independent of votes."""
    return row["uid"], f.stable([f.SALT, "follow", group])


def directions(rows, schedules, label):
    if label not in ARMS:
        raise ValueError("Unexpected arm")
    assert set(rows) == set(schedules)
    output = defaultdict(list)
    for key in sorted(rows, key=lambda k: cost_order(k, rows[k])):
        row = rows[key]
        items = f.ordered(row, "hash")
        indices = schedules[key][label]
        picked = [items[i]["name"] for i in indices]
        if picked:
            assert len(set(picked)) == len(picked)
            output[row["uid"]].append((row["scope"], row["span"], row["mode"], picked))
    return dict(output)
