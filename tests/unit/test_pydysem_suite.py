"""Unit and integration verification for the 160-case PyDySem-2.0 suite."""

from __future__ import annotations

import json
from pathlib import Path
from types import MappingProxyType

from benchmark.pydysem import (
    ANCHOR_EXPECTED_CASES,
    CATEGORY_EXPECTED_COUNTS,
    CLOSED_WORLD_CATEGORIES,
    CORE_2HOP_EXPECTED_CASES,
    GROUND_TRUTH_FILENAME,
    MIN_SIDECAR_TYPE_SITES,
    TOTAL_EXPECTED_CASES,
    PyDySemCase,
    discover_pydysem_cases,
    exact_mcnemar_test,
    isolated_case_workspace,
    score_callgraph_predictions,
    score_suite,
    validate_all_cases,
)
from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.clients_and_eval.config import AblationPreset, build_preset_config
from pythonstan.tcb_core.gates.sound_abstraction_gate import SoundAbstractionGate
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from pythonstan.untrusted_llm.budget_and_cache import (
    LLMRequest,
    LLMResponse,
    PriorityTokenBudgetLedger,
    SQLiteResponseCache,
)
from pythonstan.untrusted_llm.cert_synth import CertSynthAgent
from pythonstan.untrusted_llm.galois_strat import GaloisStratAgent

REPO_ROOT = Path(__file__).resolve().parents[2]

D7_LOOP_PROPOSALS = MappingProxyType(
    {
        "d7_04_while_partial_dispatch_ring": (
            'TypeSub(i, {"builtins.int"})',
            'TypeSub(i, {"builtins.int"})',
        ),
        "d7_05_loop_zip_setattr_codec_table": (
            'TypeSub(tag, {"builtins.str"})',
            'TypeSub(tag, {"builtins.str"})',
        ),
        "d7_06_dict_comp_class_tag_router": (
            'TypeSub(items, {"builtins.tuple"}); DictValTypeSub(routes, {"functools.partial"})',
            'VarSub(routes, {"builtins.dict"}); DictValTypeSub(routes, {"functools.partial"})',
        ),
        "d7_07_while_homogeneous_dict_type_inv": (
            'DictValTypeSub(tbl, {"counters:IntCounter"})',
            'DictValTypeSub(tbl, {"counters:IntCounter"})',
        ),
        "d7_08_loop_setdefault_bucket_partials": (
            'TypeSub(topic, {"builtins.str"})',
            'TypeSub(topic, {"builtins.str"})',
        ),
        "d7_09_while_quorum_step_convergence": (
            'TypeSub(round_id, {"builtins.int"})',
            'TypeSub(round_id, {"builtins.int"})',
        ),
        "d7_10_enumerate_pipeline_slot_mount": (
            'TypeSub(i, {"builtins.int"})',
            'TypeSub(i, {"builtins.int"})',
        ),
        "d7_11_two_chained_loops_alias_remap": (
            'TypeSub(al, {"builtins.str"})',
            'TypeSub(al, {"builtins.str"})',
        ),
        "d7_12_comprehension_isinstance_sieve": (
            'TypeSub(x, {"records_sieve:ValidRecord"})',
            'TypeSub(x, {"records_sieve:ValidRecord"})',
        ),
        "d7_22_loop_enabled_flag_class_filter": (
            'TypeSub(inst, {"builtins.object"})',
            'TypeSub(inst, {"builtins.object"})',
        ),
        "d7_23_while_tagged_queue_relational_pop": (
            'TypeSub(i, {"builtins.int"})',
            'TypeSub(i, {"builtins.int"})',
        ),
        "d7_24_layered_dict_update_prod_override": (
            'TypeSub(layer, {"builtins.dict"})',
            'TypeSub(layer, {"builtins.dict"})',
        ),
    }
)
C6_LOOP_PROPOSALS = D7_LOOP_PROPOSALS


class _FixedOracleClient:
    def __init__(self, reply_text: str) -> None:
        self._reply_text = reply_text

    def complete(self, request: LLMRequest) -> LLMResponse:
        del request
        return LLMResponse(self._reply_text, 20, 10, False, 1.0)


