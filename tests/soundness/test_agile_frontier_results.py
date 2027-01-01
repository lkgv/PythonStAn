"""Recheck the routing controls and their paired outcomes on published commitments."""

from copy import deepcopy

import pytest
from scripts.s3 import report_agile_frontier as r


def test_pairs_and_charges():
    r.main()
    stats, charges, rows = r.score.tables(False)
    assert len(rows) == len(charges) == 360
    assert {c["finish"] for c in charges} == {"stop"}
    assert sum(int(c["peak"]) for c in charges) == 626993184
    assert sum(int(c["picked"]) for c in charges) == 81
    panel = {t["policy"]: t for t in stats if t["panel"] == "All9"}
    assert (panel["all"]["observed"], panel["all"]["pairs"]) == (31, 1143)
    assert (panel["model"]["observed"], panel["model"]["aligned"]) == (24, 24)
    for name, hits in (
        ("allocate", 11),
        ("static", 21),
        ("original", 18),
        ("hash", 12),
        ("scatter", 3),
    ):
        assert (panel[name]["picks"], panel[name]["observed"]) == (81, hits)
    assert (panel["allocate"]["model_only"], panel["allocate"]["control_only"]) == (15, 2)
    assert (
        sum(t["net"] for t in stats if t["panel"].startswith("p") and t["policy"] == "allocate")
        == 13
    )


def test_paired_project_symmetry():
    assert r.flip([1, 7, 4, 1]) == (2, 16)
    assert r.flip([-1, 1, 0]) == (4, 4)
    assert r.flip([0] * 9) == (1, 1)


@pytest.mark.parametrize("key", ["allocate", "hash", "static", "model"])
def test_tamper(key):
    source = r.score.read(r.score.RESULT)
    forged = deepcopy(source)
    row = next(row for row in forged["decisions"].values() if row["assignment"][key])
    row["assignment"][key].clear()
    with pytest.raises(AssertionError):
        r.score.validate(forged)
