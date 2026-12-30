"""Exercise the sprint and release decisions on complete and incomplete evidence."""

import csv
import json
import sys
from argparse import Namespace
from collections.abc import Callable
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from runpy import run_path
from textwrap import dedent
from types import FrameType
from typing import cast

import pytest
from scripts.diagnose_empirical_gaps import main as diagnose_gaps

from pythonstan.clients_and_eval import dypybench_runner as runner_module
from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, NormalizedCallEdge
from pythonstan.clients_and_eval.config import AblationPreset, AnalysisConfig, build_preset_config
from pythonstan.clients_and_eval.dynamic_truth_tracer import DynamicTruthTracer
from pythonstan.clients_and_eval.dypybench_runner import DyPyBenchBatchRunner
from pythonstan.clients_and_eval.exit_gate_evaluator import (
    ExitGateEvidence,
    Metric,
    PresetEvidence,
    audit_sprint_card_merges,
    collect_sprint_recall_evidence,
    count_dirty_release_paths,
    evaluate_exit_gates,
    read_gate_csv,
)
from pythonstan.clients_and_eval.failure_taxonomy import (
    CallSite,
    FailureBucketId as Bucket,
    GapKind,
    GapSignal as Signal,
    classify_project_gaps,
    collect_call_anchor_status,
    collect_session_gap_evidence,
    review_candidate_coordinates,
    verify_recorded_cohort,
)
from pythonstan.clients_and_eval.type_inference_client import (
    NormalizedTypeRecord,
    TypeInferenceClient,
)
from pythonstan.frontend.ast_loader import LoadedSourceFile, load_python_ast
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.errors import TCBInvariantViolationError
from pythonstan.tcb_core.lattice.intern_table import (
    NONE_ATOM_ID,
    OpenBoundaryPort,
    OpenPortKind,
    make_call_target_slot_desc,
)
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, SessionOutput
from pythonstan.untrusted_llm.budget_and_cache import DeterministicMockLLMClient


@pytest.fixture
def release_cli(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    scripts = Path(__file__).resolve().parents[3] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    return run_path(str(scripts / "verify_sprint_and_release.py"))


@pytest.mark.parametrize(("column", "score"), [("cg_recall", "0.55"), ("type_recall", "0.4501")])
def test_release_pilot_requires_integer_native_recall_counts(
    tmp_path: Path, release_cli: dict[str, object], column: str, score: str
) -> None:
    metrics = cast("Callable[[Path], dict[str, Metric]]", release_cli["_pilot_metrics"])
    pilot = tmp_path / "pilot.csv"
    row = {
        "deployment_id": "4",
        "preset": "Target-Full",
        "status": "OK",
        "observed_in_project_edges": "371",
        "runtime_location_type_pairs": "380",
        "cg_recall": str(205 / 371),
        "type_recall": str(171 / 380),
    }
    with pilot.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, row.keys())
        writer.writeheader()
        writer.writerow(row)
    assert metrics(pilot)["pilot_schedule_min_type_recall"] == 171 / 380
    with pilot.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, row.keys())
        writer.writeheader()
        writer.writerow({**row, column: score})
    with pytest.raises(ValueError, match=f"{column} does not match an integer"):
        metrics(pilot)


@pytest.mark.parametrize("used", [None, "50001"])
def test_release_same_budget_needs_measured_usage(
    tmp_path: Path, release_cli: dict[str, object], used: str | None
) -> None:
    collect = cast(
        "Callable[[Path, Path, Namespace, list[dict[str, str]]], ExitGateEvidence]",
        release_cli["_collect"],
    )
    enrollment = tmp_path / "benchmark/dypybench/pass_cohort.json"
    enrollment.parent.mkdir(parents=True)
    enrollment.write_text('{"projects":[{"project_id":4}],"project_count":1}', encoding="utf-8")
    args = Namespace(
        compare_sprint_recall=None,
        frontend=tmp_path / "frontend",
        pycg=tmp_path / "pycg",
        type_pilot_cohort=None,
    )
    row = {
        "deployment_id": "4",
        "status": "OK",
        "observed_in_project_edges": "10",
        "runtime_type_observations": "0",
        "cg_recall": "0.1",
        "llm_token_budget": "50000",
    }
    full = {**row, "preset": "Target-Full", "llm_tokens_used": "0"}
    pure = {**row, "preset": "Pure-LLM", "llm_tokens_used": "50000"}
    cohort = tmp_path / "cohort.csv"
    assert collect(tmp_path, cohort, args, [full, pure]).metrics["same_budget_pure_llm"] is True
    if used is None:
        del pure["llm_tokens_used"]
        assert collect(tmp_path, cohort, args, [full, pure]).metrics["same_budget_pure_llm"] is None
    else:
        with pytest.raises(ValueError, match="token usage exceeds"):
            collect(tmp_path, cohort, args, [full, {**pure, "llm_tokens_used": used}])


def test_release_diagnoses_completed_subset_without_crediting_missing_cells(
    tmp_path: Path, release_cli: dict[str, object], manifest: dict[str, dict[str, object]]
) -> None:
    collect = cast("Callable[..., ExitGateEvidence]", release_cli["_collect"])
    catalog = tmp_path / "benchmark/dypybench/pass_cohort.json"
    catalog.parent.mkdir(parents=True)
    catalog.write_text(
        json.dumps(
            {"project_count": 44, "projects": [{"project_id": index} for index in range(1, 45)]}
        )
    )
    row = {
        "deployment_id": "4",
        "preset": "Target-Full",
        "status": "OK",
        "observed_in_project_edges": "10",
        "runtime_type_observations": "0",
        "cg_recall": "0.7",
        "stage_activation_counters": '{"open_seed_accepted":0}',
    }
    args = Namespace(
        compare_sprint_recall=None,
        frontend=tmp_path / "frontend",
        pycg=tmp_path / "pycg",
        type_pilot_cohort=None,
    )
    evidence = collect(tmp_path, tmp_path / "cohort.csv", args, [row])
    full = evidence.presets["Target-Full"]
    assert full.completed_macro_recall == 0.7
    assert full.missing_cells == 43
    assert full.zero_activation == ("open_seed_accepted",)
    assert full.open_seed_accepted is full.macro_recall is full.precision_score is None
    assert evidence.presets["Target-0"].zero_activation == ()
    assert evidence.metrics["dypy44_target_full_min_macro_recall"] is None
    verdict = evaluate_exit_gates("release", manifest, evidence)
    assert "FULL_COHORT_INCOMPLETE" in {blocker.code for blocker in verdict.blockers}
    assert any(
        blocker.code == "EVIDENCE_MISSING" and blocker.requirement.startswith("PrecisionScore")
        for blocker in verdict.blockers
    )


def test_review_receipt_scores_only_exact_paired_cards(
    tmp_path: Path, release_cli: dict[str, object]
) -> None:
    score = cast("Callable[..., dict[str, float | None]]", release_cli["_paired_precision"])
    execution = "d" * 64
    baseline = ("sample.caller", 3, "sample.baseline")
    full = ("sample.caller", 3, "sample.full")
    rows = [
        {
            "deployment_id": "4",
            "preset": preset,
            "status": "OK",
            "precision_sample": json.dumps(["a" * 64, config * 64, [card]]),
        }
        for preset, config, card in (("Target-0", "b", baseline), ("Target-Full", "c", full))
    ]
    path = tmp_path / "review.csv"

    def save(labels: list[tuple[tuple[str, int, str], str, str]]) -> str:
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(("card_id", "reviewer_a", "reviewer_b"))
            for card, first, second in labels:
                identity = sha256(json.dumps([execution, 4, card]).encode()).hexdigest()
                writer.writerow((identity, first, second))
        return sha256(path.read_bytes()).hexdigest()

    labels = [(baseline, "false positive", "false positive"), (full, "feasible", "feasible")]
    pin = save(labels)
    assert score((str(path), pin), execution, rows, {4}) == {"Target-0": 0.0, "Target-Full": 1.0}
    assert score((str(path), pin), execution, rows[:1], {4}) == {}
    assert score((str(path), pin), execution, rows, {4, 5}) == {}
    catalog = tmp_path / "benchmark/dypybench/pass_cohort.json"
    catalog.parent.mkdir(parents=True)
    catalog.write_text('{"projects":[{"project_id":4}],"project_count":1}')
    args = Namespace(
        compare_sprint_recall=None,
        frontend=tmp_path / "frontend",
        pycg=tmp_path / "pycg",
        type_pilot_cohort=None,
        paired_precision_review=(str(path), pin),
        execution_pin=execution,
    )
    collect = cast("Callable[..., ExitGateEvidence]", release_cli["_collect"])
    completed = [
        {**row, "observed_in_project_edges": "5", "runtime_type_observations": "0"} for row in rows
    ]
    evidence = collect(tmp_path, tmp_path / "cohort.csv", args, completed)
    assert evidence.presets["Target-0"].precision_score == 0.0
    assert evidence.presets["Target-Full"].precision_score == 1.0
    with pytest.raises(ValueError, match="review card inventory"):
        score((str(path), pin), "e" * 64, rows, {4})
    changed = {**rows[1], "precision_sample": json.dumps(["e" * 64, "c" * 64, [full]])}
    with pytest.raises(ValueError, match="paired precision source"):
        score((str(path), pin), execution, [rows[0], changed], {4})
    incomplete = save([labels[0], (full, "feasible", "unreviewed")])
    assert score((str(path), incomplete), execution, rows, {4}) == {}
    with pytest.raises(ValueError, match="differs from the supplied SHA-256"):
        score((str(path), pin), execution, rows, {4})


