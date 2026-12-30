"""Run the evaluation presets, baseline adapters, and blinded review output."""

from __future__ import annotations

import csv
import json
import random
from pathlib import Path
from typing import cast

import pytest

from pythonstan.clients_and_eval.call_graph_client import NormalizedCallEdge
from pythonstan.clients_and_eval.config import AblationPreset, build_preset_config
from pythonstan.clients_and_eval.dynamic_truth_tracer import DynamicTraceBundle, DynamicTruthTracer
from pythonstan.clients_and_eval.dypybench_runner import (
    DyPyBenchBatchRunner,
    adapt_external_baseline_output,
    export_manual_precision_sample_cards,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from pythonstan.untrusted_llm.budget_and_cache import DeterministicMockLLMClient


def _project(root: Path) -> None:
    (root / "helper.py").write_text("def identity(arg):\n    return arg\n", encoding="utf-8")
    (root / "app.py").write_text(
        """\
from helper import identity

def execute():
    local = 1
    return identity(local)

execute()

class Hooks(type):
    pass

class Configured(metaclass=Hooks):
    @property
    def field(self):
        return 1

def items():
    yield 'font'

def fields(values):
    result = {}
    for key in ('font', 'fill', 'size'):
        result[key] = getattr(values, key)
    return result
""",
        encoding="utf-8",
    )
    (root / "config.json").write_text('{"BACKEND_CLS":"app:Configured"}', encoding="utf-8")
    (root / "broken.py").write_text("def broken(\n", encoding="utf-8")


def test_eight_presets_export_stable_metrics_with_real_observations(tmp_path: Path) -> None:
    """Observe sample calls in a separate process and run the eight presets."""
    _project(tmp_path)
    dynamic = DynamicTruthTracer().collect_in_isolated_subprocess(str(tmp_path), ("app.py",))
    assert dynamic.observed_types["app", "execute", "local"] == {"builtins.int"}
    assert ("app.execute", "helper.identity") in dynamic.observed_edges
    model = DeterministicMockLLMClient.from_fixture_file(
        Path("tests/fixtures/mock_llm_responses.json")
    )
    runner = DyPyBenchBatchRunner(max_refinement_queries=4)
    rows = [
        runner.run_single_project(str(tmp_path), build_preset_config(preset), model, dynamic)
        for preset in AblationPreset
    ]
    assert [row.preset for row in rows] == [preset.value for preset in AblationPreset]
    assert all(row.status == "OK" and row.loc > 20 and row.peak_rss_mb > 0 for row in rows)
    assert all(0.0 <= row.cg_recall <= 1.0 and 0.0 <= row.type_recall <= 1.0 for row in rows)
    by_preset = {row.preset: row for row in rows}
    assert all(r.closed_fn_bugs == 0 for p, r in by_preset.items() if p not in ("Pure-LLM", "Ungated-Slice-LLM"))
    assert by_preset["Target-0"].stage1_sec > 0 and by_preset["Target-1A"].stage1_sec == 0
    assert by_preset["Pure-LLM"].stage3_llm_sec > 0 and by_preset["Pure-LLM"].llm_tokens_used > 0
    report = tmp_path / "matrix.csv"
    runner.export_csv_report(rows, str(report))
    with report.open(newline="", encoding="utf-8") as csvfile:
        result = list(csv.DictReader(csvfile))
    assert len(result) == len(AblationPreset)
    assert any(r["preset"] == "Pure-LLM" and r["status"] == "OK" for r in result)


@pytest.mark.parametrize(
    "error, status", [(TimeoutError, "TIMEOUT"), (MemoryError, "OOM"), (OSError, "INCOMPATIBLE")]
)
def test_failed_analysis_has_explicit_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: type[Exception],
    status: str,
) -> None:
    """Capture recoverable execution failures as statuses rather than recall."""
    (tmp_path / "x.py").write_text("pass\n", encoding="utf-8")

    def fail(self: DemandDrivenOrchestrator, *args: object, **kwargs: object) -> None:
        raise error("fixture failure")

    monkeypatch.setattr(DemandDrivenOrchestrator, "run_project", fail)
    result = DyPyBenchBatchRunner().run_single_project(
        str(tmp_path),
        build_preset_config(AblationPreset.TARGET_0_GLOBAL_BASE),
        DeterministicMockLLMClient({}),
    )
    assert result.status == status and result.cg_recall == result.type_recall == 0


