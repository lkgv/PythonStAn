"""Audit observed edges and types against explicit closed or open evidence."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal, TypeAlias

from pythonstan.clients_and_eval.call_graph_client import (
    NormalizedCallEdge,
    canonical_call_pair,
    compute_cg_observed_recall,
)
from pythonstan.clients_and_eval.config import AblationPreset as Preset
from pythonstan.clients_and_eval.dynamic_truth_tracer import DynamicTraceBundle
from pythonstan.clients_and_eval.type_inference_client import (
    NormalizedTypeRecord,
    canonical_runtime_type_name,
    compute_type_recall_and_coverage,
)
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal

_AlertKind: TypeAlias = Literal["CLOSED_SOUNDNESS_BUG", "OPEN_UNMATERIALIZED_GAP"]
_TypeCoordinate: TypeAlias = tuple[str, str, str]


@dataclass(frozen=True, slots=True)
class FalseNegativeAlert:
    """Describe a concrete observation without a matching static candidate."""

    kind: _AlertKind
    location: str
    missing_item: str
    suspect_stage: str


@dataclass(frozen=True, slots=True)
class DiffAuditReport:
    """Report observed recall and distinguish closed misses from open gaps."""

    passed_soundness: bool
    closed_bugs: tuple[FalseNegativeAlert, ...]
    open_gaps: tuple[FalseNegativeAlert, ...]
    cg_observed_recall: float
    type_observed_recall: float


def _missing_edges(
    static: frozenset[NormalizedCallEdge],
    boundaries: Mapping[str, bool],
    observed: frozenset[tuple[str, str]],
) -> list[tuple[str, str, bool]]:
    edge_keys = {canonical_call_pair(edge.caller_scope, edge.callee_qualname) for edge in static}
    caller_open: dict[str, bool] = {}
    for caller, opened in boundaries.items():
        key, _ = canonical_call_pair(caller, "")
        caller_open[key] = caller_open.get(key, False) or opened
    missing = {canonical_call_pair(*edge) for edge in observed}.difference(edge_keys)
    return [(caller, target, caller_open.get(caller, True)) for caller, target in sorted(missing)]


def _missing_types(
    static: Sequence[NormalizedTypeRecord],
    observed: Mapping[_TypeCoordinate, frozenset[str]],
) -> list[tuple[str, str, bool]]:
    known: dict[_TypeCoordinate, set[str]] = {}
    opened: dict[_TypeCoordinate, bool] = {}
    for record in static:
        key = record.module, record.lexical_scope, record.var_location
        known.setdefault(key, set()).update(map(canonical_runtime_type_name, record.inferred_types))
        opened[key] = opened.get(key, False) or record.has_open_boundary
    result = []
    for coordinates, types in sorted(observed.items()):
        seen = {canonical_runtime_type_name(name) for name in types}
        for lost in sorted(seen.difference(known.get(coordinates, ()))):
            result.append(("::".join(coordinates), lost, opened.get(coordinates, True)))
    return result


class SoundnessDiffGuard:
    """Distinguish a violated closed bound from a remaining analysis boundary."""

    def audit(
        self,
        static_types: Sequence[NormalizedTypeRecord],
        static_edges: frozenset[NormalizedCallEdge],
        caller_has_open_port: Mapping[str, bool],
        truth: DynamicTraceBundle,
        *,
        baseline_hit_pairs: frozenset[tuple[str, str]] = frozenset(),
    ) -> DiffAuditReport:
        """Compare each observed item against the corresponding static evidence."""
        norm_base = {canonical_call_pair(*pair) for pair in baseline_hit_pairs}
        closed_bugs: list[FalseNegativeAlert] = []
        open_gaps: list[FalseNegativeAlert] = []
        for location, missing_item, opened in _missing_edges(
            static_edges, caller_has_open_port, truth.observed_edges
        ):
            if (location, missing_item) in norm_base:
                alert = FalseNegativeAlert(
                    "CLOSED_SOUNDNESS_BUG", location, missing_item, "MonotoneRegression"
                )
                closed_bugs.append(alert)
            else:
                kind: _AlertKind = "OPEN_UNMATERIALIZED_GAP" if opened else "CLOSED_SOUNDNESS_BUG"
                (open_gaps if opened else closed_bugs).append(
                    FalseNegativeAlert(kind, location, missing_item, "Unlocalized")
                )
        for location, missing_item, opened in _missing_types(static_types, truth.observed_types):
            kind = "OPEN_UNMATERIALIZED_GAP" if opened else "CLOSED_SOUNDNESS_BUG"
            (open_gaps if opened else closed_bugs).append(
                FalseNegativeAlert(kind, location, missing_item, "Unlocalized")
            )
        type_recall, _ = compute_type_recall_and_coverage(static_types, truth.observed_types)
        return DiffAuditReport(
            not closed_bugs,
            tuple(closed_bugs),
            tuple(open_gaps),
            compute_cg_observed_recall(static_edges, truth.observed_edges),
            type_recall,
        )


def bisect_fn_introducing_stage(
    stage0_present: bool, stage1a_present: bool, stage1b_present: bool, stage_full_present: bool
) -> str:
    """Locate the earliest observed loss along the main ablation sequence."""
    if stage_full_present:
        return "NoFailure"
    if not stage0_present:
        return "Frontend_or_Stage1_Base"
    if not stage1b_present:
        return "Stage2_SMT_or_Stage4_Backfill"
    # Stage 1A uses an independent graph rather than a prefix of Stage 1B.
    return "Stage3_LLM" if stage1a_present else "Stage3_LLM_or_Integration"


@dataclass(frozen=True, slots=True)
class OpenPortCeilingReport:
    """Coverage of the supplied queried slots and its ceiling verdict."""

    open_slots: int
    total_slots: int
    ratio: float | None
    passed: bool


@dataclass(frozen=True, slots=True)
class OpenPortCeilingGuard:
    """Reject excess open slots and require a measured query denominator."""

    maximum_ratio: float

    def __post_init__(self) -> None:
        if not 0.0 <= self.maximum_ratio < 1.0:
            raise ValueError("The open-port ceiling must be in [0, 1)")

    def audit(self, queried_slots: Iterable[ProductLatticeVal]) -> OpenPortCeilingReport:
        """Measure openness from the actual queried slot values."""
        total = opened = 0
        for value in queried_slots:
            total += 1
            opened += bool(value.omega_open)
        ratio = opened / total if total else None
        return OpenPortCeilingReport(
            opened, total, ratio, ratio is not None and ratio <= self.maximum_ratio
        )


@dataclass(frozen=True, slots=True)
class AblationStageAudit:
    """Stage measurements over the paired experiment's common truth and query set."""

    observed: DiffAuditReport
    open_ports: OpenPortCeilingReport


