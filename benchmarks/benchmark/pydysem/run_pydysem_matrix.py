"""Run the 160-case PyDySem-2.0 matrix across 7 external baselines, deterministic ablations, and dual live LLMs."""

from __future__ import annotations

import argparse
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import os
from pathlib import Path
from types import MappingProxyType
from typing import Final

from benchmark.pydysem.evaluate_pydysem import (
    CATEGORY_EXPECTED_COUNTS,
    CLOSED_WORLD_CATEGORIES,
    TOTAL_EXPECTED_CASES,
    CategoryCGScore,
    PyDySemCase,
    SuiteCGScore,
    aggregate_case_scores,
    discover_pydysem_cases,
    evaluate_sidecar_types_for_case,
    exact_mcnemar_test,
    isolated_case_workspace,
    score_callgraph_predictions,
    score_suite,
)
from pythonstan.clients_and_eval.call_graph_client import canonical_call_pair
from pythonstan.clients_and_eval.config import AblationPreset, build_preset_config
from pythonstan.clients_and_eval.dypybench_runner import DyPyBenchBatchRunner
from pythonstan.clients_and_eval.external_baseline_adapters import load_external_baseline_report
from pythonstan.untrusted_llm.budget_and_cache import LLMProviderClient, LLMRequest, LLMResponse
from pythonstan.untrusted_llm.live_api_adapter import LLMProviderConfig, create_llm_client_from_config
from scripts.run_paper39_clean_matrix import (
    acquire_eval_lock,
    compute_analyzer_tree_sha256,
    release_eval_lock,
)

EXTERNAL_CG_TOOLS: Final = ("pycg2", "poto", "jarvis", "pysa")
EXTERNAL_TYPE_TOOLS: Final = ("pytype", "pyright", "pyre")
DETERMINISTIC_PRESETS: Final = (
    AblationPreset.TARGET_0_GLOBAL_BASE,
    AblationPreset.TARGET_0_PLUS_GLOBAL_ENHANCED,
    AblationPreset.TARGET_1A_STANDALONE_LOCAL_AI,
    AblationPreset.TARGET_1B_DETERMINISTIC_FULL,
    AblationPreset.TARGET_1B_NO_BACKFILL,
    AblationPreset.ABLATION_WEAK_UPDATE_ONLY,
    AblationPreset.ABLATION_HEURISTIC_FIXED,
    AblationPreset.ABLATION_UNIFORM_FULL_PARTITION,
)
LLM_PRESETS: Final = (
    AblationPreset.TARGET_2A_PLUS_OPENSEED,
    AblationPreset.TARGET_2B_PLUS_CERTSYNTH,
    AblationPreset.TARGET_2C_PLUS_GALOISSTRAT,
    AblationPreset.TARGET_FULL,
    AblationPreset.PURE_LLM_BASELINE,
    AblationPreset.UNGATED_SLICE_LLM,
)
MODEL_SPECS: Final = MappingProxyType({
    "gemini-3.8-flash": ("gemini_creds", "gemini_cache"),
    "deepseek-flash": ("deepseek_creds", "deepseek_cache"),
})


class _CacheOnlyClient(LLMProviderClient):
    """Fail-closed offline client used when only pre-populated SQLite caches are supplied."""

    def complete(self, request: LLMRequest) -> LLMResponse:
        del request
        return LLMResponse("{}", 0, 0, False, 0.0)


def _norm_deepseek_endpoint(eff_model: str, endpoint: str) -> str:
    if eff_model.startswith("deepseek") and endpoint and not endpoint.rstrip("/").endswith("/chat/completions"):
        return f"{endpoint.rstrip('/')}/chat/completions"
    return endpoint


