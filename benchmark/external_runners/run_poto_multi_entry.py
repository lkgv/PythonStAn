#!/usr/bin/env python3
"""Isolated multi-entry runner for PoToCG (ECOOP 2025 commit c9dab43) with sys.addaudithook."""

from __future__ import annotations

import argparse
import ast
import json
import os
import sys
import tempfile
import types
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from benchmark.external_runners.common import (
    CommandResult,
    DEFAULT_MAX_RSS_MB,
    DEFAULT_TIMEOUT_SEC,
    ProjectSymbolMap,
    build_project_symbol_map,
    collect_tool_receipt,
    expand_constructor_companions,
    normalize_project_qualname,
    run_monitored_command,
    scope_owner_module,
    stage_project_sources,
    write_normalized_baseline_json,
)
from benchmark.external_runners.run_callgraph_baselines import match_callees_to_ast_callsites
from pythonstan.clients_and_eval.call_graph_client import NormalizedCallEdge
from pythonstan.clients_and_eval.dypybench_runner import fold_constructor_companions


def _is_test_rel_path(rel_posix: str) -> bool:
    parts = rel_posix.split("/")
    stem = Path(parts[-1]).stem
    if stem.startswith("test_") or stem.endswith("_test") or stem == "conftest":
        return True
    return any(seg in ("test", "tests") for seg in parts[:-1])


def _poto_encl_to_qualname(raw_encl: str, pkg_dir: str) -> str:
    rel = raw_encl
    if rel.startswith(pkg_dir):
        rel = rel[len(pkg_dir) :]
    rel = rel.lstrip("/")
    file_part, sep, sym_part = rel.partition(":")
    if file_part.endswith(".py"):
        mod_parts = list(Path(file_part).with_suffix("").parts)
        if mod_parts and mod_parts[-1] == "__init__":
            mod_parts = mod_parts[:-1]
        mod_qname = ".".join(mod_parts)
    else:
        mod_qname = file_part.replace("/", ".")
    if not sep or not sym_part or sym_part == "module_initializer":
        return mod_qname
    return f"{mod_qname}.{sym_part}" if mod_qname else sym_part


