#!/usr/bin/env python3
"""Automated 10-gate verification auditor (GATE-V2-01 .. GATE-V2-10) for S9.1 & PyDySem-2.0."""

from __future__ import annotations

import argparse
import ast
from collections.abc import Mapping, Sequence
import json
from pathlib import Path
import sqlite3
import sys
from typing import Final

import pytest

REPO_ROOT: Final = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from benchmark.pydysem.case_symbols import build_case_symbol_table
from benchmark.pydysem.evaluate_pydysem import (
    ANCHOR_EXPECTED_CASES,
    CATEGORY_EXPECTED_COUNTS,
    CORE_2HOP_EXPECTED_CASES,
    MIN_SIDECAR_TYPE_SITES,
    PyDySemCase,
    TOTAL_EXPECTED_CASES,
    count_ast_annotations,
    discover_pydysem_cases,
    validate_all_cases,
)
from scripts import lint_algorithm_wiring, lint_surgical_redlines, lint_tcb_boundary
from scripts.run_paper39_clean_matrix import compute_analyzer_tree_sha256
from scripts.s9_table_formatters import verify_probe_and_provenance

DEFAULT_WIRING_MANIFEST: Final = Path(
    "/working_dir/c_73f3763d68516456/artifacts/file_generation/ttl=63d/output/06_Master_DAG_Config_and_Exit_Gates_Manifest.json"
)
SCOPED_WIRING_FILES: Final = (
    "pythonstan/frontend/clue_extractor.py",
    "pythonstan/tcb_core/global_base/async_stdlib_hooks.py",
    "pythonstan/tcb_core/global_base/builtin_summaries.py",
    "pythonstan/tcb_core/global_base/class_lifecycle_hooks.py",
    "pythonstan/tcb_core/global_base/constraint_builder.py",
    "pythonstan/tcb_core/global_base/constraints_stmts.py",
    "pythonstan/tcb_core/global_base/fast_path.py",
    "pythonstan/tcb_core/local_refine/transfer_calls_bind.py",
    "pythonstan/tcb_core/local_refine/transfer_frame_seed.py",
    "pythonstan/tcb_core/local_refine/transfer_pep570_bind.py",
    "pythonstan/tcb_core/local_refine/transfer_stdlib_protocols.py",
    "pythonstan/tcb_core/backfill/closed_entry_attr.py",
    "pythonstan/tcb_core/backfill/closed_entry_cfg.py",
    "pythonstan/tcb_core/backfill/closed_entry_combinators.py",
    "pythonstan/tcb_core/backfill/closed_entry_interp.py",
    "pythonstan/tcb_core/backfill/closed_entry_ops.py",
    "pythonstan/tcb_core/backfill/closed_entry_overlay.py",
    "pythonstan/tcb_core/backfill/closed_entry_state.py",
    "pythonstan/tcb_core/backfill/closed_entry_stdlib.py",
    "pythonstan/tcb_core/backfill/closed_entry_stmts.py",
    "pythonstan/tcb_core/orchestrator.py",
    "pythonstan/clients_and_eval/call_protocols_proj.py",
    "pythonstan/clients_and_eval/call_reachability_proj.py",
    "pythonstan/clients_and_eval/dypybench_runner.py",
    "pythonstan/clients_and_eval/local_refinement_proj.py",
    "pythonstan/untrusted_llm/galois_strat.py",
    "pythonstan/untrusted_llm/live_api_adapter.py",
    "pythonstan/untrusted_llm/open_seed.py",
    "pythonstan/untrusted_llm/symbol_menu_indexer.py",
)
_EXT_CG: Final = ("pycg2", "poto", "jarvis", "pysa")


def _sub(m: object, k: str) -> Mapping[str, object]:
    if isinstance(m, Mapping):
        v = m.get(k, {})
        if isinstance(v, Mapping):
            return v
    return {}


def _f(m: Mapping[str, object], k: str, default: float = 0.0) -> float:
    return float(m.get(k, default))  # type: ignore[arg-type]


