"""Check propagation, isolation and cost of trusted telemetry events."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from time import perf_counter_ns

import pytest

from pythonstan.tcb_core import telemetry
from pythonstan.tcb_core.telemetry import (
    InMemoryTelemetryRecorder,
    NoOpTelemetrySink,
    TelemetryEvent,
    TelemetryLevel,
    TelemetrySink,
    emit_metric_safe,
)


def test_recorder_summarizes_stages_without_sharing_state() -> None:
    """Aggregate durations by stage and preserve the order of event snapshots."""
    recorder = InMemoryTelemetryRecorder()
    first = TelemetryEvent("Stage1_Global", "build", TelemetryLevel.DEBUG, 2.0)
    recorder.record(first)
    snapshot = recorder.events()
    recorder.record(TelemetryEvent("Stage1_Global", "solve", TelemetryLevel.INFO, 3.5))
    recorder.record(TelemetryEvent("Stage2_SMT", "query", TelemetryLevel.INFO, 1.25))
    recorder.record(TelemetryEvent("Stage3_LLM", "proposal", TelemetryLevel.WARN, 4.0))
    assert recorder.summarize_stage_ms() == {
        "Stage1_Global": 5.5,
        "Stage2_SMT": 1.25,
        "Stage3_LLM": 4.0,
    }
    assert len(recorder.events()) == 4
    assert snapshot == (first,)
    assert InMemoryTelemetryRecorder().events() == ()
    assert isinstance(recorder, TelemetrySink)
    with pytest.raises(FrozenInstanceError):
        first.__setattr__("duration_ms", 10.0)


def test_metric_records_duration_and_clamps_backward_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Record elapsed time with its counters and preserve a zero lower bound."""
    monkeypatch.setattr(telemetry, "perf_counter_ns", lambda: 3_000_000)
    recorder = InMemoryTelemetryRecorder()
    emit_metric_safe(recorder, "Frontend", "load", 1_500_000, (("modules", 2),))
    emit_metric_safe(recorder, "Stage4_Backfill", "propagate", 3_000_001)
    assert recorder.events() == (
        TelemetryEvent("Frontend", "load", TelemetryLevel.INFO, 1.5, (("modules", 2),)),
        TelemetryEvent("Stage4_Backfill", "propagate", TelemetryLevel.INFO, 0.0),
    )


def test_noop_sink_handles_ten_thousand_calls_within_budget() -> None:
    """Record ten thousand prebuilt events within the five millisecond budget."""
    sink = NoOpTelemetrySink()
    assert isinstance(sink, TelemetrySink)
    event = TelemetryEvent("Stage2_Local", "slice", TelemetryLevel.INFO, 1.0)
    record = sink.record
    started = perf_counter_ns()
    for _ in range(10_000):
        record(event)
    assert perf_counter_ns() - started < 5_000_000
    assert not hasattr(sink, "__dict__")
