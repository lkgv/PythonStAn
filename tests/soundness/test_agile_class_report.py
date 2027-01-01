"""Independent checks on disjoint-site and paired marginal counts."""

from scripts.s3 import report_agile_family as f


def test_disjoint_paired_decisions():
    data = f.pool()
    sites, source, calls, cost = data
    assert len(sites) == 103 and len(source) == 9
    assert len(calls) == 206 and cost == 38_176_553_346
    assert {c["valid"] for c in calls} == {1}
    assert {c["finish"] for c in calls} == {"stop"}
    f.r.tables("familytail", False)
    f.main(False)


def test_pooled_picks_and_stronger_rerank():
    sites, source, *_ = f.pool()
    m = f.margin(sites)
    assert [m[k] for k in ("primary", "other", "picks", "plus", "minus")] == [90, 89, 173, 28, 27]
    assert (m["fresh_primary"], m["fresh_other"]) == (55, 46)
    assert f.residual(sites)["native"]["new_hits"] == 51
    assert f.margin(sites) == m
    sub = f.strata(sites, source)
    assert f.strength(sub, "change") == "32/32"
    assert f.strength(sub, "fresh_change") == "2/16"
    assert f.flip([-3, 0, 3]) == (4, 4)
    assert f.flip([]) == (1, 1)
    assert f.flip([1, 1, 1, 1]) == (2, 16)


def test_order_stability_and_new_losses():
    sites, *_ = f.pool()
    a = f.audit(sites)
    assert [a[k] for k in ("first", "agree", "available", "rescued", "given_up")] == [
        103,
        56,
        68,
        12,
        13,
    ]
    assert f.r.sensitivity(sites)["stable_first"] == 79
    assert f.r.sensitivity(sites)["stable_sets"] == 75
    assert f.r.panel(sites, "primary", True)[0]["site_hits"] == 53
    assert f.r.panel(sites, "native", True)[0]["site_hits"] == 54
