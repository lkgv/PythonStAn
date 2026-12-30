"""Evaluate the authoritative sprint and release boundaries against measured evidence."""

from __future__ import annotations

import csv
import json
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from hashlib import sha256
from io import StringIO
from math import isfinite
from operator import eq, ge, gt, le, lt
from pathlib import Path
from statistics import mean
from types import MappingProxyType
from typing import Literal, TypeAlias, cast

GateMode: TypeAlias = Literal["sprint", "release"]
Metric: TypeAlias = int | float | bool | None
GateReader: TypeAlias = Callable[[Path], bytes]
_Comparison: TypeAlias = Literal["==", ">=", "<=", ">", "<"]
_COMPARISONS = MappingProxyType({"==": eq, ">=": ge, "<=": le, ">": gt, "<": lt})

@dataclass(frozen=True, slots=True)
class PresetEvidence:
    """Measured aggregate outcomes for a single ablation preset."""
    macro_recall: float | None = None
    open_port_ratio: float | None = None
    precision_score: float | None = None
    open_seed_accepted: int | None = None
    inductive_gate_accepted: int | None = None
    galois_partitions_applied: int | None = None
    completed_macro_recall: float | None = None
    missing_cells: int | None = None
    zero_activation: tuple[str, ...] = ()
@dataclass(frozen=True, slots=True)
class ExitGateEvidence:
    """Measured scalars indexed by manifest requirement, plus ablation evidence."""
    metrics: Mapping[str, Metric]
    presets: Mapping[str, PresetEvidence] = field(default_factory=dict)
@dataclass(frozen=True, slots=True)
class GateBlocker:
    """Identify the failed condition and retain both sides for the receipt."""
    code: str
    requirement: str
    observed: Metric
    comparison: _Comparison
    expected: Metric
@dataclass(frozen=True, slots=True)
class ExitGateVerdict:
    """Represent an auditable all-or-nothing verdict."""
    blockers: tuple[GateBlocker, ...]
    @property
    def passed(self) -> bool:
        return not self.blockers

