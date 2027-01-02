"""Evaluate pair identities before pooling. Two builds of one project are never pooled."""

from __future__ import annotations

from scripts.s3.coupled9.inventory import PANEL

PAIRS = (
    *(("L", x) for x in PANEL if x != "L"),
    ("P0", "C0"),
    ("-V", "NoV"),
    ("P0", "B"),
    ("-V", "B"),
    ("CL", "C0"),
    ("Allocate", "Scan"),
    ("Allocate", "StaticScan"),
    ("Scan", "StaticScan"),
)
FIELDS = (
    "exported",
    "exact",
    "joint",
    "raw",
    "client_only",
    "linked",
    "raw_only",
    "divergent",
    "dual",
)


def delta(left, right, observed):
    a = set(map(tuple, left))
    b = set(map(tuple, right))
    assert len(a) == len(left) and len(b) == len(right)
    return dict(
        more=len(a - b),
        less=len(b - a),
        common=len(a & b & observed),
        gain=sorted((a - b) & observed),
        loss=sorted((b - a) & observed),
    )


def _fixed(a, b):
    roles = a["arm"], b["arm"]
    fixed = {k: v == b["signatures"][k] for k, v in a["signatures"].items()}
    x, y = a["metrics"], b["metrics"]
    if roles in (("L", "CL"), ("P0", "C0"), ("L", "OpenScan")):
        assert all(fixed[n] for n in ("roles", "selection", "queries"))
    if roles == ("L", "Allocate"):
        assert x["legacy"] == y["legacy"]
        assert {k: r[1] for k, r in x["costs"].items()} == {k: r[1] for k, r in y["costs"].items()}
    if roles in (("L", "-V"), ("L", "ProofScan"), ("L", "Scan"), ("L", "NoV")):
        assert fixed["roles"] and fixed["selection"]
    if roles == ("L", "ProofScan"):
        assert x["costs"] == y["costs"]
    if roles == ("L", "OpenScan"):
        assert x["costs"] == y["costs"] and y["expanded"] > 0
        inv = x["invariance"]
        assert inv and inv == y["invariance"], (
            a["uid"],
            a["mode"],
            [k for k, v in inv.items() if y["invariance"][k] != v],
        )
        assert all(a["sets"][k] == b["sets"][k] for k in ("joint", "exact", "raw"))
        assert set(map(tuple, a["sets"]["exported"])) <= set(map(tuple, b["sets"]["exported"]))
    return fixed


def comparison(a, b):
    assert all(
        a[k] == b[k]
        for k in (
            "uid",
            "mode",
            "engine",
            "seal",
            "source",
            "baseline",
            "inventory",
            "observed",
            "full_reference",
        )
    )
    assert a["metrics"]["roster"] == b["metrics"]["roster"]
    assert all(d["metrics"]["settled"] and not d["metrics"]["exhausted"] for d in (a, b))
    gold = set(map(tuple, a["observed"]))
    va, vb = [r["views"]["Production"]["values"] for r in (a, b)]
    assert len(gold) == va["labels"] == vb["labels"]
    fixed = _fixed(a, b)
    differences = {key: delta(a["sets"][key], b["sets"][key], gold) for key in FIELDS}
    for key, result in differences.items():
        assert va[key] - vb[key] == result["more"] - result["less"]
        assert va[key + "_hits"] == len(result["gain"]) + result["common"]
        assert vb[key + "_hits"] == len(result["loss"]) + result["common"]
    return dict(
        equal=fixed,
        delta=differences,
        inputs=[a["record"], b["record"]],
        arm=a["arm"],
        control=b["arm"],
    )


def panel(rows):
    assert tuple(rows) == PANEL
    assert rows["OpenScan"]["metrics"]["expanded_costs"] == rows["Scan"]["metrics"]["costs"]
    assert rows["StaticScan"]["metrics"]["costs"] == rows["Scan"]["metrics"]["costs"]
    return [comparison(rows[a], rows[b]) for a, b in PAIRS]