def _predict_case_edges(case: PyDySemCase, preset: AblationPreset) -> set[tuple[str, str]]:
    cfg = build_preset_config(preset)
    with isolated_case_workspace(case) as clean_dir:
        out = DemandDrivenOrchestrator().run_project(
            str(clean_dir),
            enable_global_base=cfg.enable_global_base,
            enable_local_refine=cfg.enable_local_refine,
            enable_smt=cfg.enable_smt,
            prefer_z3=cfg.prefer_z3,
            enable_backfill=cfg.enable_backfill,
            pointer_opts=cfg.pointer,
            ai_opts=cfg.ai,
        )
    return {
        canonical_call_pair(edge.caller_scope, edge.callee_qualname)
        for edge in CallGraphClient().extract_call_graph(out)
    }


def test_pydysem_v2_discovery_counts_and_schema() -> None:
    cases = discover_pydysem_cases(REPO_ROOT)
    assert len(cases) == TOTAL_EXPECTED_CASES == 160
    by_cat = {cat: [c for c in cases if c.category == cat] for cat in CATEGORY_EXPECTED_COUNTS}
    assert {cat: len(items) for cat, items in by_cat.items()} == dict(CATEGORY_EXPECTED_COUNTS)
    assert sum(1 for c in cases if c.tier == "anchor") == ANCHOR_EXPECTED_CASES == 24
    assert sum(1 for c in cases if c.tier == "core_2hop") == CORE_2HOP_EXPECTED_CASES == 136
    assert len({c.case_id for c in cases}) == 160

    for cat, items in by_cat.items():
        assert sum(1 for c in items if c.tier == "anchor") == 3, cat
    for case in cases:
        if case.category in CLOSED_WORLD_CATEGORIES:
            assert case.is_closed_world is True, case.case_id
        assert len(case.target_dynamic_edges) >= 1, case.case_id
        assert len(case.decoy_edges) >= 1, case.case_id
        assert len(case.types_sidecar) >= 1, case.case_id


def test_pydysem_v2_full_160_case_dynamic_and_zero_annotation_validation() -> None:
    summary = validate_all_cases(REPO_ROOT, max_workers=8, raise_on_error=True)
    assert summary.all_passed is True
    assert summary.total_cases == 160
    assert summary.anchor_cases == 24
    assert summary.core_2hop_cases == 136
    assert dict(summary.category_counts) == dict(CATEGORY_EXPECTED_COUNTS)
    assert not summary.failed_cases
    assert summary.total_annotation_count == 0
    assert summary.total_sidecar_sites >= MIN_SIDECAR_TYPE_SITES == 450
    assert summary.total_target_edges >= 160


def test_isolated_case_workspace_excludes_ground_truth() -> None:
    cases = discover_pydysem_cases(REPO_ROOT)
    d8_case = next(c for c in cases if c.case_id == "d8_04_toml_dotted_pep562_factory")
    assert (d8_case.case_dir / GROUND_TRUTH_FILENAME).is_file()
    with isolated_case_workspace(d8_case) as staged:
        assert not (staged / GROUND_TRUTH_FILENAME).exists()
        assert (staged / "main.py").is_file()
        assert (staged / "settings.toml").is_file()


def test_target_hop_scorer_decoy_and_wild_caller_fp_accounting() -> None:
    cases = {c.case_id: c for c in discover_pydysem_cases(REPO_ROOT)}
    d1 = cases["d1_01_higher_order_cb_anchor"]
    exact_score = score_callgraph_predictions(d1, d1.exact_call_edges)
    assert (exact_score.tp, exact_score.fp, exact_score.fn) == (len(d1.target_dynamic_edges), 0, 0)
    assert exact_score.exact_pass is True
    assert exact_score.f1_pct == 100.0

    with_decoy = [*d1.exact_call_edges, d1.decoy_edges[0]]
    decoy_sc = score_callgraph_predictions(d1, with_decoy)
    assert decoy_sc.tp == len(d1.target_dynamic_edges)
    assert decoy_sc.fp == 1 and decoy_sc.decoy_fp == 1
    assert decoy_sc.exact_pass is False


def test_target_1b_dominates_target_0_and_weak_update_with_mcnemar() -> None:
    cases = discover_pydysem_cases(REPO_ROOT)
    preds_0 = {c.case_id: _predict_case_edges(c, AblationPreset.TARGET_0_GLOBAL_BASE) for c in cases}
    preds_wk = {c.case_id: _predict_case_edges(c, AblationPreset.ABLATION_WEAK_UPDATE_ONLY) for c in cases}
    preds_1b = {
        c.case_id: _predict_case_edges(c, AblationPreset.TARGET_1B_DETERMINISTIC_FULL) for c in cases
    }
    suite_0 = score_suite(preds_0, REPO_ROOT)
    suite_wk = score_suite(preds_wk, REPO_ROOT)
    suite_1b = score_suite(preds_1b, REPO_ROOT)

    assert suite_1b.overall.recall_pct >= 75.0
    assert suite_1b.closed_world_d1_d6.recall_pct >= 85.0
    assert suite_1b.overall.f1_pct >= 80.0
    assert suite_1b.by_category["D6"].fp == 0
    assert suite_1b.by_category["D6"].fp < suite_wk.by_category["D6"].fp
    assert suite_1b.overall.f1_pct > suite_wk.overall.f1_pct > suite_0.overall.f1_pct

    mcn = exact_mcnemar_test(suite_1b, suite_0)
    assert float(mcn["p_value"]) < 0.001  # type: ignore[arg-type]


