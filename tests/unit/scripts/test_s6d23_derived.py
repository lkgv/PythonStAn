"""Derived tables must remain paired under complete, sparse and tied counts."""

from __future__ import annotations

from itertools import product

from scripts.s3.s6d23_review import common as c, derive, exposure, matrix
from tests.unit.scripts.test_s6d23_postcheck import _replay


def example(monkeypatch):
    data = _replay(monkeypatch)
    tables = matrix.check(data)
    for row in tables["work"].values():
        for k in (*sorted(matrix.TIMES), "expanded_endpoints"):
            row.setdefault(k, 0)
    for row in tables["safety"].values():
        for k in ("patch_sites", "trace_closed"):
            row.setdefault(k, 0)
    masks = {
        (m, u, a, g): dict(events=0, observed=0, line_hits=0, pair_hits=0)
        for (m, u, a), g in product(c.KEYS, exposure.GROUPS)
    }
    pairs = {
        (m, u, g, f): dict(gain=0, loss=0, common=0)
        for m, u, g, f in product(c.MODES, c.UIDS, exposure.GROUPS, exposure.FORMS)
    }
    return data, tables, (masks, pairs)


def test_equal_counts_are_never_a_gain(monkeypatch):
    _, tables, stress = example(monkeypatch)
    out = derive.outputs(tables, stress)
    assert {k: len(v) for k, v in out.items()} == dict(
        summary=36, costs=24, turnover=342, gates=2, scans=20, contrasts=380, stress=28
    )
    for rows in out.values():
        assert c.csv_data(rows)
    assert all(r["net_joint_hits"] == 0 and r["recall_pp"] == "0.000000" for r in out["contrasts"])
    assert all(r["proof_saving_pct"] == "" for r in out["scans"])
    assert all(r["menu_saving_pct"] == "33.333333" for r in out["scans"])
    assert all(r["additive_menu_saving_pct"] == "60.000000" for r in out["scans"])


def test_evidence_share_is_hit_weighted_by_exports():
    a = dict(exported_hits=8, exported=20, labels=10)
    b = dict(exported_hits=7, exported=10, labels=10)
    assert derive.difference(a, b, "labels") == "10.000000"
    assert derive.difference(a, b, "exported") == "-30.000000"
    assert derive.difference(a, dict(b, exported=0), "exported") == ""
