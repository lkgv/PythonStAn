"""Comprehensive S9 unit tests for WP-3 downstream propagation, WP-4 PL ablations,
Ungated-Slice-LLM, WP-5 monotone masked type evaluation metrics, and PyDySem Gate-4."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from benchmark.pydysem import (
    discover_pydysem_cases,
    isolated_case_workspace,
    score_callgraph_predictions,
)
from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.clients_and_eval.config import AblationPreset, AnalysisConfig, build_preset_config
from pythonstan.clients_and_eval.dypybench_runner import DyPyBenchBatchRunner
from pythonstan.clients_and_eval.masked_type_evaluator import (
    MaskedAnnotationBenchmark,
    evaluate_masked_type_predictions,
    extract_and_mask_pep484_annotations,
)
from pythonstan.clients_and_eval.type_inference_client import (
    NormalizedTypeRecord,
    TypeInferenceClient,
)
from pythonstan.frontend.ast_loader import load_python_ast
from pythonstan.tcb_core.gates.sound_abstraction_gate import SoundAbstractionGate
from pythonstan.tcb_core.options import TracePartitionMode
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from pythonstan.tcb_core.protocols import PartitionStrategy, RelInvProposal, SliceTelemetryDTO
from pythonstan.untrusted_llm.budget_and_cache import (
    LLMRequest,
    LLMResponse,
    PriorityTokenBudgetLedger,
    SQLiteResponseCache,
)
from pythonstan.untrusted_llm.cert_synth import CertSynthAgent
from pythonstan.untrusted_llm.galois_strat import GaloisStratAgent
from tests.unit.test_pydysem_suite import C6_LOOP_PROPOSALS, _FixedOracleClient


def _type_map(records: tuple[NormalizedTypeRecord, ...]) -> dict[tuple[str, str], tuple[str, ...]]:
    return {(r.lexical_scope, r.var_location): r.inferred_types for r in records}


def test_wp3_certsynth_unpartitioned_loop_narrows_downstream_client(tmp_path: Path) -> None:
    src = (
        "class Alpha:\n"
        "    def run(self): return 1\n"
        "class Beta:\n"
        "    def run(self): return 'two'\n"
        "def compute():\n"
        "    acc = 0\n"
        "    for i in range(64):\n"
        "        acc = 1\n"
        "    h = Alpha() if isinstance(acc, int) else Beta()\n"
        "    return h.run()\n"
        "out = compute()\n"
    )
    (tmp_path / "app.py").write_text(src, encoding="utf-8")

    class LoopAgent:
        def __init__(self) -> None:
            self.calls = 0

        def synthesize_verified_loop(self, _scope: object, _block: object, _snippet: str, check_fn: object) -> RelInvProposal | None:
            self.calls += 1
            prop = RelInvProposal("TypeSub(acc, {builtins.int})", "TypeSub(acc, {builtins.int})")
            accepted, _, _ = check_fn(prop)  # type: ignore[misc]
            return prop if accepted else None

    cfg_2b = build_preset_config(AblationPreset.TARGET_2B_PLUS_CERTSYNTH)
    assert cfg_2b.ai.trace_partition_mode is TracePartitionMode.UNPARTITIONED
    agent = LoopAgent()
    out = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        pointer_opts=cfg_2b.pointer,
        ai_opts=cfg_2b.ai,
        loop_summarizer=agent,
    )
    assert out.activation_counters.inductive_gate_accepted >= 1
    edges = CallGraphClient().extract_call_graph(out)
    callees_at_run = {e.callee_qualname for e in edges if e.caller_scope == "app.compute" and e.callsite_line == 10}
    assert callees_at_run == {"app:Alpha.run"}
    types = _type_map(TypeInferenceClient().extract_project_types(out))
    assert types[("compute", "<return>")] == ("builtins.int",)


def test_wp3_galois_strat_and_uniform_full_disambiguate_dict_key_and_inherited_mro(tmp_path: Path) -> None:
    src = (
        "class BaseHandler:\n"
        "    def execute(self): return 10\n"
        "class SubA(BaseHandler):\n"
        "    pass\n"
        "class SubB:\n"
        "    def execute(self): return 'b'\n"
        "def dispatch(flag):\n"
        "    table = {'a': SubA(), 'b': SubB()}\n"
        "    k = 'a' if flag else 'b'\n"
        "    chosen = table[k]\n"
        "    if k == 'a':\n"
        "        return chosen.execute()\n"
        "    return 0\n"
        "res = (dispatch(True), dispatch(False))\n"
    )
    (tmp_path / "pkg.py").write_text(src, encoding="utf-8")

    class ConstKeyAdvisor:
        def select_strategy(self, _dto: SliceTelemetryDTO) -> PartitionStrategy:
            return PartitionStrategy.RECV_AND_CONST_KEY

    cfg_0 = build_preset_config(AblationPreset.TARGET_0_GLOBAL_BASE)
    out_0 = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_local_refine=False,
        enable_smt=False,
        enable_backfill=False,
        pointer_opts=cfg_0.pointer,
    )
    edges_0 = {
        e.callee_qualname
        for e in CallGraphClient().extract_call_graph(out_0)
        if e.caller_scope == "pkg.dispatch" and e.callsite_line == 12
    }
    assert edges_0 == {"pkg:BaseHandler.execute", "pkg:SubB.execute"}

    cfg_2c = build_preset_config(AblationPreset.TARGET_2C_PLUS_GALOISSTRAT)
    out_2c = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        pointer_opts=cfg_2c.pointer,
        ai_opts=cfg_2c.ai,
        partition_advisor=ConstKeyAdvisor(),
    )
    edges_2c = {
        e.callee_qualname
        for e in CallGraphClient().extract_call_graph(out_2c)
        if e.caller_scope == "pkg.dispatch" and e.callsite_line == 12
    }
    assert edges_2c == {"pkg:BaseHandler.execute"}

    cfg_uf = build_preset_config(AblationPreset.ABLATION_UNIFORM_FULL_PARTITION)
    out_uf = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        pointer_opts=cfg_uf.pointer,
        ai_opts=cfg_uf.ai,
    )
    edges_uf = {
        e.callee_qualname
        for e in CallGraphClient().extract_call_graph(out_uf)
        if e.caller_scope == "pkg.dispatch" and e.callsite_line == 12
    }
    assert edges_uf == {"pkg:BaseHandler.execute"}


def test_wp3_multihop_guard_preds_activates_smt_chains_checked(tmp_path: Path) -> None:
    src = (
        "class A:\n"
        "    def step(self): return 1\n"
        "class B:\n"
        "    def step(self): return 'two'\n"
        "def leaf(obj):\n"
        "    return obj.step()\n"
        "def entry(x):\n"
        "    if isinstance(x, A):\n"
        "        return leaf(x)\n"
        "    return 0\n"
        "r1 = entry(A())\n"
        "r2 = entry(B())\n"
    )
    (tmp_path / "hop.py").write_text(src, encoding="utf-8")
    cfg_1b = build_preset_config(AblationPreset.TARGET_1B_DETERMINISTIC_FULL)
    out = DemandDrivenOrchestrator().run_project(
        str(tmp_path), pointer_opts=cfg_1b.pointer, ai_opts=cfg_1b.ai
    )
    assert out.activation_counters.smt_chains_checked > 0
    assert out.activation_counters.project_stmts_total > 0
    assert out.activation_counters.slice_stmts_total > 0


def test_wp4_strong_vs_weak_updates_and_all_new_presets(tmp_path: Path) -> None:
    src = (
        "class First:\n"
        "    def go(self): return 1\n"
        "class Second:\n"
        "    def go(self): return 2\n"
        "class Holder:\n"
        "    pass\n"
        "def run_overwrite():\n"
        "    box = Holder()\n"
        "    box.item = First()\n"
        "    box.item = Second()\n"
        "    cur = box.item\n"
        "    return cur.go()\n"
        "ans = run_overwrite()\n"
    )
    (tmp_path / "heap_case.py").write_text(src, encoding="utf-8")

    cfg_strong = build_preset_config(AblationPreset.TARGET_1B_DETERMINISTIC_FULL)
    cfg_weak = build_preset_config(AblationPreset.ABLATION_WEAK_UPDATE_ONLY)
    assert cfg_strong.ai.enable_strong_updates is True
    assert cfg_weak.ai.enable_strong_updates is False

    out_strong = DemandDrivenOrchestrator().run_project(
        str(tmp_path), pointer_opts=cfg_strong.pointer, ai_opts=cfg_strong.ai
    )
    out_weak = DemandDrivenOrchestrator().run_project(
        str(tmp_path), pointer_opts=cfg_weak.pointer, ai_opts=cfg_weak.ai
    )

    callees_strong = {
        e.callee_qualname
        for e in CallGraphClient().extract_call_graph(out_strong)
        if e.caller_scope == "heap_case.run_overwrite" and e.callsite_line == 12
    }
    callees_weak = {
        e.callee_qualname
        for e in CallGraphClient().extract_call_graph(out_weak)
        if e.caller_scope == "heap_case.run_overwrite" and e.callsite_line == 12
    }
    assert callees_strong == {"heap_case:Second.go"}
    assert callees_weak == {"heap_case:First.go", "heap_case:Second.go"}

    new_presets = (
        AblationPreset.TARGET_0_PLUS_GLOBAL_ENHANCED,
        AblationPreset.TARGET_1B_NO_BACKFILL,
        AblationPreset.ABLATION_EXHAUSTIVE_AI,
        AblationPreset.ABLATION_WEAK_UPDATE_ONLY,
        AblationPreset.ABLATION_HEURISTIC_FIXED,
        AblationPreset.ABLATION_UNIFORM_FULL_PARTITION,
    )
    runner = DyPyBenchBatchRunner()
    for preset in new_presets:
        cfg = AnalysisConfig.from_preset(preset)
        detail: dict[str, object] = {}
        metrics = runner.run_single_project(str(tmp_path), cfg, detail_out=detail)
        assert metrics.status == "OK"
        assert "slice_ratio" in detail and "per_query_cpu_ms" in detail
        if cfg.enable_local_refine:
            assert float(detail["slice_ratio"]) > 0.0  # type: ignore[arg-type]


def test_wp1_ungated_slice_llm_exposes_hallucinated_fp_and_pruned_fn(tmp_path: Path) -> None:
    src = (
        "class Alpha:\n"
        "    def act(self): return 1\n"
        "class Beta:\n"
        "    def act(self): return 2\n"
        "def choose(flag):\n"
        "    table = {'a': Alpha(), 'b': Beta()}\n"
        "    obj = table['a' if flag else 'b']\n"
        "    return obj.act()\n"
        "choose(True)\n"
        "choose(False)\n"
    )
    (tmp_path / "svc.py").write_text(src, encoding="utf-8")

    class HallucinatingMockClient:
        def __init__(self) -> None:
            self.calls = 0

        def complete(self, req: LLMRequest) -> LLMResponse:
            del req
            self.calls += 1
            payload = {
                "call_edges": [
                    {
                        "caller_scope": "svc.choose",
                        "callsite_line": 8,
                        "callee_qualname": "svc:NonExistentGhost.act",
                    }
                ],
                "types": [
                    {
                        "lexical_scope": "choose",
                        "var_location": "obj",
                        "inferred_types": ["svc.PhantomType"],
                    }
                ],
            }
            return LLMResponse(json.dumps(payload), 40, 25, False)

    cfg = build_preset_config(AblationPreset.UNGATED_SLICE_LLM)
    detail: dict[str, object] = {}
    mock = HallucinatingMockClient()
    metrics = DyPyBenchBatchRunner().run_single_project(
        str(tmp_path), cfg, llm_client=mock, detail_out=detail
    )
    assert metrics.status == "OK"
    assert mock.calls >= 1
    edges = detail["edges"]
    assert isinstance(edges, frozenset)
    line8_callees = {e.callee_qualname for e in edges if e.caller_scope == "svc.choose" and e.callsite_line == 8}
    assert line8_callees == {"svc:NonExistentGhost.act"}
    types = detail["types"]
    assert isinstance(types, tuple)
    tmap = _type_map(types)
    assert tmap[("choose", "obj")] == ("svc.PhantomType",)


@pytest.mark.parametrize(
    ("truth_types", "pred_types", "exp_cov", "exp_exact", "exp_subset", "exp_base"),
    [
        (frozenset({"builtins.int"}), ("Any", "typing.Any", "builtins.object", "Unknown"), 0.0, 0.0, 0.0, 0.0),
        (frozenset({"builtins.list[builtins.int]"}), ("builtins.list[builtins.int]",), 1.0, 1.0, 1.0, 1.0),
        (frozenset({"builtins.int", "NoneType"}), ("builtins.int",), 1.0, 0.0, 1.0, 1.0),
        (frozenset({"builtins.list[builtins.int]"}), ("builtins.list[builtins.str]",), 1.0, 0.0, 0.0, 1.0),
        (frozenset({"builtins.int"}), ("builtins.int", "builtins.str"), 1.0, 0.0, 0.0, 1.0),
    ],
)
def test_wp5_masked_type_metrics_strict_monotonicity(
    tmp_path: Path,
    truth_types: frozenset[str],
    pred_types: tuple[str, ...],
    exp_cov: float,
    exp_exact: float,
    exp_subset: float,
    exp_base: float,
) -> None:
    p = tmp_path / "m.py"
    p.write_text("def f(x: int) -> int:\n    return x\n", encoding="utf-8")
    loaded = load_python_ast(str(p), "m")
    bench = MaskedAnnotationBenchmark(
        (loaded,), {("m", "f", "x"): truth_types}, 1
    )
    recs = (NormalizedTypeRecord("m", "f", "x", pred_types, False),)
    res = evaluate_masked_type_predictions(recs, bench)
    assert res["coverage_pct"] == pytest.approx(exp_cov)
    assert res["exact_match_covered"] == pytest.approx(exp_exact)
    assert res["sound_subset_match_covered"] == pytest.approx(exp_subset)
    assert res["partial_base_match_covered"] == pytest.approx(exp_base)
    assert res["partial_base_match_covered"] >= res["sound_subset_match_covered"] >= res["exact_match_covered"]
    real_bench = extract_and_mask_pep484_annotations((loaded,))
    real_res = evaluate_masked_type_predictions(recs, real_bench)
    assert (
        real_res["partial_base_match_covered"]
        >= real_res["sound_subset_match_covered"]
        >= real_res["exact_match_covered"]
    )


def test_wp3_pep484_annotated_consumer_call_projection(tmp_path: Path) -> None:
    src = (
        "class Alpha:\n"
        "    def run(self) -> int: return 1\n"
        "class Beta:\n"
        "    def run(self) -> str: return 'two'\n"
        "def dispatch(flag: bool) -> int:\n"
        "    reg = {'active': Alpha(), 'standby': Beta()}\n"
        "    key: str = 'active' if flag else 'standby'\n"
        "    if key == 'active':\n"
        "        h = reg[key]\n"
        "        return h.run()\n"
        "    return 0\n"
        "ans = (dispatch(True), dispatch(False))\n"
    )
    (tmp_path / "ann_mod.py").write_text(src, encoding="utf-8")
    cfg_uf = build_preset_config(AblationPreset.ABLATION_UNIFORM_FULL_PARTITION)
    out = DemandDrivenOrchestrator().run_project(
        str(tmp_path), pointer_opts=cfg_uf.pointer, ai_opts=cfg_uf.ai
    )
    callees = {
        e.callee_qualname
        for e in CallGraphClient().extract_call_graph(out)
        if e.caller_scope == "ann_mod.dispatch" and e.callsite_line == 10
    }
    assert callees == {"ann_mod:Alpha.run"}


def _score_pydysem_category_arm(
    cases: list[object], preset: AblationPreset
) -> tuple[int, int, int, float]:
    cfg = build_preset_config(preset)
    tp = fp = fn = 0
    for raw_case in cases:
        case = raw_case  # type: ignore[assignment]
        with isolated_case_workspace(case) as staged:  # type: ignore[arg-type]
            cert_agent = None
            galois_agent = None
            if preset is AblationPreset.TARGET_2B_PLUS_CERTSYNTH and case.case_id in C6_LOOP_PROPOSALS:  # type: ignore[attr-defined]
                h_inv, p_sum = C6_LOOP_PROPOSALS[case.case_id]  # type: ignore[attr-defined]
                reply = json.dumps({"header_inv": h_inv, "post_summary": p_sum})
                cert_agent = CertSynthAgent(
                    _FixedOracleClient(reply),
                    PriorityTokenBudgetLedger(50_000),
                    SQLiteResponseCache(":memory:"),
                    "oracle",
                )
            elif preset is AblationPreset.TARGET_2C_PLUS_GALOISSTRAT:
                galois_agent = GaloisStratAgent(
                    _FixedOracleClient('{"strategy":"1-RecvCls+ConstKey"}'),
                    PriorityTokenBudgetLedger(50_000),
                    SQLiteResponseCache(":memory:"),
                    SoundAbstractionGate(),
                    "oracle",
                )
            out = DemandDrivenOrchestrator().run_project(
                str(staged),
                enable_global_base=cfg.enable_global_base,
                enable_local_refine=cfg.enable_local_refine,
                enable_smt=cfg.enable_smt,
                prefer_z3=cfg.prefer_z3,
                enable_backfill=cfg.enable_backfill,
                pointer_opts=cfg.pointer,
                ai_opts=cfg.ai,
                loop_summarizer=cert_agent,
                partition_advisor=galois_agent,
            )
        edges = {
            canonical_call_pair(e.caller_scope, e.callee_qualname)
            for e in CallGraphClient().extract_call_graph(out)
        }
        sc = score_callgraph_predictions(case, edges)  # type: ignore[arg-type]
        tp += sc.tp
        fp += sc.fp
        fn += sc.fn
    prec = round(100.0 * tp / max(1, tp + fp), 2)
    return tp, fp, fn, prec


def test_pydysem_gate4_c3_and_c6_end_to_end() -> None:
    all_cases = discover_pydysem_cases()
    d6_cases: list[object] = [c for c in all_cases if c.category == "D6"]
    d7_cases: list[object] = [c for c in all_cases if c.category == "D7"]
    assert len(d6_cases) == 20
    assert len(d7_cases) == 24

    tp_d7_1b, fp_d7_1b, fn_d7_1b, pr_d7_1b = _score_pydysem_category_arm(d7_cases, AblationPreset.TARGET_1B_DETERMINISTIC_FULL)
    tp_d7_2b, fp_d7_2b, fn_d7_2b, _ = _score_pydysem_category_arm(d7_cases, AblationPreset.TARGET_2B_PLUS_CERTSYNTH)
    assert tp_d7_2b > tp_d7_1b and fn_d7_2b == 0 and fn_d7_2b < fn_d7_1b
    _, fp_d7_2c, fn_d7_2c, pr_d7_2c = _score_pydysem_category_arm(d7_cases, AblationPreset.TARGET_2C_PLUS_GALOISSTRAT)
    _, fp_d7_uf, fn_d7_uf, pr_d7_uf = _score_pydysem_category_arm(d7_cases, AblationPreset.ABLATION_UNIFORM_FULL_PARTITION)
    assert fn_d7_2c <= fn_d7_1b and fn_d7_uf <= fn_d7_1b
    assert fp_d7_2c < fp_d7_1b and pr_d7_2c > pr_d7_1b
    assert fp_d7_uf < fp_d7_1b and pr_d7_uf > pr_d7_1b

    _, fp_d6_0, _, _ = _score_pydysem_category_arm(d6_cases, AblationPreset.TARGET_0_GLOBAL_BASE)
    _, fp_d6_wk, fn_d6_wk, _ = _score_pydysem_category_arm(d6_cases, AblationPreset.ABLATION_WEAK_UPDATE_ONLY)
    _, fp_d6_1b, fn_d6_1b, _ = _score_pydysem_category_arm(d6_cases, AblationPreset.TARGET_1B_DETERMINISTIC_FULL)
    assert fn_d6_wk == 0 and fn_d6_1b == 0 and fp_d6_1b == 0
    assert fp_d6_1b < fp_d6_wk
    assert fp_d6_1b < fp_d6_0
