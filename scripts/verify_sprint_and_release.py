"""Run the repository checks and evaluate sprint or release measurement receipts."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from functools import cache
from math import ceil, isfinite
from pathlib import Path
from statistics import mean, median

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmark.dypybench.results.score_manual_review import score_reviews

from pythonstan.clients_and_eval.config import AblationPreset, build_preset_config
from pythonstan.clients_and_eval.config_truth_verifier import verify_all_options_differential
from pythonstan.clients_and_eval.exit_gate_evaluator import (
    ExitGateEvidence,
    GateReader,
    Metric,
    PresetEvidence,
    audit_sprint_card_merges,
    collect_sprint_recall_evidence as _recall_comparison,
    count_dirty_release_paths,
    evaluate_exit_gates,
    read_gate_bytes,
    read_gate_csv as _csv,
    read_gate_json as _json,
    read_paired_review_labels,
)
from pythonstan.clients_and_eval.failure_taxonomy import (
    paired_precision_card_ids,
    verify_recorded_cohort,
)
from verify_task import (
    _git_output,
    _manifest_path,
    json_array as _list,
    json_object as _object,
    nonnegative_count as _count,
    run_step,
)

_PRESETS = frozenset(preset.value for preset in AblationPreset)
_TARGET_FULL = AblationPreset.TARGET_FULL.value
_PURE = AblationPreset.PURE_LLM_BASELINE.value
_RawRow = dict[str, str]
_STAGES = ("open_seed_accepted", "inductive_gate_accepted", "galois_partitions_applied")

def _optional_count(value: str | None, label: str) -> int | None:
    return _count(value, label) if value else None

def _measurement(value: str | None, label: str, truth: int | None = None) -> float | None:
    if not value:
        return None
    number = float(value)
    if not isfinite(number) or number < 0 or (truth is not None and number > 1):
        raise ValueError(f"Invalid {label} measurement: {value}")
    if truth is not None and number != (round(number * truth) / truth if truth else 1):
        raise ValueError(f"{label} does not match an integer hit count over {truth} observations")
    return number

@dataclass(frozen=True, slots=True)
class _Run:
    project: int
    preset: str
    passed: bool
    truth_edges: int
    truth_types: int
    closed_bugs: int | None
    seconds: float | None
    rss_mib: float | None
    call_recall: float | None
    type_recall: float | None
    open_slots: int | None
    queried_slots: int | None
    activation: Mapping[str, int]
    budget: int | None

def _project_ids(repo: Path) -> frozenset[int]:
    catalog = _object(_json(repo / "benchmark/dypybench/pass_cohort.json"), "PASS cohort")
    projects = _list(catalog.get("projects"), "PASS projects")
    ids = frozenset(
        _count(_object(project, "project").get("project_id"), "project_id") for project in projects
    )
    if _count(catalog.get("project_count"), "project_count") == len(ids) == len(projects):
        return ids
    raise ValueError("PASS cohort lists repeated or inconsistent project coordinates")

def _activation(row: Mapping[str, str]) -> dict[str, int]:
    raw = row.get("stage_activation_counters")
    if not raw:
        return {}
    counters = _object(json.loads(raw), "stage activation counters")
    return {name: _count(value, name) for name, value in counters.items()}

def _call_slots(row: Mapping[str, str]) -> tuple[int | None, int | None]:
    opened = _optional_count(row.get("open_port_slots"), "open_port_slots")
    queried = _optional_count(row.get("total_queried_slots"), "total_queried_slots")
    if (opened is None) != (queried is None) or (
        opened is not None and queried is not None and opened > queried
    ):
        raise ValueError("Inconsistent call slot counts")
    return opened, queried

def _measured_budget(row: Mapping[str, str]) -> int | None:
    budget = _optional_count(row.get("llm_token_budget"), "llm_token_budget")
    used = _optional_count(row.get("llm_tokens_used"), "llm_tokens_used")
    if used is not None and budget is not None and used > budget:
        raise ValueError("Measured token usage exceeds its declared budget")
    return budget if used is not None else None

def _read_run(row: Mapping[str, str]) -> _Run:
    passed = row.get("status") == "OK"
    opened, queried = _call_slots(row) if passed else (None, None)
    edges = _count(row.get("observed_in_project_edges"), "observed_in_project_edges")
    types = _count(row.get("runtime_type_observations"), "runtime_type_observations")
    return _Run(
        _count(row.get("deployment_id"), "deployment_id"),
        row["preset"],
        passed,
        edges,
        types,
        _optional_count(row.get("closed_fn_bugs"), "closed_fn_bugs") if passed else None,
        _measurement(row.get("wall_time_sec"), "wall_time_sec") if passed else None,
        _measurement(row.get("peak_rss_mb"), "peak_rss_mb") if passed else None,
        _measurement(row.get("cg_recall"), "cg_recall", edges) if passed else None,
        _measurement(row.get("type_recall"), "type_recall", types) if passed else None,
        opened,
        queried,
        _activation(row) if passed else {},
        _measured_budget(row) if passed else None,
    )

def _run_index(rows: Sequence[_RawRow], ids: frozenset[int]) -> dict[tuple[int, str], _Run]:
    indexed: dict[tuple[int, str], _Run] = {}
    for row in rows:
        run = _read_run(row)
        key = run.project, run.preset
        if run.project not in ids or run.preset not in _PRESETS or key in indexed:
            raise ValueError(f"Unexpected or repeated cohort coordinate: {key}")
        indexed[key] = run
    return indexed

def _denominator(runs: Sequence[_Run]) -> int:
    counts: dict[int, int] = {}
    for run in runs:
        if counts.setdefault(run.project, run.truth_edges) != run.truth_edges:
            raise ValueError(f"Truth denominator changed across presets for p{run.project}")
    return sum(counts.values())

def _resource_metrics(runs: Sequence[_Run]) -> dict[str, Metric]:
    times = sorted(run.seconds for run in runs if run.seconds is not None)
    rss = [run.rss_mib for run in runs if run.rss_mib is not None]
    time_complete = bool(times) and len(times) == len(runs)
    return {
        "median_wall_sec": median(times) if time_complete else None,
        "p95_wall_sec": times[ceil(0.95 * len(times)) - 1] if time_complete else None,
        "max_project_wall_sec": max(times) if time_complete else None,
        "max_project_rss_mib": max(rss) if rss and len(rss) == len(runs) else None,
    }

def _cohort_metrics(runs: Sequence[_Run]) -> dict[str, Metric]:
    completed = tuple(run for run in runs if run.passed)
    trusted = tuple(run for run in completed if run.preset != _PURE)
    closed = _total([run.closed_bugs for run in trusted])
    return {
        **_resource_metrics(completed),
        "dypybench_pass_projects_count": len({run.project for run in runs}),
        "dypybench_in_project_truth_edges_denominator": _denominator(runs),
        "dypybench_attempted_preset_runs": len(runs),
        "dypybench_unsuccessful_preset_runs": len(runs) - len(completed),
        "dypybench_total_preset_runs": len(completed),
        "dypybench_trusted_preset_runs": len(trusted),
        "closed_fn_bugs_across_all_trusted_runs_exact": closed,
        "closed_fn_bugs_exact": closed,
    }

def _frontend_metrics(path: Path, ids: frozenset[int]) -> dict[str, Metric]:
    if not path.is_file():
        return {}
    projects: set[int] = set()
    valid = loaded = 0
    for item in _list(_json(path), "frontend receipt"):
        row = _object(item, "frontend project")
        project = _count(row.get("id"), "id")
        if project in projects or project not in ids or row.get("frontend_error") is not None:
            raise ValueError(f"Unusable frontend evidence for p{project}")
        projects.add(project)
        legal, registered = (_count(row.get(key), key) for key in ("valid", "registered_valid"))
        missing = _list(row.get("missing_valid_paths"), "missing valid paths")
        if legal - registered != len(missing) or row.get("registered_invalid_paths") != []:
            raise ValueError(f"Inconsistent frontend file inventory for p{project}")
        valid += legal
        loaded += registered
    if projects != ids:
        return {}
    return {
        "dypybench_valid_py3_files_total": valid,
        "dypybench_frontend_module_load_rate_exact": loaded / valid if valid else None,
        "dypybench_module_wide_syntax_drops_exact": valid - loaded,
    }

def _total(values: Sequence[int | None]) -> int | None:
    available = [value for value in values if value is not None]
    return sum(available) if available and len(available) == len(values) else None

def _open_port_ratio(rows: Sequence[_Run]) -> float | None:
    opened = _total([run.open_slots for run in rows])
    queried = _total([run.queried_slots for run in rows])
    return opened / queried if opened is not None and queried else None

def _preset_metrics(
    rows: Sequence[_Run], project_count: int, precision: float | None = None,
) -> PresetEvidence:
    missing = project_count - len(rows)
    recalls = [run.call_recall for run in rows if run.call_recall is not None]
    diagnostic_recall = mean(recalls) if recalls else None
    counts = {name: _total([run.activation.get(name) for run in rows]) for name in _STAGES}
    return PresetEvidence(
        macro_recall=diagnostic_recall if len(recalls) == project_count else None,
        open_port_ratio=_open_port_ratio(rows) if not missing else None,
        precision_score=precision if not missing else None,
        completed_macro_recall=diagnostic_recall, missing_cells=missing,
        zero_activation=tuple(name for name, value in counts.items() if value == 0),
        **(counts if not missing else {}),
    )

def _paired_budget(runs: Mapping[tuple[int, str], _Run], projects: frozenset[int]) -> bool | None:
    paired = [
        runs[(project, preset)].budget
        for project in projects
        for preset in (_TARGET_FULL, _PURE)
        if (project, preset) in runs
    ]
    if len(paired) != 2 * len(projects) or None in paired:
        return None
    return set(paired) == {50_000}

def _pycg_metrics(rows: Sequence[_RawRow], full: Mapping[int, _Run]) -> dict[str, Metric]:
    shared: dict[int, int] = {}
    for row in rows:
        if row.get("status") != "OK":
            continue
        project = _count(row.get("deployment_id"), "deployment_id")
        if project in shared:
            raise ValueError(f"Repeated PyCG project p{project}")
        shared[project] = _count(row.get("observed_project_local_edges"), "PyCG denominator")
    total = sum(shared.values())
    evidence: dict[str, Metric] = {
        "pycg_shared_projects_count": len(shared),
        "pycg_shared_truth_edges_denominator": total,
    }
    values: list[tuple[int, float]] = []
    for project, denominator in shared.items():
        run = full.get(project)
        if run is None or run.call_recall is None or run.truth_edges != denominator:
            return evidence
        values.append((denominator, run.call_recall))
    if values and total:
        evidence["pycg26_target_full_min_macro_recall"] = mean(value for _, value in values)
        evidence["pycg26_target_full_min_micro_recall"] = (
            sum(n * value for n, value in values) / total
        )
    return evidence

def _pilot_metrics(path: Path | None) -> dict[str, Metric]:
    if path is None:
        return {}
    rows = [
        {**row, "runtime_type_observations": row["runtime_location_type_pairs"]}
        for row in _csv(path)
    ]
    runs = _run_index(rows, frozenset({4, 48}))
    result: dict[str, Metric] = {}
    for project, name in ((4, "schedule"), (48, "pickledb")):
        run = runs.get((project, _TARGET_FULL))
        if run is not None and run.passed:
            result[f"pilot_{name}_p{project}_truth_type_pairs"] = run.truth_types
            result[f"pilot_{name}_min_call_recall"] = run.call_recall
            result[f"pilot_{name}_min_type_recall"] = run.type_recall
    return result

def _repo_checks(repo: Path, manifest: Path) -> tuple[bool, bool]:
    command = sys.executable
    tcb = run_step("TCB-AST-Lint", [command, "scripts/lint_tcb_boundary.py"], repo)
    wiring_args = [command, "scripts/lint_algorithm_wiring.py", "--full-repo"]
    wiring = run_step("Algorithm-Wiring", [*wiring_args, "--manifest", str(manifest)], repo)
    return tcb and wiring, run_step("Full-Pytest", [command, "-m", "pytest", "-q"], repo)

def _fresh_cohort(repo: Path, dataset: Path, output: Path) -> Path:
    cohort = output.resolve() / "cohort.csv"
    if cohort.parent.is_dir() and any(cohort.parent.iterdir()):
        raise FileExistsError(f"Existing cohort artifacts at {cohort.parent}")
    query_cap = build_preset_config(AblationPreset.TARGET_FULL).max_refinement_queries
    args = ["env", f"PYTHONPATH={repo}", sys.executable,
        str(repo / "benchmark/dypybench/run_isolated_cohort.py"),
        str(dataset.resolve()), str(cohort.parent),
        "--workers", "8", "--wall-limit-seconds", "240", "--address-space-gib", "2",
        "--max-refinement-queries", str(query_cap),
    ]
    run_step("Isolated DyPyBench cohort", args, repo)
    if not (cohort.parent / "execution.json").is_file():
        raise ValueError("Isolated cohort did not produce its execution receipt")
    return cohort

def _paired_precision(
    review: Sequence[str], execution_pin: str, rows: Sequence[_RawRow], ids: frozenset[int],
) -> dict[str, float | None]:
    arms = paired_precision_card_ids(rows, ids, execution_pin)
    if not arms:
        return {}
    labels = read_paired_review_labels(Path(review[0]), review[1], set.union(*arms.values()))
    scores = {arm: score_reviews(labels[key] for key in keys) for arm, keys in arms.items()}
    if any(score.jointly_labeled != score.cards for score in scores.values()):
        return {}
    return {arm: score.agreed_decisive.observed_precision for arm, score in scores.items()}

def _precision_revision(repo: Path) -> str:
    revision = _git_output(repo, "rev-parse", "HEAD")
    if not revision or _git_output(repo, "status", "--porcelain") != "":
        raise ValueError("Paired precision requires the exact clean analyzer revision")
    return revision.strip()

def _collect(
    repo: Path, cohort: Path, args: argparse.Namespace,
    rows: Sequence[_RawRow] | None = None, *, read: GateReader = read_gate_bytes,
) -> ExitGateEvidence:
    comparison: Sequence[str] | None = args.compare_sprint_recall
    if comparison and comparison[0] not in _PRESETS - {_PURE}:
        raise ValueError("Sprint recall comparison requires a trusted preset")
    ids = _project_ids(repo)
    rows = _csv(cohort, read=read) if rows is None else rows
    runs = _run_index(rows, ids)
    review = getattr(args, "paired_precision_review", None)
    scores = _paired_precision(review, args.execution_pin, rows, ids) if review else {}
    full = {run.project: run for run in runs.values() if run.preset == _TARGET_FULL}
    presets = {
        preset: _preset_metrics(
            [run for run in runs.values() if run.preset == preset and run.passed],
            len(ids), scores.get(preset),
        ) for preset in sorted(_PRESETS)
    }
    truth_pin = getattr(args, "sprint_truth_sha256", None)
    return ExitGateEvidence(
        {
            **_cohort_metrics(tuple(runs.values())),
            **_recall_comparison(repo, cohort, comparison, ids, truth_sha256=truth_pin, read=read),
            **_frontend_metrics(args.frontend, ids),
            **_pycg_metrics(_csv(args.pycg), full),
            **_pilot_metrics(args.type_pilot_cohort),
            "same_budget_pure_llm": _paired_budget(runs, ids),
            "dypy44_target_full_min_macro_recall": presets[_TARGET_FULL].macro_recall,
            "dirty_root_legacy_files_exact": count_dirty_release_paths(repo),
        }, presets,
    )

def _sprint_merge_state(
    repo: Path, path: Path, manifest: Mapping[str, object], sprint_id: str | None
) -> bool | None:
    if sprint_id is None or not path.is_file():
        return None
    ledger = _object(_json(path), "PM audit ledger")
    rows = [_object(row, "audit row") for row in _list(ledger.get("card_audit_log"), "audit log")]
    tasks = [_object(card, "task") for card in _list(manifest.get("tasks"), "tasks")]
    history = _git_output(repo, "rev-list", "HEAD") or ""
    return audit_sprint_card_merges(sprint_id, tasks, rows, frozenset(history.splitlines()))

def _parse(repo: Path, argv: Sequence[str] | None) -> argparse.Namespace:
    results = repo / "benchmark/dypybench/results"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", required=True, choices=("sprint", "release"))
    parser.add_argument("--sprint-id")
    ledger = repo / "docs/development/pm_supervisor_ledger.json"
    parser.add_argument("--sprint-ledger", type=Path, default=ledger)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--cohort", type=Path, default=results / "v2_1_cohort.csv")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--fresh-cohort", type=Path, nargs=2, metavar=("DATASET", "OUTPUT"))
    source.add_argument("--recorded-cohort", type=Path, nargs=2, metavar=("DATASET", "COHORT"))
    parser.add_argument("--recorded-execution-sha256", dest="execution_pin", metavar="SHA256")
    parser.add_argument("--paired-precision-review", nargs=2, metavar=("CSV", "APPROVED_SHA256"),
                        help="Independently approved card_id, reviewer_a and reviewer_b CSV")
    parser.add_argument("--sprint-truth-sha256", metavar="SHA256")
    parser.add_argument("--frontend", type=Path, default=results / "v2_1_frontend.json")
    parser.add_argument("--pycg", type=Path, default=results / "external_baselines/pycg_cohort.csv")
    parser.add_argument("--type-pilot-cohort", type=Path)
    parser.add_argument("--compare-sprint-recall", nargs=2, metavar=("PRESET", "PREVIOUS_COHORT"))
    args = parser.parse_args(argv)
    if args.execution_pin is not None and (not args.recorded_cohort or args.compare_sprint_recall):
        parser.error("Execution pin requires --recorded-cohort without --compare-sprint-recall")
    if args.paired_precision_review and not args.execution_pin:
        parser.error("Paired precision requires --recorded-execution-sha256")
    if args.sprint_truth_sha256 and not args.compare_sprint_recall:
        parser.error("Truth pin requires --compare-sprint-recall")
    if args.mode == "sprint" and not args.sprint_id:
        parser.error("--sprint-id is required in sprint mode")
    return args

def _run_gate(repo: Path, args: argparse.Namespace) -> int:
    try:
        capture = cache(Path.read_bytes)
        manifest_path = _manifest_path(repo, args.manifest)
        manifest = _object(_json(manifest_path), "manifest")
        levels = _object(manifest.get("termination_boundaries"), "termination boundaries")
        limits = {name: _object(value, name) for name, value in levels.items()}
        cohort = _fresh_cohort(repo, *args.fresh_cohort) if args.fresh_cohort else args.cohort
        rows = None
        if args.recorded_cohort:
            dataset, cohort = args.recorded_cohort
            revision = _precision_revision(repo) if args.paired_precision_review else None
            rows = verify_recorded_cohort(
                repo, dataset / "manifest.json", cohort,
                execution_sha256=args.execution_pin, revision=revision, read=capture,
            )
        evidence = _collect(repo, cohort, args, rows, read=capture)
        merges = _sprint_merge_state(repo, args.sprint_ledger, manifest, args.sprint_id)
    except (OSError, ValueError, KeyError) as exc:
        print(f"FAIL evidence: {exc}", file=sys.stderr)
        return 1
    static, tests = _repo_checks(repo, manifest_path)
    config = verify_all_options_differential()
    metrics = {
        **evidence.metrics, "full_pytest_suite_pass": tests,
        "static_self_audit_violations_exact": 0 if static else None,
        "config_truth_verified_options_exact": config.verified_live,
        "all_sprint_cards_dual_audit_merged": merges,
    }
    verdict = evaluate_exit_gates(args.mode, limits, ExitGateEvidence(metrics, evidence.presets))
    passed = verdict.passed and static and tests
    print(json.dumps({
        "mode": args.mode, "sprint_id": args.sprint_id, "passed": passed, "metrics": metrics,
        "config_truth_unverified_options": config.dead_options,
        "presets": {preset: asdict(row) for preset, row in evidence.presets.items()},
        "blockers": [asdict(item) for item in verdict.blockers],
    }, indent=2))
    return 0 if passed else 1

def main(argv: Sequence[str] | None = None) -> int:
    """Report all blockers and fail unless every gate passes."""
    repo = Path(__file__).resolve().parents[1]
    return _run_gate(repo, _parse(repo, argv))

if __name__ == "__main__":
    raise SystemExit(main())
