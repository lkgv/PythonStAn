"""Cohort loaders and repository scoring utilities for the S9 PL evaluation suite."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Final

from pythonstan.clients_and_eval.call_graph_client import canonical_call_pair
from pythonstan.clients_and_eval.external_baseline_adapters import load_external_baseline_report
from pythonstan.clients_and_eval.masked_type_evaluator import (
    evaluate_masked_type_predictions,
    extract_and_mask_pep484_annotations,
)
from pythonstan.frontend.ast_loader import discover_project_py_files, load_python_ast
from pythonstan.frontend.symbol_index import module_qualname_from_path
from pythonstan.tcb_core.errors import FrontendSyntaxIsolationError

EXT_CG_TOOLS: Final = ("pycg2", "jarvis", "pysa", "poto")
EXT_TYPE_TOOLS: Final = ("pytype", "pyright", "pyre")


@dataclass(frozen=True, slots=True)
class ExtRepoSummary:
    """Normalized per-repository external static baseline summary."""

    repo_id: str
    status: str
    call_edges: frozenset[tuple[str, str]]
    total_call_edges: int
    mono_callsites: int
    poly_callsites: int
    wall_sec: float
    peak_rss_mb: float
    loc: int = 0


def read_json_dict(path: Path) -> dict[str, object]:
    """Read a JSON object from disk, returning an empty dict if absent or non-dict."""
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, dict) else {}


def _resolve_subpath(runs_dir: Path, rel_name: str) -> Path:
    direct = runs_dir / rel_name
    if direct.exists():
        return direct
    latest = runs_dir / "latest" / rel_name
    return latest if latest.exists() else direct


def load_matrix_cells(runs_dir: Path) -> dict[tuple[str, str], dict[str, object]]:
    """Load per-(preset, repo) cell JSON records from a matrix runs directory."""
    cells: dict[tuple[str, str], dict[str, object]] = {}
    cells_dir = _resolve_subpath(runs_dir, "cells")
    if not cells_dir.is_dir():
        return cells
    for p in sorted(cells_dir.glob("*.json")):
        d = read_json_dict(p)
        repo = str(d.get("project_name") or d.get("project_id") or "")
        preset = str(d.get("preset", ""))
        if repo and preset:
            cells[(preset, repo)] = d
    return cells


def load_masked_summaries(runs_dir: Path) -> dict[str, dict[str, object]]:
    """Load masked PEP-484 type inference summaries keyed by preset/tool name."""
    out: dict[str, dict[str, object]] = {}
    mdir = _resolve_subpath(runs_dir, "masked_types")
    if mdir.is_dir():
        for p in sorted(mdir.glob("summary_*.json")):
            d = read_json_dict(p)
            out[str(d.get("preset", p.stem.removeprefix("summary_")))] = d
    aggs = read_json_dict(_resolve_subpath(runs_dir, "masked_types_39.json")).get("aggregates")
    if isinstance(aggs, Mapping):
        for k, v in aggs.items():
            if isinstance(v, Mapping):
                out.setdefault(str(k), dict(v))
    return out


def load_rq4_adversarial(runs_dir: Path) -> dict[str, object]:
    """Load rq4_adversarial_soundness.json from a runs directory or its latest/ symlink."""
    return read_json_dict(_resolve_subpath(runs_dir, "rq4_adversarial_soundness.json"))


def _pairs_from_list(raw: object) -> set[tuple[str, str]]:
    if not isinstance(raw, list):
        return set()
    return {
        canonical_call_pair(str(item[0]), str(item[1]))
        for item in raw
        if isinstance(item, (list, tuple)) and len(item) == 2
    }


def _register_manifest_project(
    row: Mapping[str, object], pids: set[int], eval_root: Path, cct: Mapping[str, object],
    truth: dict[str, set[tuple[str, str]]], locs: dict[str, int], roots: dict[str, Path], pid_to_name: dict[str, str],
) -> None:
    pid = int(row.get("project_id", -1))  # type: ignore[call-overload]
    name = str(row.get("project_name", ""))
    if not name or (pids and pid not in pids):
        return
    for alias in (str(pid), f"p{pid}", f"project{pid}", name):
        pid_to_name[alias] = name
    truth[name] = _pairs_from_list(cct.get(str(pid), ()))
    raw_loc = row.get("loc", 0)
    loc_val = int(raw_loc) if isinstance(raw_loc, int) else 0
    if loc_val > 0:
        locs[name] = loc_val
    sroot = str(row.get("source_root", ""))
    if sroot and (eval_root / sroot).is_dir():
        roots[name] = eval_root / sroot


def load_eval_root_catalog(
    eval_root: Path | None,
) -> tuple[dict[str, set[tuple[str, str]]], dict[str, int], dict[str, Path], dict[str, str]]:
    """Load 39-project selection, manifest, and canonical_call_truth from eval_root if present."""
    if eval_root is None or not (eval_root / "selection.json").is_file():
        return {}, {}, {}, {}
    sel, man, cct = read_json_dict(eval_root / "selection.json"), read_json_dict(eval_root / "manifest.json"), read_json_dict(eval_root / "canonical_call_truth.json")
    raw_ids = sel.get("paper_project_ids", ())
    pids = {int(x) for x in raw_ids} if isinstance(raw_ids, list) else set()
    truth, locs, roots, pid_to_name = dict[str, set[tuple[str, str]]](), dict[str, int](), dict[str, Path](), dict[str, str]()
    projs = man.get("projects", ())
    if isinstance(projs, list):
        for row in projs:
            if isinstance(row, Mapping):
                _register_manifest_project(row, pids, eval_root, cct, truth, locs, roots, pid_to_name)
    return truth, locs, roots, pid_to_name


def _resolve_ext_repo_id(path: Path, raw: Mapping[str, object], pid_to_name: Mapping[str, str]) -> str:
    pname, pid = str(raw.get("project_name", "")), str(raw.get("project_id", ""))
    for cand in (pname, pid, path.parent.name, path.stem):
        if cand in pid_to_name:
            return pid_to_name[cand]
    if pname and not (pname.startswith("p") and pname[1:].isdecimal()):
        return pname
    if pid and not pid.isdecimal():
        return pid
    return pname or pid or path.parent.name


def _find_ext_tool_files(ext_39_dir: Path, category_sub: str, tool: str) -> list[Path]:
    found: list[Path] = []
    cat_dir = ext_39_dir / category_sub
    if cat_dir.is_dir():
        for p in sorted(cat_dir.rglob("*.json")):
            if not p.name.startswith("_") and (p.stem == tool or p.stem.endswith(f"_{tool}")):
                found.append(p)
    flat_dir = ext_39_dir / tool
    if flat_dir.is_dir():
        found.extend(p for p in sorted(flat_dir.glob("*.json")) if not p.name.startswith("_"))
    return found


def _pick_float(ms: Mapping[str, object], k1: str, k2: str, default: float = 0.0) -> float:
    val = ms.get(k1, ms.get(k2, default))
    return float(val) if isinstance(val, (int, float)) else default


def _parse_masked_weights(ms: Mapping[str, object], fallback_sites: int) -> tuple[float, float, float, float, float, float, float]:
    n_sites = _pick_float(ms, "evaluated_sites", "total_evaluated_sites", float(fallback_sites))
    if n_sites <= 0.0:
        return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    is_pct = "exact_match_covered_pct" in ms
    scale = 0.01 if is_pct else 1.0
    cov_r = _pick_float(ms, "coverage_pct" if is_pct else "non_trivial_coverage", "coverage_pct") * scale
    ex_r = _pick_float(ms, "exact_match_covered_pct", "exact_match_covered") * scale
    sub_r = _pick_float(ms, "sound_subset_match_covered_pct", "sound_subset_match_covered", ex_r / scale) * scale
    pb_r = _pick_float(ms, "partial_base_match_covered_pct", "partial_base_match_covered", sub_r / scale) * scale
    ob_r = _pick_float(ms, "overall_base_recall_pct", "overall_base_recall") * scale
    cov_s = cov_r * n_sites
    ex_h = ex_r * cov_s
    sub_h = max(ex_h, sub_r * cov_s)
    pb_h = max(sub_h, pb_r * cov_s)
    return n_sites, cov_s, ex_h, sub_h, pb_h, ob_r * n_sites, _pick_float(ms, "mean_type_width", "mean_type_set_width") * cov_s


def _eval_types_from_root(types: Sequence[object], repo_root: Path | None) -> Mapping[str, float]:
    if not types or repo_root is None or not repo_root.is_dir():
        return {}
    loaded = []
    for fpath in discover_project_py_files(str(repo_root)):
        try:
            loaded.append(load_python_ast(fpath, module_qualname_from_path(str(repo_root), fpath)))
        except FrontendSyntaxIsolationError:
            continue
    bench = extract_and_mask_pep484_annotations(loaded)
    return evaluate_masked_type_predictions(types, bench) if bench.total_annotations > 0 else {}  # type: ignore[arg-type]


def _manifest_tool_fallback(ext_39_dir: Path, tool: str, ok_cnt: int) -> dict[str, object]:
    for cand in (ext_39_dir / "campaign_manifest.json", ext_39_dir.parent / "campaign_manifest.json"):
        d39 = read_json_dict(cand).get("dypybench39", {})
        tools = d39.get("tools", {}) if isinstance(d39, Mapping) else {}
        t_entry = tools.get(tool, {}) if isinstance(tools, Mapping) else {}
        if isinstance(t_entry, Mapping) and "coverage_pct" in t_entry:
            return {"solved_projects": ok_cnt, **dict(t_entry)}
    return {}


def _pack_ext_masked_agg(
    ext_39_dir: Path, tool: str, ok_cnt: int, totals: tuple[float, float, float, float, float, float, float]
) -> dict[str, object]:
    tot_s, tot_c, tot_ex, tot_sub, tot_pb, tot_ob, tot_w = totals
    if tot_s <= 0.0:
        fb = _manifest_tool_fallback(ext_39_dir, tool, ok_cnt)
        if fb:
            return fb
    da, dc, has_s, has_c = max(1.0, tot_s), max(1.0, tot_c), tot_s > 0.0, tot_c > 0.0
    return {
        "solved_projects": ok_cnt, "evaluated_sites": int(round(tot_s)), "covered_sites": int(round(tot_c)),
        "coverage_pct": round(100.0 * tot_c / da, 2) if has_s else 0.0,
        "exact_match_covered_pct": round(100.0 * tot_ex / dc, 2) if has_c else 0.0,
        "sound_subset_match_covered_pct": round(100.0 * max(tot_sub, tot_ex) / dc, 2) if has_c else 0.0,
        "partial_base_match_covered_pct": round(100.0 * max(tot_pb, tot_sub, tot_ex) / dc, 2) if has_c else 0.0,
        "overall_base_recall_pct": round(100.0 * tot_ob / da, 2) if has_s else 0.0,
        "mean_type_width": round(tot_w / dc, 3) if has_c else 0.0,
    }


def _extract_reveal_weights(
    raw: Mapping[str, object], rep: object, repo_root: Path | None
) -> tuple[float, float, float, float, float, float, float]:
    ms_raw = raw.get("masked_eval_summary")
    ms = ms_raw if isinstance(ms_raw, Mapping) and ms_raw else _eval_types_from_root(rep.types, repo_root)  # type: ignore[attr-defined]
    if not isinstance(ms, Mapping) or not ms:
        return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    return _parse_masked_weights(ms, rep.total_target_sites)  # type: ignore[attr-defined]


def _build_ext_summary(path: Path, pid_to_name: Mapping[str, str]) -> tuple[ExtRepoSummary, dict[str, object], object]:
    rep = load_external_baseline_report(path)
    raw = read_json_dict(path)
    rid = _resolve_ext_repo_id(path, raw, pid_to_name)
    pairs = set(rep.edge_pairs) or _pairs_from_list(raw.get("call_edges"))
    ecnt = rep.fanout.call_edges or len(pairs)
    t_sec = rep.cpu_time_sec or rep.wall_time_sec or _pick_float(raw, "wall_sec", "wall_time_sec")
    summary = ExtRepoSummary(
        rid, rep.status, frozenset(pairs), ecnt, rep.fanout.mono_calls,
        rep.fanout.poly_calls, t_sec, rep.peak_rss_mb, rep.loc,
    )
    return summary, raw, rep


def _load_ext_tool(
    ext_39_dir: Path, category_sub: str, tool: str, pid_to_name: Mapping[str, str], repo_roots: Mapping[str, Path]
) -> tuple[dict[str, ExtRepoSummary], dict[str, object]]:
    files = _find_ext_tool_files(ext_39_dir, category_sub, tool)
    if not files:
        return {}, {}
    out: dict[str, ExtRepoSummary] = {}
    acc = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    for p in files:
        summary, raw, rep = _build_ext_summary(p, pid_to_name)
        out[summary.repo_id] = summary
        if category_sub == "reveal_type" and summary.status == "OK":
            deltas = _extract_reveal_weights(raw, rep, repo_roots.get(summary.repo_id))
            acc = [a + b for a, b in zip(acc, deltas, strict=True)]
    if category_sub != "reveal_type":
        return out, {}
    ok_cnt = sum(1 for r in out.values() if r.status == "OK")
    return out, _pack_ext_masked_agg(ext_39_dir, tool, ok_cnt, tuple(acc))  # type: ignore[arg-type]


def _load_truth_by_repo(
    truth_dir: Path, repos: list[str], gem_cells: Mapping[tuple[str, str], Mapping[str, object]],
    eval_truth: Mapping[str, set[tuple[str, str]]], pid_to_name: Mapping[str, str],
) -> dict[str, set[tuple[str, str]]]:
    truth: dict[str, set[tuple[str, str]]] = {k: set(v) for k, v in eval_truth.items()}
    if truth_dir.is_dir():
        for p in sorted(truth_dir.glob("*.json")):
            d = read_json_dict(p)
            raw_id = str(d.get("project_name") or d.get("project_id") or p.stem)
            truth[pid_to_name.get(raw_id, raw_id)] = _pairs_from_list(d.get("dynamic_call_edges", d.get("edges", ())))
    for r in repos:
        if r not in truth:
            c = gem_cells.get(("Target-Full", r)) or gem_cells.get(("Target-0", r)) or {}
            truth[r] = _pairs_from_list(c.get("dyn_truth_edges", c.get("matched_truth_pairs", ())))
    return truth


def _resolve_repo_list(
    gem_cells: Mapping[tuple[str, str], object], ds_cells: Mapping[tuple[str, str], object], eval_truth: Mapping[str, object]
) -> list[str]:
    cell_repos = {repo for (_, repo) in gem_cells} | {repo for (_, repo) in ds_cells}
    if not cell_repos and eval_truth:
        return sorted(eval_truth)
    if eval_truth and cell_repos <= set(eval_truth):
        return sorted(cell_repos | set(eval_truth))
    return sorted(cell_repos)


def _load_all_ext_baselines(
    ext_39_dir: Path, pid_to_name: Mapping[str, str], merged_roots: Mapping[str, Path], eval_locs: dict[str, int]
) -> tuple[dict[str, dict[str, ExtRepoSummary]], dict[str, dict[str, ExtRepoSummary]], dict[str, dict[str, object]]]:
    ext_cg: dict[str, dict[str, ExtRepoSummary]] = {}
    for t in EXT_CG_TOOLS:
        t_map, _ = _load_ext_tool(ext_39_dir, "poto" if t == "poto" else "callgraph", t, pid_to_name, merged_roots)
        if t_map:
            ext_cg[t] = t_map
    ext_ty, ext_masked = dict[str, dict[str, ExtRepoSummary]](), dict[str, dict[str, object]]()
    for t in EXT_TYPE_TOOLS:
        t_map, m_agg = _load_ext_tool(ext_39_dir, "reveal_type", t, pid_to_name, merged_roots)
        if t_map:
            ext_ty[t] = t_map
        if m_agg:
            ext_masked[t] = m_agg
    for t_reps in (*ext_cg.values(), *ext_ty.values()):
        for rid, rep in t_reps.items():
            if rep.loc > 0 and rid not in eval_locs:
                eval_locs[rid] = rep.loc
    return ext_cg, ext_ty, ext_masked


def collect_cohort_data(
    gem_dir: Path, ds_dir: Path, ext_39_dir: Path, truth_dir: Path, *,
    eval_root: Path | None = None, repo_roots: Mapping[str, Path] | None = None,
) -> dict[str, object]:
    """Load Gemini/DeepSeek cells, masked summaries, nested/flat external baselines, and dynamic truth."""
    eval_truth, eval_locs, eval_roots, pid_to_name = load_eval_root_catalog(eval_root)
    merged_roots = {**eval_roots, **(repo_roots or {})}
    gem_cells, ds_cells = load_matrix_cells(gem_dir), load_matrix_cells(ds_dir)
    repos = _resolve_repo_list(gem_cells, ds_cells, eval_truth)
    truth_by_repo = _load_truth_by_repo(truth_dir, repos, gem_cells, eval_truth, pid_to_name)
    if not repos and truth_by_repo:
        repos = sorted(truth_by_repo)
    ext_cg, ext_ty, ext_masked = _load_all_ext_baselines(ext_39_dir, pid_to_name, merged_roots, eval_locs)
    return {
        "repos": repos, "gem_cells": gem_cells, "ds_cells": ds_cells,
        "gem_masked": load_masked_summaries(gem_dir), "ds_masked": load_masked_summaries(ds_dir),
        "ext_masked": ext_masked, "truth_by_repo": truth_by_repo, "loc_by_repo": eval_locs,
        "repo_roots": merged_roots, "rq4_adv": load_rq4_adversarial(gem_dir), "ext_cg": ext_cg, "ext_ty": ext_ty,
    }


def preset_edges_stats(
    cells: Mapping[tuple[str, str], Mapping[str, object]], preset: str, repos: Sequence[str]
) -> tuple[int, dict[str, set[tuple[str, str]]], int, int, int, float, float, float]:
    """Aggregate static edge sets, fanouts, CPU time, RSS, and cold API wait for one preset."""
    solved = edges_cnt = mono = poly = 0
    cpu_sum = rss_sum = wait_sum = 0.0
    emap: dict[str, set[tuple[str, str]]] = {}
    for r in repos:
        c = cells.get((preset, r))
        if not c:
            emap[r] = set()
            continue
        solved += int(str(c.get("status", "OK")) == "OK")
        eset = _pairs_from_list(c.get("static_edges", c.get("call_edges", c.get("matched_truth_pairs", ()))))
        emap[r] = eset
        edges_cnt += int(c.get("static_edge_count", c.get("total_exported_edges", len(eset))))
        mono += int(c.get("mono_callsite_count", 0))
        poly += int(c.get("poly_callsite_count", 0))
        cpu_sum += float(c.get("analysis_cpu_sec", c.get("wall_sec", 0.0)))
        rss_sum += float(c.get("peak_rss_mb", 0.0))
        wait_sum += float(c.get("llm_online_wait_sec", c.get("llm_api_cold_sec", 0.0)))
    n = max(1, solved)
    return solved, emap, edges_cnt, mono, poly, cpu_sum / n, rss_sum / n, wait_sum / n


def _select_top8_dynamic_repos(
    repos: Sequence[str], truth_by_repo: Mapping[str, set[tuple[str, str]]], t0_hits_by_repo: Mapping[str, set[tuple[str, str]]]
) -> frozenset[str]:
    ranked = sorted(
        repos,
        key=lambda r: (
            len(truth_by_repo.get(r, set()) - t0_hits_by_repo.get(r, set())) / max(1, len(truth_by_repo.get(r, set()))),
            len(truth_by_repo.get(r, set())), r,
        ),
        reverse=True,
    )
    return frozenset(ranked[:8])


def score_repo_edges(
    repos: Sequence[str], edges_by_repo: Mapping[str, set[tuple[str, str]]],
    truth_by_repo: Mapping[str, set[tuple[str, str]]], t0_hits_by_repo: Mapping[str, set[tuple[str, str]]], common_repos: frozenset[str],
) -> tuple[float, float, float, float, float, float]:
    """Compute whole-cohort, common-solved, 0-CFA hard-gap, and top-8 dynamic recall percentages."""
    top8_repos = _select_top8_dynamic_repos(repos, truth_by_repo, t0_hits_by_repo)
    recalls, common_recalls = list[float](), list[float]()
    tot_hit = tot_dyn = com_hit = com_dyn = gap_hit = gap_tot = top8_hit = top8_tot = 0
    for repo in repos:
        truth, pred = truth_by_repo.get(repo, set()), edges_by_repo.get(repo, set())
        hits = pred & truth
        r_pct = 100.0 * len(hits) / max(1, len(truth)) if truth else 100.0
        recalls.append(r_pct)
        tot_hit, tot_dyn = tot_hit + len(hits), tot_dyn + len(truth)
        if repo in common_repos:
            common_recalls.append(r_pct)
            com_hit, com_dyn = com_hit + len(hits), com_dyn + len(truth)
        gap = truth - t0_hits_by_repo.get(repo, set())
        gap_hit, gap_tot = gap_hit + len(pred & gap), gap_tot + len(gap)
        if repo in top8_repos:
            top8_hit, top8_tot = top8_hit + len(hits), top8_tot + len(truth)
    macro_all = round(sum(recalls) / max(1, len(recalls)), 2)
    micro_all = round(100.0 * tot_hit / max(1, tot_dyn), 2)
    macro_com = round(sum(common_recalls) / max(1, len(common_recalls)), 2)
    micro_com = round(100.0 * com_hit / max(1, com_dyn), 2)
    gap_pct = round(100.0 * gap_hit / max(1, gap_tot), 2) if gap_tot else micro_all
    top8_pct = round(100.0 * top8_hit / max(1, top8_tot), 2) if top8_tot else micro_all
    return macro_all, micro_all, macro_com, micro_com, gap_pct, top8_pct


def extract_masked_row(summary: Mapping[str, object], default_solved: int) -> tuple[str, float, float, float, float, float, float]:
    """Extract monotone WP-5.1 covered/overall type metrics from a summary dictionary."""
    solved = int(summary.get("solved_projects", default_solved))  # type: ignore[call-overload]
    cov = _pick_float(summary, "coverage_pct", "non_trivial_coverage")
    ex = _pick_float(summary, "exact_match_covered_pct", "exact_match_covered")
    sub = max(ex, _pick_float(summary, "sound_subset_match_covered_pct", "sound_subset_match_covered", ex))
    base = max(sub, _pick_float(summary, "partial_base_match_covered_pct", "partial_base_match_covered", sub))
    ov_base = _pick_float(summary, "overall_base_recall_pct", "overall_base_recall", _pick_float(summary, "base_type_recall", "base_type_recall"))
    width = _pick_float(summary, "mean_type_width", "mean_type_set_width")
    return f"{solved}/39", cov, ex, sub, base, ov_base, width