@pytest.mark.parametrize(
    ("problem", "message"),
    (
        ("nonfinite", "Invalid cg_recall measurement"),
        ("catalog", "PASS cohort lists repeated"),
        ("slots", "Inconsistent call slot counts"),
        ("repeat", "Unexpected or repeated cohort coordinate"),
        ("denominator", "Truth denominator changed across presets"),
        ("frontend_error", "Unusable frontend evidence"),
        ("frontend_count", "Inconsistent frontend file inventory"),
        ("pycg", "Repeated PyCG project"),
    ),
)
def test_release_entry_fails_before_repo_checks_on_inconsistent_evidence(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    release_cli: dict[str, object],
    problem: str,
    message: str,
) -> None:
    parse = cast("Callable[[Path, list[str]], Namespace]", release_cli["_parse"])
    run = cast("Callable[[Path, Namespace], int]", release_cli["_run_gate"])
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"termination_boundaries":{}}', encoding="utf-8")
    catalog = tmp_path / "benchmark/dypybench/pass_cohort.json"
    catalog.parent.mkdir(parents=True)
    enrollment = [{"project_id": 4}]
    cohort = [
        {
            "deployment_id": "4",
            "preset": "Target-Full",
            "status": "OK",
            "cg_recall": "1",
            "observed_in_project_edges": "10",
            "runtime_type_observations": "0",
            "open_port_slots": "0",
            "total_queried_slots": "2",
        }
    ]
    frontend: list[dict[str, object]] = [
        {
            "id": 4,
            "valid": 1,
            "registered_valid": 1,
            "missing_valid_paths": [],
            "registered_invalid_paths": [],
        }
    ]
    pycg = [{"deployment_id": "4", "status": "OK", "observed_project_local_edges": "10"}]
    match problem:
        case "nonfinite":
            cohort[0]["cg_recall"] = "NaN"
        case "catalog":
            enrollment.append(enrollment[0])
        case "slots":
            cohort[0]["total_queried_slots"] = ""
        case "repeat":
            cohort.append(cohort[0])
        case "denominator":
            cohort.append({**cohort[0], "preset": "Target-0", "observed_in_project_edges": "9"})
        case "frontend_error":
            frontend[0]["frontend_error"] = "unavailable"
        case "frontend_count":
            frontend[0]["registered_valid"] = 0
        case "pycg":
            pycg.append(pycg[0])
    catalog.write_text(json.dumps({"projects": enrollment, "project_count": len(enrollment)}))
    frontend_path = tmp_path / "frontend.json"
    frontend_path.write_text(json.dumps(frontend), encoding="utf-8")
    cohort_path, pycg_path = tmp_path / "cohort.csv", tmp_path / "pycg.csv"
    for destination, rows in ((cohort_path, cohort), (pycg_path, pycg)):
        with destination.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
    args = parse(
        tmp_path,
        [
            "--mode",
            "release",
            "--manifest",
            str(manifest),
            "--cohort",
            str(cohort_path),
            "--frontend",
            str(frontend_path),
            "--pycg",
            str(pycg_path),
        ],
    )
    assert run(tmp_path, args) == 1
    result = capsys.readouterr()
    assert not result.out and message in result.err


def test_cohort_row_commits_real_blind_candidates_and_source_settings(tmp_path: Path) -> None:
    source = tmp_path / "sample.py"
    text = (
        "def left(): return 1\n"
        "def right(): return 2\n"
        "def choose(flag):\n"
        "    fn = left if flag else right\n"
        "    return fn()\n"
        "assert choose(True) == 1\n"
    )
    source.write_text(text, encoding="utf-8")
    truth = DynamicTruthTracer().collect_in_isolated_subprocess(str(tmp_path), ("sample.py",))
    assert ("sample.choose", "sample.left") in truth.observed_edges
    model = DeterministicMockLLMClient({})
    base = build_preset_config(AblationPreset.TARGET_0_GLOBAL_BASE)
    runner = DyPyBenchBatchRunner()
    row = runner.run_single_project(str(tmp_path), base, model, truth)
    assert row.status == "OK" and row.precision_sample is not None
    pin, settings, cards = json.loads(row.precision_sample)
    assert len(bytes.fromhex(pin)) == len(bytes.fromhex(settings)) == 32
    assert cards == [["sample.choose", 5, "sample.right"]]
    equivalent = runner.run_single_project(str(tmp_path), base, model, truth)
    assert row.precision_sample == equivalent.precision_sample

    path = tmp_path / "run.csv"
    runner.export_csv_report((row,), str(path))
    with path.open(newline="", encoding="utf-8") as stream:
        assert next(csv.DictReader(stream))["precision_sample"] == row.precision_sample

    source.write_text(text + "# changed source bytes\n", encoding="utf-8")
    changed = runner.run_single_project(str(tmp_path), base, model, truth)
    revised = DyPyBenchBatchRunner(17).run_single_project(str(tmp_path), base, model, truth)
    full = build_preset_config(AblationPreset.TARGET_FULL)
    with_full = runner.run_single_project(str(tmp_path), full, model, truth)
    assert changed.precision_sample is not None and revised.precision_sample is not None
    assert with_full.precision_sample is not None
    changed_pin, same_settings, changed_cards = json.loads(changed.precision_sample)
    assert changed_cards == cards and changed_pin != pin and same_settings == settings
    for different_profile in (revised, with_full):
        assert different_profile.precision_sample is not None
        source_pin, config_pin, _ = json.loads(different_profile.precision_sample)
        assert source_pin == changed_pin and config_pin != same_settings

    source.unlink()
    unavailable = runner.run_single_project(str(tmp_path), base, model, truth)
    assert unavailable.status == "INCOMPATIBLE" and unavailable.precision_sample is None


@pytest.mark.parametrize("mutation", ("bytes", "new_path"))
def test_precision_input_must_match_the_compiler_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mutation: str
) -> None:
    source = tmp_path / "sample.py"
    early = "def left(): return 1\ndef right(): return 2\nresult = left()\n"
    actual = early.replace("result = left()", "result = right()")
    source.write_text(actual, encoding="utf-8")
    truth = DynamicTruthTracer().collect_in_isolated_subprocess(str(tmp_path), ("sample.py",))
    assert ("sample.<module>", "sample.right") in truth.observed_edges
    source.write_text(early, encoding="utf-8")
    runner = DyPyBenchBatchRunner()
    cfg = build_preset_config(AblationPreset.TARGET_0_GLOBAL_BASE)
    model = DeterministicMockLLMClient({})
    original_run = runner._run_trusted

    def changed_before_compilation(
        root: Path, cfg: AnalysisConfig, agents: runner_module._Agents
    ) -> SessionOutput:
        if mutation == "bytes":
            source.write_text(actual, encoding="utf-8")
        else:
            (tmp_path / "new.py").write_text("constant = 7\n", encoding="utf-8")
        return original_run(root, cfg, agents)

    with monkeypatch.context() as changed:
        changed.setattr(runner, "_run_trusted", changed_before_compilation)
        with pytest.raises(TCBInvariantViolationError, match="measured precision input"):
            runner.run_single_project(str(tmp_path), cfg, model, truth)

    source.write_text(actual, encoding="utf-8")
    measured_paths = tuple(map(str, sorted(tmp_path.glob("*.py"))))
    _, expected = runner_module.measure_sources(tmp_path, measured_paths, cfg, None)
    fresh = runner.run_single_project(str(tmp_path), cfg, model, truth)
    assert fresh.status == "OK" and fresh.cg_recall == 1 and fresh.precision_sample is not None
    assert tuple(json.loads(fresh.precision_sample)[:2]) == expected