def _build_client(creds_path: str | None, fallback_model: str) -> tuple[LLMProviderClient, str]:
    if not creds_path or not Path(creds_path).is_file():
        return _CacheOnlyClient(), fallback_model
    raw = json.loads(Path(creds_path).read_text(encoding="utf-8"))
    creds = raw if isinstance(raw, dict) else {}
    eff_model = str(creds.get("model_id") or fallback_model)
    api_key = str(creds.get("api_key", ""))
    endpoint = _norm_deepseek_endpoint(eff_model, str(creds.get("endpoint", "")))
    os.environ.update({k: v for k, v in (("PYTHONSTAN_LLM_API_KEY", api_key), ("PYTHONSTAN_LLM_ENDPOINT", endpoint)) if v})
    if not (api_key or endpoint):
        return _CacheOnlyClient(), eff_model
    cfg = (
        LLMProviderConfig(eff_model, endpoint, api_key, timeout_seconds=60.0)
        if eff_model.startswith("deepseek")
        else LLMProviderConfig(eff_model, endpoint, api_key)
    )
    return create_llm_client_from_config(cfg), eff_model


def _score_selected_cases(
    cases: Sequence[PyDySemCase], pred_map: Mapping[str, Iterable[tuple[str, str]]]
) -> SuiteCGScore:
    if len(cases) == TOTAL_EXPECTED_CASES:
        return score_suite(pred_map)
    by_case = {c.case_id: score_callgraph_predictions(c, pred_map.get(c.case_id, ())) for c in cases}
    all_s = tuple(by_case.values())
    by_cat = {cat: aggregate_case_scores(cat, [s for s in all_s if s.category == cat]) for cat in CATEGORY_EXPECTED_COUNTS}
    return SuiteCGScore(
        overall=aggregate_case_scores("ALL", all_s),
        anchor_tier=aggregate_case_scores("ANCHOR_24", [s for s in all_s if s.tier == "anchor"]),
        core_2hop_tier=aggregate_case_scores("CORE_2HOP_136", [s for s in all_s if s.tier == "core_2hop"]),
        closed_world_d1_d6=aggregate_case_scores("CLOSED_D1_D6", [s for s in all_s if s.category in CLOSED_WORLD_CATEGORIES]),
        by_category=by_cat,
        by_case=by_case,
    )


def _cat_to_dict(s: CategoryCGScore) -> dict[str, object]:
    return {
        "num_cases": s.num_cases,
        "exact_pass_cases": s.exact_pass_cases,
        "exact_pass_pct": s.exact_pass_pct,
        "tp": s.tp,
        "fp": s.fp,
        "fn": s.fn,
        "decoy_fp": s.decoy_fp,
        "wild_caller_fp": s.wild_caller_fp,
        "closed_world_fn": s.closed_world_fn,
        "precision_pct": s.precision_pct,
        "recall_pct": s.recall_pct,
        "f1_pct": s.f1_pct,
        "whole_tp": s.whole_tp,
        "whole_fp": s.whole_fp,
        "whole_fn": s.whole_fn,
        "whole_precision_pct": s.whole_precision_pct,
        "whole_recall_pct": s.whole_recall_pct,
        "whole_f1_pct": s.whole_f1_pct,
    }


def _suite_to_dict(score: SuiteCGScore) -> dict[str, object]:
    return {
        "overall": _cat_to_dict(score.overall),
        "anchor_tier": _cat_to_dict(score.anchor_tier),
        "core_2hop_tier": _cat_to_dict(score.core_2hop_tier),
        "closed_world_d1_d6": _cat_to_dict(score.closed_world_d1_d6),
        "by_category": {cat: _cat_to_dict(s) for cat, s in score.by_category.items()},
    }


def _norm_type_row(raw: Mapping[str, object]) -> dict[str, float]:
    n_sites = float(raw.get("evaluated_sites", 0.0) or 0.0)
    if "exact_match_covered_pct" in raw:
        return {
            "evaluated_sites": n_sites,
            "coverage_pct": float(raw.get("coverage_pct", 0.0)) / 100.0,
            "exact_match_covered": float(raw.get("exact_match_covered_pct", 0.0)) / 100.0,
            "sound_subset_match_covered": float(raw.get("sound_subset_match_covered_pct", 0.0)) / 100.0,
            "partial_base_match_covered": float(raw.get("partial_base_match_covered_pct", 0.0)) / 100.0,
            "overall_exact_recall": float(raw.get("overall_exact_recall_pct", 0.0)) / 100.0,
            "overall_base_recall": float(raw.get("overall_base_recall_pct", 0.0)) / 100.0,
            "mean_type_width": float(raw.get("mean_type_width", 0.0)),
        }
    return {
        "evaluated_sites": n_sites,
        "coverage_pct": float(raw.get("non_trivial_coverage", raw.get("coverage_pct", 0.0))),
        "exact_match_covered": float(raw.get("exact_match_covered", 0.0)),
        "sound_subset_match_covered": float(raw.get("sound_subset_match_covered", 0.0)),
        "partial_base_match_covered": float(raw.get("partial_base_match_covered", 0.0)),
        "overall_exact_recall": float(raw.get("overall_exact_recall", 0.0)),
        "overall_base_recall": float(raw.get("overall_base_recall", 0.0)),
        "mean_type_width": float(raw.get("mean_type_width", raw.get("mean_type_set_width", 0.0))),
    }


