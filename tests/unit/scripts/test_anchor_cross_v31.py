"""Separate an admitted fallback symbol, method request and witnessed dispatch."""

import pytest
from scripts.v31.anchor_cross import baseline, projected


def item():
    pre = dict(
        reason="open",
        offered=True,
        stmt=5,
        slot=4,
        ports=1,
        ranked=True,
        exact=0,
        heuristic=0,
        exact_edge=False,
    )
    post = dict(
        target="p.f",
        installed=True,
        action="coarse",
        tags=["HeuristicSeed"],
        line=True,
        exported=True,
    )
    return pre, post


def test_binding_failure_does_not_get_credit_from_an_independent_export():
    pre, post = item()
    post.update(action="IR or signature refused", tags=[])
    row = projected(pre, post, {"span": ["p.f"]})
    assert row["admitted"] and row["unbound"] and not row["bound"]
    assert not row["raw_export_span"] and not row["raw_export_line"]


def test_same_line_support_does_not_transfer_across_expressions():
    pre, post = item()
    row = projected(pre, post, {"span": ["p.g"]})
    assert row["raw_export_line"] and not row["raw_export_span"]


def test_unobserved_expression_does_not_become_a_failed_span():
    pre, post = item()
    row = projected(pre, post, None)
    assert not row["exact_span_panel"] and not row["raw_export_span"]


def test_cannot_claim_an_exact_emission_as_a_heuristic_method():
    pre, post = item()
    post["tags"] = ["Exact"]
    with pytest.raises(AssertionError):
        projected(pre, post, None)


def test_closed_anchor_receipt_cannot_count_as_installed():
    pre, post = item()
    pre.update(reason="exact_atom", exact=1)
    with pytest.raises(AssertionError):
        projected(pre, post, None)


def test_changed_solver_signatures_cannot_be_rebased():
    with pytest.raises(AssertionError):
        baseline(28, "O2", {"emissions": [{"edges": "b"}]}, {"28.O2.coarse": {"edges": "a"}}, {})
