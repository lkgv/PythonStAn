#!/usr/bin/env python3
"""Export RQ1-RQ5 paper tables, 300 blinded review cards, and S5 top-venue gate verdicts."""

from __future__ import annotations

import argparse
import ast
import csv
import json
import random
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from statistics import mean
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    import lint_surgical_redlines as redlines
    import lint_tcb_boundary as tcb_lint
else:
    if str(Path(__file__).resolve().parents[1]) not in sys.path:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts import lint_surgical_redlines as redlines, lint_tcb_boundary as tcb_lint

from pythonstan.clients_and_eval.config import AblationPreset
from pythonstan.clients_and_eval.exit_gate_evaluator import (
    ExitGateVerdict,
    evaluate_paper39_topvenue_gates,
)

REPO_ROOT: Final = Path(__file__).resolve().parents[1]
DEFAULT_EVAL_ROOT: Final = Path("/working_dir/c_63465b03dddf41a3/workspace_eval/DyPyBench_Evaluation")
DEV6_IDS: Final = frozenset((10, 17, 23, 28, 31, 50))
TOP8_DYN_IDS: Final = (1, 6, 20, 23, 28, 30, 31, 36)
REF_T0PLUS_LABEL: Final = "Target-0+ (Eng-Enhanced)"
ALL_PRESETS: Final = tuple(p.value for p in AblationPreset)
LLM_PRESETS: Final = frozenset(("Target-2A", "Target-2B", "Target-2C", "Target-Full", "Pure-LLM"))
CROSS_PRESETS: Final = ("Target-0", "Target-1B", "Target-2A", "Target-2B", "Target-2C", "Target-Full", "Pure-LLM")
CROSS_HEADERS: Final = (
    "Backbone", "Preset", "OK_Projects", "Whole39_Macro", "Whole39_Micro", "Top8Dyn_Macro",
    "Dev6_Macro", "Holdout33_Macro", "P0_Fanout_Ratio", "A0_Anchor_Ratio", "Closed_FN_Bugs",
    "OpenSeed_Acc", "IndGate_Acc", "Galois_Applied", "Prompt_Tokens", "Completion_Tokens",
)
BLIND_HEADER: Final = ("card_id", "project_id", "project_name", "caller_scope", "callsite_line", "callee_qualname", "reviewer_a", "reviewer_b", "notes")
CardTuple = tuple[str, int, str, str, int, str]

def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))
def _write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
def _as_dict(val: object) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}
def _fmt(val: object) -> str:
    return f"{val:.4f}" if isinstance(val, float) else ("" if val is None else str(val))
def _sum_int(rows: Iterable[Mapping[str, Any]], key: str) -> int:
    return sum(int(row.get(key, 0) or 0) for row in rows)
def _mean_floats(vals: Sequence[float]) -> float:
    return mean(vals) if vals else 0.0