def _row_counts(r: Mapping[str, float]) -> tuple[int, int, int, int, int, int, float]:
    ns = int(round(r["evaluated_sites"]))
    cs = int(round(r["coverage_pct"] * r["evaluated_sites"]))
    ex = int(round(r["overall_exact_recall"] * r["evaluated_sites"]))
    bs = int(round(r["overall_base_recall"] * r["evaluated_sites"]))
    sb = int(round(r["sound_subset_match_covered"] * cs))
    pb = int(round(r["partial_base_match_covered"] * cs))
    return ns, cs, ex, bs, sb, pb, r["mean_type_width"] * cs


def _pct_or_zero(num: float, den: int) -> float:
    return round(100.0 * num / den, 2) if den > 0 else 0.0


def _aggregate_type_metrics(rows: Sequence[Mapping[str, object]]) -> dict[str, object]:
    tot_s = cov_s = ex_h = bs_h = sb_h = pb_h = 0
    w_num = 0.0
    zero_leak = True
    for raw in rows:
        if raw.get("zero_annotation_leakage_verified") is False:
            zero_leak = False
        ns, cs, ex, bs, sb, pb, wn = _row_counts(_norm_type_row(raw))
        tot_s, cov_s, ex_h, bs_h = tot_s + ns, cov_s + cs, ex_h + ex, bs_h + bs
        sb_h, pb_h, w_num = sb_h + sb, pb_h + pb, w_num + wn
    return {
        "evaluated_sites": float(tot_s),
        "covered_sites": float(cov_s),
        "coverage_pct": _pct_or_zero(cov_s, tot_s),
        "exact_match_covered_pct": _pct_or_zero(ex_h, cov_s),
        "sound_subset_match_covered_pct": _pct_or_zero(max(sb_h, ex_h), cov_s),
        "partial_base_match_covered_pct": _pct_or_zero(max(pb_h, sb_h, ex_h), cov_s),
        "overall_exact_recall_pct": _pct_or_zero(ex_h, tot_s),
        "overall_base_recall_pct": _pct_or_zero(bs_h, tot_s),
        "mean_type_width": round(w_num / cov_s, 3) if cov_s > 0 else 0.0,
        "zero_annotation_leakage_verified": zero_leak,
    }


def _run_one_case(
    case: PyDySemCase,
    preset: AblationPreset,
    llm_client: LLMProviderClient,
    cache_path: str,
    model_id: str,
    include_types: bool,
) -> tuple[str, set[tuple[str, str]], dict[str, object], dict[str, int], int, bool]:
    with isolated_case_workspace(case) as staged:
        cfg = replace(build_preset_config(preset, 50_000, cache_path), llm_model_id=model_id)
        details: dict[str, object] = {}
        DyPyBenchBatchRunner().run_single_project(str(staged), cfg, llm_client, detail_out=details)
        edges = {
            canonical_call_pair(e.caller_scope, e.callee_qualname)
            for e in details.get("edges", frozenset())  # type: ignore[union-attr]
        }
        act_raw = details.get("activation_dict", {})
        act = act_raw if isinstance(act_raw, Mapping) else {}
        cnts = {
            k: int(act.get(k, 0))
            for k in (
                "inductive_gate_checked",
                "inductive_gate_accepted",
                "open_seed_accepted",
                "galois_partitions_applied",
            )
        }
        keys_used = int(details.get("llm_cache_keys_used", 0))  # type: ignore[call-overload]
        real_api = bool(details.get("all_cache_from_real_api", False))
        t_metrics: dict[str, object] = (
            dict(evaluate_sidecar_types_for_case(case, details.get("types", ())))  # type: ignore[arg-type]
            if include_types
            else {"evaluated_sites": 0.0, "zero_annotation_leakage_verified": True}
        )
        return case.case_id, edges, t_metrics, cnts, keys_used, real_api


