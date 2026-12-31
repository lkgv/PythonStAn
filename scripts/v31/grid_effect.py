"""Exact accounting for two decision blocks and the full four-choice subexperiment."""

from __future__ import annotations

from itertools import permutations
from math import factorial

from scripts.v31.indirect import VIEWS
from scripts.v31.isolate_reasons import KEYS, amount
from scripts.v31.native import NAMES
from scripts.v31.native_report import pooled


def paths(s, o, ss, so, os, oo):
    """The extension can be introduced with either selector held constant."""
    limited = o - s
    complete = oo - ss
    opportunity_s = (os - o) - (ss - s)
    opportunity_o = (oo - o) - (so - s)
    answer_s = so - ss
    answer_o = oo - os
    change = complete - limited
    assert opportunity_s + answer_o == opportunity_o + answer_s == change
    return dict(
        limited_static=s,
        limited_model=o,
        static_static=ss,
        static_model=so,
        model_static=os,
        model_model=oo,
        limited_lead=limited,
        complete_lead=complete,
        change=change,
        opportunity_static=opportunity_s,
        opportunity_model=opportunity_o,
        choice_static=answer_s,
        choice_model=answer_o,
        interaction=answer_o - answer_s,
        opportunity_average=(opportunity_s + opportunity_o) / 2,
        choice_average=(answer_s + answer_o) / 2,
    )


def verify(r):
    assert r["choice_average"] + r["opportunity_average"] == r["change"]
    assert r["opportunity_model"] - r["opportunity_static"] == r["interaction"]
    assert r["limited_lead"] + r["change"] == r["complete_lead"]
    return {}


def corners(rows, complete, view, metric, dimension):
    def cell(a, bit):
        item = rows[a + "." + bit * dimension]
        return amount(item["effect"]["changes"][view]["after"], metric)

    x = complete["effects"]["limited_S2.limited_O2"]["changes"][view]
    y = complete["effects"]["S2.O2"]["changes"][view]
    ss, so, os, oo = (cell(a, b) for a in ("S2", "O2") for b in ("0", "1"))
    assert (ss, oo) == tuple(amount(y[k], metric) for k in ("before", "after"))
    return paths(amount(x["before"], metric), amount(x["after"], metric), ss, so, os, oo)


def attribution(data, complete):
    rows = []
    for uid, d in data.items():
        for v in VIEWS:
            for k in KEYS:
                effect = corners(d["rows"], complete[uid], v, k, len(d["lock"]["parts"]))
                rows.append(dict(project=NAMES[int(uid)], view=v, metric=k, **effect))
    return pooled(rows, ("view", "metric"), verify)


def permutation_effects(values):
    """Marginal counts over every order, without rounding the inputs or weights."""
    n = 4
    assert len(values) == 2**n
    by_position = [[] for _ in range(n)]
    for order in permutations(range(n)):
        mask = ["0"] * n
        for i in order:
            old = values["".join(mask)]
            mask[i] = "1"
            by_position[i].append(values["".join(mask)] - old)
    expected = values["1" * n] - values["0" * n]
    assert sum(map(sum, by_position)) == expected * factorial(n)
    return by_position


def inspect_pairs(values, i, j):
    assert 0 <= i < j < 4
    result = []
    for mask in sorted(values):
        if mask[i] == "1" or mask[j] == "1":
            continue

        def include(*bits):
            return values["".join("1" if n in bits else c for n, c in enumerate(mask))]

        result.append(include(i, j) - include(i) - include(j) + include())
    assert len(result) == 4
    return result


def describe(out):
    return dict(
        placements=len(out),
        numerator=sum(out),
        mean=sum(out) / len(out),
        minimum=min(out),
        maximum=max(out),
        positive=sum(x > 0 for x in out),
        negative=sum(x < 0 for x in out),
        zero=sum(x == 0 for x in out),
    )


def furl(table, mask_grid):
    shares = []
    interactions = []
    for arm in ("S2", "O2"):
        for view in VIEWS:
            for metric in KEYS:
                x = {
                    label[3:]: amount(r["effect"]["changes"][view]["after"], metric)
                    for label, r in mask_grid["rows"].items()
                    if label.startswith(arm + ".")
                }
                fields = dict(project="Furl", arm=arm, view=view, metric=metric)
                for i, delta in enumerate(permutation_effects(x)):
                    q = table[mask_grid["lock"]["parts"][i][0]]
                    shares.append(
                        dict(
                            **fields,
                            position=i + 1,
                            site=q["key"],
                            line=q["line"],
                            static=q["static"],
                            model=q["model"],
                            **describe(delta),
                        )
                    )
                    for j in range(i + 1, 4):
                        out = inspect_pairs(x, i, j)
                        interactions.append(
                            dict(**fields, first=i + 1, second=j + 1, **describe(out))
                        )
    return shares, interactions
