"""Recompute the public statistics using project-level paired units."""
import json

import pytest

from scripts.v31.fp_dev_receipts import PUBLIC, study, verify
from scripts.v31.fp_dev_tables import aggregate, cells, limits, resample, table


@pytest.fixture(scope="module")
def receipts():
    return study("dev_primary")


def test_project_table_matches_all_published_cells(receipts):
    data = cells(receipts)
    assert len(data) == 6 * 6 * 3
    assert table(data) == (PUBLIC / "dev_primary.csv").read_text()
    for uid in (15, 17, 23, 28, 41, 46):
        for a in ("B", "U", "P0", "L", "C0", "CL"):
            full = data["Production", uid, a]
            all_files = data["All", uid, a]
            assert full["budget_cpu_ns"] == all_files["budget_cpu_ns"]
            assert full["observed"] == data["Library", uid, a]["observed"]
            assert full["hits"] <= all_files["hits"]
            assert full["type_closed"] <= all_files["type_closed"]


@pytest.mark.parametrize("case", ("duplicate", "missing", "input", "joint", "negative",
                                  "path", "role", "budget", "anchor", "site", "failure"))
def test_corrupted_receipt_cannot_contribute(case):
    rows = json.loads((PUBLIC / "dev_primary.json").read_text())
    row = rows[0]
    arm = row["arms"]["L"]
    graph = row["direct"]["Production"]["L"]
    if case == "duplicate":
        rows[1] = rows[0]
    elif case == "missing":
        rows.pop()
    elif case == "input":
        row["source"] = ""
    elif case == "joint":
        graph["support"]["joint"]["hits"] += 1
    elif case == "negative":
        arm["reach"]["combined"]["current"] = "before"
    elif case == "path":
        graph["paths"]["5"]["supported"] += 1
    elif case == "role":
        arm["resources"]["pair"]["roles"] = ""
    elif case == "budget":
        arm["resources"]["timing"]["exhausted"] = 1
    elif case == "anchor":
        row["panel"]["L"]["stages"]["admitted"]["sites"] = 500
    elif case == "site":
        row["panel"]["L"]["total"] -= 1
    elif case == "failure":
        arm["reach"]["combined"]["after"]["failures"].append("pkg.f")
    with pytest.raises((AssertionError, KeyError)):
        verify(rows)


def test_resampling_keeps_project_pair_and_reweights_denominators():
    d = {}
    for i, n in ((1, 10), (2, 90)):
        for a in ("P0", "L"):
            hits = 3 + (i if a == "L" else 0)
            d["library", i, a] = dict(hits=hits, observed=n, exports=n, exact_hits=hits, joint_hits=hits)
    draws = list(resample(d, "library", {1, 2}))
    assert len(draws) == 4
    assert draws[1] == draws[2] and draws[1][0] == 3
    assert draws[0][0] == 10 and draws[-1][0] == pytest.approx(100 * 2 / 90)
    assert limits([v[-1] for v in draws]) == (2, 4, 4, 4)
    assert aggregate(d, "library", {1, 2}, "L")["hits"] == 9