def _sum_case_items(
    items: Sequence[tuple[str, set[tuple[str, str]], dict[str, object], dict[str, int], int, bool]]
) -> tuple[dict[str, set[tuple[str, str]]], list[dict[str, object]], dict[str, int], int, bool]:
    preds: dict[str, set[tuple[str, str]]] = {}
    t_rows: list[dict[str, object]] = []
    totals = dict.fromkeys(
        ("inductive_gate_checked", "inductive_gate_accepted", "open_seed_accepted", "galois_partitions_applied"),
        0,
    )
    tot_keys = 0
    all_real = True
    for cid, edges, tm, cnts, k_used, is_real in items:
        preds[cid] = edges
        t_rows.append(tm)
        for k, v in cnts.items():
            totals[k] += v
        tot_keys += k_used
        if k_used > 0 and not is_real:
            all_real = False
    return preds, t_rows, totals, tot_keys, (tot_keys > 0 and all_real)


def _evaluate_preset_on_suite(
    cases: Sequence[PyDySemCase],
    preset: AblationPreset,
    *,
    client: LLMProviderClient | None = None,
    cache_path: str = ":memory:",
    model_id: str = "deterministic-mock",
    workers: int = 1,
    include_types: bool = True,
) -> tuple[dict[str, object], SuiteCGScore]:
    llm_client = client if client is not None else _CacheOnlyClient()
    if workers > 1 and cache_path == ":memory:":
        with ThreadPoolExecutor(max_workers=workers) as pool:
            items = list(pool.map(lambda c: _run_one_case(c, preset, llm_client, cache_path, model_id, include_types), cases))
    else:
        items = [_run_one_case(c, preset, llm_client, cache_path, model_id, include_types) for c in cases]
    preds, t_rows, totals, tot_keys, all_real = _sum_case_items(items)
    checked, accepted = totals["inductive_gate_checked"], totals["inductive_gate_accepted"]
    rejected = max(0, checked - accepted)
    suite_sc = _score_selected_cases(cases, preds)
    entry: dict[str, object] = {
        "preset": preset.value,
        "model_id": model_id,
        "llm_cache_keys_used": tot_keys,
        "all_cache_from_real_api": all_real,
        "callgraph": _suite_to_dict(suite_sc),
        "types": _aggregate_type_metrics(t_rows),
        "stage_activations": totals,
        "proof_gate": {
            "inductive_gate_checked": checked,
            "inductive_gate_accepted": accepted,
            "inductive_gate_intercepted": rejected,
            "interception_rate_pct": _pct_or_zero(rejected, checked),
        },
    }
    return entry, suite_sc


def _find_ext_case_json(ext_dir: Path, category_sub: str, tool: str, case_id: str) -> Path | None:
    nested_dir = ext_dir / category_sub / case_id
    if nested_dir.is_dir():
        direct = nested_dir / f"{tool}.json"
        if direct.is_file():
            return direct
        prefixed = sorted(nested_dir.glob(f"*_{tool}.json"))
        if prefixed:
            return prefixed[0]
    flat = ext_dir / tool / f"{case_id}.json"
    return flat if flat.is_file() else None


def _load_one_ext_cg(
    ext_dir: Path, tool: str, cases: Sequence[PyDySemCase]
) -> tuple[dict[str, object], SuiteCGScore] | None:
    cat_sub = "poto" if tool == "poto" else "callgraph"
    has_flat = (ext_dir / tool).is_dir()
    if not ((ext_dir / cat_sub).is_dir() or has_flat):
        return None
    preds: dict[str, set[tuple[str, str]]] = {}
    solved = 0
    found = False
    for case in cases:
        p = _find_ext_case_json(ext_dir, cat_sub, tool, case.case_id)
        if p is not None:
            found = True
            rep = load_external_baseline_report(p)
            solved += int(rep.status == "OK")
            preds[case.case_id] = set(rep.edge_pairs)
        else:
            preds[case.case_id] = set()
    if not (found or has_flat):
        return None
    suite_sc = _score_selected_cases(cases, preds)
    return {"solved_cases": solved, "callgraph": _suite_to_dict(suite_sc)}, suite_sc