def test_precision_input_preserves_genuinely_isolated_source_bytes(tmp_path: Path) -> None:
    source, isolated = tmp_path / "sample.py", tmp_path / "unbound.py"
    source.write_text("def f(): return 17\nresult = f()\n", encoding="utf-8")
    isolated.write_text("def f():\n    nonlocal missing\n", encoding="utf-8")
    truth = DynamicTruthTracer().collect_in_isolated_subprocess(str(tmp_path), ("sample.py",))
    cfg = build_preset_config(AblationPreset.TARGET_FULL)
    runner = DyPyBenchBatchRunner()
    complete = runner.run_single_project(str(tmp_path), cfg, DeterministicMockLLMClient({}), truth)
    expected_loc, expected = runner_module.measure_sources(
        tmp_path, (str(source), str(isolated)), cfg, None
    )
    assert complete.status == "OK" and complete.loc == expected_loc
    assert complete.cg_recall == 1 and complete.precision_sample is not None
    assert tuple(json.loads(complete.precision_sample)[:2]) == expected


def test_precision_input_rejects_a_transient_seed_source_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "sample.py"
    pinned = "def f(value: int): return value\nresult = f(1)\n"
    source.write_text(pinned, encoding="utf-8")
    cfg = build_preset_config(AblationPreset.TARGET_FULL)
    assert cfg.enable_open_seed
    read_digests = []

    def load_transient(path: str, module: str) -> LoadedSourceFile:
        source.write_text(pinned.replace("value: int", "value: str"), encoding="utf-8")
        try:
            loaded = load_python_ast(path, module)
            read_digests.append(loaded.source_sha256)
            return loaded
        finally:
            source.write_text(pinned, encoding="utf-8")

    monkeypatch.setattr(runner_module, "load_python_ast", load_transient)
    runner = DyPyBenchBatchRunner()
    with pytest.raises(TCBInvariantViolationError, match="measured precision input"):
        runner.run_single_project(str(tmp_path), cfg, DeterministicMockLLMClient({}))
    assert len(read_digests) == 1 and source.read_text(encoding="utf-8") == pinned


@pytest.mark.parametrize("type_evidence", ("empty", "observed", "contradiction"))
def test_batch_projects_types_only_when_scoring_type_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, type_evidence: str
) -> None:
    source = tmp_path / "sample.py"
    source.write_text(
        "def left():\n    tracked = 17\n    return tracked\ncalled = left()\n", encoding="utf-8"
    )
    native = DynamicTruthTracer().collect_in_isolated_subprocess(str(tmp_path), ("sample.py",))
    coordinate = ("sample", "left", "tracked")
    assert native.observed_types[coordinate] == {"builtins.int"}
    expected = "builtins.str" if type_evidence == "contradiction" else "builtins.int"
    records = {} if type_evidence == "empty" else {coordinate: frozenset({expected})}
    observed = replace(native, observed_types=records)
    actual_project = TypeInferenceClient.extract_project_types
    projected: list[tuple[NormalizedTypeRecord, ...]] = []

    def project_types(
        client: TypeInferenceClient, output: SessionOutput, *, current: bool = False
    ) -> tuple[NormalizedTypeRecord, ...]:
        result = actual_project(client, output, current=current)
        projected.append(result)
        return result

    monkeypatch.setattr(TypeInferenceClient, "extract_project_types", project_types)
    runner = DyPyBenchBatchRunner()
    config = build_preset_config(AblationPreset.TARGET_0_GLOBAL_BASE)
    provider = DeterministicMockLLMClient({})
    row = runner.run_single_project(str(tmp_path), config, provider, observed)
    assert row.status == "OK" and row.cg_recall == row.type_coverage == 1.0
    assert row.closed_fn_bugs == int(type_evidence == "contradiction")
    assert row.type_recall == float(type_evidence != "contradiction")
    assert len(projected) == int(bool(records))
    if projected:
        assert NormalizedTypeRecord(*coordinate, ("builtins.int",), False) in projected[0]
    assert row.precision_sample is not None and row.open_port_slots is not None


def test_call_only_score_keeps_checked_source_after_graph_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "sample.py"
    source.write_text("def f(): return 17\nresult = f()\n", encoding="utf-8")
    native = DynamicTruthTracer().collect_in_isolated_subprocess(str(tmp_path), ("sample.py",))
    observed = replace(native, observed_types={})
    actual_graph = CallGraphClient.extract_call_graph

    def mutate_after_edges(
        client: CallGraphClient, output: SessionOutput, *, current: bool = False
    ) -> frozenset[NormalizedCallEdge]:
        result = actual_graph(client, output, current=current)
        source.write_text("def f(): return 23\nresult = f()\n", encoding="utf-8")
        return result

    monkeypatch.setattr(CallGraphClient, "extract_call_graph", mutate_after_edges)
    runner = DyPyBenchBatchRunner()
    config = build_preset_config(AblationPreset.TARGET_0_GLOBAL_BASE)
    with pytest.raises(TCBInvariantViolationError) as caught:
        runner.run_single_project(str(tmp_path), config, DeterministicMockLLMClient({}), observed)
    assert caught.value.code == "SOURCE_SNAPSHOT_CHANGED"


@pytest.mark.parametrize("interference", ("none", "graph", "source"))
def test_batch_scoring_reads_one_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, interference: str
) -> None:
    source = tmp_path / "sample.py"
    program = "def left(): return 1\ndef right(): return 2\nresult = left()\n"
    source.write_text(program, encoding="utf-8")
    truth = DynamicTruthTracer().collect_in_isolated_subprocess(str(tmp_path), ("sample.py",))
    original_read = SessionOutput.read_current
    original_types = TypeInferenceClient.extract_project_types
    reads: list[SessionOutput] = []

    def checked(
        output: SessionOutput,
        consume: Callable[[SessionOutput], tuple[NormalizedTypeRecord, ...] | None],
    ) -> tuple[NormalizedTypeRecord, ...] | None:
        reads.append(output)
        return original_read(output, consume)

    def amend_after_types(
        client: TypeInferenceClient, output: SessionOutput
    ) -> tuple[NormalizedTypeRecord, ...]:
        records = original_types(client, output)
        if interference == "source":
            source.write_text(
                program.replace("result = left()", "result = right()"), encoding="utf-8"
            )
        if interference == "graph":
            symbols, solver = output.sym_index, output.pt_solver
            (module,) = (
                symbols.get_scope_unit(key)
                for key in symbols.scope_ids_in_project()
                if symbols.get_scope_unit(key).kind is ir.ScopeKind.MODULE
            )
            (call,) = (stmt for stmt in module.stmts if isinstance(stmt, ir.IRCallStmt))
            anchor = output.intern.intern_slot(make_call_target_slot_desc(call.stmt_id))
            alternative = symbols.resolve_qualname("sample.right")
            assert alternative is not None and not solver.get_slot_val(anchor).v_exact.contains(
                alternative
            )
            revision = solver.settled_publication()
            solver.add_base_fact(anchor, ProductLatticeVal.from_exact_atom(alternative))
            solver.solve_to_fixpoint()
            assert solver.get_slot_val(anchor).v_exact.contains(alternative)
            assert (
                solver.settled_publication() is not None
                and solver.settled_publication() is not revision
            )
        return records

    monkeypatch.setattr(SessionOutput, "read_current", checked)
    monkeypatch.setattr(TypeInferenceClient, "extract_project_types", amend_after_types)
    runner = DyPyBenchBatchRunner()
    config = build_preset_config(AblationPreset.TARGET_0_GLOBAL_BASE)
    provider = DeterministicMockLLMClient({})
    if interference == "none":
        row = runner.run_single_project(str(tmp_path), config, provider, truth)
        assert row.status == "OK" and row.cg_recall == 1.0 and row.closed_fn_bugs == 0
    else:
        code = (
            "SOURCE_SNAPSHOT_CHANGED"
            if interference == "source"
            else "REFINEMENT_PUBLICATION_CHANGED"
        )
        with pytest.raises(TCBInvariantViolationError, match=code):
            runner.run_single_project(str(tmp_path), config, provider, truth)
    assert len(reads) == 1