_Rule: TypeAlias = tuple[str, _Comparison, str]
_FRONTEND = "FRONTEND_DROP_NONZERO"
_RECALL = "RECALL_BELOW_PYCG_BASELINE"
_GRADIENT = "ZERO_ABLATION_GRADIENT"
_FULL_SUITE: _Rule = ("full_pytest_suite_pass", "==", "FULL_SUITE_FAILED")
_PROJECT_LIMITS: tuple[_Rule, ...] = (
    ("max_project_wall_sec", "<=", "WALL_TIME_EXCEEDED"),
    ("max_project_rss_mib", "<=", "MEMORY_EXCEEDED"),
)
_SPRINT: tuple[_Rule, ...] = (
    ("all_sprint_cards_dual_audit_merged", "==", "SPRINT_CARDS_NOT_APPROVED"),
    _FULL_SUITE,
    ("sprint_subsystem_activation_counters_strictly_positive", "==", "STAGE_NOT_ACTIVE"),
    ("closed_fn_bugs_exact", "==", "CLOSED_FALSE_NEGATIVE"),
    *_PROJECT_LIMITS,
    ("monotone_recall_or_precision_improvement_vs_prev_sprint", "==", "NO_SPRINT_IMPROVEMENT"),
)
_RELEASE: tuple[_Rule, ...] = (
    ("dypybench_valid_py3_files_total", "==", "FRONTEND_DENOMINATOR_CHANGED"),
    ("dypybench_frontend_module_load_rate_exact", "==", _FRONTEND),
    ("dypybench_module_wide_syntax_drops_exact", "==", _FRONTEND),
    ("dypybench_pass_projects_count", "==", "COHORT_COORDINATES_CHANGED"),
    ("dypybench_in_project_truth_edges_denominator", "==", "TRUTH_DENOMINATOR_CHANGED"),
    ("dypybench_total_preset_runs", "==", "FULL_COHORT_INCOMPLETE"),
    ("dypybench_trusted_preset_runs", "==", "TRUSTED_COHORT_INCOMPLETE"),
    ("closed_fn_bugs_across_all_trusted_runs_exact", "==", "CLOSED_FALSE_NEGATIVE"),
    ("pycg_shared_projects_count", "==", "PYCG_COHORT_CHANGED"),
    ("pycg_shared_truth_edges_denominator", "==", "PYCG_DENOMINATOR_CHANGED"),
    ("pycg26_target_full_min_macro_recall", ">=", _RECALL),
    ("pycg26_target_full_min_micro_recall", ">=", _RECALL),
    ("dypy44_target_full_min_macro_recall", ">=", "DYPYBENCH_RECALL_BELOW_TARGET"),
    ("pilot_schedule_p4_truth_type_pairs", "==", "PILOT_DENOMINATOR_CHANGED"),
    ("pilot_schedule_min_call_recall", ">=", "SCHEDULE_PILOT_BELOW_TARGET"),
    ("pilot_schedule_min_type_recall", ">=", "SCHEDULE_PILOT_BELOW_TARGET"),
    ("pilot_pickledb_p48_truth_type_pairs", "==", "PILOT_DENOMINATOR_CHANGED"),
    ("pilot_pickledb_min_call_recall", ">=", "PICKLEDB_PILOT_BELOW_TARGET"),
    ("pilot_pickledb_min_type_recall", ">=", "PICKLEDB_PILOT_BELOW_TARGET"),
    ("config_truth_verified_options_exact", "==", "CONFIG_TRUTH_INCOMPLETE"),
    ("static_self_audit_violations_exact", "==", "STATIC_AUDIT_FAILED"),
    ("dirty_root_legacy_files_exact", "==", "LEGACY_FILES_PRESENT"),
)
_TOPVENUE_SCALARS: tuple[tuple[str, _Comparison, int | float | bool, str], ...] = (
    ("static_lint_violations", "==", 0, "GATE1_STATIC_LINT"),
    ("unique_analyzer_tree_hashes", "==", 1, "GATE2_TREE_HASH_DRIFT"),
    ("completed_ok_projects", ">=", 37, "GATE2_COHORT_COMPLETION"),
    ("all_llm_from_real_api", "==", True, "GATE2_NON_REAL_LLM_API"),
    ("main_matrix_closed_fn_bugs", "==", 0, "GATE3_MAIN_CLOSED_FN"),
    ("rq4_naive_prune_closed_fn_bugs", ">", 0, "GATE3_RQ4_NAIVE_CONTRAST"),
    ("rq4_product_lattice_closed_fn_bugs", "==", 0, "GATE3_RQ4_PRODUCT_SOUNDNESS"),
    ("projects_improved_full_vs_t0", ">=", 20, "GATE4_PROJECT_BREADTH"),
    ("holdout33_macro_gain", ">=", 0.0, "GATE4_HOLDOUT_REGRESSION"),
    ("poly_fanout_ratio_full_vs_0", "<=", 0.85, "GATE5_POLY_FANOUT_RATIO"),
    ("blinded_review_cards_count", "==", 300, "GATE5_BLINDED_CARDS_COUNT"),
)
_TOPVENUE_PAIRS: tuple[tuple[str, str, str], ...] = (
    ("macro_recall_full", "macro_recall_1b", "GATE5_RECALL_ORDER_FULL_VS_1B"),
    ("macro_recall_1b", "macro_recall_0", "GATE5_RECALL_ORDER_1B_VS_0"),
    ("t_annot_exact_match_full", "t_annot_exact_match_0", "GATE6_TANNOT_VS_T0"),
    ("t_annot_exact_match_full", "t_annot_exact_match_pure_llm", "GATE6_TANNOT_VS_PURE_LLM"),
)
def _metric(value: object) -> Metric:
    if isinstance(value, (int, float)) and value >= 0:
        return value if isinstance(value, int) or isfinite(value) else None
    return None
def _valid_measurement(observed: int | float, expected: int | float) -> bool:
    if isinstance(expected, bool) or isinstance(observed, bool):
        return isinstance(expected, bool) and isinstance(observed, bool)
    return not isinstance(expected, int) or isinstance(observed, int)