def _load_one_ext_type(ext_dir: Path, tool: str, cases: Sequence[PyDySemCase]) -> dict[str, object] | None:
    has_flat = (ext_dir / tool).is_dir()
    if not ((ext_dir / "reveal_type").is_dir() or has_flat):
        return None
    rows: list[dict[str, object]] = []
    solved = 0
    found = False
    for case in cases:
        p = _find_ext_case_json(ext_dir, "reveal_type", tool, case.case_id)
        if p is not None:
            found = True
            rep = load_external_baseline_report(p)
            raw = json.loads(p.read_text(encoding="utf-8"))
            solved += int(rep.status == "OK")
            row = dict(evaluate_sidecar_types_for_case(case, rep.types))
            if raw.get("zero_annotation_leakage_verified") is False:
                row["zero_annotation_leakage_verified"] = False
            rows.append(row)
    return {"solved_cases": solved, "types": _aggregate_type_metrics(rows)} if (found or has_flat) else None


def _load_external_pydysem(
    ext_dir: Path, cases: Sequence[PyDySemCase]
) -> tuple[dict[str, object], dict[str, SuiteCGScore]]:
    cg_out: dict[str, object] = {}
    cg_scores: dict[str, SuiteCGScore] = {}
    for t in EXTERNAL_CG_TOOLS:
        loaded = _load_one_ext_cg(ext_dir, t, cases)
        if loaded is not None:
            cg_out[t], cg_scores[t] = loaded
    ty_out = {t: r for t in EXTERNAL_TYPE_TOOLS if (r := _load_one_ext_type(ext_dir, t, cases)) is not None}
    return {"callgraph_baselines": cg_out, "type_baselines": ty_out}, cg_scores


def _wanted_presets(raw_presets: Sequence[str] | None) -> set[str] | None:
    if not raw_presets:
        return None
    return {s.strip() for tok in raw_presets for s in tok.split(",") if s.strip()}


def _compute_mcnemar_summary(
    ext_scores: Mapping[str, SuiteCGScore],
    det_scores: Mapping[str, SuiteCGScore],
    llm_scores: Mapping[str, Mapping[str, SuiteCGScore]],
) -> dict[str, object]:
    out: dict[str, object] = {}
    if "Target-1B" in det_scores and "pycg2" in ext_scores:
        out["Target-1B_vs_pycg2"] = exact_mcnemar_test(det_scores["Target-1B"], ext_scores["pycg2"])
    if "Target-1B" in det_scores and "Ablation-Weak-Update" in det_scores:
        out["Target-1B_vs_Weak-Update"] = exact_mcnemar_test(det_scores["Target-1B"], det_scores["Ablation-Weak-Update"])
    for mkey, mdict in llm_scores.items():
        if "Target-Full" in mdict and "Target-1B" in det_scores:
            out[f"{mkey}:Target-Full_vs_Target-1B"] = exact_mcnemar_test(mdict["Target-Full"], det_scores["Target-1B"])
        if "Target-Full" in mdict and "pycg2" in ext_scores:
            out[f"{mkey}:Target-Full_vs_pycg2"] = exact_mcnemar_test(mdict["Target-Full"], ext_scores["pycg2"])
    return out


def _compute_d7_fp_deltas(
    ours_det: Mapping[str, object], ours_llm: Mapping[str, Mapping[str, object]]
) -> dict[str, int]:
    d7_1b_fp = int(ours_det["Target-1B"]["callgraph"]["by_category"]["D7"]["fp"]) if "Target-1B" in ours_det else 0  # type: ignore[index]
    deltas: dict[str, int] = {}
    for model_key, mdict in ours_llm.items():
        for pname in ("Target-2B", "Target-2C", "Target-Full"):
            if pname in mdict:
                fp_val = int(mdict[pname]["callgraph"]["by_category"]["D7"]["fp"])  # type: ignore[index]
                deltas[f"{model_key}:{pname}"] = max(0, d7_1b_fp - fp_val)
    return deltas