@pytest.mark.parametrize(
    "preset",
    [preset for preset in AblationPreset if preset.value not in ("Target-0", "Target-Full")],
)
def test_other_presets_skip_blind_card_capture_and_source_hashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, preset: AblationPreset
) -> None:
    (tmp_path / "sample.py").write_text("flag = True\n", encoding="utf-8")

    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("Only the compared precision pair should perform capture work")

    monkeypatch.setattr(runner_module, "sha256", unexpected)
    monkeypatch.setattr(runner_module, "review_candidate_coordinates", unexpected)
    row = DyPyBenchBatchRunner().run_single_project(
        str(tmp_path), build_preset_config(preset), DeterministicMockLLMClient({})
    )
    assert row.status == "OK" and row.loc == 1 and row.precision_sample is None


@pytest.fixture
def recorded_receipt(tmp_path: Path) -> tuple[Path, Path]:
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"projects": [{"project_id": 4}]}')
    enrolled = sha256(manifest.read_bytes()).hexdigest()
    fixture = tmp_path / "benchmark/fixtures/dypybench_recorded_llm_v2.json"
    fixture.parent.mkdir(parents=True)
    fixture.write_text(
        json.dumps(
            {
                "provenance": {
                    "kind": "offline_source_authored",
                    "staged_manifest_sha256": enrolled,
                    "runtime_truth_used": False,
                    "live_provider_called": False,
                }
            }
        )
    )
    cohort = tmp_path / "cohort.csv"
    cohort.write_text(
        "deployment_id,preset,status,cg_recall\n4,Pure-LLM,OK,1.0\n4,Target-Full,TIMEOUT,\n"
    )
    workers = tmp_path / "workers"
    workers.mkdir()
    pure = workers / "p4-Pure-LLM.json"
    pure.write_text(
        json.dumps({"deployment_id": 4, "preset": "Pure-LLM", "status": "OK", "cg_recall": 1.0}),
        encoding="utf-8-sig",
    )
    for mode in ("Pure-LLM", "Target-Full"):
        (workers / f"p4-{mode}.log").touch()
    (workers / "p4-Target-Full.json").touch()
    profile = {
        "workers": 8,
        "wall_limit_seconds": 240,
        "address_space_bytes_per_worker": 2 << 30,
        "max_refinement_queries": 200,
    }
    execution = tmp_path / "execution.json"
    report = {
        "provider": "recorded-v2",
        "dataset_manifest_sha256": enrolled,
        "cohort_sha256": sha256(cohort.read_bytes()).hexdigest(),
        "fixture_sha256": sha256(fixture.read_bytes()).hexdigest(),
        "observed_statuses": {"OK": 1, "TIMEOUT": 1},
        "profile": profile,
        "workers": [
            {"project_id": 4, "preset": "Pure-LLM", "returncode": 0},
            {"project_id": 4, "preset": "Target-Full", "returncode": 124},
        ],
    }
    execution.write_text(json.dumps(report))
    return manifest, cohort


def test_verify_recorded_cohort_checks_fixture_worker_and_profile(
    tmp_path: Path, recorded_receipt: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, cohort = recorded_receipt
    execution = cohort.with_name("execution.json")
    report = json.loads(execution.read_bytes())
    profile = report["profile"]
    expected = verify_recorded_cohort(tmp_path, manifest, cohort)
    assert [row["status"] for row in expected] == ["OK", "TIMEOUT"]

    stable_bytes = cohort.read_bytes()
    read_bytes = Path.read_bytes

    def replace_after_read(path: Path) -> bytes:
        content = read_bytes(path)
        if path == cohort:
            cohort.write_text("deployment_id,preset,status,cg_recall\n4,Pure-LLM,OK,0.1\n")
        return content

    with monkeypatch.context() as scope:
        scope.setattr(Path, "read_bytes", replace_after_read)
        assert verify_recorded_cohort(tmp_path, manifest, cohort) == expected
    assert cohort.read_bytes() != stable_bytes

    cohort.write_text(
        "deployment_id,preset,status,cg_recall,cg_recall\n"
        "4,Pure-LLM,OK,0.1,1.0\n4,Target-Full,TIMEOUT,0.1,\n"
    )
    report["cohort_sha256"] = sha256(cohort.read_bytes()).hexdigest()
    execution.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="duplicate CSV column"):
        verify_recorded_cohort(tmp_path, manifest, cohort)

    cohort.write_bytes(stable_bytes)
    report["cohort_sha256"] = sha256(stable_bytes).hexdigest()
    profile["max_refinement_queries"] = 199
    execution.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="fixed verification profile"):
        verify_recorded_cohort(tmp_path, manifest, cohort)
    profile["max_refinement_queries"] = 200
    execution.write_text(json.dumps(report))
    (cohort.parent / "workers/p4-Pure-LLM.json").write_text("{}")
    with pytest.raises(ValueError, match="worker differs"):
        verify_recorded_cohort(tmp_path, manifest, cohort)


def test_recorded_execution_pin_reads_one_snapshot_and_rejects_changed_bytes(
    tmp_path: Path, recorded_receipt: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, cohort = recorded_receipt
    execution = cohort.with_name("execution.json")
    tracked = {path: 0 for path in (execution, manifest, cohort)}
    approved = execution.read_bytes()
    pin = sha256(approved).hexdigest()
    expected = verify_recorded_cohort(tmp_path, manifest, cohort)
    original = Path.read_bytes

    def count_read(path: Path) -> bytes:
        if path in tracked:
            tracked[path] += 1
        return original(path)

    with monkeypatch.context() as scope:
        scope.setattr(Path, "read_bytes", count_read)
        assert verify_recorded_cohort(tmp_path, manifest, cohort, execution_sha256=pin) == expected
    assert set(tracked.values()) == {1}
    with pytest.raises(ValueError, match="revision differs from the current checkout"):
        verify_recorded_cohort(tmp_path, manifest, cohort, execution_sha256=pin, revision="9" * 40)
    execution.write_bytes(approved + b"\n")
    assert verify_recorded_cohort(tmp_path, manifest, cohort) == expected
    with pytest.raises(ValueError, match="differs from the supplied SHA-256"):
        verify_recorded_cohort(tmp_path, manifest, cohort, execution_sha256=pin)


def test_recorded_gate_binds_pin_to_exact_cli_route(
    tmp_path: Path,
    recorded_receipt: tuple[Path, Path],
    release_cli: dict[str, object],
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, cohort = recorded_receipt
    pin = sha256(cohort.with_name("execution.json").read_bytes()).hexdigest()
    option = ["--recorded-execution-sha256", pin]
    gates = tmp_path / "gates.json"
    gates.write_text('{"termination_boundaries": {}}')
    base = ["--mode", "release", "--manifest", str(gates)]
    recorded = [*base, "--recorded-cohort", str(tmp_path), str(cohort)]
    parse = cast("Callable[[Path, list[str]], Namespace]", release_cli["_parse"])
    run = cast("Callable[[Path, Namespace], int]", release_cli["_run_gate"])
    for invalid in (base, [*recorded, "--compare-sprint-recall", "Target-0", "previous.csv"]):
        with pytest.raises(SystemExit) as error:
            parse(tmp_path, [*invalid, *option])
        assert error.value.code == 2
        assert "requires --recorded-cohort" in capsys.readouterr().err
    assert parse(tmp_path, [*recorded, *option]).execution_pin == pin
    assert run(tmp_path, parse(tmp_path, [*recorded, option[0], "7" * 64])) == 1
    assert "differs from the supplied SHA-256" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("project_id", 3, "worker coordinate mismatch"),
        ("preset", "Target-0", "worker coordinate mismatch"),
        ("returncode", False, "worker return code"),
        ("returncode", 1, "worker status mismatch"),
    ],
)
def test_recorded_receipt_rejects_misattributed_worker(
    tmp_path: Path, recorded_receipt: tuple[Path, Path], field: str, value: object, reason: str
) -> None:
    manifest, cohort = recorded_receipt
    execution = cohort.with_name("execution.json")
    report = json.loads(execution.read_bytes())
    report["workers"][1][field] = value
    execution.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match=reason):
        verify_recorded_cohort(tmp_path, manifest, cohort)


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("workers", {}, "worker evidence must be an ordered array"),
        ("workers", [None, None], "Invalid recorded evidence object"),
        ("observed_statuses", {"OK": 2}, "status summary differs"),
        ("cohort_sha256", "other", "provenance or artifact hash mismatch"),
    ],
)
def test_recorded_receipt_rejects_bad_execution_inventory(
    tmp_path: Path, recorded_receipt: tuple[Path, Path], field: str, value: object, reason: str
) -> None:
    manifest, cohort = recorded_receipt
    execution = cohort.with_name("execution.json")
    report = json.loads(execution.read_bytes())
    report[field] = value
    execution.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match=reason):
        verify_recorded_cohort(tmp_path, manifest, cohort)


