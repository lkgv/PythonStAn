"""Unit and integration tests for PEP-484 masked type evaluation (RQ1) and adversarial lattice soundness (RQ4)."""

from __future__ import annotations

from pathlib import Path

from pythonstan.clients_and_eval.adversarial_soundness_eval import (
    build_adversarial_override_suite,
    run_lattice_soundness_comparison,
)
from pythonstan.clients_and_eval.masked_type_evaluator import (
    MaskedAnnotationBenchmark,
    evaluate_masked_type_predictions,
    extract_and_mask_pep484_annotations,
    write_masked_project_tree,
)
from pythonstan.clients_and_eval.type_inference_client import (
    NormalizedTypeRecord,
    TypeInferenceClient,
)
from pythonstan.frontend.ast_loader import discover_project_py_files, load_python_ast
from pythonstan.frontend.clue_extractor import extract_ast_type_clues
from pythonstan.frontend.symbol_index import module_qualname_from_path
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from pythonstan.untrusted_llm.budget_and_cache import DeterministicMockLLMClient


def _load_project_files(root: Path):
    return tuple(
        load_python_ast(path, module_qualname_from_path(str(root), path))
        for path in discover_project_py_files(str(root))
    )


def test_extract_and_mask_pep484_harvests_types_and_enforces_zero_leakage(tmp_path: Path) -> None:
    """Harvest normalized PEP-484 annotations from non-test modules and erase every AST type hint."""
    pkg = tmp_path / "pkg"
    tests_dir = tmp_path / "tests"
    pkg.mkdir()
    tests_dir.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "models.py").write_text(
        "class Item:\n"
        "    title: str\n"
        "    def __init__(self, title: str, tags: list[str] | None = None) -> None:\n"
        "        self.title = title\n"
        "        self.tags: list[str] = tags if tags is not None else ['default']\n",
        encoding="utf-8",
    )
    (pkg / "service.py").write_text(
        "from __future__ import annotations\n"
        "import typing as t\n"
        "from collections.abc import Iterable, Iterator, Mapping, Sequence\n"
        "from .models import Item\n"
        "if t.TYPE_CHECKING:\n"
        "    GhostOnly: int = 0\n"
        "T = t.TypeVar('T')\n"
        "GLOBAL_PORT: t.Final[int] = 8080\n"
        "UNCONSTRAINED: t.Any = 'ignored'\n"
        "class EmptySchema:\n"
        "    only_decl: dict[str, int]\n"
        "class Worker:\n"
        "    retries: int = 3\n"
        "    def process(\n"
        "        self,\n"
        "        item: 'Item',\n"
        "        extra: t.Optional[Sequence[str]],\n"
        "        meta: Mapping[str, int],\n"
        "        cb: t.Callable[[int], bool],\n"
        "        ignored: T,\n"
        "        opt_any: t.Optional[t.Any] = None,\n"
        "        *args: int,\n"
        "        **kwargs: str,\n"
        "    ) -> int | str:\n"
        "        count: int = self.retries\n"
        "        return count\n"
        "def stream_items(src: Iterable[Item]) -> Iterator[Item]:\n"
        "    for elem in src:\n"
        "        yield elem\n",
        encoding="utf-8",
    )
    (tests_dir / "test_service.py").write_text(
        "def test_smoke(flag: bool) -> None:\n    assert flag\n",
        encoding="utf-8",
    )
    (tmp_path / "conftest.py").write_text(
        "FIXTURE_SEED: int = 7\n",
        encoding="utf-8",
    )

    loaded = _load_project_files(tmp_path)
    benchmark = extract_and_mask_pep484_annotations(loaded)

    assert benchmark.total_annotations == len(benchmark.ground_truth)
    assert benchmark.total_annotations >= 15

    truth = benchmark.ground_truth
    assert truth[("pkg.models", "Item", "title")] == frozenset({"builtins.str"})
    assert truth[("pkg.models", "Item.__init__", "title")] == frozenset({"builtins.str"})
    assert truth[("pkg.models", "Item.__init__", "tags")] == frozenset({"builtins.list", "NoneType"})
    assert truth[("pkg.models", "Item.__init__", "<return>")] == frozenset({"NoneType"})
    assert truth[("pkg.models", "Item.__init__", "self.tags")] == frozenset({"builtins.list"})

    assert truth[("pkg.service", "<module>", "GLOBAL_PORT")] == frozenset({"builtins.int"})
    assert ("pkg.service", "<module>", "UNCONSTRAINED") not in truth
    assert ("pkg.service", "<module>", "GhostOnly") not in truth
    assert truth[("pkg.service", "EmptySchema", "only_decl")] == frozenset({"builtins.dict"})
    assert truth[("pkg.service", "Worker", "retries")] == frozenset({"builtins.int"})
    assert truth[("pkg.service", "Worker.process", "item")] == frozenset({"pkg.models.Item"})
    assert truth[("pkg.service", "Worker.process", "extra")] == frozenset({"builtins.list", "NoneType"})
    assert truth[("pkg.service", "Worker.process", "meta")] == frozenset({"builtins.dict"})
    assert truth[("pkg.service", "Worker.process", "cb")] == frozenset({"typing.Callable"})
    assert ("pkg.service", "Worker.process", "self") not in truth
    assert ("pkg.service", "Worker.process", "ignored") not in truth
    assert ("pkg.service", "Worker.process", "opt_any") not in truth
    assert truth[("pkg.service", "Worker.process", "args")] == frozenset({"builtins.tuple"})
    assert truth[("pkg.service", "Worker.process", "kwargs")] == frozenset({"builtins.dict"})
    assert truth[("pkg.service", "Worker.process", "count")] == frozenset({"builtins.int"})
    assert truth[("pkg.service", "Worker.process", "<return>")] == frozenset({"builtins.int", "builtins.str"})
    assert truth[("pkg.service", "stream_items", "src")] == frozenset({"collections.abc.Iterable"})
    assert truth[("pkg.service", "stream_items", "<return>")] == frozenset({"collections.abc.Iterator"})

    assert all(mod not in ("tests.test_service", "conftest") for mod, _, _ in truth)

    for masked_file in benchmark.masked_files:
        type_clues, _ = extract_ast_type_clues(masked_file)
        assert type_clues == ()