def _check(
    blockers: list[GateBlocker], requirement: str, observed: object,
    comparison: _Comparison, expected: object, failure: str,
) -> None:
    actual, target = _metric(observed), _metric(expected)
    if target is None:
        failure = "MANIFEST_REQUIREMENT_MISSING"
    elif actual is None or not _valid_measurement(actual, target):
        failure = "EVIDENCE_MISSING"
    elif _is_ratio(requirement) and (actual > 1 or target > 1):
        failure = "EVIDENCE_INVALID"
    elif _COMPARISONS[comparison](actual, target):
        return
    blockers.append(GateBlocker(failure, requirement, actual, comparison, target))
def _is_ratio(requirement: str) -> bool:
    key = requirement.casefold()
    parts = ("recall", "load_rate", "precision_score", "precisionscore", "openportratio")
    return any(p in key for p in parts)
def _limits(
    blockers: list[GateBlocker], rules: tuple[_Rule, ...],
    measured: Mapping[str, Metric], limits: Mapping[str, object],
) -> None:
    for key, comparison, failure in rules:
        _check(blockers, key, measured.get(key), comparison, limits.get(key), failure)
def _ablation_conditions(
    presets: Mapping[str, PresetEvidence],
) -> dict[str, tuple[Metric, _Comparison, Metric]]:
    absent = PresetEvidence()
    base, local, full = (presets.get(n, absent) for n in ("Target-0", "Target-1B", "Target-Full"))
    pr = base.open_port_ratio
    cap = None if pr is None or not 0 < pr <= 1 else 0.9 * pr
    s_ev, p_ev, g_ev = (presets.get(n, absent) for n in ("Target-2A", "Target-2B", "Target-2C"))
    acts = (
        ("Target-2A.open_seed_accepted", s_ev.open_seed_accepted),
        ("Target-2B.inductive_gate_accepted", p_ev.inductive_gate_accepted),
        ("Target-2C.galois_partitions_applied", g_ev.galois_partitions_applied),
    )
    b_rec, l_rec, f_rec = base.macro_recall, local.macro_recall, full.macro_recall
    return {
        "OpenPortRatio(Target-1B) <= 0.90 * OpenPortRatio(Target-0)": (
            local.open_port_ratio, "<=", cap
        ),
        "MacroRecall(Target-1B) >= MacroRecall(Target-0)": (l_rec, ">=", b_rec),
        **{f"Activation({name}) > 0": (val, ">", 0) for name, val in acts},
        "MacroRecall(Target-Full) > MacroRecall(Target-0)": (f_rec, ">", b_rec),
        "PrecisionScore(Target-Full) > PrecisionScore(Target-0)": (
            full.precision_score, ">", base.precision_score
        ),
        "MacroRecall(Pure-LLM) > 0.0": (presets.get("Pure-LLM", absent).macro_recall, ">", 0.0),
    }
def _ablation(
    blockers: list[GateBlocker], limits: Mapping[str, object], evidence: ExitGateEvidence
) -> None:
    conditions = _ablation_conditions(evidence.presets)
    key = "ablation_strict_inequalities"
    entries = limits.get(key)
    if not isinstance(entries, list) or sorted(map(str, entries)) != sorted(conditions):
        msg = "MANIFEST_REQUIREMENT_MISSING"
        blockers.append(GateBlocker(msg, key, None, "==", len(conditions)))
    for requirement, (value, comparison, expected) in conditions.items():
        if expected is None:
            blockers.append(GateBlocker("EVIDENCE_MISSING", requirement, value, comparison, None))
        else:
            _check(blockers, requirement, value, comparison, expected, _GRADIENT)
def _release_resources(
    blockers: list[GateBlocker], metrics: Mapping[str, Metric], sprint: Mapping[str, object]
) -> None:
    _limits(blockers, (_FULL_SUITE,), metrics, sprint)
    for requirement, limit, failure in (
        ("median_wall_sec", 5.0, "MEDIAN_WALL_TIME_EXCEEDED"),
        ("p95_wall_sec", 60.0, "P95_WALL_TIME_EXCEEDED"),
    ):
        _check(blockers, requirement, metrics.get(requirement), "<", limit, failure)
    _limits(blockers, _PROJECT_LIMITS, metrics, sprint)
    budget = "same_budget_pure_llm"
    _check(blockers, budget, metrics.get(budget), "==", True, "LLM_BUDGET_MISMATCH")