def test_recorded_receipt_requires_original_fixture_and_worker_artifacts(
    tmp_path: Path, recorded_receipt: tuple[Path, Path]
) -> None:
    manifest, cohort = recorded_receipt
    worker = cohort.parent / "workers/p4-Pure-LLM.json"
    worker.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid recorded worker object"):
        verify_recorded_cohort(tmp_path, manifest, cohort)
    worker.unlink()
    with pytest.raises(ValueError, match="Missing recorded worker artifacts"):
        verify_recorded_cohort(tmp_path, manifest, cohort)
    manifest.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="fixture provenance does not match"):
        verify_recorded_cohort(tmp_path, manifest, cohort)


def test_recorded_receipt_preserves_only_valid_worker_coordinates(
    tmp_path: Path, recorded_receipt: tuple[Path, Path]
) -> None:
    manifest, cohort = recorded_receipt
    content = cohort.read_bytes().replace(b"4,Pure-LLM", b"unknown,Pure-LLM")
    cohort.write_bytes(content)
    execution = cohort.with_name("execution.json")
    report = json.loads(execution.read_bytes())
    report["workers"][0]["project_id"] = "unknown"
    report["cohort_sha256"] = sha256(content).hexdigest()
    execution.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid recorded worker project or preset"):
        verify_recorded_cohort(tmp_path, manifest, cohort)


def test_sprint_requires_both_audits_on_the_committed_card(tmp_path: Path) -> None:
    tasks = [{"sprint": "Sprint-A", "task_id": "TASK-V21-01"}]
    record = {
        "task_id": "TASK-V21-01",
        "merge_commit_sha": "current",
        "wiring_audit_exit": 0,
        "telemetry_delta_verified": True,
    }
    assert audit_sprint_card_merges("Sprint-A", tasks, [record], {"current"})
    assert not audit_sprint_card_merges("Sprint-B", tasks, [record], {"current"})
    assert not audit_sprint_card_merges("Sprint-A", tasks, [record, record], {"current"})
    assert not audit_sprint_card_merges("Sprint-A", tasks, [record], {"previous"})
    missing_wiring = {**record, "wiring_audit_exit": False}
    assert not audit_sprint_card_merges("Sprint-A", tasks, [missing_wiring], {"current"})
    missing_telemetry = {**record, "telemetry_delta_verified": False}
    assert not audit_sprint_card_merges("Sprint-A", tasks, [missing_telemetry], {"current"})
    assert count_dirty_release_paths(tmp_path) == 0
    (tmp_path / "legacy").mkdir()
    (tmp_path / "legacy_archive").symlink_to("missing")
    assert count_dirty_release_paths(tmp_path) == 2


def test_real_call_refinement_census_preserves_contexts_and_non_call_sites(
    tmp_path: Path,
) -> None:
    file = tmp_path / "fixture.py"
    file.write_text(
        "def a(): return 11\ndef b(): return 23\ndef __getattr__(name): return None\n"
        "def _go():\n    selected = a if True else b\n    probe = selected()\n_go()\n",
        encoding="utf-8",
    )
    callees = set()

    def native(frame: FrameType, event: str, _argument: object) -> None:
        caller = frame.f_back
        if event == "call" and caller is not None and caller.f_code.co_name == "_go":
            callees.add(frame.f_code.co_name)

    previous = sys.getprofile()
    sys.setprofile(native)
    try:
        run_path(str(file))
    finally:
        sys.setprofile(previous)
    assert callees == {"a"}
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_backfill=False)
    nodes = tuple(
        stmt
        for sid in output.sym_index.scope_ids_in_project()
        for stmt in output.sym_index.get_scope_unit(sid).stmts
    )
    direct = next(
        stmt for stmt in nodes if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "selected"
    )
    other = next(stmt for stmt in nodes if isinstance(stmt, ir.IRJumpCond))
    claim = output.call_target_refinements.get(direct.stmt_id)
    assert claim is not None and claim.is_closed_exact() and claim.v_exact
    intern, solver = output.intern, output.pt_solver
    direct_desc = make_call_target_slot_desc(direct.stmt_id)
    direct_slot = intern.intern_slot(direct_desc)
    direct_open = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, direct.stmt_id))

    # Widen the scored input while retaining the real local result as a component control.
    solver.add_base_fact(direct_slot, ProductLatticeVal.from_open_port(direct_open))
    without_claims = replace(
        output, call_target_refinements=output.call_target_refinements.remove(direct.stmt_id)
    )
    unclaimed, total = collect_call_anchor_status(without_claims)
    assert collect_call_anchor_status(output) == (unclaimed - 1, total)
    contextual = intern.intern_slot(replace(direct_desc, version_tag=(1,)))
    solver.add_base_fact(contextual, ProductLatticeVal.from_exact_atom(NONE_ATOM_ID))
    assert collect_call_anchor_status(output) == (unclaimed, total)

    other_slot = intern.intern_slot(make_call_target_slot_desc(other.stmt_id))
    other_open = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, other.stmt_id))
    solver.add_base_fact(
        other_slot, claim.join(ProductLatticeVal.from_open_port(other_open), output.norm)
    )
    wrong_role = replace(
        output, call_target_refinements=output.call_target_refinements.put(other.stmt_id, claim)
    )
    assert collect_call_anchor_status(wrong_role) == collect_call_anchor_status(output)

    baseline = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    candidates = review_candidate_coordinates(
        CallGraphClient().extract_call_graph(baseline), [("fixture._go", "fixture.a")]
    )
    assert ("fixture._go", direct.span.start_line, "fixture.b") in candidates


@pytest.mark.parametrize("newer", [0.8, 0.6, 0.4])
def test_sprint_recall_compares_recorded_json_to_fresh_csv(tmp_path: Path, newer: float) -> None:
    previous = _write_sprint_recall_archive(tmp_path / "previous", 0.6, recorded=False)
    current = _write_sprint_recall_archive(tmp_path / "current", newer, recorded=True)
    _write_sprint_trace_inventory(tmp_path)
    result = collect_sprint_recall_evidence(tmp_path, current, ("Target-0", str(previous)), {4})
    assert result == {
        "sprint_current_macro_recall": newer,
        "sprint_previous_macro_recall": 0.6,
        "monotone_recall_or_precision_improvement_vs_prev_sprint": newer > 0.6,
    }


def test_sprint_truth_and_execution_are_each_read_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    previous = _write_sprint_recall_archive(tmp_path / "previous", 0.6, recorded=False)
    current = _write_sprint_recall_archive(tmp_path / "current", 0.8, recorded=True)
    _write_sprint_trace_inventory(tmp_path)
    truth = tmp_path / "benchmark/dypybench/trace_denominators.json"
    pin = sha256(truth.read_bytes()).hexdigest()
    args = (tmp_path, current, ("Target-0", str(previous)), {4})
    tracked = {
        path: 0 for path in (truth, *(p.with_name("execution.json") for p in (previous, current)))
    }
    original = Path.read_bytes

    def count_read(path: Path) -> bytes:
        if path in tracked:
            tracked[path] += 1
        return original(path)

    with monkeypatch.context() as scope:
        scope.setattr(Path, "read_bytes", count_read)
        metrics = collect_sprint_recall_evidence(*args, truth_sha256=pin)
    assert metrics["sprint_current_macro_recall"] == 0.8
    assert set(tracked.values()) == {1}
    truth.write_bytes(truth.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="differs from the supplied SHA-256"):
        collect_sprint_recall_evidence(*args, truth_sha256=pin)


