"""Prevent a restricted cache from silently changing the reported treatment."""

import pytest
from scripts.v31.complete_audit import coverage, extraction, verify_choice
from scripts.v31.complete_effect import PAIRINGS, site_counts
from scripts.v31.indirect import VIEWS
from scripts.v31.replay_complete import contrast, rates


def example():
    job = dict(key="q", request="h", protected=False, alternatives=2, fresh=True)
    row = dict(
        key="q",
        request="h",
        protected=False,
        candidates=["A", "B"],
        allowed=["A", "B"],
        static="A",
        model="B",
        available=True,
        reason="accepted",
    )
    return row, dict(row, model=None, available=False, reason="not covered"), job


def test_new_and_exact_reuse():
    new, old, job = example()
    verify_choice(new, old, job)
    verify_choice(new, new, dict(job, fresh=False))
    verify_choice(dict(new, model=None, reason="out of menu"), old, job)


@pytest.mark.parametrize(
    "change",
    [
        dict(key="q2"),
        dict(available=False),
        dict(static="B"),
        dict(model="C"),
        dict(request="other"),
        dict(protected=True),
        dict(candidates=["A"]),
        dict(model=None, reason=""),
    ],
)
def test_reject_treatment_drift(change):
    new, old, job = example()
    with pytest.raises(AssertionError):
        verify_choice(dict(new, **change), old, job)


def test_reused_reply_must_stay_fixed():
    new, _, job = example()
    with pytest.raises(AssertionError):
        verify_choice(dict(new, model="A"), new, dict(job, fresh=False))


def test_interaction_uses_all_four_measurements():
    scores = dict(zip(("limited_S2", "limited_O2", "S2", "O2"), (110, 114, 135, 147), strict=True))
    effects = {}
    for left, right in PAIRINGS:
        state = dict(before=dict(hits=scores[left]), after=dict(hits=scores[right]))
        effects[left + "." + right] = dict(changes=dict(Production=state))
    result = contrast(17, dict(effects=effects), "Production")
    assert result["change"] == 8
    assert result["complete_lead"] == 12 and result["limited_lead"] == 4
    effects["S2.O2"]["changes"]["Production"]["before"]["hits"] = 134
    with pytest.raises(AssertionError):
        contrast(17, dict(effects=effects), "Production")


def test_width_counts_each_target_once_at_a_call_site():
    data = {
        "edges": [
            ("a", "f", 1, "Exact"),
            ("a", "f", 1, "HeuristicSeed"),
            ("a", "g", 1, "Exact"),
            ("a", "g", 2, "Exact"),
        ]
    }
    observed = {("a", "f"), ("test_foo.c", "x")}
    assert site_counts(data, "All", observed) == dict(observed=2, sites=2, width_sum=3)
    assert site_counts(data, "Production", observed)["observed"] == 1


def test_width_preserves_weight_and_both_trace_views():
    cells = {"S2": {"views": {k: dict(hits=1, sites=2, mean_width=1.5, exports=2) for k in VIEWS}}}
    index = {"S2": {k: dict(observed=3, sites=2, width_sum=3) for k in VIEWS}}
    rows = list(coverage(28, cells, index))
    assert len(rows) == 2 and rows[0]["unwitnessed"] == 1
    assert rates(rows[0]) == dict(recall_pct=33.33333, witnessed_pct=50.0, mean_width=1.5)
    index["S2"]["All"]["width_sum"] = 2
    with pytest.raises(AssertionError):
        list(coverage(28, cells, index))


def test_require_full_trace_even_without_test_files():
    x = dict(
        project="Dev-6",
        view="All",
        exports=3,
        unwitnessed=1,
        hits=2,
        observed=5009,
        width_sum=3,
        sites=1,
    )
    assert rates(x)["mean_width"] == 3
    with pytest.raises(AssertionError):
        rates(dict(x, observed=1412))


def test_missing_comparison():
    with pytest.raises(AssertionError):
        extraction({}, {})