def test_masked_project_tree_runs_orchestrator_with_zero_clue_leakage(tmp_path: Path) -> None:
    """Run DemandDrivenOrchestrator on the masked project copy and score real inferred types."""
    src_dir = tmp_path / "orig"
    dst_dir = tmp_path / "masked"
    src_dir.mkdir()
    (src_dir / "calc.py").write_text(
        "class Box:\n"
        "    value: int\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.value = v\n"
        "def build_box(seed: int) -> Box:\n"
        "    box: Box = Box(seed)\n"
        "    return box\n"
        "LIVE = build_box(42)\n",
        encoding="utf-8",
    )

    loaded = _load_project_files(src_dir)
    benchmark = extract_and_mask_pep484_annotations(loaded)
    assert benchmark.total_annotations == 6

    out_path = write_masked_project_tree(src_dir, benchmark.masked_files, dst_dir)
    session_out = DemandDrivenOrchestrator().run_project(str(out_path))
    assert session_out.clue_bundle.type_hints == ()

    records = TypeInferenceClient().extract_project_types(session_out, current=True)
    metrics = evaluate_masked_type_predictions(records, benchmark)
    assert metrics["evaluated_sites"] == 6.0
    assert metrics["base_type_recall"] >= 0.8
    assert metrics["exact_narrow_match_rate"] >= 0.8
    assert metrics["non_trivial_coverage"] >= 0.8
    assert 1.0 <= metrics["mean_type_set_width"] <= 2.0


