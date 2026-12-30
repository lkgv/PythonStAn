"""The line witness cannot attribute a call to the wrong statement."""

from __future__ import annotations

from types import SimpleNamespace as Row

import pytest
from scripts.v31.nested_effect import tagged
from scripts.v31.nested_trial import CLOCK, LINE, SCOPE, STMTS, blocked, withhold
from scripts.v31.replay_nested import details


def rows():
    return [
        [SCOPE, LINE, STMTS[1], 4, CLOCK, True],
        [SCOPE, LINE, 750, 19, "pkg.log", False],
        [SCOPE, LINE, 900, 6, "pkg.f", True],
        [SCOPE, LINE, STMTS[0], 12, CLOCK, True],
    ]


@pytest.mark.parametrize(
    "bits,slots", [("11", [4, 6, 12]), ("10", [6, 12]), ("01", [4, 6]), ("00", [6])]
)
def test_omit_after_verification_in_original_order(bits, slots):
    approved = [Row(accepted=True, target_slot=s) for s in (4, 6, 12)]
    assert [x.target_slot for x in withhold(approved, rows(), bits)] == slots


@pytest.mark.parametrize("bad", [0, 2, True, "all", "1", "000", None])
def test_wrong_bits(bad):
    with pytest.raises(ValueError):
        blocked(rows(), bad)


def test_conflict_missing_slot_and_source_rejected():
    for bad in (rows()[:-1], rows() + rows()[:1], [rows()[0] + ["source"], *rows()[1:]]):
        with pytest.raises((AssertionError, ValueError)):
            blocked(bad, "11")
    with pytest.raises(AssertionError):
        withhold([Row(accepted=True, target_slot=x) for x in [12, 6, 4]], rows(), "10")


def test_line_status_requires_caller_and_line():
    data = {
        "edges": [
            ["src." + SCOPE, CLOCK, LINE, "HeuristicSeed"],
            [SCOPE, CLOCK, LINE + 1, "Exact"],
            ["other", CLOCK, LINE, "Exact"],
        ]
    }
    assert tagged(data, "edges") == ["HeuristicSeed"]


def test_pair_hit_on_outer_call_does_not_imply_inner_edge():
    spans = [[SCOPE, LINE, 28, LINE, 38], [SCOPE, LINE, 28, LINE, 65]]
    code = dict(locations=spans, arity=[0, 1], names=["now", "strftime"])
    info = dict(
        heuristic=[CLOCK], exact=[], closed=False, target_closed=False, open_ports=1, keywords=0
    )
    inner = dict(
        **info,
        slot=2,
        stmt=STMTS[0],
        span=spans[0],
        errors=["missing_argument"],
        positional=0,
        links=[],
    )
    outer = dict(
        **info,
        slot=5,
        stmt=STMTS[1],
        span=spans[1],
        errors=[],
        positional=1,
        links=[[CLOCK, "HeuristicSeed"]],
    )
    event = dict(mask="11", items=[inner, outer], forwarded=200)
    trial = dict(detail=event, export=["HeuristicSeed"], raw=["HeuristicSeed"])
    a, b = details(code, "O2", "11", trial)
    assert not a["same_statement_heuristic"] and b["same_statement_heuristic"]
    assert a["exported_line_heuristic"] and b["exported_line_heuristic"]
    assert a["errors"] == "missing_argument"
    with pytest.raises(AssertionError):
        details(code, "O2", "10", trial)
    with pytest.raises(AssertionError):
        details(code, "O2", "11", dict(trial, detail=dict(event, items=[outer, inner])))