@dataclass(frozen=True, slots=True)
class AblationGuardReport:
    """Ablation regressions and localized closed omissions."""

    violations: tuple[str, ...]
    closed_bugs: tuple[FalseNegativeAlert, ...]

    @property
    def passed(self) -> bool:
        return not (self.violations or self.closed_bugs)


_BASE = Preset.TARGET_0_GLOBAL_BASE
_STANDALONE = Preset.TARGET_1A_STANDALONE_LOCAL_AI
_DETERMINISTIC = Preset.TARGET_1B_DETERMINISTIC_FULL
_FULL = Preset.TARGET_FULL
_EXTENSIONS = (
    Preset.TARGET_2A_PLUS_OPENSEED,
    Preset.TARGET_2B_PLUS_CERTSYNTH,
    Preset.TARGET_2C_PLUS_GALOISSTRAT,
)
_REQUIRED = (_BASE, _STANDALONE, _DETERMINISTIC, *_EXTENSIONS, _FULL)
_COMPARISONS = (
    (_BASE, _DETERMINISTIC),
    *((_DETERMINISTIC, mode) for mode in _EXTENSIONS),
    *((mode, _FULL) for mode in _EXTENSIONS),
)


def _present(stage: AblationStageAudit, lost: FalseNegativeAlert) -> bool:
    alerts = (*stage.observed.closed_bugs, *stage.observed.open_gaps)
    return all(
        (alert.location, alert.missing_item) != (lost.location, lost.missing_item)
        for alert in alerts
    )


def _localize(
    stages: Mapping[Preset, AblationStageAudit], mode: Preset, alert: FalseNegativeAlert
) -> FalseNegativeAlert:
    if all(stage in stages for stage in (_BASE, _STANDALONE, _DETERMINISTIC, _FULL)):
        suspect = bisect_fn_introducing_stage(
            _present(stages[_BASE], alert),
            _present(stages[_STANDALONE], alert),
            _present(stages[_DETERMINISTIC], alert),
            _present(stages[_FULL], alert),
        )
        if suspect != "NoFailure":
            return replace(alert, suspect_stage=suspect)
    return replace(alert, suspect_stage=mode.value)


def _compare(low: AblationStageAudit, high: AblationStageAudit) -> tuple[str, ...]:
    violations = []
    if (
        high.observed.cg_observed_recall < low.observed.cg_observed_recall
        or high.observed.type_observed_recall < low.observed.type_observed_recall
    ):
        violations.append("observed recall decreased")
    before, after = low.open_ports.ratio, high.open_ports.ratio
    if before is not None and after is not None and after > before:
        violations.append("open-port ratio increased")
    return tuple(violations)


class AblationMonotonicityGuard:
    """Audit related portions of the full ablation graph and localize closed misses."""

    def audit(self, stages: Mapping[Preset, AblationStageAudit]) -> AblationGuardReport:
        """Evaluate the seven trusted presets over matched evidence."""
        violations = []
        closed: list[FalseNegativeAlert] = []
        for mode in _REQUIRED:
            evidence = stages.get(mode)
            if evidence is None:
                violations.append(f"{mode.value} lacks paired evidence")
                continue
            if not evidence.open_ports.passed:
                violations.append(f"{mode.value} fails the open-port ceiling")
            closed.extend(_localize(stages, mode, alert) for alert in evidence.observed.closed_bugs)
        for low, high in _COMPARISONS:
            if low in stages and high in stages:
                violations.extend(
                    f"{low.value} → {high.value} {regression}"
                    for regression in _compare(stages[low], stages[high])
                )
        return AblationGuardReport(tuple(violations), tuple(closed))
