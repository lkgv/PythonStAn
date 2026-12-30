"""Resolve source tickets against the exact IR statement before counting a match."""

import pytest
from scripts.v31.flow_report import decision, line_metrics
from scripts.v31.method_effect import contrast
from scripts.v31.proposal_flow import attempts, status, validate


def test_identical_line_match_elsewhere_is_not_a_verified_solver_path():
    ticket = dict(
        model="p.y",
        model_hit=1,
        protected=True,
        supported={"p.y"},
        exact_span=None,
        verified_menu=["p.y"],
    )
    flags = ["exact", "exact", "absent"]
    status = decision(ticket, "model", None, flags)
    stats = line_metrics(status)
    assert stats["credited"] and stats["shield_line"]
    assert not stats["through_line"] and not stats["through_new_both"]


def test_raw_edge_can_be_filtered_or_export_on_a_different_line():
    ticket = dict(
        model="p.y",
        model_hit=1,
        protected=False,
        supported={"p.y"},
        exact_span=["p.y"],
        verified_menu=["p.y"],
    )
    install = dict(action="coarse", raw=["HeuristicSeed"])
    x = decision(ticket, "model", install, ["other_line", "absent", "absent"])
    assert x["pair"] and not x["export"]
    stats = line_metrics(x)
    assert stats["filtered_line"] and not stats["through_span"]
    y = decision(ticket, "model", install, ["open", "absent", "absent"])
    stats = line_metrics(y)
    assert stats["through_span"] and stats["through_new_both"] and not stats["through_exact"]


def group(stmts=(4,)):
    return dict(a=dict(line=15, scope="p.f", statements=list(stmts), protected=False, static="p.g"))


def example(stmt=4):
    return dict(
        rule="coarse",
        items=[
            dict(
                action="plain",
                stmt=stmt,
                callee="p.g",
                scope="p.f",
                line=15,
                anchor_closed=False,
                target_closed=False,
            )
        ],
    )


def test_other_statement_on_line_is_not_the_proposal():
    with pytest.raises(ValueError):
        attempts(group(), "S2", example(5))
    with pytest.raises(ValueError):
        attempts(group() | dict(b=group()["a"]), "S2", example())


def test_no_second_credit_for_the_same_verified_statement():
    receiver = example()
    receiver["items"] *= 2
    with pytest.raises(AssertionError):
        attempts(group(), "S2", receiver)


def test_no_closed_anchor_credit():
    receiver = example()
    receiver["items"][0]["anchor_closed"] = True
    with pytest.raises(AssertionError):
        attempts(group(), "S2", receiver)


def test_meter_totals_close_without_a_label():
    record = dict(
        receiver=example(),
        projection={"a": ["absent"] * 3},
        seeds={"consulted": 1, "source verified": 1},
    )
    assert list(validate(group(), "S2", record)) == ["a"]
    record["seeds"]["consulted"] = 2
    with pytest.raises(AssertionError):
        validate(group(), "S2", record)


def test_exact_elsewhere_does_not_upgrade_this_line():
    at = {("p.f", "p.g"): {(10, "Exact"), (15, "HeuristicSeed")}}
    assert status(at, group()["a"], "p.g") == "open"
    at["p.f", "p.g"].add((15, "Exact"))
    assert status(at, group()["a"], "p.g") == "exact"


def cell(n):
    return dict(
        hits=n,
        exports=n + 2,
        unwitnessed=2,
        sites=5,
        width_sum=n + 2,
        observed=10,
        closed_typed=4,
        exact_hits=3,
        open_records=7,
    )


def test_binding_interaction_subtracts_both_plain_controls():
    table = {
        ("S2", "plain"): cell(4),
        ("S2", "coarse"): cell(6),
        ("O2", "plain"): cell(5),
        ("O2", "coarse"): cell(9),
    }
    result = contrast(table, "interaction")
    assert result["hits"] == 2 and result["recall_pp"] == 20
    assert result["unwitnessed"] == result["exact_hits"] == 0
    assert result["mean_width"] == 0.4
    table["O2", "coarse"]["observed"] = 15
    with pytest.raises(AssertionError):
        contrast(table, "interaction")
