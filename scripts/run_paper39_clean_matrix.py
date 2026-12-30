#!/usr/bin/env python3
"""Execute the locked 39-project PythonStAn experiment tiers under a single tree hash."""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import multiprocessing as mp
import os
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from functools import partial
from hashlib import sha256
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter, sleep
from typing import Any, Final

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pythonstan.clients_and_eval import (
    adversarial_soundness_eval as adv_eval, call_graph_client as cgc, config as eval_cfg,
    dypybench_runner as runner_mod, failure_taxonomy as tax_mod, masked_type_evaluator as masked_mod,
)
from pythonstan.clients_and_eval.dynamic_truth_tracer import DynamicTraceBundle
from pythonstan.frontend.ast_loader import discover_project_py_files, load_python_ast
from pythonstan.frontend.symbol_index import module_qualname_from_path
from pythonstan.tcb_core.errors import FrontendSyntaxIsolationError
from pythonstan.untrusted_llm import budget_and_cache as bc, live_api_adapter as live_api

REPO_ROOT: Final = Path(__file__).resolve().parents[1]
DEFAULT_EVAL_ROOT: Final = "/working_dir/c_63465b03dddf41a3/workspace_eval/DyPyBench_Evaluation"
SMOKE3_IDS, DEV6_IDS = (4, 48, 50), (10, 17, 23, 28, 31, 50)
ALL_PRESETS: Final = tuple(p.value for p in eval_cfg.AblationPreset)
CORE_8_PRESETS: Final = ("Target-0", "Target-1A", "Target-1B", "Target-2A", "Target-2B", "Target-2C", "Target-Full", "Pure-LLM")
MASKED_PRESETS: Final = ("Target-0", "Target-1B", "Target-2B", "Target-2C", "Target-Full", "Pure-LLM", "Ungated-Slice-LLM", "Ablation-Exhaustive-AI", "Ablation-Weak-Update", "Target-1B-NoBackfill", "Ablation-Heuristic-Fixed", "Ablation-Uniform-Full")
LLM_PRESETS: Final = frozenset(("Target-2A", "Target-2B", "Target-2C", "Target-Full", "Pure-LLM", "Ungated-Slice-LLM"))
NON_T0_SUP: Final = frozenset(("Target-0", "Target-1A", "Pure-LLM", "Ungated-Slice-LLM", "Ablation-Weak-Update", "Target-1B-NoBackfill", "Ablation-Exhaustive-AI"))
OFFLINE_MODELS: Final = frozenset(("deterministic-mock", "recorded-v2"))
FinishHook = Callable[[dict[str, Any], dict[str, Any] | None, int | None, float], None]

def _sum_int(rows: Iterable[Mapping[str, Any]], key: str) -> int:
    return sum(int(row.get(key, 0) or 0) for row in rows)
def _ratio(num: int, den: int) -> float:
    return num / den if den else 0.0
