"""Reconcile receiver decisions and paired changes on the six global-only projects."""

from __future__ import annotations

import sys
from fractions import Fraction
from itertools import product
from types import MappingProxyType

from scripts.v31.check_public import load
from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, pooled, ratio
from scripts.v31.order_report import verify_file
from scripts.v31.paired_stats import family, paired
from scripts.v31.receiver_report import RULES
from scripts.v31.replay_safety import receiver

ARMS = ("S2", "O2")
VIEWS = ("Production", "All")
METRICS = ("hits", "unwitnessed", "exact_hits", "closed_typed", "exports", "open_records")
CONTRASTS = MappingProxyType(
    {
        "static_bound": (("S2", "coarse", 1), ("S2", "plain", -1)),
        "model_bound": (("O2", "coarse", 1), ("O2", "plain", -1)),
        "model_over_static_plain": (("O2", "plain", 1), ("S2", "plain", -1)),
        "model_over_static_bound": (("O2", "coarse", 1), ("S2", "coarse", -1)),
        "interaction": (
            ("O2", "coarse", 1),
            ("O2", "plain", -1),
            ("S2", "coarse", -1),
            ("S2", "plain", 1),
        ),
    }
)
RATES = (
    ("recall_pp", "hits", "observed", 100),
    ("witness_share_pp", "hits", "exports", 100),
    ("mean_width", "width_sum", "sites", 1),
)


def clean(row):
    numeric = {
        k: int(v)
        for k, v in row.items()
        if k
        not in (
            "project",
            "arm",
            "receiver",
            "view",
            "recall_pct",
            "observed_share_pct",
            "bloat_per_hit",
            "mean_width",
        )
    }
    assert numeric["hits"] + numeric["unwitnessed"] == numeric["exports"]
    assert numeric["exact_hits"] <= numeric["hits"] <= numeric["observed"]
    assert numeric["width_sum"] >= numeric["sites"] >= numeric["narrow_sites"]
    for col, top, bottom, scale in (
        ("recall_pct", "hits", "observed", 100),
        ("observed_share_pct", "hits", "exports", 100),
        ("bloat_per_hit", "exports", "hits", 1),
        ("mean_width", "width_sum", "sites", 1),
    ):
        assert round(numeric[top] * scale / numeric[bottom], 4) == float(row[col])
    return dict(
        project=row["project"],
        arm=row["arm"],
        receiver=row["receiver"],
        view=row["view"],
        **numeric,
    )


def derive(r):
    return dict(
        recall_pct=ratio(r["hits"], r["observed"], 100),
        witness_share_pct=ratio(r["hits"], r["exports"], 100),
        mean_width=ratio(r["width_sum"], r["sites"]),
        exports_per_hit=ratio(r["exports"], r["hits"]),
    )


def contrast(table, name):
    changes = CONTRASTS[name]
    parts = [(table[arm, rule], mult) for arm, rule, mult in changes]
    assert len({row["observed"] for row, _ in parts}) == 1
    out = {k: sum(r[k] * s for r, s in parts) for k in METRICS}
    for field, top, bottom, scale in RATES:
        exact = sum(s * Fraction(r[top], r[bottom]) for r, s in parts)
        out[field] = round(float(scale * exact), 7)
    assert out["hits"] + out["unwitnessed"] == out["exports"]
    return out


def differences(data):
    projects = (*[NAMES[u] for u in DEV], "Dev-6")
    assert len(data) == len(projects) * len(VIEWS) * len(RULES) * len(ARMS)
    for project, v in product(projects, VIEWS):
        sub = {
            (r["arm"], r["receiver"]): r for r in data if (r["project"], r["view"]) == (project, v)
        }
        assert set(sub) == set(product(ARMS, RULES))
        for name in CONTRASTS:
            yield dict(project=project, view=v, comparison=name, **contrast(sub, name))


def inference(delta):
    records = []
    for group, v, k in product(
        CONTRASTS, VIEWS, ("hits", "unwitnessed", "exact_hits", "closed_typed")
    ):
        subset = [
            r[k]
            for r in delta
            if r["project"] != "Dev-6" and (r["comparison"], r["view"]) == (group, v)
        ]
        assert len(subset) == len(DEV)
        records.append(dict(comparison=group, view=v, metric=k, **paired(subset)))
    return family(records)


def controls(table, flow):
    lookup = {(r["project"], r["arm"]): r for r in flow}
    assert len(lookup) == len(flow) == (len(DEV) + 1) * len(ARMS)
    assert len(table) == len(DEV) * len(ARMS) * len(RULES)
    for row in table:
        tip = lookup[row["project"], row["arm"]]
        assert row["requests"] == tip["admitted"]
        if row["receiver"] == "coarse":
            assert row["coarse"] == tip["installed"] and row["direct_raw"] == tip["raw"]
            assert row["direct_matched_pairs"] == tip["raw_witnessed_pairs"]


def run(record=False):
    receiver("global")
    controls(load("method_global_checks.csv"), load("method_flow.csv"))
    rows = [clean(r) for r in load("method_global.csv")]
    data = pooled(rows, ("arm", "receiver", "view"), derive)
    changed = list(differences(data))
    for key, table in (("summary", data), ("changes", changed), ("inference", inference(changed))):
        verify_file(PUB / f"method_{key}.csv", table, record)
    for r in data:
        if r["project"] == "Dev-6":
            print(
                r["arm"],
                r["receiver"],
                r["view"],
                r["hits"],
                r["exports"],
                r["exact_hits"],
                r["closed_typed"],
            )


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["record"]):
        raise SystemExit("Enable assertions, optional record")
    run(bool(sys.argv[1:]))
