"""Check stage-counter aggregation and residual provenance."""

from dataclasses import FrozenInstanceError, asdict
from typing import Literal

import pytest

from pythonstan.graph.cfg_model import SourceSpan
from pythonstan.tcb_core.errors import (
    GateRejectedProposalSignal,
    PythonStAnError,
    SyntaxResidualRecord,
    format_diagnostic_context,
)
from pythonstan.tcb_core.telemetry import (
    InMemoryTelemetryRecorder,
    NoOpTelemetrySink,
    RecordingTelemetryFanout,
    StageActivationCounters,
    TelemetryEvent,
    TelemetryLevel,
    emit_metric_safe,
)

_EXPECTED = StageActivationCounters(
    total_py_files_discovered=1,
    syntax_valid_files_loaded=2,
    syntax_residual_stmts=3,
    synthesized_entry_roots=4,
    class_init_bindings=5,
    mro_attr_hits=6,
    super_resolutions=7,
    per_scope_closed_funcs=8,
    local_slices_executed=9,
    interproc_summaries_applied=10,
    scalar_domain_refinements=11,
    container_view_refinements=12,
    branch_refinements_applied=13,
    smt_branches_pruned=14,
    smt_chains_checked=15,
    narrowing_passes_run=16,
    inductive_gate_checked=17,
    inductive_gate_accepted=18,
    galois_partitions_applied=19,
    sound_gate_merges=20,
    open_seed_accepted=21,
    modules_sealed=22,
    mode_a_consumer_overlays=23,
    mode_b_producer_redirects=24,
)


def test_empty_recorder_has_exactly_zero_counts() -> None:
    recorder = InMemoryTelemetryRecorder()
    counters = recorder.build_activation_counters()
    assert asdict(counters) == dict.fromkeys(asdict(_EXPECTED), 0)
    assert len(asdict(counters)) == 27
    assert recorder.export_summary() == ({}, counters)
    assert not hasattr(counters, "__dict__")
    with pytest.raises(FrozenInstanceError):
        counters.__setattr__("mro_attr_hits", 1)


def test_events_aggregate_exact_counts_and_times() -> None:
    recorder = InMemoryTelemetryRecorder()
    deltas = tuple(asdict(_EXPECTED).items())
    stages: tuple[
        Literal[
            "Frontend",
            "Stage1_Global",
            "Stage2_Local",
            "Stage2_SMT",
            "Stage3_LLM",
            "Stage4_Backfill",
        ],
        ...,
    ] = (
        "Frontend",
        "Stage1_Global",
        "Stage2_Local",
        "Stage2_SMT",
        "Stage3_LLM",
        "Stage4_Backfill",
    )
    for i, stage in enumerate(stages):
        batch = deltas[i * 4 : (i + 1) * 4]
        # Supply each counter as two distinct deltas and include an unrelated metric.
        smaller = tuple((name, 1) for name, _value in batch)
        larger = tuple((name, value - 1) for name, value in batch)
        recorder.record(TelemetryEvent(stage, "first", TelemetryLevel.INFO, 0.25, smaller))
        recorder.record(
            TelemetryEvent(stage, "second", TelemetryLevel.WARN, 0.75, (*larger, ("other", -2)))
        )
    recorder.record(TelemetryEvent("Frontend", "untagged", TelemetryLevel.DEBUG, 0.5))

    stage_ms, counters = recorder.export_summary()
    assert counters == _EXPECTED
    assert recorder.build_activation_counters() == _EXPECTED
    assert stage_ms == {**dict.fromkeys(stages, 1.0), "Frontend": 1.5}
    assert stage_ms == recorder.summarize_stage_ms()


def test_negative_activation_delta_cannot_cancel() -> None:
    recorder = InMemoryTelemetryRecorder()
    counters = (("class_init_bindings", 8), ("class_init_bindings", -2))
    recorder.record(TelemetryEvent("Stage1_Global", "invalid", TelemetryLevel.WARN, 0.0, counters))
    with pytest.raises(AssertionError, match="Negative activation delta for class_init_bindings"):
        recorder.build_activation_counters()


def test_syntax_residual_and_legacy_error_diagnostic() -> None:
    span = SourceSpan("sample.py", 12, 5, 13, 6)
    residual = SyntaxResidualRecord("sample.py", "pkg.main", span, "UnknownStmt", 36)

    assert residual.span is span
    assert residual.fallback_port_id == 36
    assert str(residual) == "sample.py:12 (pkg.main): UnknownStmt requires fallback port 36"
    with pytest.raises(FrozenInstanceError):
        residual.__setattr__("node_type", "ChangedStmt")
    assert str(PythonStAnError("E1", "sample.py:12", "detail")) == "[E1] sample.py:12: detail"