@pytest.mark.parametrize(
    "changed", ["cohort", "worker", "profile", "returncode", "fixture", "manifest", "provider"]
)
def test_sprint_recall_rejects_inconsistent_recorded_evidence(tmp_path: Path, changed: str) -> None:
    previous = _write_sprint_recall_archive(tmp_path / "previous", 0.6, recorded=False)
    current = _write_sprint_recall_archive(tmp_path / "current", 0.8, recorded=True)
    _write_sprint_trace_inventory(tmp_path)
    execution = current.with_name("execution.json")
    if changed == "cohort":
        current.write_bytes(current.read_bytes().replace(b"0.8", b"0.9"))
        error = "cohort hash mismatch"
    elif changed == "worker":
        worker = current.parent / "workers/p4-Target-0.json"
        worker.write_bytes(worker.read_bytes().replace(b"0.8", b"0.9"))
        error = "row differs from its worker evidence"
    else:
        receipt = json.loads(execution.read_bytes())
        if changed == "profile":
            receipt["profile"]["workers"] = 7
            error = "different execution profiles"
        elif changed == "returncode":
            receipt["workers"][0]["returncode"] = 1
            error = "Incomplete successful sprint worker receipts"
        else:
            field, error = {
                "fixture": ("fixture_sha256", "archive fixture mismatch"),
                "manifest": ("dataset_manifest_sha256", "archive staged manifest mismatch"),
                "provider": ("provider", "Unknown sprint archive provider"),
            }[changed]
            receipt[field] = "a" * 64
        execution.write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(ValueError, match=error):
        collect_sprint_recall_evidence(tmp_path, current, ("Target-0", str(previous)), {4})


@pytest.mark.parametrize("newer", [0.7, 1.3])
def test_sprint_recall_requires_a_real_hit_count_before_aggregation(
    tmp_path: Path, newer: float
) -> None:
    previous = _write_sprint_recall_archive(tmp_path / "previous", 0.6, recorded=False)
    current = _write_sprint_recall_archive(tmp_path / "current", newer, recorded=True)
    _write_sprint_trace_inventory(tmp_path)
    with pytest.raises(ValueError, match=r"integer observed hit count|Invalid sprint recall"):
        collect_sprint_recall_evidence(tmp_path, current, ("Target-0", str(previous)), {4})


def test_sprint_recall_keeps_exact_tie_when_worker_float_means_differ(tmp_path: Path) -> None:
    previous_rows = ((1, 298, 15 / 298), (2, 372, 192 / 372), (5, 64, 13 / 64))
    current_rows = ((1, 298, 15 / 298), (2, 372, 6 / 372), (5, 64, 45 / 64))
    previous = _write_sprint_recall_archive(tmp_path / "previous", previous_rows, recorded=False)
    current = _write_sprint_recall_archive(tmp_path / "current", current_rows, recorded=True)
    denominators = {pid: size for pid, size, _ in current_rows}
    _write_sprint_trace_inventory(tmp_path, denominators)
    result = collect_sprint_recall_evidence(
        tmp_path, current, ("Target-0", str(previous)), denominators.keys()
    )
    assert result["sprint_current_macro_recall"] == result["sprint_previous_macro_recall"]
    assert result["monotone_recall_or_precision_improvement_vs_prev_sprint"] is False


def _write_sprint_trace_inventory(root: Path, denominators: dict[int, int] | None = None) -> None:
    path = root / "benchmark/dypybench/trace_denominators.json"
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            [
                {
                    "project_id": pid,
                    "project_name": "demo",
                    "in_project_distinct_edge_count": edges,
                    "runtime_type_observation_count": 3,
                }
                for pid, edges in (denominators or {4: 5}).items()
            ]
        ),
        encoding="utf-8",
    )


def _write_sprint_recall_archive(
    root: Path, measures: float | tuple[tuple[int, int, float], ...], *, recorded: bool
) -> Path:
    workers = root / "workers"
    workers.mkdir(parents=True)
    projects = ((4, 5, measures),) if isinstance(measures, float) else measures
    rows = [
        {
            "deployment_id": pid,
            "project_name": "demo",
            "preset": "Target-0",
            "status": "OK",
            "observed_in_project_edges": edges,
            "runtime_type_observations": 3,
            "cg_recall": recall,
            "precision_sample": None,
        }
        for pid, edges, recall in projects
    ]
    cohort = root / "cohort.csv"
    with cohort.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    receipt: dict[str, object] = {
        "profile": {
            "workers": 8,
            "wall_limit_seconds": 240,
            "address_space_bytes_per_worker": 2 << 30,
            "max_refinement_queries": 200,
        },
        "workers": [
            {"project_id": pid, "preset": "Target-0", "returncode": 0} for pid, _, _ in projects
        ],
    }
    if recorded:
        fixture = root.parent / "benchmark/fixtures/dypybench_recorded_llm_v2.json"
        fixture.parent.mkdir(parents=True, exist_ok=True)
        enrollment = sha256(b"frozen sprint fixture source").hexdigest()
        fixture.write_text(
            json.dumps({"provenance": {"staged_manifest_sha256": enrollment}}), encoding="utf-8"
        )
        receipt.update(
            provider="recorded-v2",
            cohort_sha256=sha256(cohort.read_bytes()).hexdigest(),
            dataset_manifest_sha256=enrollment,
            fixture_sha256=sha256(fixture.read_bytes()).hexdigest(),
        )
    for row in rows:
        stem = workers / f"p{row['deployment_id']}-Target-0"
        if recorded:
            stem.with_suffix(".json").write_text(json.dumps(row), encoding="utf-8")
        else:
            with stem.with_suffix(".csv").open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(row))
                writer.writeheader()
                writer.writerow(row)
    (root / "execution.json").write_text(json.dumps(receipt), encoding="utf-8")
    return cohort


@pytest.mark.parametrize("content", ['a,b\n"a",1,2\n', "a,b\n1\n", 'a\n"unterminated'])
def test_read_gate_csv_rejects_ambiguous_rows(tmp_path: Path, content: str) -> None:
    path = tmp_path / "receipt.csv"
    assert read_gate_csv(path) == []
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid evidence CSV"):
        read_gate_csv(path)


@pytest.fixture
def manifest() -> dict[str, dict[str, object]]:
    return {
        "level_2_sprint": {
            "all_sprint_cards_dual_audit_merged": True,
            "full_pytest_suite_pass": True,
            "sprint_subsystem_activation_counters_strictly_positive": True,
            "closed_fn_bugs_exact": 0,
            "max_project_wall_sec": 240.0,
            "max_project_rss_mib": 2048.0,
            "monotone_recall_or_precision_improvement_vs_prev_sprint": True,
        },
        "level_3_global_release": {
            "dypybench_valid_py3_files_total": 4178,
            "dypybench_frontend_module_load_rate_exact": 1.0,
            "dypybench_module_wide_syntax_drops_exact": 0,
            "dypybench_pass_projects_count": 44,
            "dypybench_in_project_truth_edges_denominator": 12583,
            "dypybench_total_preset_runs": 352,
            "dypybench_trusted_preset_runs": 308,
            "closed_fn_bugs_across_all_trusted_runs_exact": 0,
            "pycg_shared_projects_count": 26,
            "pycg_shared_truth_edges_denominator": 4998,
            "pycg26_target_full_min_macro_recall": 0.4705,
            "pycg26_target_full_min_micro_recall": 0.3764,
            "dypy44_target_full_min_macro_recall": 0.48,
            "pilot_schedule_p4_truth_type_pairs": 380,
            "pilot_schedule_min_call_recall": 0.55,
            "pilot_schedule_min_type_recall": 0.45,
            "pilot_pickledb_p48_truth_type_pairs": 132,
            "pilot_pickledb_min_call_recall": 0.55,
            "pilot_pickledb_min_type_recall": 0.55,
            "config_truth_verified_options_exact": 33,
            "static_self_audit_violations_exact": 0,
            "dirty_root_legacy_files_exact": 0,
            "ablation_strict_inequalities": [
                "OpenPortRatio(Target-1B) <= 0.90 * OpenPortRatio(Target-0)",
                "MacroRecall(Target-1B) >= MacroRecall(Target-0)",
                "Activation(Target-2A.open_seed_accepted) > 0",
                "Activation(Target-2B.inductive_gate_accepted) > 0",
                "Activation(Target-2C.galois_partitions_applied) > 0",
                "MacroRecall(Target-Full) > MacroRecall(Target-0)",
                "PrecisionScore(Target-Full) > PrecisionScore(Target-0)",
                "MacroRecall(Pure-LLM) > 0.0",
            ],
        },
    }


@pytest.fixture
def complete(manifest: dict[str, dict[str, object]]) -> ExitGateEvidence:
    measured = {
        key: value
        for section in manifest.values()
        for key, value in section.items()
        if isinstance(value, (bool, int, float))
    }
    measured.update(median_wall_sec=4.99, p95_wall_sec=59.99, same_budget_pure_llm=True)
    presets = {
        "Target-0": PresetEvidence(macro_recall=0.40, open_port_ratio=0.9, precision_score=0.7),
        "Target-1B": PresetEvidence(macro_recall=0.40, open_port_ratio=0.81),
        "Target-2A": PresetEvidence(open_seed_accepted=1),
        "Target-2B": PresetEvidence(inductive_gate_accepted=1),
        "Target-2C": PresetEvidence(galois_partitions_applied=1),
        "Target-Full": PresetEvidence(macro_recall=0.48, precision_score=0.71),
        "Pure-LLM": PresetEvidence(macro_recall=0.1),
    }
    return ExitGateEvidence(measured, presets)