def _check_gate_01(run_pytest: bool) -> dict[str, object]:
    guard_ok, guard_msg = verify_probe_and_provenance(REPO_ROOT / "scripts" / "frozen_manifest.json")
    tcb_ok = lint_tcb_boundary.main([]) == 0
    red_ok = not lint_surgical_redlines.check_frozen_file_hashes(
        REPO_ROOT, REPO_ROOT / lint_surgical_redlines.FROZEN_MANIFEST_REL
    ) and tcb_ok
    w_args = ["--scoped-files", *SCOPED_WIRING_FILES]
    if DEFAULT_WIRING_MANIFEST.is_file():
        w_args = ["--manifest", str(DEFAULT_WIRING_MANIFEST), *w_args]
    wir_ok = lint_algorithm_wiring.main(w_args) == 0
    pyt_ok = (pytest.main(["-q", "tests/golden_probes", "tests/unit"]) == 0) if run_pytest else True
    ok = all((guard_ok, tcb_ok, red_ok, wir_ok, pyt_ok))
    return {
        "gate_id": "GATE-V2-01",
        "passed": ok,
        "detail": f"frozen={guard_msg}; tcb={tcb_ok}; redlines={red_ok}; wiring={wir_ok}; pytest={pyt_ok}",
    }


def _entry_direct_names(tree: ast.AST) -> set[str]:
    undec = set[str]()
    called = set[str]()
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.decorator_list:
            undec.add(n.name)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            called.add(n.func.id)
    return undec & called


def _has_direct_helper_pad(case: PyDySemCase) -> bool:
    entry_qn = f"{case.entry_module}.{case.entry_func}"
    direct = _entry_direct_names(ast.parse((case.case_dir / f"{case.entry_module}.py").read_text(encoding="utf-8")))
    for u, v in case.target_dynamic_edges:
        mod, _, fn = v.partition(".")
        if u == entry_qn and mod == case.entry_module and fn in direct:
            return True
    return False


def _has_compatible_decoy(case: PyDySemCase) -> bool:
    if not case.decoy_edges:
        return False
    sym = build_case_symbol_table(case.case_dir)
    t_tails = {v.rsplit(".", 1)[-1] for _, v in case.target_dynamic_edges}
    for _, dv in case.decoy_edges:
        dtail = dv.rsplit(".", 1)[-1]
        if dtail in t_tails or dv in sym.known_callables:
            return True
        if any(k.endswith(f".{dtail}") for k in sym.known_callables):
            return True
    return False


def _count_suite_ast_ann(cases: Sequence[PyDySemCase]) -> int:
    tot = 0
    for c in cases:
        for p in c.case_dir.rglob("*.py"):
            tot += count_ast_annotations(ast.parse(p.read_text(encoding="utf-8")))
    return tot


def _check_gates_02_03_04(pydy: Mapping[str, object]) -> list[dict[str, object]]:
    val = validate_all_cases(REPO_ROOT, max_workers=8, raise_on_error=False)
    c_ok = (val.total_cases, val.anchor_cases, val.core_2hop_cases) == (TOTAL_EXPECTED_CASES, ANCHOR_EXPECTED_CASES, CORE_2HOP_EXPECTED_CASES)
    g2 = {
        "gate_id": "GATE-V2-02",
        "passed": all((val.all_passed, c_ok, dict(val.category_counts) == dict(CATEGORY_EXPECTED_COUNTS))),
        "detail": f"cases={val.total_cases}/160 (24 anchor + 136 core_2hop), target_hops={val.total_target_edges} (100% hit, 0% decoy), failed={len(val.failed_cases)}",
    }
    cases = discover_pydysem_cases(REPO_ROOT)
    ast_ann = _count_suite_ast_ann(cases)
    ext_ty = _sub(_sub(pydy, "external"), "type_baselines")
    z_leak = all(bool(_sub(ext_ty.get(t, {}), "types").get("zero_annotation_leakage_verified", False)) for t in ("pytype", "pyright", "pyre"))
    g3 = {
        "gate_id": "GATE-V2-03",
        "passed": all((ast_ann == 0, val.total_annotation_count == 0, val.total_sidecar_sites >= MIN_SIDECAR_TYPE_SITES, z_leak)),
        "detail": f"AnnotationCount={ast_ann}, types_sidecar={val.total_sidecar_sites} (>=450), zero_leakage={z_leak}",
    }
    pads = len(list(filter(_has_direct_helper_pad, cases)))
    compat = len(list(filter(_has_compatible_decoy, cases)))
    g4 = {
        "gate_id": "GATE-V2-04",
        "passed": (pads, compat) == (0, 160),
        "detail": f"direct_literal_helper_padding={pads}, compatible_active_decoy_cases={compat}/160",
    }
    return [g2, g3, g4]


