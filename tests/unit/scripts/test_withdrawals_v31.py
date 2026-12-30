"""Safety receipts must preserve coverage and location identity."""

import pytest
from scripts.v31.type_withdrawals import audit_sites, audit_views, cases, totals


def location(module="public", param="value"):
    return dict(
        site=[module, "f", param],
        heuristic=True,
        formal=True,
        ports=0,
        exact_atoms=0,
        heuristic_atoms=1,
        observed=True,
    )


def fixture():
    a = location()
    b = dict(
        location("tests.example"), observed=False, heuristic=False, exact_atoms=1, heuristic_atoms=0
    )
    proof = dict(site=a["site"], closed_pred=["str"], missed=["int"])
    meta = dict(typed=10, old_closed=7, heuristic_only=0, both=1)
    rows = [
        dict(meta, view="Production", guarded_closed=6, open_callers_only=0),
        dict(meta, view="All", guarded_closed=5, open_callers_only=1),
    ]
    audit = dict(
        exit_checks=1,
        checked=5,
        closed_before=3,
        closed_after=2,
        missed_before=1,
        missed_after=0,
        exit_flags=0,
    )
    return dict(
        project="PyJWT",
        uid=15,
        arm="H",
        measure=audit,
        views=rows,
        failures=[proof],
        withdrawals=[a, b],
    )


def test_observations_and_static_population_have_distinct_denominators():
    raw = fixture()
    audit_sites(raw)
    audit_views(raw)
    prod, all_files = totals([raw], "H")
    assert prod["withdrawn"] == 1 and all_files["withdrawn"] == 2
    assert prod["observed_withdrawals"] == all_files["observed_withdrawals"] == 1
    (case,) = cases(raw)
    assert case["production"] and case["guarded_status"] == "open"
    assert case["missed"] == "int" and case["prior_prediction"] == "str"


@pytest.mark.parametrize(
    "edit",
    [
        "duplicate",
        "unobserved",
        "missing",
        "failure",
        "port",
        "no_closure",
        "wrong_reason",
        "no_types",
    ],
)
def test_mismatch_is_rejected(edit):
    raw = fixture()
    a = raw["withdrawals"][0]
    if edit == "duplicate":
        raw["withdrawals"].append(a)
    elif edit == "unobserved":
        a["observed"] = False
    elif edit == "missing":
        raw["failures"].clear()
    elif edit == "failure":
        raw["failures"][0]["missed"] = ["str"]
    elif edit == "port":
        a["ports"] = 1
    elif edit == "no_closure":
        raw["measure"]["closed_after"] = 3
    elif edit == "wrong_reason":
        raw["views"][1]["heuristic_only"] = 2
    elif edit == "no_types":
        raw["uid"] = 23
    with pytest.raises(AssertionError):
        audit_sites(raw)
        audit_views(raw)