def _write_table(out_dir: Path, stem: str, title: str, headers: Sequence[str], rows: Sequence[Sequence[object]], note: str = "") -> None:
    str_rows = [[_fmt(v) for v in row] for row in rows]
    with (out_dir / f"{stem}.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(str_rows)
    lines = [f"# {title}", "", "| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for r in str_rows:
        lines.append("| " + " | ".join(r) + " |")
    if note:
        lines.extend(("", f"_{note}_"))
    (out_dir / f"{stem}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
def _count_lint_violations(repo_root: Path) -> int:
    manifest = repo_root / redlines.FROZEN_MANIFEST_REL
    issues = [*tcb_lint.check_clean_repo_root(repo_root), *redlines.check_frozen_file_hashes(repo_root, manifest)]
    for target in tcb_lint._default_targets(repo_root):
        issues.extend(tcb_lint.audit_python_file(target, repo_root))
    return len(issues)
def _load_companion(run_dir: Path, fname: str, strict_312: bool, hashes: set[str], missing: list[str]) -> dict[str, Any]:
    fp = run_dir / fname
    if not fp.is_file():
        if strict_312:
            missing.append(fname)
        return {}
    data: dict[str, Any] = _read_json(fp)
    if h := data.get("analyzer_tree_sha256"):
        hashes.add(str(h))
    return data
def _load_run_bundle(run_dir: Path, strict_312: bool) -> tuple[dict[tuple[int, str], dict[str, Any]], dict[str, Any], dict[str, Any], dict[str, Any], set[str], list[str]]:
    cells: dict[tuple[int, str], dict[str, Any]] = {}
    hashes, missing = set[str](), list[str]()
    cells_dir = run_dir / "cells"
    for p in sorted(cells_dir.glob("cell_p*.json")) if cells_dir.is_dir() else ():
        row = _read_json(p)
        cells[(int(row["project_id"]), str(row["preset"]))] = row
        if h := row.get("analyzer_tree_sha256"):
            hashes.add(str(h))
    names = ("masked_types_39.json", "rq4_adversarial_soundness.json", "external_baselines_39.json")
    companions = [_load_companion(run_dir, fn, strict_312, hashes, missing) for fn in names]
    if strict_312 and len(cells) != 312:
        missing.append(f"cells({len(cells)}/312)")
    if len(hashes) > 1 and not strict_312:
        raise ValueError(f"Mismatched analyzer_tree_sha256 across artifacts: {sorted(hashes)}")
    return cells, companions[0], companions[1], companions[2], hashes, missing
def _load_ref_t0plus_cells(ref_dir: Path | None) -> tuple[bool, dict[tuple[int, str], dict[str, Any]]]:
    if ref_dir is None or not (cells_dir := ref_dir.resolve() / "cells").is_dir():
        return False, {}
    files = sorted(cells_dir.glob("cell_p*_Target-0.json")) or sorted(cells_dir.glob("cell_p*.json"))
    rows = (_read_json(p) for p in files)
    return True, {(int(r["project_id"]), REF_T0PLUS_LABEL): r for r in rows if str(r.get("preset")) == "Target-0"}
def _preset_order(has_ref: bool) -> tuple[str, ...]:
    return (ALL_PRESETS[0], REF_T0PLUS_LABEL, *ALL_PRESETS[1:]) if has_ref else ALL_PRESETS
def _tdyn_preset_row(cells: Mapping[tuple[int, str], Mapping[str, Any]], pr: str) -> Sequence[object]:
    rec_vals, cov_vals, obs_total = list[float](), list[float](), 0
    for (_, p_name), c in cells.items():
        if p_name == pr and c.get("status") == "OK" and int(c.get("tdyn_obs_count", 0)) > 0:
            obs_total += int(c["tdyn_obs_count"])
            if c.get("tdyn_type_recall") is not None:
                rec_vals.append(float(c["tdyn_type_recall"]))
            if c.get("tdyn_type_coverage") is not None:
                cov_vals.append(float(c["tdyn_type_coverage"]))
    rec, cov = _mean_floats(rec_vals), _mean_floats(cov_vals)
    return ("T_dyn (Runtime-Subset)", pr, obs_total, rec, rec, None, None, cov, cov, None)
def _type4py_row(ext: Mapping[str, Any]) -> Sequence[object] | None:
    projs = _as_dict(ext.get("type4py")).get("projects")
    if not isinstance(projs, list) or not projs:
        return None
    recs = [int(p["type4py"]["matches"]) / int(p["observed_type_pairs"]) for p in projs if int(p.get("observed_type_pairs", 0)) > 0]
    covs = [int(p["type4py"]["covered_locations"]) / int(p["observed_locations"]) for p in projs if int(p.get("observed_locations", 0)) > 0]
    r_val, c_val = _mean_floats(recs), _mean_floats(covs)
    return ("T_dyn (Runtime-Subset)", "Type4Py", _sum_int(projs, "observed_type_pairs"), r_val, r_val, None, None, c_val, c_val, None)
def _export_rq1_table(out_dir: Path, cells: Mapping[tuple[int, str], Mapping[str, Any]], masked: Mapping[str, Any], ext: Mapping[str, Any]) -> None:
    headers = ("Benchmark_Track", "Tool_or_Preset", "Sites_or_Projects", "Macro_Base_Recall", "Micro_Base_Recall", "Macro_Exact_Narrow", "Micro_Exact_Narrow", "Macro_Coverage", "Micro_Coverage", "Mean_Set_Width")
    rows: list[Sequence[object]] = []
    aggs = _as_dict(masked.get("aggregates"))
    for pr in ("Target-0", "Target-1B", "Target-Full", "Pure-LLM"):
        a = _as_dict(aggs.get(pr))
        rows.append(("T_annot (Masked-39)", pr, int(a.get("total_evaluated_sites", 0)), float(a.get("macro_base_type_recall", 0.0)), float(a.get("micro_base_type_recall", 0.0)), float(a.get("macro_exact_narrow_match_rate", 0.0)), float(a.get("micro_exact_narrow_match_rate", 0.0)), float(a.get("macro_non_trivial_coverage", 0.0)), float(a.get("micro_non_trivial_coverage", 0.0)), float(a.get("macro_mean_type_set_width", 0.0))))
    for pr in ("Target-0", "Target-1B", "Target-Full", "Pure-LLM"):
        rows.append(_tdyn_preset_row(cells, pr))
    if (t4p := _type4py_row(ext)) is not None:
        rows.append(t4p)
    pyr = _as_dict(ext.get("pyright"))
    raw_pyr_projs = pyr.get("projects")
    pyr_rows: list[Mapping[str, Any]] = [r for r in raw_pyr_projs if isinstance(r, dict)] if isinstance(raw_pyr_projs, list) else []
    rows.append(("Pyright-Diag (39)", "Pyright", f"{pyr.get('completed_ok', 0)}/{pyr.get('total_projects', 0)}", None, None, None, None, None, None, f"errors={_sum_int(pyr_rows, 'error_count')}"))
    _write_table(out_dir, "table1_rq1_type_inference", "RQ1: Type Inference Accuracy on Held-Out PEP-484 (T_annot) and Runtime (T_dyn) Benchmarks", headers, rows)
def _subset_recalls(cells: Mapping[tuple[int, str], Mapping[str, Any]], pids: Iterable[int], preset: str) -> tuple[float, float, int]:
    sub = [cells[(i, preset)] for i in pids if (i, preset) in cells and cells[(i, preset)].get("status") == "OK"]
    tot_truth = _sum_int(sub, "truth_edges")
    return _mean_floats([float(c["cg_recall"]) for c in sub]), (_sum_int(sub, "hit_edges") / tot_truth if tot_truth else 0.0), len(sub)
def _p0_fanout_for_preset(cells: Mapping[tuple[int, str], Mapping[str, Any]], pids: Sequence[int], preset: str, key: str) -> tuple[float, float]:
    sum_0 = sum_x = cnt = 0
    for pid in pids:
        m0 = _as_dict(cells.get((pid, "Target-0"), {}).get(key))
        mx = _as_dict(cells.get((pid, preset), {}).get(key))
        for site, v0 in m0.items():
            if isinstance(v0, int) and v0 >= 2:
                cnt, sum_0, vx = cnt + 1, sum_0 + v0, mx.get(site, 1)
                sum_x += max(1, int(vx)) if isinstance(vx, int) else 1
    return (sum_x / cnt, sum_x / sum_0) if cnt else (0.0, 1.0)
def _collect_preset_candidates(cells: Mapping[tuple[int, str], Mapping[str, Any]], pids: Sequence[int], pr: str, rng: random.Random) -> list[CardTuple]:
    pool: list[CardTuple] = []
    for pid in pids:
        cell = cells.get((pid, pr), {})
        for item in (cell.get("unobserved_poly_candidates") or ()):
            if isinstance(item, list) and len(item) == 3:
                pool.append((pr, pid, str(cell.get("project_name", "")), str(item[0]), int(item[1]), str(item[2])))
    rng.shuffle(pool)
    return pool
def _select_300_cards(buckets: Mapping[str, Sequence[CardTuple]]) -> list[CardTuple]:
    selected, seen, counts = list[CardTuple](), set[tuple[str, int, str, int, str]](), dict[str, int]()
    for pr in ("Target-0", "Target-1B", "Target-Full"):
        for cand in buckets.get(pr, ()):
            sig = (cand[0], cand[1], cand[3], cand[4], cand[5])
            if sig not in seen and counts.get(pr, 0) < 100:
                seen.add(sig)
                selected.append(cand)
                counts[pr] = counts.get(pr, 0) + 1
    for pool in buckets.values():
        for cand in pool:
            sig = (cand[0], cand[1], cand[3], cand[4], cand[5])
            if len(selected) < 300 and sig not in seen:
                seen.add(sig)
                selected.append(cand)
    random.Random(2026).shuffle(selected)
    return selected[:300]
def _export_blinded_300(out_dir: Path, cells: Mapping[tuple[int, str], Mapping[str, Any]], pids: Sequence[int], tree_sha: str) -> int:
    rng = random.Random(42)
    order = ("Target-0", "Target-1B", "Target-Full", "Target-2A", "Target-2B", "Target-2C", "Target-1A", "Pure-LLM")
    selected = _select_300_cards({pr: _collect_preset_candidates(cells, pids, pr, rng) for pr in order})
    key_map: dict[str, dict[str, Any]] = {}
    with (out_dir / "blinded_300_poly_edges.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(BLIND_HEADER)
        for idx, (pr, pid, pname, caller, line, callee) in enumerate(selected, start=1):
            cid = f"CARD-{idx:03d}"
            writer.writerow((cid, pid, pname, caller, line, callee, "", "", ""))
            key_map[cid] = {"preset": pr, "project_id": pid, "project_name": pname, "caller_scope": caller, "callsite_line": line, "callee_qualname": callee}
    _write_json(out_dir / "private_300_poly_edges_key.json", {"analyzer_tree_sha256": tree_sha, "total_cards": len(selected), "cards": key_map})
    return len(selected)
def _export_rq2_table(out_dir: Path, cells: Mapping[tuple[int, str], Mapping[str, Any]], aug_cells: Mapping[tuple[int, str], Mapping[str, Any]], presets: Sequence[str], pids: Sequence[int], ext: Mapping[str, Any], tree_sha: str) -> int:
    pycg = _as_dict(ext.get("pycg"))
    common_ids = [int(x) for x in pycg.get("common_ids", ())]
    dev_ids, hold_ids = [i for i in pids if i in DEV6_IDS], [i for i in pids if i not in DEV6_IDS]
    headers = ("Preset_or_Tool", "OK_Projects", "Full39_Macro_Recall", "Full39_Micro_Recall", "Common23_Macro_Recall", "Common23_Micro_Recall", "Dev6_Macro_Recall", "Holdout33_Macro_Recall", "P0_Mean_Fanout", "P0_Fanout_Ratio", "A0_Anchor_Ratio", "Closed_FN_Bugs")
    rows: list[Sequence[object]] = []
    for pr in presets:
        f_mac, f_mic, ok_n = _subset_recalls(aug_cells, pids, pr)
        c_mac, c_mic, _ = _subset_recalls(aug_cells, common_ids, pr)
        d_mac, _, _ = _subset_recalls(aug_cells, dev_ids, pr)
        h_mac, _, _ = _subset_recalls(aug_cells, hold_ids, pr)
        p0_mean, p0_rat = _p0_fanout_for_preset(aug_cells, pids, pr, "callsite_fanouts")
        _, a0_rat = _p0_fanout_for_preset(aug_cells, pids, pr, "anchor_fanouts")
        bugs = _sum_int([aug_cells[(i, pr)] for i in pids if (i, pr) in aug_cells], "closed_fn_bugs")
        rows.append((pr, ok_n, f_mac, f_mic, c_mac, c_mic, d_mac, h_mac, p0_mean, p0_rat, a0_rat, bugs))
    if pycg:
        rows.append(("PyCG", int(pycg.get("common_count", 0)), None, None, float(pycg.get("common_macro_recall", 0.0)), float(pycg.get("common_micro_recall", 0.0)), None, None, None, None, None, None))
    _write_table(out_dir, "table2_rq2_call_graph_and_fanout", "RQ2: Call-Graph Recall, Generalization (Dev-6 vs Holdout-33), and Polymorphic Fanout Compression", headers, rows)
    return _export_blinded_300(out_dir, cells, pids, tree_sha)
def _preset_gate_totals(cells: Mapping[tuple[int, str], Mapping[str, Any]], pids: Sequence[int], pr: str) -> tuple[int, int, int, int, int, int, int, float, float]:
    acts, certs, t1s, t3s = list[Mapping[str, Any]](), list[Mapping[str, Any]](), list[float](), list[float]()
    for i in pids:
        c = cells.get((i, pr), {})
        acts.append(_as_dict(c.get("stage_activation_counters")))
        certs.append(_as_dict(c.get("certsynth_diagnostics")))
        tr = _as_dict(c.get("triage_diagnostics"))
        if int(tr.get("sites_with_candidates", 0)) > 0:
            t1s.append(float(tr.get("top1", 0.0)))
            t3s.append(float(tr.get("top3", 0.0)))
    return (_sum_int(acts, "open_seed_accepted"), _sum_int(acts, "inductive_gate_checked"), _sum_int(acts, "inductive_gate_accepted"), _sum_int(certs, "preflight_filtered"), _sum_int(certs, "first_pass_accepted"), _sum_int(certs, "cert_repair_rescued"), _sum_int(acts, "galois_partitions_applied"), _mean_floats(t1s), _mean_floats(t3s))
def _node_has_dyn_protocol(node: ast.AST) -> bool:
    if isinstance(node, ast.FunctionDef) and node.name in ("__getattr__", "__getattribute__"):
        return True
    if isinstance(node, ast.ClassDef) and any(k.arg == "metaclass" for k in node.keywords):
        return True
    if isinstance(node, ast.Import):
        return any(a.name == "importlib" or a.name.startswith("importlib.") for a in node.names)
    return isinstance(node, ast.ImportFrom) and bool(node.module and (node.module == "importlib" or node.module.startswith("importlib.")))
def _project_has_dyn_ast(proot: Path) -> bool:
    for py in proot.rglob("*.py"):
        if "test" in py.parts or "tests" in py.parts:
            continue
        try:
            tree = ast.parse(py.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, SyntaxError):
            continue
        if any(_node_has_dyn_protocol(n) for n in ast.walk(tree)):
            return True
    return False
def _ast_dyn_subset(pids: Sequence[int], eval_root: Path) -> list[int]:
    mf = eval_root / "manifest.json"
    if not mf.is_file():
        return []
    by_id = {int(r["project_id"]): eval_root / str(r["source_root"]) for r in _read_json(mf).get("projects", ())}
    return [i for i in pids if (d := by_id.get(i)) is not None and d.is_dir() and _project_has_dyn_ast(d)]
def _dyn_protocol_subset(cells: Mapping[tuple[int, str], Mapping[str, Any]], pids: Sequence[int], eval_root: Path) -> list[int]:
    found = _ast_dyn_subset(pids, eval_root)
    if 0 < len(found) < len(pids):
        return found
    ratios = [float(cells.get((i, "Target-0"), {}).get("open_port_ratio") or 0.0) for i in pids]
    thresh = max(0.25, sorted(ratios)[len(ratios) // 2]) if ratios else 0.25
    return [pid for pid, r in zip(pids, ratios, strict=False) if r >= thresh]
def _has_loop_candidates(cells: Mapping[tuple[int, str], Mapping[str, Any]], pid: int) -> bool:
    for pr in ("Target-2B", "Target-Full"):
        c = cells.get((pid, pr), {})
        af, cd = _as_dict(c.get("stage_activation_counters")), _as_dict(c.get("certsynth_diagnostics"))
        if int(af.get("inductive_gate_checked", 0)) + int(cd.get("preflight_filtered", 0)) > 0:
            return True
    return False
def _rq3_subsets(cells: Mapping[tuple[int, str], Mapping[str, Any]], pids: Sequence[int], eval_root: Path) -> tuple[list[int], list[int], list[int]]:
    poly = [i for i in pids if int(cells.get((i, "Target-0"), {}).get("poly_callsite_count", 0)) >= 10]
    loops = [i for i in pids if _has_loop_candidates(cells, i)]
    dyn = _dyn_protocol_subset(cells, pids, eval_root)
    return poly, loops, dyn
def _recovered_gap_edges(cells: Mapping[tuple[int, str], Mapping[str, Any]], pids: Sequence[int], pr: str) -> int:
    total = 0
    for i in pids:
        hit_p = {tuple(p) for p in cells.get((i, pr), {}).get("matched_truth_pairs", ())}
        hit_0 = {tuple(p) for p in cells.get((i, "Target-0"), {}).get("matched_truth_pairs", ())}
        total += len(hit_p - hit_0)
    return total
def _export_table2b(out_dir: Path, aug_cells: Mapping[tuple[int, str], Mapping[str, Any]], presets: Sequence[str], pids: Sequence[int], t0_missed: int) -> None:
    headers = ("Preset", "Whole39_Macro", "Whole39_Micro", "UnresolvedGap_Recovered", "UnresolvedGap_Rate", "Top8Dyn_Macro", "Top8Dyn_Micro", "Dev6_Macro", "Holdout33_Macro", "Closed_FN_Bugs")
    top8_ids = [i for i in pids if i in TOP8_DYN_IDS]
    dev_ids, hold_ids = [i for i in pids if i in DEV6_IDS], [i for i in pids if i not in DEV6_IDS]
    rows: list[Sequence[object]] = []
    for pr in presets:
        w_mac, w_mic, _ = _subset_recalls(aug_cells, pids, pr)
        rec = _recovered_gap_edges(aug_cells, pids, pr)
        rate = rec / t0_missed if t0_missed else 0.0
        t8_mac, t8_mic = _subset_recalls(aug_cells, top8_ids, pr)[:2]
        d_mac, h_mac = _subset_recalls(aug_cells, dev_ids, pr)[0], _subset_recalls(aug_cells, hold_ids, pr)[0]
        bugs = _sum_int([aug_cells[(i, pr)] for i in pids if (i, pr) in aug_cells], "closed_fn_bugs")
        rows.append((pr, w_mac, w_mic, rec, rate, t8_mac, t8_mic, d_mac, h_mac, bugs))
    _write_table(out_dir, "table2b_dual_denominator_and_top8", "RQ2b: Dual-Denominator Unresolved-Gap Recovery and Top-8 Dynamic Cohort Breakdown", headers, rows)
def _export_rq3_table(out_dir: Path, cells: Mapping[tuple[int, str], Mapping[str, Any]], aug_cells: Mapping[tuple[int, str], Mapping[str, Any]], presets: Sequence[str], pids: Sequence[int], eval_root: Path) -> None:
    poly_ids, loop_ids, dyn_ids = _rq3_subsets(cells, pids, eval_root)
    top8_ids = [i for i in pids if i in TOP8_DYN_IDS]
    headers = ("Preset", "Whole39_Macro", "Whole39_Micro", "Gap_Break_Rate", "Top8Dyn_Macro", "Top8Dyn_Micro", "HighPoly_Macro", "LoopHeavy_Macro", "DynProtocol_Macro", "OpenSeed_Acc", "IndGate_Chk", "IndGate_Acc", "Cert_Preflight", "Cert_1stPass", "Cert_Rescued", "Galois_Applied", "Triage_Top1", "Triage_Top3")
    t0_cells = [cells.get((i, "Target-0"), {}) for i in pids]
    t0_missed = max(0, _sum_int(t0_cells, "truth_edges") - _sum_int(t0_cells, "hit_edges"))
    _export_table2b(out_dir, aug_cells, presets, pids, t0_missed)
    rows: list[Sequence[object]] = []
    for pr in presets:
        w_mac, w_mic, _ = _subset_recalls(aug_cells, pids, pr)
        brk = _recovered_gap_edges(aug_cells, pids, pr) / t0_missed if t0_missed else 0.0
        t8_mac, t8_mic = _subset_recalls(aug_cells, top8_ids, pr)[:2]
        rows.append((pr, w_mac, w_mic, brk, t8_mac, t8_mic, _subset_recalls(aug_cells, poly_ids, pr)[0], _subset_recalls(aug_cells, loop_ids, pr)[0], _subset_recalls(aug_cells, dyn_ids, pr)[0], *_preset_gate_totals(aug_cells, pids, pr)))
    _write_table(out_dir, "table3_rq3_dual_denominator_ablation", "RQ3: Orthogonal 8-Preset Ablation with Dual Denominators and Three-Gate Verification Telemetry", headers, rows)
def _in_loc_bucket(loc: int, lo: int, hi: int) -> bool:
    return lo <= loc <= hi
def _rq5_bucket_row(b_label: str, pr: str, sub: Sequence[Mapping[str, Any]]) -> Sequence[object]:
    pt, ct = _sum_int(sub, "prompt_tokens"), _sum_int(sub, "completion_tokens")
    cost = round((pt * 0.015 + ct * 0.06) / 1000.0, 4)
    return ("RQ5_Efficiency_By_Scale", b_label, pr, len(sub), _mean_floats([float(c["cg_recall"]) for c in sub]), _sum_int(sub, "closed_fn_bugs"), _mean_floats([float(c["analysis_cpu_sec"]) for c in sub]), _mean_floats([float(c["llm_api_cold_sec"]) for c in sub]), _mean_floats([float(c["peak_rss_mb"]) for c in sub]), pt, ct, cost)
def _export_rq4_rq5_table(out_dir: Path, cells: Mapping[tuple[int, str], Mapping[str, Any]], pids: Sequence[int], rq4: Mapping[str, Any]) -> None:
    headers = ("Section", "Mode_or_Bucket", "Preset", "Projects", "CG_Recall", "Closed_FN_Bugs", "Mean_CPU_Sec", "Mean_API_Cold_Sec", "Mean_Peak_RSS_MB", "Prompt_Tokens", "Completion_Tokens", "Cost_USD_Cents")
    rows: list[Sequence[object]] = []
    rq4_sum, n_cases = _as_dict(rq4.get("summary")), len(rq4.get("cases", ()))
    for mode in ("AbsorbingTop", "NaiveLLMReplaceAndPrune", "OursProductLattice"):
        ms = _as_dict(rq4_sum.get(mode))
        rows.append(("RQ4_Adversarial_Soundness", mode, "-", n_cases, float(ms.get("mean_cg_recall", 0.0)), int(ms.get("total_closed_fn_bugs", 0)), None, None, None, None, None, None))
    bounds = (("Small (<5k LOC)", 0, 4999), ("Medium (5k-20k LOC)", 5000, 20000), ("Large (>20k LOC)", 20001, 10**9), ("All", 0, 10**9))
    for b_label, lo, hi in bounds:
        for pr in ("Target-0", "Target-1B", "Target-Full", "Pure-LLM"):
            sub = [cells[(i, pr)] for i in pids if (i, pr) in cells and _in_loc_bucket(int(cells[(i, pr)].get("loc", 0)), lo, hi)]
            if sub:
                rows.append(_rq5_bucket_row(b_label, pr, sub))
    _write_table(out_dir, "table4_rq4_rq5_soundness_and_efficiency", "RQ4 & RQ5: Non-Absorbing Product Lattice Soundness and Scale-Bucketed Resource/Token Cost", headers, rows, "Token cost computed at $0.15/1M prompt tokens and $0.60/1M completion tokens (USD cents).")
def _backbone_preset_row(backbone: str, pr: str, b_cells: Mapping[tuple[int, str], Mapping[str, Any]], b_pids: Sequence[int], top8: Sequence[int], dev: Sequence[int], hold: Sequence[int]) -> Sequence[object] | None:
    ok_pids = [i for i in b_pids if b_cells.get((i, pr), {}).get("status") == "OK"]
    if not ok_pids:
        return None
    w_mac, w_mic, ok_n = _subset_recalls(b_cells, b_pids, pr)
    ok_sub, gates = [b_cells[(i, pr)] for i in ok_pids], _preset_gate_totals(b_cells, ok_pids, pr)
    _, p0_rat = _p0_fanout_for_preset(b_cells, ok_pids, pr, "callsite_fanouts")
    _, a0_rat = _p0_fanout_for_preset(b_cells, ok_pids, pr, "anchor_fanouts")
    return (backbone, pr, ok_n, w_mac, w_mic, _subset_recalls(b_cells, top8, pr)[0], _subset_recalls(b_cells, dev, pr)[0], _subset_recalls(b_cells, hold, pr)[0], p0_rat, a0_rat, _sum_int(ok_sub, "closed_fn_bugs"), gates[0], gates[2], gates[6], _sum_int(ok_sub, "prompt_tokens"), _sum_int(ok_sub, "completion_tokens"))
def _backbone_rows(backbone: str, b_cells: Mapping[tuple[int, str], Mapping[str, Any]]) -> list[Sequence[object]]:
    b_pids = sorted({pid for pid, _ in b_cells})
    top8, dev, hold = [i for i in b_pids if i in TOP8_DYN_IDS], [i for i in b_pids if i in DEV6_IDS], [i for i in b_pids if i not in DEV6_IDS]
    return [r for pr in CROSS_PRESETS if (r := _backbone_preset_row(backbone, pr, b_cells, b_pids, top8, dev, hold)) is not None]
def _export_cross_backbone_table(out_dir: Path, cells: Mapping[tuple[int, str], Mapping[str, Any]], masked: Mapping[str, Any], ds_dir: Path | None) -> None:
    if ds_dir is None or not (cells_dir := ds_dir.resolve() / "cells").is_dir():
        return
    ds_cells = {(int(r["project_id"]), str(r["preset"])): r for p in sorted(cells_dir.glob("cell_p*.json")) for r in (_read_json(p),)}
    ds_masked = _read_json(mp) if (mp := ds_dir.resolve() / "masked_types_39.json").is_file() else {}
    ds_aggs, gm_aggs = _as_dict(_as_dict(ds_masked).get("aggregates")), _as_dict(masked.get("aggregates"))
    note = f"Masked T_annot Target-Full exact-narrow match: gemini-3.8-flash={float(_as_dict(gm_aggs.get('Target-Full')).get('macro_exact_narrow_match_rate', 0.0)):.4f}, deepseek-flash={float(_as_dict(ds_aggs.get('Target-Full')).get('macro_exact_narrow_match_rate', 0.0)):.4f}." if ds_aggs else ""
    rows = [*_backbone_rows("gemini-3.8-flash", cells), *_backbone_rows("deepseek-flash", ds_cells)]
    _write_table(out_dir, "table5_cross_backbone_generalization", "Cross-Backbone Generalization: Gemini 3.8 Flash vs. DeepSeek Flash", CROSS_HEADERS, rows, note)
def _project_improved(cells: Mapping[tuple[int, str], Mapping[str, Any]], pid: int) -> bool:
    c0, cf = cells.get((pid, "Target-0"), {}), cells.get((pid, "Target-Full"), {})
    if int(cf.get("hit_edges", 0)) > int(c0.get("hit_edges", 0)) or float(cf.get("cg_recall", 0.0)) > float(c0.get("cg_recall", 0.0)):
        return True
    return min(_p0_fanout_for_preset(cells, (pid,), "Target-Full", "callsite_fanouts")[1], _p0_fanout_for_preset(cells, (pid,), "Target-Full", "anchor_fanouts")[1]) < 1.0
def _all_llm_verified_real(cells: Mapping[tuple[int, str], Mapping[str, Any]], masked: Mapping[str, Any], rq4: Mapping[str, Any]) -> bool:
    llm_cells = [c for (_, pr), c in cells.items() if pr in LLM_PRESETS]
    if not llm_cells or _sum_int(llm_cells, "llm_cache_keys_used") <= 0:
        return False
    return all(c.get("from_real_api") is True for c in llm_cells) and masked.get("all_llm_from_real_api") is True and rq4.get("all_llm_from_real_api") is True
def _build_gate_summary(repo_root: Path, cells: Mapping[tuple[int, str], Mapping[str, Any]], pids: Sequence[int], masked: Mapping[str, Any], rq4: Mapping[str, Any], hashes: set[str], cards_count: int) -> dict[str, object]:
    ok_projs = sum(all(cells.get((i, pr), {}).get("status") == "OK" for pr in ALL_PRESETS) for i in pids)
    trusted_bugs = _sum_int([c for (_, pr), c in cells.items() if pr != "Pure-LLM"], "closed_fn_bugs")
    rq4_sum, m_aggs = _as_dict(rq4.get("summary")), _as_dict(masked.get("aggregates"))
    hold_ids = [i for i in pids if i not in DEV6_IDS]
    _, cs_rat = _p0_fanout_for_preset(cells, pids, "Target-Full", "callsite_fanouts")
    _, an_rat = _p0_fanout_for_preset(cells, pids, "Target-Full", "anchor_fanouts")
    return {
        "static_lint_violations": _count_lint_violations(repo_root), "unique_analyzer_tree_hashes": len(hashes),
        "completed_ok_projects": ok_projs, "all_llm_from_real_api": _all_llm_verified_real(cells, masked, rq4),
        "main_matrix_closed_fn_bugs": trusted_bugs,
        "rq4_naive_prune_closed_fn_bugs": int(_as_dict(rq4_sum.get("NaiveLLMReplaceAndPrune")).get("total_closed_fn_bugs", 0)),
        "rq4_product_lattice_closed_fn_bugs": int(_as_dict(rq4_sum.get("OursProductLattice")).get("total_closed_fn_bugs", -1)),
        "projects_improved_full_vs_t0": sum(_project_improved(cells, i) for i in pids),
        "holdout33_macro_gain": _subset_recalls(cells, hold_ids, "Target-Full")[0] - _subset_recalls(cells, hold_ids, "Target-0")[0],
        "macro_recall_full": _subset_recalls(cells, pids, "Target-Full")[0],
        "macro_recall_1b": _subset_recalls(cells, pids, "Target-1B")[0],
        "macro_recall_0": _subset_recalls(cells, pids, "Target-0")[0],
        "poly_fanout_ratio_full_vs_0": min(cs_rat, an_rat),
        "callsite_poly_fanout_ratio_full_vs_0": cs_rat, "anchor_poly_fanout_ratio_full_vs_0": an_rat,
        "blinded_review_cards_count": cards_count,
        "t_annot_exact_match_full": float(_as_dict(m_aggs.get("Target-Full")).get("macro_exact_narrow_match_rate", 0.0)),
        "t_annot_exact_match_0": float(_as_dict(m_aggs.get("Target-0")).get("macro_exact_narrow_match_rate", 0.0)),
        "t_annot_exact_match_pure_llm": float(_as_dict(m_aggs.get("Pure-LLM")).get("macro_exact_narrow_match_rate", 0.0)),
    }
def _emit_verdict(out_dir: Path, tree_sha: str, summary: Mapping[str, object], missing: Sequence[str], verify: bool) -> int:
    verdict: ExitGateVerdict = evaluate_paper39_topvenue_gates(summary)
    passed = verdict.passed and not missing
    _write_json(out_dir / "exit_gates_verdict.json", {"analyzer_tree_sha256": tree_sha, "passed": passed, "missing_artifacts": list(missing), "summary": dict(summary), "blockers": [asdict(b) for b in verdict.blockers]})
    if not verify:
        return 0
    for m in missing:
        print(f"MISSING_ARTIFACT: {m}", file=sys.stderr)
    for b in verdict.blockers:
        print(f"GATE_BLOCKER [{b.code}]: {b.requirement} (observed={b.observed!r} {b.comparison} expected={b.expected!r})", file=sys.stderr)
    return 0 if passed else 1
def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run-dir", type=Path, required=True)
    p.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    p.add_argument("--eval-root", type=Path, default=DEFAULT_EVAL_ROOT)
    p.add_argument("--ref-t0plus-dir", type=Path, default=None)
    p.add_argument("--compare-deepseek-dir", type=Path, default=None)
    p.add_argument("--verify-exit-gates", action="store_true")
    args = p.parse_args(argv)
    run_dir = args.run_dir.resolve()
    cells, masked, rq4, ext, hashes, missing = _load_run_bundle(run_dir, args.verify_exit_gates)
    has_ref, ref_cells = _load_ref_t0plus_cells(args.ref_t0plus_dir)
    aug_cells, presets = {**cells, **ref_cells}, _preset_order(has_ref)
    pids = sorted({pid for pid, _ in cells})
    tree_sha = next(iter(hashes)) if len(hashes) == 1 else "MISMATCHED_OR_EMPTY"
    out_dir = run_dir / "paper_artifacts"
    out_dir.mkdir(parents=True, exist_ok=True)
    _export_rq1_table(out_dir, cells, masked, ext)
    cards_count = _export_rq2_table(out_dir, cells, aug_cells, presets, pids, ext, tree_sha)
    _export_rq3_table(out_dir, cells, aug_cells, presets, pids, args.eval_root.resolve())
    _export_rq4_rq5_table(out_dir, cells, pids, rq4)
    _export_cross_backbone_table(out_dir, cells, masked, args.compare_deepseek_dir)
    summary = _build_gate_summary(args.repo_root.resolve(), cells, pids, masked, rq4, hashes, cards_count)
    return _emit_verdict(out_dir, tree_sha, summary, missing, args.verify_exit_gates)
if __name__ == "__main__":
    raise SystemExit(main())