def test_empty_or_syntax_only_project_is_incompatible(tmp_path: Path) -> None:
    """An unavailable analysis does not receive a successful empty score."""
    model = DeterministicMockLLMClient({})
    runner = DyPyBenchBatchRunner()
    baseline = build_preset_config(AblationPreset.TARGET_0_GLOBAL_BASE)
    assert runner.run_single_project(str(tmp_path), baseline, model).status == "INCOMPATIBLE"
    (tmp_path / "broken.py").write_text("def invalid(\n", encoding="utf-8")
    for preset in (AblationPreset.TARGET_0_GLOBAL_BASE, AblationPreset.PURE_LLM_BASELINE):
        assert (
            runner.run_single_project(str(tmp_path), build_preset_config(preset), model).status
            == "INCOMPATIBLE"
        )
    with pytest.raises(ValueError, match="nonnegative"):
        DyPyBenchBatchRunner(-1)


def _file(root: Path, name: str, data: object) -> str:
    path = root / f"{name}.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def test_normalizes_supported_external_formats(tmp_path: Path) -> None:
    """Adapt classic adjacency, a structured type export, and REST predictions."""
    pycg_path = _file(tmp_path, "pycg", {"pkg.f": ["pkg.g", None], "pkg.g": []})
    assert adapt_external_baseline_output("pycg", pycg_path) == (
        (),
        frozenset({NormalizedCallEdge("pkg", "pkg.f", 0, "pkg.g", "Exact")}),
    )
    call = {"caller_scope": "pkg.f", "callee_qualname": "pkg:g", "callsite_line": 11}
    record = {
        "module": "pkg",
        "lexical_scope": "f",
        "var_location": "x",
        "inferred_types": ["builtins.int", 5],
    }
    export = _file(
        tmp_path,
        "export",
        {"types": [record, {}], "edges": [call, {}, dict(call, callsite_line=-1)]},
    )
    for tool in ("poto_plus", "potocg"):
        rows, edges = adapt_external_baseline_output(tool, export)
        assert len(rows) == len(edges) == 1
        assert rows[0].inferred_types == ("builtins.int",)
        assert next(iter(edges)).callsite_line == 11
    type4py = _file(
        tmp_path,
        "type4py",
        {
            "module": "pkg",
            "response": {
                "classes": [
                    {
                        "q_name": "pkg.C",
                        "variables_p": {"member": [["str", 0.8]]},
                        "funcs": [
                            {
                                "q_name": "pkg.C.f",
                                "params_p": {"x": [["int", 0.9], ["int", 0.8]]},
                                "ret_type_p": [["str", 0.9]],
                                "variables_p": {"none": []},
                            },
                            {},
                        ],
                    },
                ]
            },
        },
    )
    records, edges = adapt_external_baseline_output("type4py", type4py)
    assert not edges
    assert {(row.lexical_scope, row.var_location) for row in records} == {
        ("C", "member"),
        ("C.f", "x"),
        ("C.f", "<return>"),
    }
    with pytest.raises(ValueError, match="Unknown external baseline"):
        adapt_external_baseline_output(cast("str", "other"), pycg_path)


def test_sample_cards_are_seeded_local_and_polymorphic() -> None:
    """Review only unobserved candidate targets with a pair of reviewer fields."""
    truth = DynamicTraceBundle("pkg", frozenset({("pkg.f", "pkg.seen")}), {}, 0, False)
    edges = frozenset(
        {
            NormalizedCallEdge("pkg", "pkg.f", 7, "pkg:seen", "Exact"),
            NormalizedCallEdge("pkg", "pkg.f", 7, "pkg:blind", "HeuristicSeed"),
            NormalizedCallEdge("pkg", "pkg.f", 7, "pkg:other", "Exact"),
            NormalizedCallEdge("pkg", "pkg.f", 8, "pkg:monomorphic", "Exact"),
        }
    )
    prior = random.getstate()
    first = export_manual_precision_sample_cards(edges, truth, 10, 19)
    assert first == export_manual_precision_sample_cards(edges, truth, 10, 19)
    assert random.getstate() == prior
    assert "pkg.blind" in first and "pkg.other" in first and "Reviewer B" in first
    assert (
        "pkg.seen" not in first and "pkg.monomorphic" not in first and "HeuristicSeed" not in first
    )
    assert "pkg.blind" not in export_manual_precision_sample_cards(edges, truth, -1)