def run_matrix(args: argparse.Namespace) -> dict[str, object]:
    lock_path = Path(args.lock_file) if getattr(args, "lock_file", None) else None
    if lock_path is not None:
        acquire_eval_lock(lock_path)
    try:
        tree_sha = compute_analyzer_tree_sha256()
        all_cases = discover_pydysem_cases()
        limit = int(getattr(args, "limit_cases", 0) or 0)
        cases = all_cases[:limit] if limit > 0 else all_cases
        wanted = _wanted_presets(getattr(args, "presets", None))
        ext, ext_scores = _load_external_pydysem(Path(args.ext_dir), cases)

        ours_det: dict[str, object] = {}
        det_scores: dict[str, SuiteCGScore] = {}
        for p in DETERMINISTIC_PRESETS:
            if wanted is None or p.value in wanted:
                ent, sc = _evaluate_preset_on_suite(cases, p, workers=args.workers)
                ours_det[p.value], det_scores[p.value] = ent, sc

        ours_llm: dict[str, dict[str, object]] = {}
        llm_scores: dict[str, dict[str, SuiteCGScore]] = {}
        wanted_models = _wanted_presets(getattr(args, "models", None))
        for model_key, (cred_attr, cache_attr) in MODEL_SPECS.items():
            if wanted_models is not None and model_key not in wanted_models:
                continue
            client, eff_model = _build_client(getattr(args, cred_attr, None), model_key)
            cache_arg = getattr(args, cache_attr, None) or ":memory:"
            ours_llm[model_key] = {}
            llm_scores[model_key] = {}
            for p in LLM_PRESETS:
                if wanted is None or p.value in wanted:
                    ent, sc = _evaluate_preset_on_suite(
                        cases, p, client=client, cache_path=cache_arg, model_id=eff_model, workers=1
                    )
                    ours_llm[model_key][p.value], llm_scores[model_key][p.value] = ent, sc

        d7_deltas = _compute_d7_fp_deltas(ours_det, ours_llm)
        payload: dict[str, object] = {
            "benchmark": "PyDySem-2.0",
            "schema_version": "pydysem_v2",
            "analyzer_tree_sha256": tree_sha,
            "total_cases": len(cases),
            "category_counts": dict(CATEGORY_EXPECTED_COUNTS),
            "external": ext,
            "deterministic_presets": ours_det,
            "llm_presets": ours_llm,
            "mcnemar_tests": _compute_mcnemar_summary(ext_scores, det_scores, llm_scores),
            "d7_post_loop_and_context_fp_reduced": d7_deltas,
            "c6_post_loop_and_context_fp_reduced": d7_deltas,
        }
        out_path = Path(args.out_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        return payload
    finally:
        if lock_path is not None:
            release_eval_lock(lock_path)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Evaluate PyDySem-2.0 160-case call-graph and sidecar-type matrix.")
    ap.add_argument("--runs-dir", default="runs/s9_1_pydysem_v2")
    ap.add_argument("--ext-dir", default="runs/s9_1_external_baselines/pydysem_v2_160")
    ap.add_argument("--gemini-creds", default=None)
    ap.add_argument("--deepseek-creds", default=None)
    ap.add_argument("--gemini-cache", default="runs/pydysem_v2_gemini_cache.sqlite3")
    ap.add_argument("--deepseek-cache", default="runs/pydysem_v2_deepseek_cache.sqlite3")
    ap.add_argument("--out-json", default="runs/s9_1_pydysem_v2/pydysem_v2_160_results.json")
    ap.add_argument("--lock-file", default="/working_dir/c_16003862f50f5239/s9_1_eval.pid")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--limit-cases", type=int, default=0)
    ap.add_argument("--presets", nargs="+", default=None)
    ap.add_argument("--models", nargs="+", default=None)
    return ap.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    run_matrix(_parse_args(argv))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
