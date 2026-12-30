"""A visit changing raw edges can have a different published footprint."""

import pytest
from scripts.v31.queue_focus import SITE, classify, traced


def entry(stmt, pair, tag="Exact"):
    return dict(
        query=str(stmt),
        additions=[pair],
        removals=[],
        adds=1,
        removes=0,
        targets=[["additive", "Param"]],
        modes={"additive": 1},
        tags={tag: 1},
        plus=[pair],
        minus=[],
    )


def example():
    return dict(
        pool=[dict(key=str(q), stmt=q) for q in (1, SITE)],
        work=[entry(1, "x"), entry(SITE, "y", "HeuristicSeed")],
    )


def test_failed_publication_has_no_final_credit():
    data = dict(
        counterfactual={"H": example()},
        cases=[dict(id="y", direction="lost", stages={"H": {"present": False}})],
    )
    row = traced(data, "H", {"x", "else"})
    assert row["unique_raw_pairs"] == row["raw_h_only_pairs"] == row["seeded_rows"] == 1
    assert not row["final_h_only_pairs_from_visit"]
    assert row["visit"] == 2 and row["other_rows_in_ao2"] == row["other_rows_ao2_only"] == 1


@pytest.mark.parametrize(
    "changed", [dict(tags={"other": 1}), dict(adds=0), dict(targets=[]), dict(removes=1)]
)
def test_inconsistent_event_fails(changed):
    record = example()
    record["work"][-1].update(changed)
    with pytest.raises(AssertionError):
        classify(record)


def test_require_distinct_focus_visit():
    record = example()
    record["work"].extend(list(record["work"]))
    with pytest.raises(AssertionError):
        classify(record)
