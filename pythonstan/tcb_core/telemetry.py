"""Session-local interfaces for recording structured analysis timings."""

from __future__ import annotations

from dataclasses import dataclass, fields
from enum import Enum
from time import perf_counter_ns
from typing import Literal, Protocol, runtime_checkable


class TelemetryLevel(Enum):
    """Severity of a recorded analysis event."""

    DEBUG = "DEBUG"
    INFO = "INFO"
    WARN = "WARN"


@dataclass(frozen=True, slots=True)
class TelemetryEvent:
    """An immutable timing and counter snapshot for one analysis stage."""

    stage: Literal[
        "Frontend", "Stage1_Global", "Stage2_Local", "Stage2_SMT", "Stage3_LLM", "Stage4_Backfill"
    ]
    event_name: str
    level: TelemetryLevel
    duration_ms: float
    counters: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True, slots=True)
class StageActivationCounters:
    """Actual counts of frontend and analysis operations for one session."""

    total_py_files_discovered: int = 0
    syntax_valid_files_loaded: int = 0
    syntax_residual_stmts: int = 0
    synthesized_entry_roots: int = 0
    class_init_bindings: int = 0
    mro_attr_hits: int = 0
    super_resolutions: int = 0
    per_scope_closed_funcs: int = 0
    local_slices_executed: int = 0
    interproc_summaries_applied: int = 0
    scalar_domain_refinements: int = 0
    container_view_refinements: int = 0
    branch_refinements_applied: int = 0
    smt_branches_pruned: int = 0
    smt_chains_checked: int = 0
    narrowing_passes_run: int = 0
    inductive_gate_checked: int = 0
    inductive_gate_accepted: int = 0
    galois_partitions_applied: int = 0
    sound_gate_merges: int = 0
    open_seed_accepted: int = 0
    modules_sealed: int = 0
    mode_a_consumer_overlays: int = 0
    mode_b_producer_redirects: int = 0
    slice_stmts_total: int = 0
    project_stmts_total: int = 0
    watchdog_state_merges: int = 0


@runtime_checkable
class TelemetrySink(Protocol):
    """Destination for structured telemetry events."""

    def record(self, event: TelemetryEvent) -> None:
        """Consume one event."""
        ...


class NoOpTelemetrySink:
    """Accept telemetry events without making allocations or keeping state."""

    __slots__ = ()

    def record(self, event: TelemetryEvent) -> None:
        """Discard one event."""
        return None


class InMemoryTelemetryRecorder:
    """Record analysis timings independently for one session."""

    def __init__(self) -> None:
        """Start with an empty event log."""
        self._events: list[TelemetryEvent] = []

    def record(self, event: TelemetryEvent) -> None:
        """Append an event to the current session log."""
        self._events.append(event)

    def events(self) -> tuple[TelemetryEvent, ...]:
        """Return an immutable snapshot in insertion order."""
        return tuple(self._events)

    def build_activation_counters(self) -> StageActivationCounters:
        """Sum recognized activation deltas across recorded events."""
        totals = dict.fromkeys((field.name for field in fields(StageActivationCounters)), 0)
        for event in self._events:
            for name, value in event.counters:
                if name in totals:
                    assert value >= 0, f"Negative activation delta for {name}"
                    totals[name] += value
        assert all(v >= 0 for v in totals.values())
        return StageActivationCounters(**totals)

    def export_summary(self) -> tuple[dict[str, float], StageActivationCounters]:
        """Return elapsed stage timings and activation counters."""
        return self.summarize_stage_ms(), self.build_activation_counters()

    def summarize_stage_ms(self) -> dict[str, float]:
        """Return the elapsed milliseconds for each observed stage."""
        totals: dict[str, float] = {}
        for event in self._events:
            totals[event.stage] = totals.get(event.stage, 0.0) + event.duration_ms
        return totals


def emit_metric_safe(
    sink: TelemetrySink,
    stage: Literal[
        "Frontend", "Stage1_Global", "Stage2_Local", "Stage2_SMT", "Stage3_LLM", "Stage4_Backfill"
    ],
    event_name: str,
    start_ns: int,
    counters: tuple[tuple[str, int], ...] = (),
) -> None:
    """Record a timing with zero duration if the clock moved backward.

    Args:
        sink: Receiver of the new event.
        stage: Analysis stage to credit with the duration.
        event_name: Diagnostic name for the timed operation.
        start_ns: Operation start from the performance counter.
        counters: Immutable named counters accompanying the timing.

    Invariants:
        Duration emitted to the sink is always nonnegative.
    """
    elapsed_ms = max(0.0, (perf_counter_ns() - start_ns) / 1_000_000.0)
    sink.record(TelemetryEvent(stage, event_name, TelemetryLevel.INFO, elapsed_ms, counters))


@dataclass(frozen=True, slots=True)
class RecordingTelemetryFanout:
    """Record events in a session log and forward them to the requested sink."""

    output: InMemoryTelemetryRecorder
    sink: TelemetrySink

    def record(self, event: TelemetryEvent) -> None:
        self.output.record(event)
        self.sink.record(event)