def test_inherited_rejection_diagnostic_fields() -> None:
    rejection = GateRejectedProposalSignal(
        "INVALID", "sample.py:10", "invalid invariant", "BAD_STEP", "loop body"
    )
    assert (rejection.code, rejection.location, rejection.detail) == (
        "INVALID",
        "sample.py:10",
        "invalid invariant",
    )
    assert rejection.reason_code == "BAD_STEP"
    assert rejection.diagnostic_payload == "loop body"
    assert str(rejection) == "[INVALID] sample.py:10: invalid invariant"
    assert format_diagnostic_context("sample.py", 0, "pkg", "loading") == (
        "sample.py:<module> (pkg): loading"
    )


def test_timing_snapshot_and_backward_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pythonstan.tcb_core.telemetry.perf_counter_ns", lambda: 1_250_000)
    recorder = InMemoryTelemetryRecorder()
    emit_metric_safe(recorder, "Frontend", "parse", 1_000_000)
    snapshot = recorder.events()
    emit_metric_safe(recorder, "Stage1_Global", "solve", 1_500_000)
    NoOpTelemetrySink().record(snapshot[0])

    assert len(snapshot) == 1
    assert recorder.events() == (
        TelemetryEvent("Frontend", "parse", TelemetryLevel.INFO, 0.25),
        TelemetryEvent("Stage1_Global", "solve", TelemetryLevel.INFO, 0.0),
    )


def test_fanout_orders_recorders_before_the_observer(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, TelemetryEvent]] = []

    class TracingRecorder(InMemoryTelemetryRecorder):
        def __init__(self, label: str) -> None:
            super().__init__()
            self.label = label

        def record(self, event: TelemetryEvent) -> None:
            super().record(event)
            seen.append((self.label, event))

    class Observer:
        def record(self, event: TelemetryEvent) -> None:
            assert primary.events()[-1] is event and secondary.events()[-1] is event
            seen.append(("observer", event))

    primary = TracingRecorder("primary")
    secondary = TracingRecorder("secondary")
    fanout = RecordingTelemetryFanout(primary, RecordingTelemetryFanout(secondary, Observer()))
    first = TelemetryEvent("Stage1_Global", "index", TelemetryLevel.DEBUG, 2.0)
    fanout.record(first)
    monkeypatch.setattr("pythonstan.tcb_core.telemetry.perf_counter_ns", lambda: 2_000_000)
    emit_metric_safe(fanout, "Frontend", "load", 750_000, (("syntax_valid_files_loaded", 3),))
    second = primary.events()[1]

    assert second == TelemetryEvent(
        "Frontend", "load", TelemetryLevel.INFO, 1.25, (("syntax_valid_files_loaded", 3),)
    )
    assert primary.events() == secondary.events() == (first, second)
    assert seen == [
        (label, event)
        for event in (first, second)
        for label in ("primary", "secondary", "observer")
    ]
    assert all(event is primary.events()[index // 3] for index, (_, event) in enumerate(seen))
    summary = (
        {"Stage1_Global": 2.0, "Frontend": 1.25},
        StageActivationCounters(syntax_valid_files_loaded=3),
    )
    assert primary.export_summary() == secondary.export_summary() == summary


@pytest.mark.parametrize("failure_at", ("primary", "secondary", "observer"))
def test_fanout_propagates_errors_without_recording_to_later_sinks(failure_at: str) -> None:
    event = TelemetryEvent("Frontend", "load", TelemetryLevel.WARN, 0.0)
    error = ValueError("receiver refused the event")
    attempts: list[str] = []

    class Recorder(InMemoryTelemetryRecorder):
        def __init__(self, label: str) -> None:
            super().__init__()
            self.label = label

        def record(self, value: TelemetryEvent) -> None:
            assert value is event
            attempts.append(self.label)
            if failure_at == self.label:
                raise error
            super().record(value)

    primary, secondary, observer = (Recorder(s) for s in ("primary", "secondary", "observer"))
    fanout = RecordingTelemetryFanout(primary, RecordingTelemetryFanout(secondary, observer))
    with pytest.raises(ValueError) as raised:
        fanout.record(event)

    assert raised.value is error
    labels = ["primary", "secondary", "observer"]
    failure = labels.index(failure_at)
    assert attempts == labels[: failure + 1]
    assert primary.events() == ((event,) if failure > 0 else ())
    assert secondary.events() == ((event,) if failure > 1 else ())
    assert observer.events() == ()