def _run_poto_child_worker(
    stage_dir: Path,
    poto_repo: Path,
    raw_out_path: Path,
    top_packages: Sequence[str],
) -> int:
    """Execute inside isolated child process with sys.addaudithook enforcement."""
    stage_resolved = str(stage_dir.resolve())
    pkg_dir = stage_resolved + "/"
    poto_resolved = str(poto_repo.resolve())
    top_pkg_set = set(top_packages)

    # Ensure stage_dir is NEVER on sys.path so concrete eval cannot import target modules
    sys.path[:] = [
        p for p in sys.path if p and str(Path(p).resolve()) != stage_resolved
    ]
    sys.path.insert(0, poto_resolved)
    sys.path.insert(1, os.path.join(poto_resolved, "pt_engine"))

    audit_counters = {
        "dynamic_exec_count": 0,
        "guarded_file_exec": 0,
        "blocked_guard_attempts": 0,
    }

    def _in_dynamic_string_eval() -> bool:
        frame = sys._getframe(1)
        depth = 0
        while frame is not None and depth < 40:
            if frame.f_code.co_filename == "<string>":
                return True
            frame = frame.f_back
            depth += 1
        return False

    def _audit_hook(event: str, args: tuple[object, ...]) -> None:
        if event in (
            "subprocess.Popen",
            "os.system",
            "os.popen",
            "os.posix_spawn",
            "os.posix_spawnp",
            "socket.connect",
        ):
            audit_counters["blocked_guard_attempts"] += 1
            raise PermissionError(f"PoTo sandbox blocked external side-effect event: {event}")

        if event == "open" and args:
            target = args[0]
            mode = str(args[1]) if len(args) > 1 and args[1] is not None else "r"
            if isinstance(target, (str, os.PathLike)):
                try:
                    resolved = os.path.realpath(os.fspath(target))
                except OSError:
                    resolved = str(target)
                if resolved == stage_resolved or resolved.startswith(pkg_dir):
                    if any(ch in mode for ch in ("w", "a", "x", "+")):
                        audit_counters["blocked_guard_attempts"] += 1
                        raise PermissionError("PoTo sandbox blocked write to staged source")
                    if _in_dynamic_string_eval():
                        audit_counters["blocked_guard_attempts"] += 1
                        raise PermissionError("PoTo sandbox blocked dynamic eval open of target source")

        if event == "exec" and args:
            code_obj = args[0]
            if isinstance(code_obj, types.CodeType):
                fname = code_obj.co_filename
                if fname == "<string>":
                    audit_counters["dynamic_exec_count"] += 1
                elif fname and (fname == stage_resolved or fname.startswith(pkg_dir)):
                    audit_counters["blocked_guard_attempts"] += 1
                    raise PermissionError(f"Blocked direct execution of benchmark file: {fname}")

    sys.addaudithook(_audit_hook)

    try:
        import pt_engine.worklist as pworklist
        import pt_engine.globals as pglobals
        import pt_engine.datatypes as pdatatypes
        from pt_engine.solvers.call_stmt_solver import CallStmt
        from pt_engine.visitors.function_visitor import add_function_rep
        from pt_engine.visitors.module_visitor import ModuleVisitor

        # Patch ModuleVisitor so all discovered top-level project packages/modules stay in package_env
        def _patched_visit_import(self: object, node: ast.Import) -> None:
            import_list = getattr(self, "import_list")
            mod_obj = getattr(self, "module_obj")
            is_internal = False
            for alias in node.names:
                import_list.append(alias.name)
                root_pkg = alias.name.partition(".")[0]
                if root_pkg in top_pkg_set:
                    is_internal = True
            if is_internal:
                mod_obj.add_package_env(node)
            else:
                mod_obj.add_extern_env(node)

        def _patched_visit_import_from(self: object, node: ast.ImportFrom) -> None:
            import_list = getattr(self, "import_list")
            mod_obj = getattr(self, "module_obj")
            if node.level and node.level > 0:
                mod_obj.add_package_env(node)
                return
            mod_name = node.module or ""
            root_pkg = mod_name.partition(".")[0]
            if root_pkg in top_pkg_set:
                mod_obj.add_package_env(node)
            else:
                import_list.append(mod_name)
                mod_obj.add_extern_env(node)

        ModuleVisitor.visit_Import = _patched_visit_import
        ModuleVisitor.visit_ImportFrom = _patched_visit_import_from

        primary_pkg = top_packages[0] if top_packages else "pkg"
        pglobals.reset_globals()
        pglobals.curr_package_dir = pkg_dir
        pglobals.package_name = primary_pkg
        pworklist.worklist.clear()

        pworklist.init_package_env(pkg_dir, primary_pkg)

        # Discover and parse test files so tests/ entrypoints are also registered
        test_modules: list[tuple[str, object]] = []
        for py_path in sorted(stage_dir.rglob("*.py")):
            if py_path.is_symlink():
                continue
            s_path = str(py_path.resolve()).replace("\\", "/")
            if s_path in pglobals.package_env:
                continue
            mv = ModuleVisitor(s_path, primary_pkg)
            try:
                src = py_path.read_text(encoding="utf-8", errors="replace")
                tree = ast.parse(src, type_comments=True)
                mv.visit(tree)
                mv.post_process()
            except (SyntaxError, ValueError, OSError):
                continue
            pglobals.package_env[s_path] = mv.module_obj
            test_modules.append((s_path, mv.module_obj))

        pworklist.add_module_initializers_to_worklist(True)
        pworklist.init_class_hierarchy()
        pworklist.init_mros()
        pworklist.init_properties()

        enqueued_public = 0
        enqueued_tests = 0

        # 1. Enqueue top-level public functions across non-test package modules
        test_path_set = {p for p, _ in test_modules}
        for mod_path, mod_obj in list(pglobals.package_env.items()):
            rel_posix = mod_path[len(pkg_dir) :] if mod_path.startswith(pkg_dir) else mod_path
            is_test = mod_path in test_path_set or _is_test_rel_path(rel_posix)
            if not is_test:
                for fn in mod_obj.funcs:
                    if not fn.name.startswith("_") or fn.name in ("main", "__call__"):
                        params = [
                            a.arg
                            for a in (
                                *fn.args.posonlyargs,
                                *fn.args.args,
                                *([fn.args.vararg] if fn.args.vararg else []),
                                *fn.args.kwonlyargs,
                                *([fn.args.kwarg] if fn.args.kwarg else []),
                            )
                        ]
                        if fn not in pglobals.stmts:
                            add_function_rep(mod_obj, mod_path, fn, params)
                        pworklist.add_to_worklist(fn)
                        pglobals.encl_path.setdefault(fn, f"{rel_posix}:{fn.name}")
                        enqueued_public += 1
            else:
                # 2. Enqueue top-level test_* functions AND TestCase test_* methods
                for fn in mod_obj.funcs:
                    if fn.name.startswith("test"):
                        params = [a.arg for a in (*fn.args.posonlyargs, *fn.args.args)]
                        if fn not in pglobals.stmts:
                            add_function_rep(mod_obj, mod_path, fn, params)
                        pworklist.add_to_worklist(fn)
                        pglobals.encl_path.setdefault(fn, f"{rel_posix}:{fn.name}")
                        enqueued_tests += 1
                for cls in mod_obj.classes:
                    test_methods = [
                        elem
                        for elem in cls.body
                        if isinstance(elem, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and (elem.name.startswith("test") or elem.name in ("setUp", "setUpClass"))
                    ]
                    if not any(m.name.startswith("test") for m in test_methods):
                        continue
                    cls_key = f"{mod_path}:{cls.name}"
                    meta_oid = pglobals.meta_objects.get(cls_key)
                    user_oid = None
                    if meta_oid and meta_oid in pglobals.objects:
                        user_oid = f"o_{pglobals.fresh_obj()}"
                        pglobals.objects[user_oid] = pdatatypes.Object(
                            "user",
                            cls_meta_obj=pglobals.objects[meta_oid],
                            module_name=mod_path,
                        )
                    for m_fn in test_methods:
                        params = [a.arg for a in (*m_fn.args.posonlyargs, *m_fn.args.args)]
                        pglobals.module_names[m_fn] = mod_path
                        pglobals.encl_class[m_fn] = cls
                        if m_fn not in pglobals.stmts:
                            add_function_rep(mod_obj, mod_path, m_fn, params)
                        if user_oid and "self" in pglobals.local_env.get(m_fn, {}):
                            pglobals.pt_graph.addEdge(pglobals.local_env[m_fn]["self"], user_oid, "")
                        pworklist.add_to_worklist(m_fn)
                        pglobals.encl_path.setdefault(m_fn, f"{rel_posix}:{cls.name}.{m_fn.name}")
                        if m_fn.name.startswith("test"):
                            enqueued_tests += 1

        pworklist.worklist_solve(True)

        # Extract call_graph edges AND CallStmt pointer targets BEFORE reset_globals()
        cg_pairs: list[tuple[str, str]] = []
        for edge in pglobals.call_graph.getAllEdges():
            src_raw = pglobals.encl_path.get(edge.src)
            tgt_raw = pglobals.encl_path.get(edge.tgt)
            if isinstance(src_raw, str) and isinstance(tgt_raw, str):
                cg_pairs.append(
                    (_poto_encl_to_qualname(src_raw, pkg_dir), _poto_encl_to_qualname(tgt_raw, pkg_dir))
                )

        stmt_sites: list[dict[str, object]] = []
        for func_def, stmts_list in pglobals.stmts.items():
            src_raw = pglobals.encl_path.get(func_def)
            if not isinstance(src_raw, str):
                continue
            caller_q = _poto_encl_to_qualname(src_raw, pkg_dir)
            for idx, st in enumerate(stmts_list):
                if not isinstance(st, CallStmt):
                    continue
                targets: list[str] = []
                for fvar in st.funcs:
                    if isinstance(fvar, str) and fvar.startswith("c_"):
                        continue
                    for oedge in pglobals.pt_graph.getEdgesFromSource(fvar):
                        oid = oedge.tgt
                        if isinstance(oid, str) and oid.startswith("c_"):
                            continue
                        obj = pglobals.objects.get(oid)
                        if obj is None:
                            continue
                        if obj.kind == "meta_func" and obj.func in pglobals.encl_path:
                            targets.append(_poto_encl_to_qualname(pglobals.encl_path[obj.func], pkg_dir))
                        elif obj.kind == "meta_cls" and obj.cls is not None and obj.module_name:
                            targets.append(
                                _poto_encl_to_qualname(f"{obj.module_name}:{obj.cls.name}", pkg_dir)
                            )
                if targets:
                    stmt_sites.append({"caller": caller_q, "site_idx": idx, "targets": targets})

        payload = {
            "ok": True,
            "cg_pairs": cg_pairs,
            "stmt_sites": stmt_sites,
            "enqueued_public_funcs": enqueued_public,
            "enqueued_test_funcs": enqueued_tests,
            **audit_counters,
        }
        raw_out_path.write_text(json.dumps(payload), encoding="utf-8")
        return 0
    except BaseException as exc:
        err_payload = {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            **audit_counters,
        }
        raw_out_path.write_text(json.dumps(err_payload), encoding="utf-8")
        return 2


def _parse_poto_worker_output(
    worker_data: dict[str, object], sym_map: ProjectSymbolMap
) -> tuple[list[NormalizedCallEdge], dict[str, list[str]]]:
    caller_to_callees: dict[str, set[str]] = defaultdict(set)
    for pair in worker_data.get("cg_pairs", ()):
        if isinstance(pair, list) and len(pair) == 2:
            rc, rt = pair
            if isinstance(rc, str) and isinstance(rt, str):
                caller, c_in = normalize_project_qualname(rc, sym_map)
                callee, t_in = normalize_project_qualname(rt, sym_map)
                if c_in and t_in:
                    caller_to_callees[caller].add(callee)

    poto_callsite_targets: dict[str, list[str]] = {}
    for row in worker_data.get("stmt_sites", ()):
        if not isinstance(row, dict):
            continue
        raw_caller = row.get("caller")
        site_idx = row.get("site_idx", 0)
        raw_targets = row.get("targets")
        if not isinstance(raw_caller, str) or not isinstance(raw_targets, list):
            continue
        caller, c_in = normalize_project_qualname(raw_caller, sym_map)
        if not c_in:
            continue
        site_proj: list[str] = []
        for rt in raw_targets:
            if isinstance(rt, str):
                callee, t_in = normalize_project_qualname(rt, sym_map)
                if t_in:
                    caller_to_callees[caller].add(callee)
                    for comp in expand_constructor_companions(caller, 0, callee, sym_map):
                        site_proj.append(comp)
        if site_proj:
            poto_callsite_targets[f"{caller}#stmt{site_idx}"] = list(
                fold_constructor_companions(site_proj)
            )

    edges: list[NormalizedCallEdge] = []
    ast_sites: dict[str, list[str]] = {}
    for caller, callees in sorted(caller_to_callees.items()):
        c_edges, c_sites = match_callees_to_ast_callsites(caller, sorted(callees), sym_map)
        edges.extend(c_edges)
        ast_sites.update(c_sites)

    final_sites = poto_callsite_targets if poto_callsite_targets else ast_sites
    return edges, final_sites


def run_poto_project(
    project_root: str | Path,
    out_json_path: str | Path,
    *,
    project_name: str | None = None,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    max_rss_mb: float = DEFAULT_MAX_RSS_MB,
) -> Path:
    """Run multi-entry PoToCG in a sandboxed child process and write normalized JSON output."""
    sym_map = build_project_symbol_map(project_root)
    proj_label = project_name or sym_map.project_root.name
    receipt = collect_tool_receipt("poto")
    if not sym_map.discovered_files:
        empty_res = CommandResult("INCOMPATIBLE", 1, 0.0, 0.0, 0.0, "", "No Python files found")
        return write_normalized_baseline_json(
            out_json_path,
            project_name=proj_label,
            tool_receipt=receipt,
            cmd_result=empty_res,
            loc=0,
            extra_metadata={"poto_dynamic_exec_count": 0, "poto_guarded_file_exec": 0},
        )

    edges: list[NormalizedCallEdge] = []
    callsite_targets: dict[str, list[str]] = {}
    extra: dict[str, object] = {
        "poto_dynamic_exec_count": 0,
        "poto_guarded_file_exec": 0,
    }

    with tempfile.TemporaryDirectory(prefix="s9_poto_") as td:
        td_path = Path(td)
        stage_dir = td_path / "stage"
        empty_cwd = td_path / "empty_cwd"
        empty_cwd.mkdir(parents=True, exist_ok=True)
        stage_project_sources(sym_map, stage_dir, flatten_src_layout=True)

        top_pkgs = sorted(
            {
                p.name.removesuffix(".py")
                for p in stage_dir.iterdir()
                if p.name not in ("__pycache__", "setup.py")
                and (p.is_dir() or p.suffix == ".py")
            }
        )
        raw_out = td_path / "poto_worker.json"
        cmd = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--_child-worker",
            "--stage-dir",
            str(stage_dir),
            "--poto-repo",
            receipt.path,
            "--raw-out",
            str(raw_out),
            "--top-pkgs",
            json.dumps(top_pkgs),
        ]
        res = run_monitored_command(
            cmd,
            cwd=empty_cwd,
            timeout_sec=timeout_sec,
            max_rss_mb=max_rss_mb,
            set_rlimit_as=True,
        )
        worker_data: dict[str, object] = {}
        if raw_out.is_file():
            try:
                worker_data = json.loads(raw_out.read_text(encoding="utf-8"))
            except ValueError:
                worker_data = {}

        if isinstance(worker_data.get("dynamic_exec_count"), int):
            extra["poto_dynamic_exec_count"] = worker_data["dynamic_exec_count"]
        if isinstance(worker_data.get("guarded_file_exec"), int):
            extra["poto_guarded_file_exec"] = worker_data["guarded_file_exec"]
        if isinstance(worker_data.get("blocked_guard_attempts"), int):
            extra["poto_blocked_guard_attempts"] = worker_data["blocked_guard_attempts"]
        if isinstance(worker_data.get("enqueued_public_funcs"), int):
            extra["poto_enqueued_public_funcs"] = worker_data["enqueued_public_funcs"]
        if isinstance(worker_data.get("enqueued_test_funcs"), int):
            extra["poto_enqueued_test_funcs"] = worker_data["enqueued_test_funcs"]

        if res.status == "OK":
            if res.returncode != 0 or not worker_data.get("ok"):
                err_msg = str(worker_data.get("error") or res.stderr or res.stdout)[-1000:]
                StatusVal = "OOM" if "MemoryError" in err_msg else "INCOMPATIBLE"
                res = CommandResult(
                    StatusVal,
                    res.returncode,
                    res.wall_time_sec,
                    res.cpu_time_sec,
                    res.peak_rss_mb,
                    res.stdout,
                    res.stderr,
                )
                extra["error_message"] = err_msg
            else:
                edges, callsite_targets = _parse_poto_worker_output(worker_data, sym_map)
        else:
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


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--_child-worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--stage-dir", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--poto-repo", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--raw-out", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--top-pkgs", type=str, default="[]", help=argparse.SUPPRESS)

    parser.add_argument("--project-root", type=Path)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--project-name", default=None)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SEC)
    parser.add_argument("--max-rss-mb", type=float, default=DEFAULT_MAX_RSS_MB)
    args = parser.parse_args(argv)

    if args._child_worker:
        return _run_poto_child_worker(
            args.stage_dir,
            args.poto_repo,
            args.raw_out,
            json.loads(args.top_pkgs),
        )

    if args.project_root is None or args.out_dir is None:
        parser.error("--project-root and --out-dir are required")

    proj = args.project_name or args.project_root.resolve().name
    out_path = args.out_dir.resolve() / f"{proj}_poto.json"
    written = run_poto_project(
        args.project_root,
        out_path,
        project_name=proj,
        timeout_sec=args.timeout,
        max_rss_mb=args.max_rss_mb,
    )
    data = json.loads(written.read_text(encoding="utf-8"))
    fanout = data.get("fanout_summary", {})
    print(
        f"[poto] status={data['status']} edges={fanout.get('call_edges', 0)} "
        f"mono={fanout.get('mono_calls', 0)} poly={fanout.get('poly_calls', 0)} "
        f"dyn_exec={data.get('poto_dynamic_exec_count', 0)} "
        f"guarded_file_exec={data.get('poto_guarded_file_exec', 0)} "
        f"wall={data['wall_time_sec']}s rss={data['peak_rss_mb']}MB -> {written}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