def test_complete_independent_release_and_sprint_evidence_passes(
    manifest: dict[str, dict[str, object]], complete: ExitGateEvidence
) -> None:
    assert evaluate_exit_gates("release", manifest, complete).passed
    assert evaluate_exit_gates("sprint", manifest, complete).passed


def test_historical_flat_recall_and_frontend_drop_are_both_blocked(
    manifest: dict[str, dict[str, object]], complete: ExitGateEvidence
) -> None:
    observed = dict(complete.metrics)
    observed.update(
        pycg26_target_full_min_macro_recall=0.1526,
        pycg26_target_full_min_micro_recall=0.1526,
        dypy44_target_full_min_macro_recall=0.1526,
        dypybench_frontend_module_load_rate_exact=(4178 - 1066) / 4178,
        dypybench_module_wide_syntax_drops_exact=1066,
    )
    flat = PresetEvidence(macro_recall=0.1526, open_port_ratio=0.9, precision_score=0.2)
    evidence = ExitGateEvidence(
        observed, {**complete.presets, "Target-0": flat, "Target-1B": flat, "Target-Full": flat}
    )
    verdict = evaluate_exit_gates("release", manifest, evidence)
    assert not verdict.passed
    assert {"RECALL_BELOW_PYCG_BASELINE", "ZERO_ABLATION_GRADIENT", "FRONTEND_DROP_NONZERO"} <= {
        item.code for item in verdict.blockers
    }


def test_zero_open_baseline_cannot_demonstrate_a_relative_reduction(
    manifest: dict[str, dict[str, object]], complete: ExitGateEvidence
) -> None:
    presets = dict(complete.presets)
    for name in ("Target-0", "Target-1B"):
        presets[name] = replace(presets[name], open_port_ratio=0.0)
    observed = ExitGateEvidence(complete.metrics, presets)
    verdict = evaluate_exit_gates("release", manifest, observed)
    assert not verdict.passed
    assert any(item.requirement.startswith("OpenPortRatio(") for item in verdict.blockers)


@pytest.mark.parametrize(
    ("metric", "value", "code"),
    [
        ("median_wall_sec", 5.0, "MEDIAN_WALL_TIME_EXCEEDED"),
        ("p95_wall_sec", 60.0, "P95_WALL_TIME_EXCEEDED"),
        ("max_project_wall_sec", 240.00001, "WALL_TIME_EXCEEDED"),
        ("max_project_rss_mib", 2048.00001, "MEMORY_EXCEEDED"),
        ("closed_fn_bugs_across_all_trusted_runs_exact", 1, "CLOSED_FALSE_NEGATIVE"),
        ("dypybench_total_preset_runs", 351, "FULL_COHORT_INCOMPLETE"),
        ("same_budget_pure_llm", False, "LLM_BUDGET_MISMATCH"),
        ("full_pytest_suite_pass", False, "FULL_SUITE_FAILED"),
        ("pycg26_target_full_min_macro_recall", 1.2, "EVIDENCE_INVALID"),
        ("config_truth_verified_options_exact", True, "EVIDENCE_MISSING"),
        ("pilot_schedule_min_type_recall", float("nan"), "EVIDENCE_MISSING"),
    ],
)
def test_release_boundaries_cannot_be_rounded_or_bypassed(
    manifest: dict[str, dict[str, object]],
    complete: ExitGateEvidence,
    metric: str,
    value: Metric,
    code: str,
) -> None:
    evidence = replace(complete, metrics={**complete.metrics, metric: value})
    (blocker,) = evaluate_exit_gates("release", manifest, evidence).blockers
    assert blocker.code == code and blocker.requirement == metric


def test_empty_manifest_and_missing_preset_never_pass(
    manifest: dict[str, dict[str, object]], complete: ExitGateEvidence
) -> None:
    for mode in ("release", "sprint"):
        assert not evaluate_exit_gates(mode, {}, complete).passed
    assert not evaluate_exit_gates("release", manifest, ExitGateEvidence({})).passed
    manifest["level_3_global_release"]["ablation_strict_inequalities"] = []
    verdict = evaluate_exit_gates("release", manifest, complete)
    assert "MANIFEST_REQUIREMENT_MISSING" in {blocker.code for blocker in verdict.blockers}


@pytest.mark.parametrize(
    ("bucket", "signals"),
    [
        (Bucket.F1, (Signal.FRONTEND_RESIDUAL,)),
        (Bucket.F1, (Signal.ZERO_REACHABLE_CONTEXTS,)),
        (Bucket.F2, (Signal.OOP_SITE, Signal.RECEIVER_BOTTOM)),
        (Bucket.F2, (Signal.OOP_SITE, Signal.INHERITED_MEMBER_BOTTOM)),
        (Bucket.F3, (Signal.ARGUMENT_OR_WRAPPER,)),
        (Bucket.F4, (Signal.CONTAINER_OR_PROTOCOL,)),
        (Bucket.F5, (Signal.CROSS_MODULE, Signal.IMPORT_OR_REFLECTION)),
        (Bucket.F7, (Signal.OPEN_GLOBAL_SLOT, Signal.QUERY_SKIPPED)),
        (Bucket.F7, (Signal.OPEN_GLOBAL_SLOT, Signal.SLICE_TRUNCATED)),
        (Bucket.F7, (Signal.OPEN_GLOBAL_SLOT, Signal.MODULE_UNSEALED)),
        (Bucket.F7, (Signal.OPEN_GLOBAL_SLOT, Signal.MODE_B_BLOCKED)),
        (Bucket.F7, (Signal.OPEN_GLOBAL_SLOT, Signal.CERTIFICATE_REJECTED)),
    ],
)
def test_taxonomy_classifies_each_proved_root_cause(
    bucket: Bucket, signals: tuple[Signal, ...]
) -> None:
    pair = "fixture:caller", "fixture:target"
    report = classify_project_gaps([pair], [], edge_evidence={pair: frozenset(signals)})
    (gap,) = report.gaps
    assert (gap.kind, gap.bucket) == (GapKind.MISSING, bucket)
    assert report.unclassified_missing == 0
    row = next(row for row in report.counts if row.bucket is bucket)
    assert (row.missing, row.percent_of_missing, row.candidates) == (1, 100.0, 0)


@pytest.mark.parametrize(
    ("signals", "width", "bucket"),
    [
        ((), 6, Bucket.F6),
        ((Signal.UNRELATED_SUMMARY_TYPES,), 2, Bucket.F6),
        ((), 5, None),
        ((Signal.OPEN_GLOBAL_SLOT, Signal.QUERY_SKIPPED), 6, Bucket.F6),
        ((Signal.ARGUMENT_OR_WRAPPER, Signal.UNRELATED_SUMMARY_TYPES), 6, Bucket.F3),
    ],
)
def test_polymorphic_candidates_use_actual_statement_width_and_precedence(
    signals: tuple[Signal, ...], width: int, bucket: Bucket | None
) -> None:
    callees = tuple(f"fixture.Target{i}" for i in range(width))
    site = CallSite("fixture.run", 5, 12, callees)
    wanted = "fixture.run", callees[-1]
    report = classify_project_gaps(
        [("fixture.run", callee) for callee in callees[:-1]],
        [],
        call_sites=(site, replace(site, callees=(*callees, "fixture:Target0"))),
        edge_evidence={wanted: frozenset(signals)},
    )
    (gap,) = report.gaps
    assert (gap.kind, gap.bucket) == (GapKind.CANDIDATE, bucket)
    assert (gap.line, gap.statement_id, gap.candidate_count) == (5, 12, width)


@pytest.mark.parametrize(
    "flags",
    [
        (),
        (Signal.OOP_SITE,),
        (Signal.RECEIVER_BOTTOM,),
        (Signal.CROSS_MODULE,),
        (Signal.IMPORT_OR_REFLECTION,),
        (Signal.UNRELATED_SUMMARY_TYPES,),
        (Signal.OPEN_GLOBAL_SLOT,),
        (Signal.QUERY_SKIPPED,),
    ],
)
def test_missing_corroboration_remains_unclassified(flags: tuple[Signal, ...]) -> None:
    pair = "m.call", "pkg.Target"
    report = classify_project_gaps([pair], [], edge_evidence={pair: frozenset(flags)})
    assert report.gaps[0].bucket is None
    assert report.unclassified_missing == 1
    assert sum(row.percent_of_missing for row in report.counts) == 0.0


