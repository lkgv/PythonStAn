"""Each old request has zero incremental cost in the follow-up."""

import pytest
from scripts.v31.replay_supplement import cost, rates, totals


def fixture(fresh=True):
    item = dict(request="key", fresh=fresh, reservation_nano=2000000 if fresh else 0)
    row = dict(
        attempt="1411" if fresh else "2",
        request_sha256="key",
        experiment="lens.demo",
        status="ok",
        input_tokens="1000",
        completion_tokens="6",
        cache_hit_tokens="0",
        reserved_usd="0.002000000",
        estimated_usd="0.000153600",
        peak_usd="0.000307200",
    )
    return item, row


@pytest.mark.parametrize("fresh", [False, True])
def test_incremental_and_historical_charges_are_distinct(fresh):
    item, row = fixture(fresh)
    x = cost(item, row, "lens.demo")
    result = rates(dict(group="new" if fresh else "earlier", **x))
    assert result["historical_estimate_usd"] == "0.000153600"
    assert result["incremental_estimate_usd"] == ("0.000153600" if fresh else "0.000000000")


@pytest.mark.parametrize(
    "key,value",
    [
        ("reserved_usd", "0.002100000"),
        ("attempt", "1410"),
        ("status", "pending"),
        ("request_sha256", "wrong"),
    ],
)
def test_rejects_misallocated_attempts(key, value):
    item, row = fixture()
    row[key] = value
    with pytest.raises(AssertionError):
        cost(item, row, "lens.demo")


def test_empty_fresh_group_reports_missing_cache_rate():
    x = totals([], {}, {})
    assert x["estimated_nano"] == 0 and x["requests"] == 0
    assert rates(dict(group="new", **x))["cache_pct"] is None


def test_truncation_is_charged_and_retained():
    item, row = fixture()
    row["status"] = "truncated"
    x = totals([item], {"key": row}, {"key": "lens.demo"})
    assert x["estimated_nano"] == 153600 and x["truncated"] == 1 and x["ok"] == 0
