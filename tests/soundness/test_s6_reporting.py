from __future__ import annotations

import pytest

from scripts.s3 import report_projection as rp
from scripts.s3 import study_membership as mem
from scripts.s3 import study_types as widths


def test_report_denominators_charge_withdrawn_claims_and_keep_added_claims_separate():
    sets = [set(), {"x"}, {"y"}, {"x", "y"}]
    before = dict(enumerate([1, 3, 1, 1, 1, -2, 0]))
    after = dict(enumerate([3, 1, 2, -1, 0, 1, 1]))
    outcomes = mem.costs(before, after, sets, sets, {3}, {3}, {1})
    row = dict(uid="6", arm="L", view="Production", **outcomes,
               **widths.accounting(before, after, sets, sets))
    result = rp.sum_width([row])
    assert result["before_closed"] == result["after_closed"] == 5
    assert result["closed_to_closed"] == 3
    assert result["reopened_errors"] == 1 and result["removed_clean"] == 1
    assert rp.rate(result["closed_to_closed"], result["before_closed"]) == "60.00%"
    with pytest.raises(AssertionError):
        rp.sum_width([dict(row, reopened_missing=0)])
    with pytest.raises(AssertionError):
        rp.sum_width([dict(row, closed_to_closed=5)])
    with pytest.raises(AssertionError):
        rp.sum_width([dict(row, kept_replaced=0)])


def test_combine_only_the_same_project_and_build_in_the_report():
    template = dict(uid="6", mode="full", view="All", arm="L", source="s2r", width_before="1",
                    width_after="2", coordinate='["module","a","val"]', missed_before='["Y"]',
                    missed_after="[]", status="covered")
    rows = [template, dict(template, view="Production"), dict(template, uid="40"),
            dict(template, view="Production", mode="library", status="open")]
    body = rp.ledger(rows)
    assert body.count("covered 1→2") == 2 and body.count("open 1→2") == 1
    assert body.count("Test") == 1 and body.count("Prod") == 1
    with pytest.raises(AssertionError):
        rp.ledger(rows + [template])
    with pytest.raises(AssertionError):
        rp.ledger([dict(template, view="Production")])


def test_digest_comparison_rejects_treatment_substitution():
    headers = ("roles_plan", "queries_plan", "selection_plan", "visits", "interpreted",
               "attempts", "admissions", "raw", "edges", "types")
    rows = []
    for arm in (*rp.SHARED, "NoV", "-V"):
        for i in range(18 if arm in rp.SHARED else 6):
            rows.append(dict(source="s2r", view="Production", arm=arm,
                             right=f"{arm}-{i}", **{"same_" + k: 1 for k in headers}))
    clocks = [dict(receipt=r["right"]) for r in rows]
    assert rp.repeatability(rows, clocks).count(" | 0 | 0 |") > 4
    clocks[-1] = {"receipt": "unknown"}
    with pytest.raises(AssertionError):
        rp.repeatability(rows, clocks)


def test_recheck_logs_must_cover_each_group_exactly_once_in_original_order():
    from scripts.s3 import study_rechecks as verify
    a = "6 full B 200 30\ns6a 6 full verified 1 A\n"
    b = "15 library L 200 1\ns6a 15 library verified 1 B\n"
    texts = {"6:full": a, "15:library": b}
    assert verify.join(b+a, texts) == ["15:library", "6:full"]
    [combined] = list(verify.observations([(a+b).encode()], texts))
    assert combined["rows"] == 2 and combined["order"] == ["6:full", "15:library"]
    for records in ([a], [a, a+b], [a+b+b], [b + a.replace("30", "31")],
                    [a, b.rstrip()], [a+b+"unparsed\n"], [b, a.replace("s6a", "s6b")]):
        with pytest.raises(AssertionError):
            list(verify.observations([r.encode() for r in records], texts))