def _verified_merge(row: Mapping[str, object], ancestors: Collection[str]) -> bool:
    commit, wiring = row.get("merge_commit_sha"), row.get("wiring_audit_exit")
    return (
        isinstance(commit, str) and commit in ancestors
        and type(wiring) is int and wiring == 0 and row.get("telemetry_delta_verified") is True
    )
def audit_sprint_card_merges(
    sprint_id: str, tasks: Sequence[Mapping[str, object]],
    audit_log: Sequence[Mapping[str, object]], ancestors: Collection[str],
) -> bool:
    """Verify that every named task has both audit results and an ancestral merge."""
    expected = {
        name for task in tasks
        if task.get("sprint") == sprint_id and isinstance(name := task.get("task_id"), str)
    }
    if not expected:
        return False
    relevant = [
        row for row in audit_log if isinstance(name := row.get("task_id"), str) and name in expected
    ]
    if len(relevant) != len(expected):
        return False
    return {row["task_id"] for row in relevant if _verified_merge(row, ancestors)} == expected
def count_dirty_release_paths(repo: Path) -> int:
    """Count legacy paths that are prohibited in a release checkout."""
    paths = (
        "legacy", "legacy_archive", "configs/analysis_profiles", "docs/development/next",
        "docs/refactor/evidence", "05_Task_DAG_and_Review_Audit_Manifest.json",
        "CODE_STANDARD.txt", "stubs/stdlib/somelib.py",
    )
    return sum((repo / path).exists() or (repo / path).is_symlink() for path in paths)

_RecallCoordinate: TypeAlias = tuple[str, ...]
_SPRINT_PROFILE = frozenset(
    ("workers", "wall_limit_seconds", "address_space_bytes_per_worker", "max_refinement_queries")
)
_TRUTH_FIELDS = ("project_name", "in_project_distinct_edge_count", "runtime_type_observation_count")
_RUN_FIELDS = ("project_name", "observed_in_project_edges", "runtime_type_observations")

def read_gate_bytes(
    path: Path, expected_sha256: str | None = None, *, read: GateReader | None = None
) -> bytes:
    """Read evidence once and check an independently supplied digest."""
    content = path.read_bytes() if read is None else read(path)
    if expected_sha256 is not None and sha256(content).hexdigest() != expected_sha256:
        raise ValueError(f"{path} differs from the supplied SHA-256")
    return content
def read_gate_json(
    path: Path, expected_sha256: str | None = None, *, read: GateReader | None = None
) -> object:
    """Decode the same captured bytes that were checked."""
    return json.loads(read_gate_bytes(path, expected_sha256, read=read))
