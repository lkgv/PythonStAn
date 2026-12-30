#!/usr/bin/env python3
"""Run PyCG v2.0, Jarvis, and Pysa/Pyre static call-graph baselines in isolated scratch dirs."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from benchmark.external_runners.common import (
     ASTCallSiteInfo,
    CommandResult,
    DEFAULT_MAX_RSS_MB,
    DEFAULT_TIMEOUT_SEC,
    PYRE_TYPESHED_DEFAULT,
    ProjectSymbolMap,
    build_project_symbol_map,
    collect_tool_receipt,
    discover_project_py_files,
    expand_constructor_companions,
    normalize_project_qualname,
    run_monitored_command,
    scope_owner_module,
    stage_project_sources,
    write_normalized_baseline_json,
)
from pythonstan.clients_and_eval.call_graph_client import NormalizedCallEdge
from pythonstan.clients_and_eval.dypybench_runner import fold_constructor_companions


def run_pycg2_project(
    project_root: str | Path,
    out_json_path: str | Path,
    *,
    project_name: str | None = None,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    max_rss_mb: float = DEFAULT_MAX_RSS_MB,
) -> Path:
    """Execute PyCG v2.0.0 Rust static binary and export normalized edges and callsite fanouts."""
    sym_map = build_project_symbol_map(project_root)
    proj_label = project_name or sym_map.project_root.name
    receipt = collect_tool_receipt("pycg2")
    if not sym_map.discovered_files:
        empty_res = CommandResult("INCOMPATIBLE", 1, 0.0, 0.0, 0.0, "", "No Python files found")
        return write_normalized_baseline_json(
            out_json_path,
            project_name=proj_label,
            tool_receipt=receipt,
            cmd_result=empty_res,
            loc=0,
        )

    edges: list[NormalizedCallEdge] = []
    callsite_targets: dict[str, list[str]] = {}
    extra: dict[str, object] = {}

    with tempfile.TemporaryDirectory(prefix="s9_pycg2_") as td:
        td_path = Path(td)
        stage_dir = td_path / "stage"
        stage_project_sources(sym_map, stage_dir, flatten_src_layout=True)
        staged_files = discover_project_py_files(str(stage_dir))
        raw_out = td_path / "pycg2_raw.json"
        cmd = [
            receipt.path,
            "--package",
            str(stage_dir),
            "--cap",
            "1000",
            "-o",
            str(raw_out),
            *staged_files,
        ]
        res = run_monitored_command(
            cmd,
            cwd=stage_dir,
            timeout_sec=timeout_sec,
            max_rss_mb=max_rss_mb,
            set_rlimit_as=False,
        )
        if res.status == "OK":
            if not raw_out.is_file() or res.returncode != 0:
                res = CommandResult(
                    "INCOMPATIBLE",
                    res.returncode,
                    res.wall_time_sec,
                    res.cpu_time_sec,
                    res.peak_rss_mb,
                    res.stdout,
                    res.stderr,
                )
            else:
                raw_data = json.loads(raw_out.read_text(encoding="utf-8"))
                edges, callsite_targets = _parse_pycg2_output(raw_data, sym_map)
                extra["raw_caller_count"] = len(raw_data.get("calls", {}))
        if res.status != "OK":
            extra["error_message"] = (res.stderr or res.stdout)[-1000:]

    return write_normalized_baseline_json(
        out_json_path,
        project_name=proj_label,
        tool_receipt=receipt,
        cmd_result=res,
        loc=sym_map.loc,
        edges=edges,
        callsite_targets=callsite_targets,
        extra_metadata=extra,
    )


def _parse_pycg2_output(
    raw_data: Mapping[str, object], sym_map: ProjectSymbolMap
) -> tuple[list[NormalizedCallEdge], dict[str, list[str]]]:
    calls_obj = raw_data.get("calls")
    if not isinstance(calls_obj, dict):
        return [], {}
    edges: list[NormalizedCallEdge] = []
    callsite_targets: dict[str, list[str]] = {}
    for raw_caller, raw_sites in calls_obj.items():
        if not isinstance(raw_caller, str) or not isinstance(raw_sites, list):
            continue
        caller, caller_in_proj = normalize_project_qualname(raw_caller, sym_map)
        if not caller_in_proj:
            continue
        caller_mod = scope_owner_module(caller, sym_map)
        for idx, site in enumerate(raw_sites):
            if not isinstance(site, dict):
                continue
            line = site.get("line", 0)
            col = site.get("col", idx)
            line_no = int(line) if isinstance(line, int) and line >= 0 else 0
            col_no = int(col) if isinstance(col, int) else idx
            callees_raw = site.get("callees")
            if not isinstance(callees_raw, list):
                continue
            site_targets: list[str] = []
            for rc in callees_raw:
                if not isinstance(rc, str):
                    continue
                callee, callee_in_proj = normalize_project_qualname(rc, sym_map)
                if not callee_in_proj:
                    continue
                for comp in expand_constructor_companions(caller, line_no, callee, sym_map):
                    site_targets.append(comp)
                    edges.append(NormalizedCallEdge(caller_mod, caller, line_no, comp, "Exact"))
            if site_targets:
                site_key = f"{caller}@{line_no}:{col_no}"
                existing = callsite_targets.setdefault(site_key, [])
                existing.extend(site_targets)
    return edges, callsite_targets


def run_jarvis_project(
    project_root: str | Path,
    out_json_path: str | Path,
    *,
    project_name: str | None = None,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    max_rss_mb: float = DEFAULT_MAX_RSS_MB,
) -> Path:
    """Execute Jarvis (jarviscg --precision) and align function-level edges to AST callsites."""
    sym_map = build_project_symbol_map(project_root)
    proj_label = project_name or sym_map.project_root.name
    receipt = collect_tool_receipt("jarvis")
    if not sym_map.discovered_files:
        empty_res = CommandResult("INCOMPATIBLE", 1, 0.0, 0.0, 0.0, "", "No Python files found")
        return write_normalized_baseline_json(
            out_json_path,
            project_name=proj_label,
            tool_receipt=receipt,
            cmd_result=empty_res,
            loc=0,
        )

    edges: list[NormalizedCallEdge] = []
    callsite_targets: dict[str, list[str]] = {}
    extra: dict[str, object] = {}

    with tempfile.TemporaryDirectory(prefix="s9_jarvis_") as td:
        td_path = Path(td)
        stage_dir = td_path / "stage"
        stage_project_sources(sym_map, stage_dir, flatten_src_layout=True)
        staged_files = discover_project_py_files(str(stage_dir))
        raw_out = td_path / "jarvis_raw.json"
        cmd = [
            receipt.path,
            *staged_files,
            "--package",
            str(stage_dir),
            "--precision",
            "-o",
            str(raw_out),
        ]
        res = run_monitored_command(
            cmd,
            cwd=stage_dir,
            timeout_sec=timeout_sec,
            max_rss_mb=max_rss_mb,
            set_rlimit_as=True,
        )
        if res.status == "OK":
            if not raw_out.is_file() or res.returncode != 0:
                res = CommandResult(
                    "INCOMPATIBLE",
                    res.returncode,
                    res.wall_time_sec,
                    res.cpu_time_sec,
                    res.peak_rss_mb,
                    res.stdout,
                    res.stderr,
                )
            else:
                raw_data = json.loads(raw_out.read_text(encoding="utf-8"))
                edges, callsite_targets = _parse_jarvis_output(raw_data, sym_map)
                extra["raw_caller_count"] = len(raw_data) if isinstance(raw_data, dict) else 0
        if res.status != "OK":
            extra["error_message"] = (res.stderr or res.stdout)[-1000:]

    return write_normalized_baseline_json(
        out_json_path,
        project_name=proj_label,
        tool_receipt=receipt,
        cmd_result=res,
        loc=sym_map.loc,
        edges=edges,
        callsite_targets=callsite_targets,
        extra_metadata=extra,
    )


def _candidate_syntactic_names(
    callee: str, caller_mod: str, sym_map: ProjectSymbolMap
) -> set[str]:
    names: set[str] = set()
    tail = callee.rsplit(".", 1)[-1]
    names.add(tail)
    if tail in ("__init__", "__new__"):
        cls_cand = callee.rsplit(".", 1)[0]
        if cls_cand in sym_map.classes:
            names.add(cls_cand.rsplit(".", 1)[-1])
            for alias, target in sym_map.module_imports.get(caller_mod, {}).items():
                norm_t, _ = normalize_project_qualname(target, sym_map)
                if norm_t == cls_cand:
                    names.add(alias)
    if callee in sym_map.classes:
        names.add(tail)
    for alias, target in sym_map.module_imports.get(caller_mod, {}).items():
        norm_t, _ = normalize_project_qualname(target, sym_map)
        if norm_t == callee:
            names.add(alias)
    return names


def match_callees_to_ast_callsites(
    caller: str,
    raw_in_proj_callees: Sequence[str],
    sym_map: ProjectSymbolMap,
) -> tuple[list[NormalizedCallEdge], dict[str, list[str]]]:
    """Match function-level callees (Jarvis/PoTo) to AST callsites for line coordinates & fanouts."""
    caller_mod = scope_owner_module(caller, sym_map)
    ast_sites = sym_map.callsites_by_scope.get(caller, [])
    fallback_line = sym_map.scope_start_line.get(caller, 1)

    edges: list[NormalizedCallEdge] = []
    site_map: dict[str, list[str]] = defaultdict(list)

    by_name: dict[str, list[ASTCallSiteInfo]] = defaultdict(list)
    unnamed_sites: list[ASTCallSiteInfo] = []
    for s in ast_sites:
        if s.call_name:
            by_name[s.call_name].append(s)
        else:
            unnamed_sites.append(s)

    for callee in sorted(set(raw_in_proj_callees)):
        cand_names = _candidate_syntactic_names(callee, caller_mod, sym_map)
        matched_sites: list[ASTCallSiteInfo] = []
        is_method = (
            "." in callee
            and callee.rsplit(".", 1)[0] in sym_map.classes
            and not callee.endswith((".__init__", ".__new__"))
        )
        for cname in cand_names:
            if cname in by_name:
                hits = by_name[cname]
                if is_method and any(h.is_attr for h in hits):
                    matched_sites.extend(h for h in hits if h.is_attr)
                else:
                    matched_sites.extend(hits)

        if not matched_sites and callee.endswith(".__call__") and ast_sites:
            matched_sites.extend(unnamed_sites or ast_sites[:1])
        elif not matched_sites and unnamed_sites:
            matched_sites.extend(unnamed_sites)

        if matched_sites:
            seen_coords: set[tuple[int, int]] = set()
            for ms in matched_sites:
                coord = (ms.lineno, ms.col_offset)
                if coord in seen_coords:
                    continue
                seen_coords.add(coord)
                explicit_init = ms.call_name in ("__init__", "__new__")
                comps = expand_constructor_companions(
                    caller,
                    ms.lineno,
                    callee,
                    sym_map,
                    is_explicit_dunder_init_call=explicit_init,
                )
                site_key = f"{caller}@{ms.lineno}:{ms.col_offset}"
                for comp in comps:
                    site_map[site_key].append(comp)
                    edges.append(NormalizedCallEdge(caller_mod, caller, ms.lineno, comp, "Exact"))
        else:
            comps = expand_constructor_companions(caller, 0, callee, sym_map)
            site_key = f"{caller}@{fallback_line}:implicit"
            for comp in comps:
                site_map[site_key].append(comp)
                edges.append(NormalizedCallEdge(caller_mod, caller, fallback_line, comp, "Exact"))

    return edges, {k: list(fold_constructor_companions(v)) for k, v in site_map.items() if v}


def _parse_jarvis_output(
    raw_data: object, sym_map: ProjectSymbolMap
) -> tuple[list[NormalizedCallEdge], dict[str, list[str]]]:
    if not isinstance(raw_data, dict):
        return [], {}
    caller_to_callees: dict[str, set[str]] = defaultdict(set)
    for raw_caller, raw_targets in raw_data.items():
        if not isinstance(raw_caller, str) or not isinstance(raw_targets, list):
            continue
        caller, caller_in_proj = normalize_project_qualname(raw_caller, sym_map)
        if not caller_in_proj:
            continue
        for rt in raw_targets:
            if not isinstance(rt, str):
                continue
            callee, callee_in_proj = normalize_project_qualname(rt, sym_map)
            if callee_in_proj:
                caller_to_callees[caller].add(callee)

    all_edges: list[NormalizedCallEdge] = []
    all_sites: dict[str, list[str]] = {}
    for caller, callees in sorted(caller_to_callees.items()):
        c_edges, c_sites = match_callees_to_ast_callsites(caller, sorted(callees), sym_map)
        all_edges.extend(c_edges)
        all_sites.update(c_sites)
    return all_edges, all_sites


def run_pysa_project(
    project_root: str | Path,
    out_json_path: str | Path,
    *,
    project_name: str | None = None,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    max_rss_mb: float = DEFAULT_MAX_RSS_MB,
) -> Path:
    """Execute Pysa (pyre analyze --no-verify --save-results-to) in an isolated scratch dir."""
    sym_map = build_project_symbol_map(project_root)
    proj_label = project_name or sym_map.project_root.name
    receipt = collect_tool_receipt("pysa")
    if not sym_map.discovered_files:
        empty_res = CommandResult("INCOMPATIBLE", 1, 0.0, 0.0, 0.0, "", "No Python files found")
        return write_normalized_baseline_json(
            out_json_path,
            project_name=proj_label,
            tool_receipt=receipt,
            cmd_result=empty_res,
            loc=0,
        )

    edges: list[NormalizedCallEdge] = []
    callsite_targets: dict[str, list[str]] = {}
    extra: dict[str, object] = {}

    with tempfile.TemporaryDirectory(prefix="s9_pysa_") as td:
        td_path = Path(td)
        stage_dir = td_path / "repo"
        stage_project_sources(sym_map, stage_dir, flatten_src_layout=True)

        (stage_dir / "pyrefly.toml").write_text(
            'check-unannotated-defs = true\ninfer-return-types = "checked"\n',
            encoding="utf-8",
        )
        taint_dir = td_path / "taint"
        taint_dir.mkdir(parents=True, exist_ok=True)
        (taint_dir / "taint.config").write_text(
            '{"sources": [], "sinks": [], "features": [], "rules": []}\n',
            encoding="utf-8",
        )
        pyre_cfg = {
            "source_directories": ["."],
            "taint_models_path": ["../taint"],
            "typeshed": PYRE_TYPESHED_DEFAULT,
        }
        (stage_dir / ".pyre_configuration").write_text(
            json.dumps(pyre_cfg, indent=2) + "\n", encoding="utf-8"
        )
        pysa_out = td_path / "pysa_out"
        pysa_out.mkdir(parents=True, exist_ok=True)

        cmd = [
            receipt.path,
            "--noninteractive",
            "analyze",
            "--no-verify",
            "--save-results-to",
            str(pysa_out),
        ]
        res = run_monitored_command(
            cmd,
            cwd=stage_dir,
            timeout_sec=timeout_sec,
            max_rss_mb=max_rss_mb,
            set_rlimit_as=False,
        )
        cg_path = pysa_out / "call-graph.json"
        ov_path = pysa_out / "override-graph.json"
        if res.status == "OK":
            if not cg_path.is_file() or res.returncode != 0:
                res = CommandResult(
                    "INCOMPATIBLE",
                    res.returncode,
                    res.wall_time_sec,
                    res.cpu_time_sec,
                    res.peak_rss_mb,
                    res.stdout,
                    res.stderr,
                )
            else:
                overrides = _load_pysa_overrides(ov_path) if ov_path.is_file() else {}
                hocg_path = pysa_out / "higher-order-call-graph.json"
                parse_paths = [cg_path, *([hocg_path] if hocg_path.is_file() else [])]
                edges, callsite_targets, row_count = _parse_pysa_call_graphs(
                    parse_paths, overrides, sym_map
                )
                extra["pysa_callgraph_rows"] = row_count
        if res.status != "OK":
            extra["error_message"] = (res.stderr or res.stdout)[-1000:]

    return write_normalized_baseline_json(
        out_json_path,
        project_name=proj_label,
        tool_receipt=receipt,
        cmd_result=res,
        loc=sym_map.loc,
        edges=edges,
        callsite_targets=callsite_targets,
        extra_metadata=extra,
    )


def _load_pysa_overrides(ov_path: Path) -> dict[str, tuple[str, ...]]:
    direct: dict[str, list[str]] = {}
    with ov_path.open("r", encoding="utf-8") as stream:
        for line in stream:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if obj.get("kind") != "override_graph":
                continue
            data = obj.get("data")
            if isinstance(data, dict):
                base = data.get("callable")
                subs = data.get("overrides")
                if isinstance(base, str) and isinstance(subs, list):
                    direct[base] = [s for s in subs if isinstance(s, str)]
    return {k: tuple(v) for k, v in direct.items()}


def _expand_pysa_override(target: str, overrides: Mapping[str, Sequence[str]]) -> list[str]:
    if not (target.startswith("Override[") and target.endswith("]")):
        return [target]
    root = target[9:-1].strip()
    expanded: list[str] = []
    stack = [root]
    seen: set[str] = set()
    while stack:
        cur = stack.pop()
        if cur in seen or len(seen) >= 64:
            continue
        seen.add(cur)
        expanded.append(cur)
        stack.extend(overrides.get(cur, ()))
    return expanded


def _extract_pysa_site_raw_targets(
    site_obj: Mapping[str, object], overrides: Mapping[str, Sequence[str]]
) -> list[tuple[str, bool]]:
    """Return (raw_target, is_constructor_site) pairs from a Pysa call-graph location entry."""
    found: list[tuple[str, bool]] = []
    for sub_val in site_obj.values():
        if not isinstance(sub_val, dict):
            continue
        for key, arr in sub_val.items():
            is_ctor = key in ("init_calls", "new_calls")
            if key == "higher_order_parameters" and isinstance(arr, list):
                for hop in arr:
                    if isinstance(hop, dict) and isinstance(hop.get("calls"), list):
                        for item in hop["calls"]:
                            if isinstance(item, dict) and isinstance(item.get("target"), str):
                                for exp in _expand_pysa_override(item["target"], overrides):
                                    found.append((exp, False))
                continue
            if not isinstance(arr, list):
                continue
            for item in arr:
                if isinstance(item, str):
                    for exp in _expand_pysa_override(item, overrides):
                        found.append((exp, is_ctor))
                elif isinstance(item, dict):
                    tgt = item.get("target")
                    if isinstance(tgt, str):
                        for exp in _expand_pysa_override(tgt, overrides):
                            found.append((exp, is_ctor))
                    if is_ctor and isinstance(item.get("receiver_class"), str):
                        found.append((item["receiver_class"], True))
    return found


def _parse_pysa_loc_line(loc_str: str) -> int:
    head = loc_str.partition(":")[0]
    return int(head) if head.isdigit() else 0


def _parse_pysa_call_graph(
    cg_path: Path,
    overrides: Mapping[str, Sequence[str]],
    sym_map: ProjectSymbolMap,
) -> tuple[list[NormalizedCallEdge], dict[str, list[str]], int]:
    edges: list[NormalizedCallEdge] = []
    callsite_targets: dict[str, list[str]] = {}
    rows = 0

    with cg_path.open("r", encoding="utf-8") as stream:
        for raw_line in stream:
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                obj = json.loads(raw_line)
            except ValueError:
                continue
            if obj.get("kind") not in ("call_graph", "higher_order_call_graph"):
                continue
            rows += 1
            data = obj.get("data")
            if not isinstance(data, dict):
                continue
            raw_caller = data.get("callable")
            calls_map = data.get("calls")
            if not isinstance(raw_caller, str) or not isinstance(calls_map, dict):
                continue
            caller, caller_in_proj = normalize_project_qualname(raw_caller, sym_map)
            if not caller_in_proj:
                continue
            caller_mod = scope_owner_module(caller, sym_map)

            for loc_str, site_obj in calls_map.items():
                if not isinstance(loc_str, str) or not isinstance(site_obj, dict):
                    continue
                line_no = _parse_pysa_loc_line(loc_str)
                site_targets: list[str] = []
                for raw_tgt, is_ctor in _extract_pysa_site_raw_targets(site_obj, overrides):
                    callee, callee_in_proj = normalize_project_qualname(raw_tgt, sym_map)
                    if not callee_in_proj:
                        continue
                    comps = expand_constructor_companions(
                        caller,
                        line_no,
                        callee,
                        sym_map,
                        is_explicit_dunder_init_call=not is_ctor and callee.endswith(".__init__"),
                    )
                    for comp in comps:
                        site_targets.append(comp)
                        edges.append(NormalizedCallEdge(caller_mod, caller, line_no, comp, "Exact"))
                if site_targets:
                    site_key = f"{caller}@{loc_str}"
                    existing = callsite_targets.setdefault(site_key, [])
                    existing.extend(site_targets)

    return edges, callsite_targets, rows



def _parse_pysa_call_graphs(
    cg_paths: Sequence[Path],
    overrides: Mapping[str, Sequence[str]],
    sym_map: ProjectSymbolMap,
) -> tuple[list[NormalizedCallEdge], dict[str, list[str]], int]:
    all_edges: list[NormalizedCallEdge] = []
    merged_sites: dict[str, list[str]] = {}
    total_rows = 0
    for path in cg_paths:
        e_part, s_part, r_part = _parse_pysa_call_graph(path, overrides, sym_map)
        all_edges.extend(e_part)
        for k, vals in s_part.items():
            merged_sites.setdefault(k, []).extend(vals)
        total_rows += r_part
    return all_edges, merged_sites, total_rows


def run_selected_callgraph_baselines(
    project_root: str | Path,
    out_dir: str | Path,
    *,
    tools: Iterable[str] = ("pycg2", "jarvis", "pysa"),
    project_name: str | None = None,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    max_rss_mb: float = DEFAULT_MAX_RSS_MB,
) -> dict[str, Path]:
    """Run requested static call-graph baselines on one project root and write JSON outputs."""
    dst_dir = Path(out_dir).resolve()
    dst_dir.mkdir(parents=True, exist_ok=True)
    proj = project_name or Path(project_root).resolve().name
    outputs: dict[str, Path] = {}
    dispatch = {
        "pycg2": run_pycg2_project,
        "jarvis": run_jarvis_project,
        "pysa": run_pysa_project,
    }
    for tool in tools:
        if tool not in dispatch:
            raise ValueError(f"Unsupported call-graph tool '{tool}' (expected one of {tuple(dispatch)})")
        out_path = dst_dir / f"{proj}_{tool}.json"
        outputs[tool] = dispatch[tool](
            project_root,
            out_path,
            project_name=proj,
            timeout_sec=timeout_sec,
            max_rss_mb=max_rss_mb,
        )
    return outputs


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--project-name", default=None)
    parser.add_argument("--tools", nargs="+", default=["pycg2", "jarvis", "pysa"])
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SEC)
    parser.add_argument("--max-rss-mb", type=float, default=DEFAULT_MAX_RSS_MB)
    args = parser.parse_args(argv)

    written = run_selected_callgraph_baselines(
        args.project_root,
        args.out_dir,
        tools=args.tools,
        project_name=args.project_name,
        timeout_sec=args.timeout,
        max_rss_mb=args.max_rss_mb,
    )
    for tool, path in written.items():
        data = json.loads(path.read_text(encoding="utf-8"))
        fanout = data.get("fanout_summary", {})
        print(
            f"[{tool}] status={data['status']} edges={fanout.get('call_edges', 0)} "
            f"mono={fanout.get('mono_calls', 0)} poly={fanout.get('poly_calls', 0)} "
            f"wall={data['wall_time_sec']}s rss={data['peak_rss_mb']}MB -> {path}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