def test_d7_galois_strat_and_cert_synth_loops_activate() -> None:
    cases = {c.case_id: c for c in discover_pydysem_cases(REPO_ROOT)}
    cfg_2c = build_preset_config(AblationPreset.TARGET_2C_PLUS_GALOISSTRAT)
    galois_fp_1b = 0
    galois_fp_2c = 0
    for cid in sorted(k for k in cases if k.startswith("d7_") and 13 <= int(k[3:5]) <= 21):
        g_case = cases[cid]
        edges_1b = _predict_case_edges(g_case, AblationPreset.TARGET_1B_DETERMINISTIC_FULL)
        galois_fp_1b += score_callgraph_predictions(g_case, edges_1b).fp
        with isolated_case_workspace(g_case) as staged_2c:
            advisor = GaloisStratAgent(
                _FixedOracleClient('{"strategy":"1-RecvCls+ConstKey"}'),
                PriorityTokenBudgetLedger(50_000),
                SQLiteResponseCache(":memory:"),
                SoundAbstractionGate(),
                "oracle",
            )
            out_2c = DemandDrivenOrchestrator().run_project(
                str(staged_2c),
                enable_global_base=cfg_2c.enable_global_base,
                enable_local_refine=cfg_2c.enable_local_refine,
                enable_smt=cfg_2c.enable_smt,
                prefer_z3=cfg_2c.prefer_z3,
                enable_backfill=cfg_2c.enable_backfill,
                pointer_opts=cfg_2c.pointer,
                ai_opts=cfg_2c.ai,
                partition_advisor=advisor,
            )
        edges_2c = {
            canonical_call_pair(edge.caller_scope, edge.callee_qualname)
            for edge in CallGraphClient().extract_call_graph(out_2c)
        }
        sc_2c = score_callgraph_predictions(g_case, edges_2c)
        assert sc_2c.fn == 0, cid
        galois_fp_2c += sc_2c.fp
    assert galois_fp_1b >= 9
    assert galois_fp_2c < galois_fp_1b

    cfg_2b = build_preset_config(AblationPreset.TARGET_2B_PLUS_CERTSYNTH)
    assert len(D7_LOOP_PROPOSALS) == 12
    fn_1b_total = 0
    fn_2b_total = 0
    for cid, (header_inv, post_summary) in D7_LOOP_PROPOSALS.items():
        loop_case = cases[cid]
        fn_1b_total += score_callgraph_predictions(
            loop_case, _predict_case_edges(loop_case, AblationPreset.TARGET_1B_DETERMINISTIC_FULL)
        ).fn
        reply = json.dumps({"header_inv": header_inv, "post_summary": post_summary})
        with isolated_case_workspace(loop_case) as staged_2b:
            agent = CertSynthAgent(
                _FixedOracleClient(reply),
                PriorityTokenBudgetLedger(50_000),
                SQLiteResponseCache(":memory:"),
                "oracle",
            )
            out_2b = DemandDrivenOrchestrator().run_project(
                str(staged_2b),
                enable_global_base=cfg_2b.enable_global_base,
                enable_local_refine=cfg_2b.enable_local_refine,
                enable_smt=cfg_2b.enable_smt,
                prefer_z3=cfg_2b.prefer_z3,
                enable_backfill=cfg_2b.enable_backfill,
                pointer_opts=cfg_2b.pointer,
                ai_opts=cfg_2b.ai,
                loop_summarizer=agent,
            )
        assert out_2b.activation_counters.inductive_gate_accepted >= 1, cid
        edges_2b = {
            canonical_call_pair(edge.caller_scope, edge.callee_qualname)
            for edge in CallGraphClient().extract_call_graph(out_2b)
        }
        fn_2b_total += score_callgraph_predictions(loop_case, edges_2b).fn
    assert fn_1b_total >= 10
    assert fn_2b_total == 0