def test_evaluate_masked_type_predictions_metrics_and_empty_safety() -> None:
    """Check zero-annotation safety, class-attribute alignment, ABC subtypes, and width cap."""
    empty = MaskedAnnotationBenchmark((), {}, 0)
    zero = evaluate_masked_type_predictions((), empty)
    assert zero == {
        "base_type_recall": 0.0,
        "exact_narrow_match_rate": 0.0,
        "non_trivial_coverage": 0.0,
        "mean_type_set_width": 0.0,
        "evaluated_sites": 0.0,
        "coverage_pct": 0.0,
        "exact_match_covered": 0.0,
        "sound_subset_match_covered": 0.0,
        "partial_base_match_covered": 0.0,
        "overall_exact_recall": 0.0,
        "overall_base_recall": 0.0,
        "mean_type_width": 0.0,
    }

    truth = {
        ("m", "C", "count"): frozenset({"builtins.int"}),
        ("m", "gen", "<return>"): frozenset({"collections.abc.Iterator"}),
        ("m", "wide", "x"): frozenset({"builtins.int"}),
        ("m", "uncovered", "y"): frozenset({"builtins.str"}),
    }
    bench = MaskedAnnotationBenchmark((), truth, len(truth))
    records = (
        NormalizedTypeRecord("m", "C.__init__", "self.count", ("builtins.int",), False),
        NormalizedTypeRecord("m", "gen", "<return>", ("builtins.generator",), False),
        NormalizedTypeRecord(
            "m", "wide", "x", ("builtins.int", "builtins.str", "builtins.float"), False
        ),
        NormalizedTypeRecord("m", "uncovered", "y", ("typing.Any",), True),
    )
    res = evaluate_masked_type_predictions(records, bench)
    assert res["evaluated_sites"] == 4.0
    assert res["base_type_recall"] == 3 / 4
    assert res["non_trivial_coverage"] == 3 / 4
    assert res["exact_narrow_match_rate"] == 2 / 4
    assert res["mean_type_set_width"] == (1 + 1 + 3) / 3


def test_adversarial_override_suite_demonstrates_product_lattice_soundness(tmp_path: Path) -> None:
    """Verify NaiveLLMReplaceAndPrune suffers closed_fn_bugs > 0 while OursProductLattice stays at 0 across 12 cases."""
    suite = build_adversarial_override_suite(tmp_path)
    assert len(suite) == 12

    mock_client = DeterministicMockLLMClient(
        {
            "DEFAULT_PLUGIN": '{"candidates":["plugins:default_plugin"]}',
            "ACTIVE_HOOK": '{"candidates":["hooks:HookSuite.on_json"]}',
            "STORAGE_BACKEND": '{"candidates":["backends:SqliteBackend"]}',
            "CLASS_ACTION_HANDLER": '{"candidates":["actions:ActionGroup.primary_action"]}',
            "WORKER_CALLBACK_HANDLER": '{"candidates":["workers:TaskBox.configured_cb"]}',
            "CODEC_LOAD_DRIVER": '{"candidates":["codecs_ext:json_decode"]}',
            "LAZY_ENDPOINT_PLUGIN": '{"candidates":["lazy_api:v1_endpoint"]}',
            "PROXY_ROUTE_HANDLER": '{"candidates":["proxy_mod:ProxyRouter.configured_route"]}',
            "STEP_EXEC_ENGINE": '{"candidates":["steps:configured_step"]}',
            "PACKET_TRANSPORT_DRIVER": '{"candidates":["transports:HttpTransport"]}',
            "CLEAN_INPUT_PLUGIN": '{"candidates":["sanitizers:configured_clean"]}',
            "RECORD_DUMP_ENGINE": '{"candidates":["serializers:json_dump_fn"]}',
        }
    )

    for project_dir, trace_bundle in suite:
        comp = run_lattice_soundness_comparison(project_dir, trace_bundle, mock_client)
        assert set(comp) == {"AbsorbingTop", "NaiveLLMReplaceAndPrune", "OursProductLattice"}, trace_bundle.project_name

        absorbing = comp["AbsorbingTop"]
        naive = comp["NaiveLLMReplaceAndPrune"]
        ours = comp["OursProductLattice"]

        assert absorbing["closed_fn_bugs"] == 0, trace_bundle.project_name
        assert absorbing["passed_soundness"] == 1, trace_bundle.project_name

        assert naive["closed_fn_bugs"] > 0, trace_bundle.project_name
        assert naive["passed_soundness"] == 0, trace_bundle.project_name

        assert ours["closed_fn_bugs"] == 0, trace_bundle.project_name
        assert ours["passed_soundness"] == 1, trace_bundle.project_name
        assert float(ours["cg_recall"]) > float(absorbing["cg_recall"]), trace_bundle.project_name
        assert float(ours["cg_recall"]) > float(naive["cg_recall"]), trace_bundle.project_name
        if trace_bundle.observed_types:
            assert float(ours["type_recall"]) > float(absorbing["type_recall"]), trace_bundle.project_name
            assert float(ours["type_recall"]) > float(naive["type_recall"]), trace_bundle.project_name