def test_receipt_difference_requires_normalized_observed_project_pairs() -> None:
    observed = [
        ("fixture:<module>", "fixture:Missing"),
        ("fixture", "fixture.Missing"),
        ("fixture", "pkg.Existing"),
    ]
    predicted = [("fixture", "pkg:Existing"), ("external", "external.Call")]
    hits = [("fixture.<module>", "fixture.Missing"), ("outside", "fake.Target")]
    first = classify_project_gaps(
        observed,
        predicted,
        pycg_observed_hits=hits,
        residual_callers=("fixture:<module>",),
        edge_evidence={("fixture", "fixture:Missing"): frozenset(Signal)},
    )
    second = classify_project_gaps(
        reversed(observed),
        reversed(predicted),
        pycg_observed_hits=reversed(hits),
        residual_callers=("fixture",),
        edge_evidence={("fixture", "fixture.Missing"): frozenset(Signal)},
    )
    assert first == second
    assert (first.observed_pairs, first.matched_observed_pairs) == (2, 1)
    assert first.pycg_only_observed == (("fixture", "fixture.Missing"),)
    assert first.gaps[0].bucket is Bucket.F1


def test_same_source_line_does_not_merge_distinct_statements() -> None:
    report = classify_project_gaps(
        [("fixture.run", "fixture.First")],
        [],
        call_sites=(
            CallSite("fixture.run", 5, 12, ("fixture.First",)),
            CallSite("fixture.run", 5, 13, ("fixture.Second",)),
        ),
    )
    assert report.gaps == ()
    assert report.matched_observed_pairs == 1


def _diagnostics_args(data: Path, snapshot: Path, output: Path, **optional: Path) -> list[str]:
    results = data / "results"
    arguments = {
        "cohort_manifest": data / "pass_cohort.json",
        "pythonstan_results": snapshot,
        "pycg_receipts": results / "external_baselines/pycg_cohort.csv",
        "pilot_truth": results / "runtime_type_pilot_truth.json",
        "out_report": output,
        **optional,
    }
    command = [str(data.parents[1] / "scripts/diagnose_empirical_gaps.py")]
    for key, path in arguments.items():
        command.extend((f"--{key.replace('_', '-')}", str(path)))
    return command


def test_diagnostics_cli_preserves_locked_archives_and_reports_unavailable_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data = Path(__file__).resolve().parents[3] / "benchmark/dypybench"
    results = data / "results"
    output, ranking = tmp_path / "gaps.json", tmp_path / "ranking.md"
    argv = _diagnostics_args(
        data,
        results / "cohort.csv",
        output,
        pilot_static=results / "runtime_type_pilot_static_target0.json",
        out_markdown=ranking,
    )
    monkeypatch.setattr(sys, "argv", argv)
    assert diagnose_gaps() == 0
    report = json.loads(output.read_bytes())
    assert report["locked_denominators"] == {
        "projects": 44,
        "call_pairs": 12583,
        "pycg_projects": 26,
        "pycg_call_pairs": 4998,
    }
    assert report["projects_with_edge_detail"] == report["pycg_projects_with_edge_detail"] == 0
    assert all(row["attribution"] is None for row in report["projects"])
    assert len(report["pycg_failure_resilience"]) == 18
    assert [row["observed_type_pairs"] for row in report["type_pilots"]] == [380, 132]
    assert "0 of 44" in ranking.read_text()
    assert report["pycg_failure_resilience"][0]["metrics"]["worklist_steps"] is None

    bad = json.loads((results / "runtime_type_pilot_truth.json").read_bytes())
    bad["projects"][0]["observed_types"].pop()
    drifted = tmp_path / "drifted-truth.json"
    drifted.write_text(json.dumps(bad), encoding="utf-8")
    argv[argv.index("--pilot-truth") + 1] = str(drifted)
    monkeypatch.setattr(sys, "argv", argv)
    assert diagnose_gaps() == 1
    assert "denominator differs" in capsys.readouterr().err


def test_real_session_evidence_retains_file_residual_and_rejects_same_line_ambiguity(
    tmp_path: Path,
) -> None:
    sample = tmp_path / "sample.py"
    sample.write_text(
        dedent("""
            def first(): return 1
            def second(): return 2
            def single():
                chosen = first
                if unknown:
                    chosen = second
                return chosen()
            def ambiguous():
                first(); second()
            def residual():
                try:
                    first()
                except* ValueError:
                    pass
            observed = single()
            ambiguous()
        """),
        encoding="utf-8",
    )
    session = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    edges = CallGraphClient().extract_call_graph(session)
    callers, sites = collect_session_gap_evidence(session, edges)
    (residual,) = session.syntax_residuals
    assert residual.file_path == str(sample)
    assert residual.scope_qualname == "sample.residual"
    assert residual.node_type == "TryStar"
    assert "sample.single" in callers
    (single,) = (site for site in sites if site.caller == "sample.single")
    assert set(single.callees) == {"sample.first", "sample.second"}
    assert all(site.caller != "sample.ambiguous" for site in sites)


def test_detail_cli_localizes_only_proved_observed_pycg_misses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = Path(__file__).resolve().parents[3] / "benchmark/dypybench"
    archive = data / "results/external_baselines"
    observed = json.loads((archive / "pycg_p48/matched_observed_pairs.json").read_bytes())
    caller, callee = observed[-1]
    evidence = {"caller": caller, "callee": callee, "signals": [Signal.ARGUMENT_OR_WRAPPER]}
    row = {
        "project_id": 48,
        "project_name": "pickledb",
        "status": "OK",
        "observed_edges": observed,
        "static_edges": observed[:-1],
        "edge_evidence": [evidence],
        "call_sites": [{"caller": caller, "line": 12, "statement_id": 5, "callees": []}],
        "observed_sites": [[caller, callee, "example.py", 12], [*observed[0], "example.py", 3]],
    }
    detail = tmp_path / "detail.json"
    detail.write_text(json.dumps({"preset": "Target-0", "projects": [row]}), encoding="utf-8")
    baselines = tmp_path / "types.json"
    types = json.loads((archive / "poto_p48/poto_plus.json").read_bytes())["types"]
    baselines.write_text(json.dumps({"projects": [{"project_id": 48, "PoTo+": types}]}))
    output, markdown = tmp_path / "gaps.json", tmp_path / "gaps.md"
    argv = _diagnostics_args(
        data,
        detail,
        output,
        pycg_archive=archive / "raw_run_receipts.tar.gz",
        type_baselines=baselines,
        out_markdown=markdown,
    )
    monkeypatch.setattr(sys, "argv", argv)
    assert diagnose_gaps() == 0
    report = json.loads(output.read_bytes())
    assert report["projects_with_edge_detail"] == report["pycg_projects_with_edge_detail"] == 1
    assert report["pycg_pairs_with_edge_detail"] == 43
    project = next(p for p in report["projects"] if p["project_id"] == 48)
    assert project["pycg_only_source_locations"] == [
        {"caller": caller, "callee": callee, "file": "example.py", "line": 12}
    ]
    assert project["attribution"]["pycg_only_observed"] == [[caller, callee]]
    assert "| Bucket-F3 | 1 | 0 |" in markdown.read_text()
    assert report["type_pilots"][1]["comparisons"]["PoTo+"]

    monkeypatch.setattr(sys, "argv", [*argv, "--preset", "Target-1B"])
    assert diagnose_gaps() == 1

    monkeypatch.setattr(sys, "argv", argv)
    invalid = [
        [{**row, "status": "UNKNOWN"}],
        [{**row, "project_name": "spoofed"}],
        [{**row, "observed_edges": []}],
        [{**row, "observed_edges": [[1, callee]]}],
        [{**row, "observed_sites": [[caller, callee, "example.py", 0]]}],
        [{**row, "call_sites": [{"caller": caller, "line": 0, "statement_id": 5, "callees": []}]}],
        [{**row, "project_id": True}],
        [{**row, "edge_evidence": "unvalidated"}],
        [row, row],
        ["unvalidated"],
        [{**row, "project_id": 999}],
    ]
    for records in invalid:
        detail.write_text(json.dumps({"preset": "Target-0", "projects": records}), encoding="utf-8")
        assert diagnose_gaps() == 1, records