def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))
def _write_json(path: Path, data: object) -> None:
    tmp = path.with_suffix(f"{path.suffix}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
def _resolve_cache_db(args: argparse.Namespace) -> str:
    db = Path(args.cache_db).resolve() if args.cache_db else (args.runs_dir.resolve() / "llm_response_cache.sqlite3")
    db.parent.mkdir(parents=True, exist_ok=True)
    return str(db)
def _is_source_artifact(path: Path) -> bool:
    return path.is_file() and not path.is_symlink() and "__pycache__" not in path.parts and path.suffix != ".pyc"
def compute_analyzer_tree_sha256(repo_root: Path = REPO_ROOT) -> str:
    """Compute deterministic SHA-256 across pythonstan/ and stubs/ source files."""
    digest, files = sha256(), list[tuple[str, Path]]()
    for folder in ("pythonstan", "stubs"):
        if (base := repo_root / folder).is_dir():
            files.extend((p.relative_to(repo_root).as_posix(), p) for p in base.rglob("*") if _is_source_artifact(p))
    for rel_posix, path in sorted(files):
        digest.update(rel_posix.encode("utf-8") + b"\0" + sha256(path.read_bytes()).digest() + b"\0")
    return digest.hexdigest()
def _pid_alive(pid: int) -> bool:
    try:
        if pid > 0:
            os.kill(pid, 0)
        return pid > 0
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
def acquire_eval_lock(lock_path: Path) -> None:
    """Acquire exclusive PID lock or raise RuntimeError if an active evaluation holds it."""
    my_pid = os.getpid()
    if lock_path.is_file():
        raw = lock_path.read_text(encoding="utf-8").strip()
        old_pid = int(raw) if raw.isdecimal() else -1
        if old_pid != my_pid and _pid_alive(old_pid):
            raise RuntimeError(f"Active evaluation process {old_pid} already holds {lock_path}")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text(f"{my_pid}\n", encoding="utf-8")
def release_eval_lock(lock_path: Path) -> None:
    """Remove the PID lock file only if owned by the current process."""
    if lock_path.is_file() and lock_path.read_text(encoding="utf-8").strip() == str(os.getpid()):
        lock_path.unlink(missing_ok=True)
def _norm_ds_ep(eff: str, ep: str) -> str:
    return f"{ep.rstrip('/')}/chat/completions" if (eff.startswith("deepseek") and ep and not ep.rstrip("/").endswith("/chat/completions")) else ep
def _load_llm_config(model_id: str, creds_file: str | None) -> live_api.LLMProviderConfig:
    if not creds_file:
        return live_api.LLMProviderConfig.from_environment(model_id)
    creds = _read_json(Path(creds_file))
    eff = model_id or str(creds.get("model_id", "gemini-3.8-flash"))
    key, ep = str(creds.get("api_key", "")), _norm_ds_ep(eff, str(creds.get("endpoint", "")))
    os.environ.update({k: v for k, v in (("PYTHONSTAN_LLM_API_KEY", key), ("PYTHONSTAN_LLM_ENDPOINT", ep)) if v})
    if not (ep or key):
        return live_api.LLMProviderConfig.from_environment(eff)
    return live_api.LLMProviderConfig(eff, ep, key, timeout_seconds=60.0) if eff.startswith("deepseek") else live_api.LLMProviderConfig(eff, ep, key)
def _prepare_run_dir(runs_root: Path, tree_sha: str) -> Path:
    run_dir, latest = runs_root / tree_sha, runs_root / "latest"
    (run_dir / "cells").mkdir(parents=True, exist_ok=True)
    if latest.is_symlink() or latest.is_file():
        latest.unlink()
    latest.symlink_to(tree_sha)
    return run_dir
def _parse_csv_tokens(items: Sequence[str] | None) -> tuple[str, ...]:
    return tuple(s for item in (items or ()) for tok in item.split(",") if (s := tok.strip()))
def _load_eval_catalog(eval_root: Path) -> tuple[tuple[int, ...], dict[int, dict[str, Any]], dict[str, Any], dict[str, Any]]:
    sel, manifest = _read_json(eval_root / "selection.json"), _read_json(eval_root / "manifest.json")
    return tuple(map(int, sel["paper_project_ids"])), {int(r["project_id"]): dict(r) for r in manifest["projects"]}, _read_json(eval_root / "canonical_call_truth.json"), _read_json(eval_root / "canonical_runtime_type_truth.json")
def _poly_stats(edges: Iterable[cgc.NormalizedCallEdge], truth_pairs: Iterable[tuple[str, str]], pid: int) -> dict[str, Any]:
    raw_sites: dict[str, list[str]] = {}
    for e in edges:
        raw_sites.setdefault(f"{e.caller_module}|{e.caller_scope}|{e.callsite_line}", []).append(e.callee_qualname)
    folded = {k: runner_mod.fold_constructor_companions(v) for k, v in raw_sites.items()}
    fanouts, poly = {k: len(v) for k, v in folded.items() if v}, {k: list(v) for k, v in sorted(folded.items()) if len(v) >= 2}
    kept = [e for e in edges if cgc.canonical_call_pair("", e.callee_qualname)[1] in folded.get(f"{e.caller_module}|{e.caller_scope}|{e.callsite_line}", ())]
    cands = [list(c) for c in tax_mod.review_candidate_coordinates(kept, truth_pairs, sample_size=40, seed=42 + pid)]
    return {"callsite_fanouts": fanouts, "poly_callsites": poly, "mono_callsite_count": list(fanouts.values()).count(1), "poly_callsite_count": len(poly), "mean_own_poly_fanout": mean(map(len, poly.values())) if poly else 0.0, "unobserved_poly_candidates": cands}
def _base_cell(payload: Mapping[str, Any], status: str, wall_sec: float) -> dict[str, Any]:
    pid, preset, is_llm = int(payload["pid"]), str(payload["preset"]), str(payload["preset"]) in LLM_PRESETS
    norm_calls = {cgc.canonical_call_pair(str(a), str(b)) for a, b in payload["call_truth"]}
    return {
        "analyzer_tree_sha256": payload["tree_sha"], "project_id": pid, "project_name": payload["project_name"], "cohort": "Dev-6" if pid in DEV6_IDS else "Holdout-33",
        "loc": 0, "preset": preset, "status": status, "anytime_budget_capped": wall_sec > float(payload["soft_timeout"]), "wall_sec": wall_sec, "analysis_cpu_sec": wall_sec,
        "slice_ratio": 0.0, "per_query_cpu_ms": 0.0, "llm_api_cold_sec": 0.0, "peak_rss_mb": 0.0, "llm_model_id": str(payload["model_id"]) if is_llm else "",
        "from_real_api": False if is_llm else None, "llm_cache_keys_used": 0, "prompt_tokens": 0, "completion_tokens": 0, "llm_tokens_used": 0, "estimated_cost_usd": 0.0,
        "truth_edges": len(norm_calls), "hit_edges": 0, "cg_recall": 0.0, "matched_truth_pairs": [], "static_edges": [], "total_exported_edges": 0, "heur_edges": 0, "closed_fn_bugs": 0,
        "open_port_slots": None, "total_queried_slots": None, "open_port_ratio": None, "anchor_fanouts": {}, "callsite_fanouts": {}, "poly_callsites": {},
        "mono_callsite_count": 0, "poly_callsite_count": 0, "mean_own_poly_fanout": 0.0, "unobserved_poly_candidates": [],
        "stage_activation_counters": {}, "certsynth_diagnostics": None, "triage_diagnostics": None, "tdyn_obs_count": 0, "tdyn_type_recall": None, "tdyn_type_coverage": None,
    }
def _real_flag(preset: str, model_id: str, keys: int, cache_real: bool) -> bool | None:
    return None if preset not in LLM_PRESETS else (False if model_id in OFFLINE_MODELS else (cache_real if keys > 0 else True))
def _est_cost(preset: str, model_id: str, pt: int, ct: int) -> float:
    return round(((0.14 * pt + 0.28 * ct) if model_id.startswith("deepseek") else (0.15 * pt + 0.60 * ct)) / 1e6, 6) if preset in LLM_PRESETS else 0.0
def _cell_worker(payload: dict[str, Any], result_path: str) -> None:
    pid, preset, llm_cfg = int(payload["pid"]), str(payload["preset"]), _load_llm_config(str(payload["model_id"]), payload.get("creds_file"))
    calls, base_hits = frozenset((str(a), str(b)) for a, b in payload["call_truth"]), frozenset((str(a), str(b)) for a, b in payload.get("baseline_hit_pairs", ()))
    types = {(str(m), str(s), str(v)): frozenset(map(str, ns)) for m, s, v, ns in payload["type_truth"]}
    truth = DynamicTraceBundle(str(payload["project_name"]), calls, types, 0, False)
    cfg, details = replace(eval_cfg.build_preset_config(eval_cfg.AblationPreset(preset), 50_000, str(payload["cache_db"])), llm_model_id=llm_cfg.model_id), dict[str, Any]()
    m = runner_mod.DyPyBenchBatchRunner(None if preset == "Ablation-Exhaustive-AI" else 200).run_single_project(str(payload["project_root"]), cfg, live_api.create_llm_client_from_config(llm_cfg), truth, detail_out=details, baseline_hit_pairs=base_hits)
    edges, norm_truth = details.get("edges", frozenset()), frozenset(cgc.canonical_call_pair(a, b) for a, b in calls)
    norm_static = {cgc.canonical_call_pair(e.caller_scope, e.callee_qualname) for e in edges}
    matched, pt, ct, keys = sorted(map(list, norm_static & norm_truth)), int(details.get("prompt_tokens", 0)), int(details.get("completion_tokens", 0)), int(details.get("llm_cache_keys_used", 0))
    tdyn_obs, heur_cnt, cpu_sec = sum(map(len, types.values())), sum(e.provenance == "HeuristicSeed" for e in edges), max(0.0, m.wall_time_sec - float(details.get("live_http_wait_sec", 0.0)))
    _write_json(Path(result_path), _base_cell(payload, m.status, m.wall_time_sec) | _poly_stats(edges, norm_truth, pid) | {
        "loc": m.loc, "analysis_cpu_sec": cpu_sec, "anytime_budget_capped": cpu_sec > float(payload["soft_timeout"]),
        "slice_ratio": float(details.get("slice_ratio", 0.0)), "per_query_cpu_ms": float(details.get("per_query_cpu_ms", 0.0)),
        "llm_api_cold_sec": float(details.get("llm_api_cold_sec", 0.0)), "peak_rss_mb": m.peak_rss_mb,
        "llm_model_id": llm_cfg.model_id if preset in LLM_PRESETS else "", "from_real_api": _real_flag(preset, llm_cfg.model_id, keys, bool(details.get("all_cache_from_real_api"))),
        "llm_cache_keys_used": keys, "prompt_tokens": pt, "completion_tokens": ct, "llm_tokens_used": max(m.llm_tokens_used, pt + ct), "estimated_cost_usd": _est_cost(preset, llm_cfg.model_id, pt, ct),
        "hit_edges": len(matched), "cg_recall": m.cg_recall, "matched_truth_pairs": matched, "static_edges": sorted(map(list, norm_static)), "total_exported_edges": len(edges), "heur_edges": heur_cnt,
        "closed_fn_bugs": m.closed_fn_bugs, "open_port_slots": m.open_port_slots, "total_queried_slots": m.total_queried_slots, "open_port_ratio": m.open_port_ratio,
        "anchor_fanouts": details.get("anchor_fanouts", {}), "stage_activation_counters": details.get("activation_dict", {}), "certsynth_diagnostics": details.get("certsynth_diagnostics"),
        "triage_diagnostics": details.get("triage_diagnostics"), "tdyn_obs_count": tdyn_obs, "tdyn_type_recall": m.type_recall if tdyn_obs else None, "tdyn_type_coverage": m.type_coverage if tdyn_obs else None,
    })
def _reap_proc(proc: Any, res_file: Path, timed_out: bool) -> tuple[dict[str, Any] | None, int | None]:
    if timed_out:
        proc.terminate()
        proc.join(timeout=3.0)
        if proc.is_alive():
            proc.kill()
    proc.join(timeout=5.0)
    res = _read_json(res_file) if (not timed_out and proc.exitcode == 0 and res_file.is_file()) else None
    return res, (-124 if timed_out else proc.exitcode)
def _run_spawn_batch(tasks: Sequence[dict[str, Any]], worker_fn: Any, workers: int, hard_timeout: float, on_finish: FinishHook | None = None) -> list[tuple[dict[str, Any], dict[str, Any] | None, int | None, float]]:
    ctx, pending = mp.get_context("spawn"), list(reversed(list(enumerate(tasks))))
    active: list[tuple[dict[str, Any], Any, Path, float]] = []
    finished: list[tuple[dict[str, Any], dict[str, Any] | None, int | None, float]] = []
    with TemporaryDirectory(prefix="p39_ipc_") as ipc_dir:
        while pending or active:
            while pending and len(active) < workers:
                idx, task = pending.pop()
                res_file = Path(ipc_dir) / f"res_{idx}.json"
                proc = ctx.Process(target=worker_fn, args=(task, str(res_file)))
                proc.start()
                active.append((task, proc, res_file, perf_counter()))
            running = []
            for task, proc, res_file, t0 in active:
                if proc.is_alive() and (perf_counter() - t0) <= hard_timeout:
                    running.append((task, proc, res_file, t0))
                else:
                    elapsed = perf_counter() - t0
                    res, code = _reap_proc(proc, res_file, proc.is_alive())
                    if on_finish is not None:
                        on_finish(task, res, code, elapsed)
                    finished.append((task, res, code, elapsed))
            active = running
            if active:
                sleep(0.05)
    return finished
def _fanout_ratio_on_p0(cells: Mapping[tuple[int, str], Mapping[str, Any]], pids: Sequence[int], key: str) -> tuple[float, float, float]:
    sum_0 = sum_f = cnt = 0
    for pid in pids:
        m0, mf = cells[(pid, "Target-0")].get(key, {}), cells[(pid, "Target-Full")].get(key, {})
        for site, c0 in (m0.items() if isinstance(m0, dict) else ()):
            if isinstance(c0, int) and c0 >= 2:
                cnt, sum_0, raw_f = cnt + 1, sum_0 + c0, (mf.get(site, 1) if isinstance(mf, dict) else 1)
                sum_f += max(1, int(raw_f)) if isinstance(raw_f, int) else 1
    return (sum_0 / cnt, sum_f / cnt, sum_f / sum_0) if cnt else (0.0, 0.0, 1.0)
def _load_dev6_cells(cells_dir: Path, tree_sha: str) -> dict[tuple[int, str], dict[str, Any]]:
    pairs = ((i, pr, cells_dir / f"cell_p{i}_{pr}.json") for i in DEV6_IDS for pr in CORE_8_PRESETS)
    rows = ((i, pr, _read_json(p)) for i, pr, p in pairs if p.is_file())
    return {(i, pr): r for i, pr, r in rows if r.get("analyzer_tree_sha256") == tree_sha}
def _dev6_llm_and_act(cells: Mapping[tuple[int, str], Mapping[str, Any]]) -> tuple[int, int, int, int, bool]:
    acts = [c["stage_activation_counters"] for c in cells.values() if isinstance(c.get("stage_activation_counters"), dict)]
    llm_cells = [c for (_, pr), c in cells.items() if pr in LLM_PRESETS]
    llm_keys = _sum_int(llm_cells, "llm_cache_keys_used")
    return _sum_int(acts, "open_seed_accepted"), _sum_int(acts, "inductive_gate_accepted"), _sum_int(acts, "galois_partitions_applied"), llm_keys, (llm_keys > 0 and all(c.get("from_real_api") is True for c in llm_cells))
def evaluate_dev6_gate_receipt(cells_dir: Path, tree_sha: str) -> dict[str, Any]:
    """Verify the four hard Dev-6 admission gates across all 48 Dev-6 cells."""
    cells = _load_dev6_cells(cells_dir, tree_sha)
    if len(cells) != 48 or not all(c.get("status") == "OK" for c in cells.values()):
        gates = dict.fromkeys(("gate1_zero_closed_fn", "gate2_monotone_macro_recall", "gate3_poly_fanout_drop_15pct", "gate4_stage3_active_and_real_api"), False)
        return {"analyzer_tree_sha256": tree_sha, "passed": False, "gates": gates, "metrics": {"cells_complete": len(cells)}}
    closed_ok = _sum_int([c for (_, pr), c in cells.items() if pr != "Pure-LLM"], "closed_fn_bugs") == 0
    r0, r1, rf = (mean([float(cells[(i, pr)]["cg_recall"]) for i in DEV6_IDS]) for pr in ("Target-0", "Target-1B", "Target-Full"))
    cs_0, cs_f, cs_r = _fanout_ratio_on_p0(cells, DEV6_IDS, "callsite_fanouts")
    an_0, an_f, an_r = _fanout_ratio_on_p0(cells, DEV6_IDS, "anchor_fanouts")
    eff_r, (seed_acc, ind_acc, gal_acc, llm_keys, real_ok) = min(cs_r, an_r), _dev6_llm_and_act(cells)
    gates = {"gate1_zero_closed_fn": closed_ok, "gate2_monotone_macro_recall": rf > r1 > r0, "gate3_poly_fanout_drop_15pct": eff_r <= 0.85, "gate4_stage3_active_and_real_api": min(seed_acc, ind_acc, gal_acc) > 0 and real_ok}
    metrics = {"cells_complete": 48, "macro_recall_0": r0, "macro_recall_1b": r1, "macro_recall_full": rf, "callsite_poly_fanout_0": cs_0, "callsite_poly_fanout_full": cs_f, "callsite_poly_fanout_ratio": cs_r, "anchor_poly_fanout_0": an_0, "anchor_poly_fanout_full": an_f, "anchor_poly_fanout_ratio": an_r, "effective_poly_fanout_ratio": eff_r, "open_seed_accepted": seed_acc, "inductive_gate_accepted": ind_acc, "galois_partitions_applied": gal_acc, "llm_cache_keys_used": llm_keys, "all_llm_from_real_api": real_ok}
    return {"analyzer_tree_sha256": tree_sha, "passed": all(gates.values()), "gates": gates, "metrics": metrics}
def _enforce_holdout_unlock(run_dir: Path, tree_sha: str, unlock_flag: bool, dag_ledger: Path | None) -> None:
    receipt = _read_json(rp) if (rp := run_dir / "dev6_gate_receipt.json").is_file() else {}
    if receipt.get("analyzer_tree_sha256") != tree_sha or receipt.get("passed") is not True:
        raise PermissionError("Holdout locked: dev6_gate_receipt.json missing or not passed for current tree SHA-256")
    if not unlock_flag and not (dag_ledger and dag_ledger.is_file() and _read_json(dag_ledger).get("holdout33_unlocked") is True):
        raise PermissionError("Holdout locked: require --unlock-holdout33 or dag_state.json holdout33_unlocked=true")
def _pack_masked_cell(sc: Mapping[str, float], tot_t: int, n_s: int) -> dict[str, Any]:
    cov, ex_h = round(sc["non_trivial_coverage"] * n_s), round(sc["overall_exact_recall"] * n_s)
    ss_h, pb_h, ob_h = round(sc["sound_subset_match_covered"] * cov), round(sc["partial_base_match_covered"] * cov), round(sc["overall_base_recall"] * n_s)
    return {
        **sc, "evaluated_sites": n_s, "total_truth_types": tot_t, "hit_types": round(sc["base_type_recall"] * tot_t), "narrow_hits": round(sc["exact_narrow_match_rate"] * n_s),
        "covered_sites": cov, "exact_hits": ex_h, "sound_subset_hits": ss_h, "partial_base_hits": pb_h, "overall_base_hits": ob_h, "width_sum": round(sc["mean_type_set_width"] * cov),
        "coverage_pct": round(100.0 * sc["coverage_pct"], 4), "exact_match_covered_pct": round(100.0 * sc["exact_match_covered"], 4),
        "sound_subset_match_covered_pct": round(100.0 * sc["sound_subset_match_covered"], 4), "partial_base_match_covered_pct": round(100.0 * sc["partial_base_match_covered"], 4),
        "overall_exact_recall_pct": round(100.0 * sc["overall_exact_recall"], 4), "overall_base_recall_pct": round(100.0 * sc["overall_base_recall"], 4), "mean_type_width": round(sc["mean_type_width"], 4),
    }
def _masked_worker(payload: dict[str, Any], result_path: str) -> None:
    pid, root, llm_cfg = int(payload["pid"]), Path(str(payload["project_root"])).resolve(), _load_llm_config(str(payload["model_id"]), payload.get("creds_file"))
    loaded, all_real = [], llm_cfg.model_id not in OFFLINE_MODELS
    for path in discover_project_py_files(str(root)):
        try:
            loaded.append(load_python_ast(path, module_qualname_from_path(str(root), path)))
        except FrontendSyntaxIsolationError:
            continue
    bench = masked_mod.extract_and_mask_pep484_annotations(loaded)
    if bench.total_annotations == 0:
        _write_json(Path(result_path), {"project_id": pid, "project_name": payload["project_name"], "total_annotations": 0, "presets": {}, "llm_keys": 0, "all_real": all_real})
        return
    client, out_presets, total_keys = live_api.create_llm_client_from_config(llm_cfg), dict[str, Any](), 0
    with TemporaryDirectory(prefix=f"masked_p{pid}_") as scratch:
        m_root = masked_mod.write_masked_project_tree(root, bench.masked_files, Path(scratch) / f"project{pid}")
        truth = DynamicTraceBundle(str(payload["project_name"]), frozenset(), dict(bench.ground_truth), 0, False)
        for p_str in map(str, payload["presets"]):
            cfg, details = replace(eval_cfg.build_preset_config(eval_cfg.AblationPreset(p_str), 50_000, str(payload["cache_db"])), llm_model_id=llm_cfg.model_id), dict[str, Any]()
            runner_mod.DyPyBenchBatchRunner(None if p_str == "Ablation-Exhaustive-AI" else 200).run_single_project(str(m_root), cfg, client, truth, detail_out=details)
            sc, keys = masked_mod.evaluate_masked_type_predictions(details.get("types", ()), bench), int(details.get("llm_cache_keys_used", 0))
            if p_str in LLM_PRESETS and keys > 0:
                total_keys, all_real = total_keys + keys, all_real and bool(details.get("all_cache_from_real_api"))
            out_presets[p_str] = _pack_masked_cell(sc, sum(map(len, bench.ground_truth.values())), len(bench.ground_truth))
    _write_json(Path(result_path), {"project_id": pid, "project_name": payload["project_name"], "total_annotations": bench.total_annotations, "presets": out_presets, "llm_keys": total_keys, "all_real": all_real})
def _agg_masked_preset(valid: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    z_keys = ("macro_base_type_recall", "micro_base_type_recall", "macro_exact_narrow_match_rate", "micro_exact_narrow_match_rate", "macro_non_trivial_coverage", "micro_non_trivial_coverage", "macro_mean_type_set_width", "micro_mean_type_set_width", "coverage_pct", "exact_match_covered_pct", "sound_subset_match_covered_pct", "partial_base_match_covered_pct", "overall_exact_recall_pct", "overall_base_recall_pct", "mean_type_width")
    if not valid:
        return dict.fromkeys(z_keys, 0.0) | {"total_evaluated_sites": 0, "evaluated_sites": 0, "covered_sites": 0, "exact_hits": 0, "sound_subset_hits": 0, "partial_base_hits": 0, "overall_base_hits": 0, "width_sum": 0}
    tot_t, tot_s, tot_c = _sum_int(valid, "total_truth_types"), _sum_int(valid, "evaluated_sites"), _sum_int(valid, "covered_sites")
    ex_h, ss_h, pb_h, ob_h, ws = _sum_int(valid, "exact_hits"), _sum_int(valid, "sound_subset_hits"), _sum_int(valid, "partial_base_hits"), _sum_int(valid, "overall_base_hits"), _sum_int(valid, "width_sum")
    widths = [float(x["mean_type_set_width"]) for x in valid if int(x["covered_sites"]) > 0]
    return {
        "macro_base_type_recall": mean([float(x["base_type_recall"]) for x in valid]), "micro_base_type_recall": _ratio(_sum_int(valid, "hit_types"), tot_t),
        "macro_exact_narrow_match_rate": mean([float(x["exact_narrow_match_rate"]) for x in valid]), "micro_exact_narrow_match_rate": _ratio(_sum_int(valid, "narrow_hits"), tot_s),
        "macro_non_trivial_coverage": mean([float(x["non_trivial_coverage"]) for x in valid]), "micro_non_trivial_coverage": _ratio(tot_c, tot_s),
        "macro_mean_type_set_width": mean(widths) if widths else 0.0, "micro_mean_type_set_width": _ratio(ws, tot_c),
        "total_evaluated_sites": tot_s, "evaluated_sites": tot_s, "covered_sites": tot_c, "exact_hits": ex_h, "sound_subset_hits": ss_h, "partial_base_hits": pb_h, "overall_base_hits": ob_h, "width_sum": ws,
        "coverage_pct": round(100.0 * _ratio(tot_c, tot_s), 4), "exact_match_covered_pct": round(100.0 * _ratio(ex_h, tot_c), 4),
        "sound_subset_match_covered_pct": round(100.0 * _ratio(ss_h, tot_c), 4), "partial_base_match_covered_pct": round(100.0 * _ratio(pb_h, tot_c), 4),
        "overall_exact_recall_pct": round(100.0 * _ratio(ex_h, tot_s), 4), "overall_base_recall_pct": round(100.0 * _ratio(ob_h, tot_s), 4), "mean_type_width": round(_ratio(ws, tot_c), 4),
    }
def _collect_masked_aggs(proj_rows: Sequence[Mapping[str, Any]], presets: Sequence[str]) -> dict[str, Any]:
    annot = [r for r in proj_rows if int(r["total_annotations"]) > 0]
    return {pr: _agg_masked_preset([r["presets"][pr] for r in annot]) for pr in presets}
def _run_masked_tier(args: argparse.Namespace, run_dir: Path, tree_sha: str, pids: Sequence[int], projects: Mapping[int, Mapping[str, Any]]) -> int:
    presets, creds, db = _parse_csv_tokens(args.presets) or MASKED_PRESETS, (str(args.creds_file) if args.creds_file else None), _resolve_cache_db(args)
    tasks = [{"pid": i, "project_name": projects[i]["project_name"], "project_root": str(Path(args.eval_root) / str(projects[i]["source_root"])), "presets": presets, "model_id": args.model_id, "creds_file": creds, "cache_db": db} for i in pids]
    proj_rows = sorted([r for _, r, _, _ in _run_spawn_batch(tasks, _masked_worker, args.workers, args.hard_timeout * 2.0) if r is not None], key=lambda r: int(r["project_id"]))
    all_real = bool(proj_rows) and _sum_int(proj_rows, "llm_keys") > 0 and all(bool(r["all_real"]) for r in proj_rows)
    _write_json(run_dir / "masked_types_39.json", {"analyzer_tree_sha256": tree_sha, "model_id": args.model_id, "all_llm_from_real_api": all_real, "aggregates": _collect_masked_aggs(proj_rows, presets), "projects": proj_rows})
    return 0 if len(proj_rows) == len(pids) else 1
class _CachedAdversarialClient(bc.LLMProviderClient):
    def __init__(self, delegate: bc.LLMProviderClient, cache: bc.SQLiteResponseCache, model_id: str) -> None:
        self._delegate, self._cache, self._model_id, self.used = delegate, cache, model_id, dict[str, bc.LLMResponse]()
    def complete(self, req: bc.LLMRequest) -> bc.LLMResponse:
        key = bc.compute_prompt_cache_key(self._model_id, req)
        if (cached := self._cache.get(key)) is not None:
            self.used[key] = cached
            return cached
        resp = self._delegate.complete(req)
        if resp.raw_text.strip():
            self._cache.put(key, resp)
            self.used[key] = self._cache.get(key) or resp
        return resp
def _run_adversarial_tier(args: argparse.Namespace, run_dir: Path, tree_sha: str) -> int:
    llm_cfg, cache = _load_llm_config(args.model_id, str(args.creds_file) if args.creds_file else None), bc.SQLiteResponseCache(_resolve_cache_db(args))
    try:
        wrapped, cases_out = _CachedAdversarialClient(live_api.create_llm_client_from_config(llm_cfg), cache, llm_cfg.model_id), list[dict[str, Any]]()
        with TemporaryDirectory(prefix="rq4_adv_") as scratch:
            for case_dir, trace_bundle in adv_eval.build_adversarial_override_suite(Path(scratch)):
                cases_out.append({"case_name": trace_bundle.project_name, "modes": adv_eval.run_lattice_soundness_comparison(case_dir, trace_bundle, wrapped)})
        resps = tuple(wrapped.used.values())
    finally:
        cache.close()
    totals = {m: {"mean_cg_recall": mean([float(c["modes"][m]["cg_recall"]) for c in cases_out]), "total_closed_fn_bugs": _sum_int([c["modes"][m] for c in cases_out], "closed_fn_bugs"), "total_open_gaps": _sum_int([c["modes"][m] for c in cases_out], "open_gaps"), "all_passed_soundness": _sum_int([c["modes"][m] for c in cases_out], "passed_soundness") == len(cases_out)} for m in ("AbsorbingTop", "NaiveLLMReplaceAndPrune", "OursProductLattice")}
    real_ok = llm_cfg.model_id not in OFFLINE_MODELS and bool(resps) and all(r.from_real_api for r in resps)
    _write_json(run_dir / "rq4_adversarial_soundness.json", {"analyzer_tree_sha256": tree_sha, "model_id": llm_cfg.model_id, "all_llm_from_real_api": real_ok, "llm_cache_keys_used": len(resps), "summary": totals, "cases": cases_out})
    return 0
async def _pyright_one(sem: asyncio.Semaphore, pid: int, name: str, root: Path, timeout: float) -> dict[str, Any]:
    async with sem:
        t0 = perf_counter()
        proc = await asyncio.create_subprocess_exec("/usr/local/bin/pyright", "--outputjson", str(root), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except TimeoutError:
            proc.kill()
            await proc.communicate()
            return {"project_id": pid, "project_name": name, "status": "TIMEOUT", "wall_sec": perf_counter() - t0}
        elapsed = perf_counter() - t0
        try:
            data = json.loads(out.decode("utf-8", errors="replace"))
            s = data["summary"]
        except (ValueError, KeyError, TypeError):
            return {"project_id": pid, "project_name": name, "status": "INCOMPATIBLE", "wall_sec": elapsed}
        unk = sum("Unknown" in str(d.get("rule", "")) for d in data.get("generalDiagnostics", ()) if isinstance(d, dict))
        return {"project_id": pid, "project_name": name, "status": "OK", "wall_sec": elapsed, "version": data.get("version", ""), "files_analyzed": int(s.get("filesAnalyzed", 0)), "error_count": int(s.get("errorCount", 0)), "warning_count": int(s.get("warningCount", 0)), "unknown_rule_diagnostics": unk, "pyright_time_sec": float(s.get("timeInSec", elapsed))}
def _run_pyright_tier(args: argparse.Namespace, run_dir: Path, tree_sha: str, pids: Sequence[int], projects: Mapping[int, Mapping[str, Any]]) -> int:
    async def runner() -> list[dict[str, Any]]:
        sem = asyncio.Semaphore(max(1, args.workers))
        return list(await asyncio.gather(*(_pyright_one(sem, i, str(projects[i]["project_name"]), Path(args.eval_root) / str(projects[i]["source_root"]), args.hard_timeout) for i in pids)))
    pyright_rows, ext = sorted(asyncio.run(runner()), key=lambda r: int(r["project_id"])), REPO_ROOT / "benchmark/dypybench/results/external_baselines"
    with (ext / "pycg_cohort.csv").open(encoding="utf-8", newline="") as f:
        pycg_all = [dict(r) for r in csv.DictReader(f) if int(r["deployment_id"]) in set(pids)]
    pycg_ok = [r for r in pycg_all if r["status"] == "OK"]
    c_edges = _sum_int(pycg_ok, "observed_project_local_edges")
    pycg_out = {"common_ids": [int(r["deployment_id"]) for r in pycg_ok], "common_count": len(pycg_ok), "common_macro_recall": mean([float(r["observed_recall"]) for r in pycg_ok]) if pycg_ok else 0.0, "common_micro_recall": _ratio(_sum_int(pycg_ok, "observed_matches"), c_edges), "archived_summary_44": _read_json(ext / "pycg_summary.json"), "cohort_rows": pycg_all}
    _write_json(run_dir / "external_baselines_39.json", {"analyzer_tree_sha256": tree_sha, "pyright": {"completed_ok": sum(r["status"] == "OK" for r in pyright_rows), "total_projects": len(pyright_rows), "projects": pyright_rows}, "pycg": pycg_out, "poto_p48": _read_json(ext / "poto_p48/summary.json"), "type4py": _read_json(REPO_ROOT / "benchmark/dypybench/results/type4py/pilot_scores.json")})
    return 0
def _should_skip_cell(cell_path: Path, tree_sha: str, resume: bool) -> bool:
    return bool(resume and cell_path.is_file() and (r := _read_json(cell_path)).get("status") == "OK" and r.get("analyzer_tree_sha256") == tree_sha)
def _code_to_status(code: int | None) -> str:
    return "TIMEOUT" if code == -124 else ("OOM" if code in (-9, 137) else "INCOMPATIBLE")
def _persist_cell(cells_dir: Path, task: dict[str, Any], res: dict[str, Any] | None, code: int | None, elapsed: float) -> None:
    _write_json(cells_dir / f"cell_p{task['pid']}_{task['preset']}.json", res or _base_cell(task, _code_to_status(code), elapsed))
def _load_t0_hits(cells_dir: Path, pid: int, tree_sha: str, preset: str) -> list[Any]:
    if preset in NON_T0_SUP or not (p0 := cells_dir / f"cell_p{pid}_Target-0.json").is_file():
        return []
    r0 = _read_json(p0)
    return list(r0.get("matched_truth_pairs", [])) if (r0.get("status") == "OK" and r0.get("analyzer_tree_sha256") == tree_sha) else []
def _build_wave_tasks(
    args: argparse.Namespace, cells_dir: Path, tree_sha: str, pids: Sequence[int], wave_presets: Sequence[str],
    projects: Mapping[int, Mapping[str, Any]], calls: Mapping[str, Any], types: Mapping[str, Any], cache_db: str,
) -> list[dict[str, Any]]:
    creds = str(args.creds_file) if args.creds_file else None
    return [
        {
            "tree_sha": tree_sha, "pid": i, "preset": pr, "project_name": projects[i]["project_name"],
            "project_root": str(Path(args.eval_root) / str(projects[i]["source_root"])), "call_truth": calls[str(i)],
            "type_truth": types.get(str(i), []), "model_id": args.model_id, "creds_file": creds,
            "cache_db": cache_db, "soft_timeout": args.soft_timeout, "baseline_hit_pairs": _load_t0_hits(cells_dir, i, tree_sha, pr),
        }
        for i in pids for pr in wave_presets if not _should_skip_cell(cells_dir / f"cell_p{i}_{pr}.json", tree_sha, args.resume)
    ]
def _run_matrix_cells(args: argparse.Namespace, run_dir: Path, tree_sha: str, pids: Sequence[int], projects: Mapping[int, Mapping[str, Any]], calls: Mapping[str, Any], types: Mapping[str, Any]) -> int:
    presets, cells_dir, cache_db = _parse_csv_tokens(args.presets) or ALL_PRESETS, run_dir / "cells", _resolve_cache_db(args)
    if "Target-0" in presets:
        t0_tasks = _build_wave_tasks(args, cells_dir, tree_sha, pids, ("Target-0",), projects, calls, types, cache_db)
        _run_spawn_batch(t0_tasks, _cell_worker, args.workers, args.hard_timeout, partial(_persist_cell, cells_dir))
    rest_presets = tuple(pr for pr in presets if pr != "Target-0")
    if rest_presets:
        rest_tasks = _build_wave_tasks(args, cells_dir, tree_sha, pids, rest_presets, projects, calls, types, cache_db)
        _run_spawn_batch(rest_tasks, _cell_worker, args.workers, args.hard_timeout, partial(_persist_cell, cells_dir))
    if args.tier != "dev6":
        return 0
    receipt = evaluate_dev6_gate_receipt(cells_dir, tree_sha)
    _write_json(run_dir / "dev6_gate_receipt.json", receipt)
    return 0 if receipt["passed"] else 2
def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--tier", required=True, choices=("smoke3", "dev6", "holdout33", "full39", "masked", "adversarial", "pyright"))
    p.add_argument("--eval-root", default=DEFAULT_EVAL_ROOT)
    p.add_argument("--cache-db")
    p.add_argument("--model-id", default="gemini-3.8-flash")
    p.add_argument("--runs-dir", type=Path, default=REPO_ROOT / "runs")
    p.add_argument("--lock-file", type=Path, default=Path("/tmp/pythonstan_eval.pid"))
    for flag in ("--creds-file", "--dag-ledger"):
        p.add_argument(flag, type=Path)
    p.add_argument("--workers", type=int, default=2)
    p.add_argument("--soft-timeout", type=float, default=120.0)
    p.add_argument("--hard-timeout", type=float, default=180.0)
    for flag in ("--pids", "--presets"):
        p.add_argument(flag, nargs="+")
    p.add_argument("--resume", action="store_true")
    p.add_argument("--unlock-holdout33", action="store_true")
    return p
def _select_pids(tier: str, raw_pids: Sequence[str] | None, paper_ids: Sequence[int]) -> tuple[int, ...]:
    if user := tuple(map(int, _parse_csv_tokens(raw_pids))):
        return tuple(i for i in user if i in set(paper_ids))
    if tier in ("smoke3", "dev6"):
        return SMOKE3_IDS if tier == "smoke3" else DEV6_IDS
    return tuple(i for i in paper_ids if i not in DEV6_IDS) if tier == "holdout33" else tuple(paper_ids)
def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        acquire_eval_lock(args.lock_file)
        tree_sha = compute_analyzer_tree_sha256(REPO_ROOT)
        run_dir = _prepare_run_dir(args.runs_dir.resolve(), tree_sha)
        if args.tier == "adversarial":
            return _run_adversarial_tier(args, run_dir, tree_sha)
        paper_ids, projects, calls, types = _load_eval_catalog(Path(args.eval_root).resolve())
        if args.tier in ("holdout33", "full39"):
            _enforce_holdout_unlock(run_dir, tree_sha, args.unlock_holdout33, args.dag_ledger)
        pids = _select_pids(args.tier, args.pids, paper_ids)
        if args.tier == "masked":
            return _run_masked_tier(args, run_dir, tree_sha, pids, projects)
        if args.tier == "pyright":
            return _run_pyright_tier(args, run_dir, tree_sha, pids, projects)
        return _run_matrix_cells(args, run_dir, tree_sha, pids, projects, calls, types)
    except (RuntimeError, PermissionError) as exc:
        print(f"EVAL_BLOCKED: {exc}", file=sys.stderr)
        return 3
    finally:
        release_eval_lock(args.lock_file)
if __name__ == "__main__":
    raise SystemExit(main())