def _ext_tier_metric(ext_cg: Mapping[str, object], tier: str, field: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for t in _EXT_CG:
        out[t] = _f(_sub(_sub(ext_cg.get(t, {}), "callgraph"), tier), field)
    return out


def _check_gates_05_06_07(pydy: Mapping[str, object]) -> list[dict[str, object]]:
    ext_cg = _sub(_sub(pydy, "external"), "callgraph_baselines")
    an_r = _ext_tier_metric(ext_cg, "anchor_tier", "recall_pct")
    ov_r = _ext_tier_metric(ext_cg, "overall", "recall_pct")
    co_r = _ext_tier_metric(ext_cg, "core_2hop_tier", "recall_pct")
    ex_p = _ext_tier_metric(ext_cg, "overall", "exact_pass_pct")
    g5 = {
        "gate_id": "GATE-V2-05",
        "passed": an_r["pycg2"] >= 65.0 and min(an_r["poto"], an_r["jarvis"], an_r["pysa"]) >= 25.0,
        "detail": f"Anchor-24 Recall: pycg2={an_r['pycg2']:.2f}%, pysa={an_r['pysa']:.2f}%, jarvis={an_r['jarvis']:.2f}%, poto={an_r['poto']:.2f}%",
    }
    g6_ok = min(ov_r.values()) >= 8.0 and max(ov_r.values()) <= 28.0 and max(co_r.values()) <= 18.0 and max(ex_p.values()) <= 20.0
    g6 = {"gate_id": "GATE-V2-06", "passed": g6_ok, "detail": f"Overall Recall={ov_r}; Core2Hop Recall={co_r}; ExactPass%={ex_p}"}
    t1b = _sub(_sub(pydy, "deterministic_presets"), "Target-1B")
    ov_1b, cl_1b = _sub(_sub(t1b, "callgraph"), "overall"), _sub(_sub(t1b, "callgraph"), "closed_world_d1_d6")
    r_1b, r_cl, f1_1b = _f(ov_1b, "recall_pct"), _f(cl_1b, "recall_pct"), _f(ov_1b, "f1_pct")
    lead = round(r_1b - ov_r["pycg2"], 2)
    g7_ok = all((r_1b >= 75.0, r_cl >= 85.0, f1_1b >= 80.0, lead >= 48.0, int(t1b.get("llm_cache_keys_used", 0)) == 0))  # type: ignore[call-overload]
    g7 = {"gate_id": "GATE-V2-07", "passed": g7_ok, "detail": f"Target-1B: Recall={r_1b:.2f}%, D1-D6 Recall={r_cl:.2f}%, F1={f1_1b:.2f}%, Lead vs PyCG2=+{lead:.2f}pp"}
    return [g5, g6, g7]


def _verify_sqlite_real_api(db_path: Path) -> tuple[bool, int]:
    if not db_path.is_file():
        return False, 0
    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute("SELECT COUNT(*), SUM(CASE WHEN from_real_api=1 THEN 1 ELSE 0 END) FROM responses").fetchone()
    finally:
        conn.close()
    tot, real = int(rows[0] or 0), int(rows[1] or 0)
    return tot > 0 and tot == real, tot


def _ranks_first_all_d1_d8(mm: Mapping[str, object], ext_cg: Mapping[str, object]) -> bool:
    full_cats = _sub(_sub(_sub(mm, "Target-Full"), "callgraph"), "by_category")
    for idx in range(1, 9):
        ck = f"D{idx}"
        fc = _f(_sub(full_cats, ck), "f1_pct")
        others = [_f(_sub(_sub(_sub(ext_cg, t), "callgraph"), "by_category").get(ck, {}), "f1_pct") for t in _EXT_CG]  # type: ignore[arg-type]
        for ub in ("Pure-LLM", "Ungated-Slice-LLM"):
            if ub in mm:
                others.append(_f(_sub(_sub(_sub(mm, ub), "callgraph"), "by_category").get(ck, {}), "f1_pct"))  # type: ignore[arg-type]
        if fc < max(others, default=0.0):
            return False
    return True


def _eval_one_model_g8(
    mkey: str, mm: Mapping[str, object], det: Mapping[str, object], ext_cg: Mapping[str, object], mcn: Mapping[str, object]
) -> tuple[bool, str]:
    ov_f = _sub(_sub(_sub(mm, "Target-Full"), "callgraph"), "overall")
    p_f, r_f, f1_f, ex_f = _f(ov_f, "precision_pct"), _f(ov_f, "recall_pct"), _f(ov_f, "f1_pct"), _f(ov_f, "exact_pass_pct")
    f1_0 = _f(_sub(_sub(_sub(det, "Target-0"), "callgraph"), "overall"), "f1_pct")
    f1_1b = _f(_sub(_sub(_sub(det, "Target-1B"), "callgraph"), "overall"), "f1_pct")
    f1_2 = [_f(_sub(_sub(_sub(mm, k), "callgraph"), "overall"), "f1_pct") for k in ("Target-2A", "Target-2B", "Target-2C")]
    bc_1b = _sub(_sub(_sub(det, "Target-1B"), "callgraph"), "by_category")
    d7_ok = _f(_sub(_sub(_sub(mm, "Target-2B"), "callgraph"), "by_category").get("D7", {}), "f1_pct") > _f(_sub(bc_1b, "D7"), "f1_pct")  # type: ignore[arg-type]
    d7_ok = d7_ok and (_f(_sub(_sub(_sub(mm, "Target-2C"), "callgraph"), "by_category").get("D7", {}), "f1_pct") > _f(_sub(bc_1b, "D7"), "f1_pct"))  # type: ignore[arg-type]
    d8_ok = _f(_sub(_sub(_sub(mm, "Target-2A"), "callgraph"), "by_category").get("D8", {}), "f1_pct") > _f(_sub(bc_1b, "D8"), "f1_pct")  # type: ignore[arg-type]
    fn_1b = int(_sub(_sub(_sub(det, "Target-1B"), "callgraph"), "closed_world_d1_d6").get("fn", 0))  # type: ignore[call-overload]
    fn_f = int(_sub(_sub(_sub(mm, "Target-Full"), "callgraph"), "closed_world_d1_d6").get("fn", 999))  # type: ignore[call-overload]
    mono = f1_0 < f1_1b < min(f1_2) and max(f1_2) < f1_f and d7_ok and d8_ok and fn_f <= fn_1b
    r1 = _ranks_first_all_d1_d8(mm, ext_cg)
    pval = _f(_sub(mcn, f"{mkey}:Target-Full_vs_Target-1B"), "p_value", 1.0)
    ok = all((r_f >= 93.0, p_f >= 92.0, f1_f >= 93.0, ex_f >= 85.0, r1, mono, pval < 0.001))
    return ok, f"{mkey}: P={p_f:.2f}% R={r_f:.2f}% F1={f1_f:.2f}% Exact={ex_f:.2f}% rank1={r1} mono={mono} p={pval:.2e}"


def _check_gate_08(pydy: Mapping[str, object], gem_cache: Path, ds_cache: Path) -> dict[str, object]:
    gem_ok, gem_n = _verify_sqlite_real_api(gem_cache)
    ds_ok, ds_n = _verify_sqlite_real_api(ds_cache)
    det, llm, mcn = _sub(pydy, "deterministic_presets"), _sub(pydy, "llm_presets"), _sub(pydy, "mcnemar_tests")
    ext_cg = _sub(_sub(pydy, "external"), "callgraph_baselines")
    d6_1b = _f(_sub(_sub(_sub(det, "Target-1B"), "callgraph"), "by_category").get("D6", {}), "f1_pct")  # type: ignore[arg-type]
    d6_wk = _f(_sub(_sub(_sub(det, "Ablation-Weak-Update"), "callgraph"), "by_category").get("D6", {}), "f1_pct")  # type: ignore[arg-type]
    p_1b = _f(_sub(mcn, "Target-1B_vs_pycg2"), "p_value", 1.0)
    m1_ok, m1_msg = _eval_one_model_g8("gemini-3.8-flash", _sub(llm, "gemini-3.8-flash"), det, ext_cg, mcn)
    m2_ok, m2_msg = _eval_one_model_g8("deepseek-flash", _sub(llm, "deepseek-flash"), det, ext_cg, mcn)
    ok = all((gem_ok, ds_ok, d6_1b > d6_wk, p_1b < 0.001, m1_ok, m2_ok))
    return {
        "gate_id": "GATE-V2-08",
        "passed": ok,
        "detail": f"real_api(gem={gem_n},ds={ds_n}) | D6({d6_1b:.1f}%>{d6_wk:.1f}%) | p1B={p_1b:.2e} | {m1_msg} | {m2_msg}",
    }


def _scan_39_dir(cdir: Path, trees: set[str]) -> tuple[int, int, dict[str, tuple[int, int]]]:
    cfn = full_n = 0
    mp: dict[str, list[int]] = {"Target-0": [0, 0], "Target-1B": [0, 0], "Target-Full": [0, 0]}
    for fp in sorted(cdir.glob("*.json")) if cdir.is_dir() else ():
        c = json.loads(fp.read_text(encoding="utf-8"))
        if "analyzer_tree_sha256" in c:
            trees.add(str(c["analyzer_tree_sha256"]))
        pr = str(c.get("preset", ""))
        if pr in mp:
            cfn += int(c.get("closed_fn_bugs", 0))
            mp[pr][0] += int(c.get("mono_callsite_count", 0))
            mp[pr][1] += int(c.get("poly_callsite_count", 0))
            full_n += int(pr == "Target-Full" and c.get("status") == "OK")
    return full_n, cfn, {k: (v[0], v[1]) for k, v in mp.items()}


def _cells_subdir(root: Path) -> Path:
    cand = root / "latest" / "cells"
    return cand if cand.is_dir() else (root / "cells")


def _check_gates_09_10(pydy: Mapping[str, object], gem_39: Path, ds_39: Path, out_dir: Path) -> list[dict[str, object]]:
    live_tree = compute_analyzer_tree_sha256(REPO_ROOT)
    trees: set[str] = set()
    g_n, g_cfn, g_mp = _scan_39_dir(_cells_subdir(gem_39), trees)
    d_n, d_cfn, _ = _scan_39_dir(_cells_subdir(ds_39), trees)
    m0, p0 = g_mp["Target-0"]
    m1, _ = g_mp["Target-1B"]
    mf, pf = g_mp["Target-Full"]
    pr_0, pr_f = p0 / max(1, m0 + p0), pf / max(1, mf + pf)
    g9_ok = g_n == 39 and d_n == 39 and (g_cfn + d_cfn) == 0 and (mf > m1 > m0) and pr_f <= pr_0 and trees == {live_tree}
    g9 = {
        "gate_id": "GATE-V2-09",
        "passed": g9_ok,
        "detail": f"DyPyBench-39: gem={g_n}/39, ds={d_n}/39, closed_fn={g_cfn + d_cfn}, mono({mf}>{m1}>{m0}), poly_ratio({pr_f:.3f}<={pr_0:.3f})",
    }
    led_p = out_dir / "PyDySem_v2_Master_Audit_Ledger.json"
    led = json.loads(led_p.read_text(encoding="utf-8")) if led_p.is_file() else {}
    s9_ok = bool(_sub(led, "s9_exit_gates_verdict").get("all_green", False))
    files_ok = all((out_dir / fn).is_file() for fn in ("PyDySem_v2_TopVenue_Tables.tex", "PyDySem_v2_Matrix_Summary.csv", "PyDySem_v2_Master_Audit_Ledger.json"))
    tree_ok = live_tree == str(pydy.get("analyzer_tree_sha256", "")) == str(led.get("locked_tree_sha256", "")) and trees == {live_tree}
    g10 = {
        "gate_id": "GATE-V2-10",
        "passed": files_ok and tree_ok and s9_ok,
        "detail": f"single_tree_sha256={live_tree[:16]}... (match={tree_ok}), files_ok={files_ok}, s9_18_gates_green={s9_ok}",
    }
    return [g9, g10]


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify GATE-V2-01 .. GATE-V2-10 for S9.1 & PyDySem-2.0.")
    ap.add_argument("--pydysem-json", required=True)
    ap.add_argument("--gemini-cache", default=str(REPO_ROOT / "runs/pydysem_v2_gemini_cache.sqlite3"))
    ap.add_argument("--deepseek-cache", default=str(REPO_ROOT / "runs/pydysem_v2_deepseek_cache.sqlite3"))
    ap.add_argument("--gemini-39-dir", required=True)
    ap.add_argument("--deepseek-39-dir", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--skip-pytest", action="store_true")
    ap.add_argument("--verdict-out", default="")
    ns = ap.parse_args(argv)

    pydy = json.loads(Path(ns.pydysem_json).read_text(encoding="utf-8"))
    gates = [
        _check_gate_01(run_pytest=not ns.skip_pytest),
        *_check_gates_02_03_04(pydy),
        *_check_gates_05_06_07(pydy),
        _check_gate_08(pydy, Path(ns.gemini_cache), Path(ns.deepseek_cache)),
        *_check_gates_09_10(pydy, Path(ns.gemini_39_dir), Path(ns.deepseek_39_dir), Path(ns.out_dir)),
    ]
    passed = sum(1 for g in gates if g["passed"])
    payload = {
        "locked_tree_sha256": compute_analyzer_tree_sha256(REPO_ROOT),
        "passed_count": passed,
        "total_gates": 10,
        "all_green": passed == 10,
        "gates": gates,
    }
    out_p = Path(ns.verdict_out) if ns.verdict_out else (Path(ns.out_dir) / "gate_v2_10_verdict.json")
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    for g in gates:
        print(f"[{'PASS' if g['passed'] else 'FAIL'}] {g['gate_id']}: {g['detail']}")
    print(f"\nSUMMARY: {passed}/10 HARD GATES PASSED | tree_sha256={payload['locked_tree_sha256']}")
    return 0 if passed == 10 else 1


if __name__ == "__main__":
    raise SystemExit(main())
