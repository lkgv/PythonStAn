"""Public S3 accounting checks. No journal, credentials or transport required."""
from __future__ import annotations

import pytest

from scripts.s3.inference import aggregate, batches, digest, money, prices


def settled(number, *, factor=1):
    return dict(attempt=str(number), input_tokens="1000", cache_hit_tokens="600",
                completion_tokens="40", peak_usd=money(171600), estimated_usd=money(171600 // factor),
                request_sha256=str(number) * 64, started_utc=f"2026-12-31T16:10:0{number}+00:00",
                latency_ms=str(1000 * number), status="ok")


@pytest.mark.parametrize("factor", [1, 2])
def test_cache_savings_reprice_at_original_rate(factor):
    values = prices(settled(1, factor=factor))
    assert values["hit"] == 3600 // factor
    assert values["miss"] == 120000 // factor
    assert values["output"] == 48000 // factor
    assert values["no_cache"] == 348000 // factor
    assert values["discount"] == 176400 // factor
    assert values["offpeak"] == factor - 1


def test_price_reconciliation_handles_two_rates_and_overlapping_requests():
    rows = [settled(3), settled(2, factor=2)]
    out = aggregate("test", "synthetic", rows)
    assert out["requests"] == out["ok"] == 2
    assert out["ordered_digest"] == digest(["2"*64, "3"*64])
    assert out["estimated_usd"] == money(257400)
    assert out["cache_pct"] == 60
    assert out["aggregate_latency_s"] == 5
    assert out["span_estimated_s"] == 4
    assert out["p99_ms"] == 3000
    assert out["off_peak"] == 1


@pytest.mark.parametrize("field,value", [("estimated_usd", "0.2"), ("cache_hit_tokens", "1001"),
                                          ("completion_tokens", "-1"), ("peak_usd", "0")])
def test_cost_corruption_stops_release(field, value):
    with pytest.raises(AssertionError):
        prices(dict(settled(1), **{field: value}))


def test_batch_uses_exact_committed_order_and_contiguous_settlement_window():
    keys = ["2"*64, "1"*64]
    block = dict(items=2, order=digest(keys), name="synthetic")
    project = dict(uid=6, rows=[[k] for k in keys], batches=[block])
    ledger = {str(i)*64: settled(i) for i in (1, 2)}
    result, = batches(project, ledger)
    assert (result["first"], result["last"]) == (1, 2)
    with pytest.raises(AssertionError):
        list(batches(dict(project, rows=list(reversed(project["rows"]))), ledger))
    with pytest.raises(AssertionError):
        list(batches(project, {**ledger, keys[0]: settled(3)}))
    with pytest.raises(AssertionError):
        list(batches(project, {**ledger, keys[0]: settled(1)}))

def test_cache_receipt_must_belong_to_current_ledger_and_all_eight_tasks(monkeypatch, tmp_path):
    from hashlib import sha256
    from scripts.s3 import report_inference as report
    journal = tmp_path / "journal.csv"
    journal.write_bytes(b"fixture")
    monkeypatch.setattr(report, "LEDGER", journal)
    decisions = {("All", k): {"items": "1"} for k in report.FIELDS if k not in ("All", "lookup")}
    decisions["All", "seeds"] = {"items": "5960", "follow": "1"}
    top = {"requests": "5968"}
    receipts = report.START_ID + 5968 + 1046
    audit = dict(integrity="ok", unchanged_database=True, ledger_sha256=sha256(b"fixture").hexdigest(),
                 cache_hits=receipts, quarantined_replies=1046, identical_batch_replies=receipts-1047,
                 smoke_replies=1)
    report.reconcile(audit, decisions, top)
    with pytest.raises(AssertionError):
        report.reconcile(audit, decisions, {"requests": "5967"})
    with pytest.raises(AssertionError):
        report.reconcile(dict(audit, cache_hits=receipts-1), decisions, top)
    with pytest.raises(AssertionError):
        report.reconcile(audit, {**decisions, ("All", "All"): {"items": "5967"}}, top)
    journal.write_bytes(b"new fixture")
    with pytest.raises(AssertionError):
        report.reconcile(audit, decisions, top)