def read_gate_csv(
    path: Path, *, content: bytes | None = None, read: GateReader = read_gate_bytes
) -> list[dict[str, str]]:
    """Read evidence rows without losing duplicate or surplus cells."""
    if content is None and not path.is_file():
        return []
    content = read(path) if content is None else content
    try:
        rows = csv.reader(StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
        header = next(rows, [])
        if "" in header or len(set(header)) != len(header):
            raise ValueError("Empty or duplicate CSV column")
        return [dict(zip(header, row, strict=True)) for row in rows if row]
    except (csv.Error, ValueError) as exc:
        raise ValueError(f"Invalid evidence CSV {path}: {exc}") from exc
def read_paired_review_labels(
    path: Path, digest: str, card_ids: Collection[str],
) -> dict[str, tuple[str, str]]:
    """Verify and decode independently approved labels for the entire blinded batch."""
    rows = read_gate_csv(path, content=read_gate_bytes(path, digest))
    labels = {row["card_id"]: (row["reviewer_a"], row["reviewer_b"]) for row in rows}
    if len(labels) != len(rows) or labels.keys() != card_ids:
        raise ValueError("Incorrect paired precision review card inventory")
    return labels
def read_gate_worker_json(path: Path, read: GateReader = read_gate_bytes) -> dict[str, str]:
    """Normalize the exact worker fields written to a recorded cohort CSV."""
    record = json.loads(read(path))
    if not isinstance(record, dict) or any(not isinstance(key, str) for key in record):
        raise ValueError(f"Invalid recorded worker object in {path}")
    return {str(key): "" if value is None else str(value) for key, value in record.items()}
def _evidence_objects(data: object, path: Path) -> list[dict[str, object]]:
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise ValueError(f"Invalid sprint evidence table in {path}")
    return cast("list[dict[str, object]]", data)
def _sprint_profile(execution: object, receipt: Path) -> dict[str, int]:
    match execution:
        case {"profile": dict() as profile} if profile.keys() == _SPRINT_PROFILE and all(
            type(value) is int and value >= int(key != "max_refinement_queries")
            for key, value in profile.items()
        ):
            return cast("dict[str, int]", profile)
    raise ValueError(f"Invalid sprint execution profile in {receipt}")
def _check_sprint_workers(path: Path, data: object, preset: str, expected: Collection[str]) -> None:
    workers = [row for row in _evidence_objects(data, path) if row.get("preset") == preset]
    successful = {
        str(row["project_id"]) for row in workers
        if type(row.get("returncode")) is int and row.get("returncode") == 0
    }
    if successful != expected or len(workers) != len(expected):
        raise ValueError(f"Incomplete successful sprint worker receipts in {path}")
def _archived_score(path: Path, row: dict[str, str], read: GateReader) -> Fraction:
    stored = (
        [read_gate_worker_json(path, read)]
        if path.suffix == ".json" else read_gate_csv(path, read=read)
    )
    if stored != [row]:
        raise ValueError(f"Sprint row differs from its worker evidence in {path}")
    score = float(row["cg_recall"])
    if not 0.0 <= score <= 1.0:
        raise ValueError(f"Invalid sprint recall in {path}")
    denominator = int(row["observed_in_project_edges"])
    fraction = Fraction(round(score * denominator), denominator) if denominator else Fraction(1)
    if denominator < 0 or float(fraction) != score:
        raise ValueError(f"Sprint recall does not match an integer observed hit count in {path}")
    return fraction
def _worker_suffix(repo: Path, record: Mapping[str, object], data: bytes, read: GateReader) -> str:
    if record.get("provider") is None:
        return ".csv"
    if record["provider"] != "recorded-v2":
        raise ValueError("Unknown sprint archive provider")
    if sha256(data).hexdigest() != record.get("cohort_sha256"):
        raise ValueError("Recorded sprint cohort hash mismatch")
    fixture = read(repo / "benchmark/fixtures/dypybench_recorded_llm_v2.json")
    if record.get("fixture_sha256") != sha256(fixture).hexdigest():
        raise ValueError("Recorded sprint archive fixture mismatch")
    manifest = json.loads(fixture)["provenance"]["staged_manifest_sha256"]
    if record.get("dataset_manifest_sha256") != manifest:
        raise ValueError("Recorded sprint archive staged manifest mismatch")
    return ".json"
def _archived_recalls(
    repo: Path, path: Path, execution: object, preset: str,
    checkpoints: Mapping[str, _RecallCoordinate], read: GateReader,
) -> dict[str, Fraction]:
    receipt = path.with_name("execution.json")
    if not isinstance(execution, dict):
        raise ValueError(f"Invalid sprint execution object in {receipt}")
    content = read(path)
    suffix = _worker_suffix(repo, execution, content, read)
    _check_sprint_workers(receipt, execution.get("workers"), preset, checkpoints.keys())
    scores: dict[str, Fraction] = {}
    for row in read_gate_csv(path, content=content):
        if row["preset"] != preset:
            continue
        project, coordinate = row["deployment_id"], tuple(row[key] for key in _RUN_FIELDS)
        if project in scores or row["status"] != "OK" or checkpoints.get(project) != coordinate:
            raise ValueError(f"Incomparable sprint cohort coordinate p{project} in {path}")
        worker = path.parent / "workers" / f"p{project}-{preset}{suffix}"
        scores[project] = _archived_score(worker, row, read)
    if scores.keys() != checkpoints.keys():
        raise ValueError(f"Incomplete sprint cohort {path} for {preset}")
    return scores
def collect_sprint_recall_evidence(
    repo: Path, current: Path, comparison: Sequence[str] | None, projects: Collection[int],
    *, truth_sha256: str | None = None, read: GateReader = read_gate_bytes,
) -> dict[str, Metric]:
    """Compare two complete same-preset sprint archives with their own worker evidence."""
    if comparison is None:
        return {}
    preset, previous_path = comparison
    previous, truth = Path(previous_path), repo / "benchmark/dypybench/trace_denominators.json"
    coordinates = _evidence_objects(read_gate_json(truth, truth_sha256, read=read), truth)
    locked = {
        str(r["project_id"]): tuple(str(r[k]) for k in _TRUTH_FIELDS) for r in coordinates
    }
    expected = {str(project) for project in projects}
    if not expected or locked.keys() != expected or len(locked) != len(coordinates):
        raise ValueError("Sprint truth coordinates differ from locked PASS projects")
    receipts = [path.with_name("execution.json") for path in (current, previous)]
    executions = [read_gate_json(receipt, read=read) for receipt in receipts]
    if _sprint_profile(executions[0], receipts[0]) != _sprint_profile(executions[1], receipts[1]):
        raise ValueError("Sprint archives have different execution profiles")
    observed = mean(_archived_recalls(repo, current, executions[0], preset, locked, read).values())
    baseline = mean(_archived_recalls(repo, previous, executions[1], preset, locked, read).values())
    return {
        "sprint_current_macro_recall": float(observed),
        "sprint_previous_macro_recall": float(baseline),
        "monotone_recall_or_precision_improvement_vs_prev_sprint": observed > baseline,
    }
def evaluate_exit_gates(
    mode: GateMode, manifest: Mapping[str, Mapping[str, object]], evidence: ExitGateEvidence
) -> ExitGateVerdict:
    """Apply hard gates, including the supplementary release-time resource thresholds."""
    blockers: list[GateBlocker] = []
    sprint = manifest.get("level_2_sprint", {})
    if mode == "sprint":
        _limits(blockers, _SPRINT, evidence.metrics, sprint)
    else:
        release = manifest.get("level_3_global_release", {})
        _limits(blockers, _RELEASE, evidence.metrics, release)
        _release_resources(blockers, evidence.metrics, sprint)
        _ablation(blockers, release, evidence)
    return ExitGateVerdict(tuple(blockers))
def _finite_num(val: object, *, exact_int: bool = False) -> int | float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    if exact_int:
        return val if type(val) is int else None
    return val if isfinite(float(val)) else None
def _check_topvenue_scalar(
    blockers: list[GateBlocker], key: str, cmp_op: _Comparison,
    target: int | float | bool, code: str, raw: object,
) -> None:
    if isinstance(target, bool):
        if type(raw) is bool and _COMPARISONS[cmp_op](raw, target):
            return
        fail = "EVIDENCE_MISSING" if type(raw) is not bool else code
        blockers.append(GateBlocker(fail, key, raw if type(raw) is bool else None, cmp_op, target))
        return
    actual = _finite_num(raw, exact_int=type(target) is int)
    if actual is None:
        blockers.append(GateBlocker("EVIDENCE_MISSING", key, None, cmp_op, target))
    elif key == "poly_fanout_ratio_full_vs_0" and actual < 0.0:
        blockers.append(GateBlocker("EVIDENCE_INVALID", key, actual, cmp_op, target))
    elif not _COMPARISONS[cmp_op](actual, target):
        blockers.append(GateBlocker(code, key, actual, cmp_op, target))
def evaluate_paper39_topvenue_gates(summary: Mapping[str, object]) -> ExitGateVerdict:
    """Evaluate all six S5 top-venue publication exit gates against an aggregated run summary."""
    blockers: list[GateBlocker] = []
    for key, cmp_op, target, code in _TOPVENUE_SCALARS:
        _check_topvenue_scalar(blockers, key, cmp_op, target, code, summary.get(key))
    for lhs_key, rhs_key, code in _TOPVENUE_PAIRS:
        req = f"{lhs_key} > {rhs_key}"
        lhs, rhs = _finite_num(summary.get(lhs_key)), _finite_num(summary.get(rhs_key))
        if lhs is None or rhs is None:
            blockers.append(GateBlocker("EVIDENCE_MISSING", req, lhs, ">", rhs))
        elif not 0.0 <= lhs <= 1.0 or not 0.0 <= rhs <= 1.0:
            blockers.append(GateBlocker("EVIDENCE_INVALID", req, lhs, ">", rhs))
        elif not lhs > rhs:
            blockers.append(GateBlocker(code, req, lhs, ">", rhs))
    return ExitGateVerdict(tuple(blockers))
