"""Shared process monitoring, physical RSS enforcement, and symbol canonicalization."""

from __future__ import annotations

import ast
import hashlib
import importlib.metadata
import json
import os
import resource
import shutil
import signal
import subprocess
import tempfile
import time
import tokenize
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final, Literal

from pythonstan.clients_and_eval.call_graph_client import NormalizedCallEdge, canonical_call_pair
from pythonstan.clients_and_eval.dypybench_runner import fold_constructor_companions
from pythonstan.frontend.ast_loader import discover_project_py_files
from pythonstan.frontend.symbol_index import module_qualname_from_path, resolve_relative_qualname

RunStatus = Literal["OK", "TIMEOUT", "OOM", "INCOMPATIBLE"]

PYCG2_BIN_DEFAULT: Final = (
    "/working_dir/c_36e3713b2084a96f/ext_tools/pycg_v2/"
    "pycg-v2.0.0-x86_64-unknown-linux-musl/pycg"
)
PYCG2_EXPECTED_SHA256: Final = (
    "c3aa0355ce8e276810e7cb96f82a247e5d7c8ae187cd26f07d88218c2721804c"
)
POTO_REPO_DEFAULT: Final = "/working_dir/c_36e3713b2084a96f/ext_tools/PoTo"
POTO_EXPECTED_COMMIT: Final = "c9dab43c90cb6c8a3a5e1afa76e3be2bf9919b91"
PYRE_TYPESHED_DEFAULT: Final = "/usr/local/lib/pyre_check/typeshed"

DEFAULT_TIMEOUT_SEC: Final = 300.0
DEFAULT_MAX_RSS_MB: Final = 4096.0
_POLL_INTERVAL_SEC: Final = 0.20
_CLK_TCK: Final = float(os.sysconf("SC_CLK_TCK"))
_PAGE_BYTES: Final = int(os.sysconf("SC_PAGE_SIZE"))


@dataclass(frozen=True, slots=True)
class ToolReceipt:
    """Verified binary/package version and cryptographic digest for one external tool."""

    tool_name: str
    version: str
    path: str
    sha256_or_commit: str


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Resource-monitored external command execution outcome."""

    status: RunStatus
    returncode: int
    wall_time_sec: float
    cpu_time_sec: float
    peak_rss_mb: float
    stdout: str
    stderr: str


@dataclass(frozen=True, slots=True)
class ASTCallSiteInfo:
    """One syntactic call or decorator site inside a project lexical scope."""

    lineno: int
    col_offset: int
    call_name: str | None
    is_attr: bool
    is_decorator: bool = False


@dataclass(slots=True)
class ProjectSymbolMap:
    """Static symbol table, src-layout alias map, and AST callsite index for one project."""

    project_root: Path
    discovered_files: tuple[str, ...]
    loc: int
    modules: set[str]
    file_to_module: dict[str, str]
    rel_to_module: dict[str, str]
    src_alias_to_canonical: dict[str, str]
    all_scopes: set[str]
    classes: set[str]
    functions: set[str]
    class_bases_raw: dict[str, tuple[str, ...]]
    class_methods: dict[str, dict[str, str]]
    scope_start_line: dict[str, int]
    no_locals_to_canonical: dict[str, str]
    module_imports: dict[str, dict[str, str]]
    module_local_classes: dict[str, dict[str, str]]
    unique_class_by_short_name: dict[str, str]
    callsites_by_scope: dict[str, list[ASTCallSiteInfo]]
    unparsed_files: list[str]


def build_tool_env(extra_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Prepend ~/.local/bin to PATH without mutating global os.environ."""
    env = os.environ.copy()
    local_bin = os.path.expanduser("~/.local/bin")
    cur_path = env.get("PATH", "")
    parts = [p for p in cur_path.split(os.pathsep) if p]
    if local_bin not in parts:
        parts.insert(0, local_bin)
    env["PATH"] = os.pathsep.join(parts)
    if extra_env:
        env.update(extra_env)
    return env


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _pkg_version(dist_name: str, fallback: str = "unknown") -> str:
    try:
        return importlib.metadata.version(dist_name)
    except importlib.metadata.PackageNotFoundError:
        return fallback


def _resolve_cli_path(binary_name: str) -> Path:
    env = build_tool_env()
    found = shutil.which(binary_name, path=env.get("PATH"))
    if found is None:
        raise FileNotFoundError(f"External CLI binary not found on PATH: {binary_name}")
    return Path(found).resolve()


def _read_git_head(repo_dir: Path) -> str:
    git_head = repo_dir / ".git" / "HEAD"
    if git_head.is_file():
        raw = git_head.read_text(encoding="utf-8").strip()
        if raw.startswith("ref: "):
            ref_path = repo_dir / ".git" / raw[5:].strip()
            if ref_path.is_file():
                return ref_path.read_text(encoding="utf-8").strip()
        return raw
    return "unknown"


def collect_tool_receipt(tool_name: str) -> ToolReceipt:
    """Collect and verify version and binary/commit digest for an installed external baseline."""
    if tool_name == "pycg2":
        bin_path = Path(os.environ.get("PYCG2_BIN", PYCG2_BIN_DEFAULT)).resolve()
        digest = _sha256_file(bin_path)
        if digest != PYCG2_EXPECTED_SHA256:
            raise ValueError(f"PyCG v2.0 SHA-256 mismatch: {digest} != {PYCG2_EXPECTED_SHA256}")
        return ToolReceipt("pycg2", "2.0.0", str(bin_path), digest)
    if tool_name == "jarvis":
        bin_path = _resolve_cli_path("jarviscg")
        return ToolReceipt("jarvis", _pkg_version("jarviscg", "0.1.0rc7"), str(bin_path), _sha256_file(bin_path))
    if tool_name in ("pysa", "pyre"):
        bin_path = _resolve_cli_path("pyre")
        ver = _pkg_version("pyre-check", "0.10.0")
        pyrefly_ver = _pkg_version("pyrefly", "")
        full_ver = f"{ver}+pyrefly-{pyrefly_ver}" if (tool_name == "pysa" and pyrefly_ver) else ver
        return ToolReceipt(tool_name, full_ver, str(bin_path), _sha256_file(bin_path))
    if tool_name == "poto":
        repo = Path(os.environ.get("POTO_REPO", POTO_REPO_DEFAULT)).resolve()
        commit = _read_git_head(repo)
        if commit != POTO_EXPECTED_COMMIT:
            raise ValueError(f"PoTo commit mismatch: {commit} != {POTO_EXPECTED_COMMIT}")
        return ToolReceipt("poto", "ecoop2025-c9dab43", str(repo), commit)
    if tool_name == "pytype":
        py_bin = Path(os.sys.executable).resolve()
        return ToolReceipt("pytype", _pkg_version("pytype", "2024.10.11"), str(py_bin), _sha256_file(py_bin))
    if tool_name == "pyright":
        bin_path = _resolve_cli_path("pyright")
        env = build_tool_env()
        proc = subprocess.run([str(bin_path), "--version"], capture_output=True, text=True, env=env, timeout=15)
        ver = proc.stdout.strip().removeprefix("pyright ").strip() or "1.1.414"
        return ToolReceipt("pyright", ver, str(bin_path), _sha256_file(bin_path))
    raise ValueError(f"Unsupported tool receipt query: {tool_name}")


def _proc_tree_stats(root_pid: int) -> tuple[float, float]:
    """Return (total_physical_rss_mb, total_live_cpu_sec) across root_pid and all descendants."""
    children_of: dict[int, list[int]] = defaultdict(list)
    proc_stats: dict[int, tuple[int, int]] = {}
    try:
        entries = [int(name) for name in os.listdir("/proc") if name.isdigit()]
    except OSError:
        return 0.0, 0.0
    for pid in entries:
        try:
            raw_stat = Path(f"/proc/{pid}/stat").read_bytes()
            rparen = raw_stat.rfind(b")")
            if rparen < 0:
                continue
            fields = raw_stat[rparen + 2 :].split()
            ppid = int(fields[1])
            utime_ticks = int(fields[11])
            stime_ticks = int(fields[12])
            raw_statm = Path(f"/proc/{pid}/statm").read_bytes().split()
            rss_pages = int(raw_statm[1]) if len(raw_statm) > 1 else 0
            children_of[ppid].append(pid)
            proc_stats[pid] = (rss_pages, utime_ticks + stime_ticks)
        except (OSError, ValueError, IndexError):
            continue
    if root_pid not in proc_stats and root_pid not in children_of:
        return 0.0, 0.0
    total_rss_pages = 0
    total_ticks = 0
    stack = [root_pid]
    seen: set[int] = set()
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        if cur in proc_stats:
            pages, ticks = proc_stats[cur]
            total_rss_pages += pages
            total_ticks += ticks
        stack.extend(children_of.get(cur, ()))
    rss_mb = (total_rss_pages * _PAGE_BYTES) / (1024.0 * 1024.0)
    cpu_sec = total_ticks / _CLK_TCK if _CLK_TCK > 0 else 0.0
    return rss_mb, cpu_sec


def _kill_process_group(pid: int) -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pid, sig)
        except ProcessLookupError:
            return
        except PermissionError:
            try:
                os.kill(pid, sig)
            except OSError:
                return
        if sig == signal.SIGTERM:
            time.sleep(0.05)


def run_monitored_command(
    cmd: Sequence[str],
    *,
    cwd: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    max_rss_mb: float = DEFAULT_MAX_RSS_MB,
    set_rlimit_as: bool = False,
) -> CommandResult:
    """Run an external CLI while polling physical /proc VmRSS and enforcing timeout & 4 GiB RAM."""
    merged_env = build_tool_env(env)
    max_bytes = int(max_rss_mb * 1024 * 1024)

    def _preexec() -> None:
        os.setsid()
        if set_rlimit_as:
            try:
                resource.setrlimit(resource.RLIMIT_AS, (max_bytes, max_bytes))
            except (ValueError, OSError):
                pass

    with tempfile.TemporaryDirectory(prefix="s9_cmd_io_") as io_dir:
        out_path = Path(io_dir) / "stdout.txt"
        err_path = Path(io_dir) / "stderr.txt"
        with out_path.open("wb") as out_f, err_path.open("wb") as err_f:
            started = time.perf_counter()
            proc = subprocess.Popen(
                list(cmd),
                cwd=str(cwd) if cwd is not None else None,
                env=merged_env,
                stdout=out_f,
                stderr=err_f,
                preexec_fn=_preexec,
            )
            peak_rss_mb = 0.0
            peak_live_cpu = 0.0
            status: RunStatus = "OK"
            returncode = -1
            wait_cpu = 0.0
            wait_rss_mb = 0.0

            while True:
                rss_mb, live_cpu = _proc_tree_stats(proc.pid)
                if rss_mb > peak_rss_mb:
                    peak_rss_mb = rss_mb
                if live_cpu > peak_live_cpu:
                    peak_live_cpu = live_cpu

                if peak_rss_mb > max_rss_mb:
                    status = "OOM"
                    _kill_process_group(proc.pid)

                elapsed = time.perf_counter() - started
                if status == "OK" and elapsed > timeout_sec:
                    status = "TIMEOUT"
                    _kill_process_group(proc.pid)

                try:
                    wpid, wstatus, rusage = os.wait4(proc.pid, os.WNOHANG)
                except ChildProcessError:
                    returncode = proc.returncode if proc.returncode is not None else -9
                    break

                if wpid == proc.pid:
                    returncode = os.waitstatus_to_exitcode(wstatus)
                    wait_cpu = float(rusage.ru_utime + rusage.ru_stime)
                    wait_rss_mb = float(rusage.ru_maxrss) / 1024.0
                    proc.returncode = returncode
                    break

                if status in ("OOM", "TIMEOUT"):
                    try:
                        _, wstatus, rusage = os.wait4(proc.pid, 0)
                        returncode = os.waitstatus_to_exitcode(wstatus)
                        wait_cpu = float(rusage.ru_utime + rusage.ru_stime)
                        wait_rss_mb = float(rusage.ru_maxrss) / 1024.0
                        proc.returncode = returncode
                    except ChildProcessError:
                        pass
                    break

                time.sleep(_POLL_INTERVAL_SEC)

            wall_sec = time.perf_counter() - started

        stdout = out_path.read_text(encoding="utf-8", errors="replace")
        stderr = err_path.read_text(encoding="utf-8", errors="replace")

    final_rss_mb = max(peak_rss_mb, min(wait_rss_mb, max_rss_mb * 2.0) if wait_rss_mb > 0 else 0.0)
    final_cpu_sec = max(wait_cpu, peak_live_cpu)
    if status == "OK" and set_rlimit_as and returncode != 0 and "MemoryError" in (stderr + stdout):
        status = "OOM"
    return CommandResult(
        status=status,
        returncode=returncode,
        wall_time_sec=round(wall_sec, 4),
        cpu_time_sec=round(final_cpu_sec, 4),
        peak_rss_mb=round(final_rss_mb, 3),
        stdout=stdout,
        stderr=stderr,
    )


def _extract_call_name(expr: ast.expr) -> tuple[str | None, bool]:
    if isinstance(expr, ast.Name):
        return expr.id, False
    if isinstance(expr, ast.Attribute):
        return expr.attr, True
    if isinstance(expr, ast.Call):
        return _extract_call_name(expr.func)
    return None, False


def _index_scope_calls(body: Sequence[ast.stmt], out: list[ASTCallSiteInfo]) -> None:
    pending: list[ast.AST] = list(reversed(body))
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for deco in node.decorator_list:
                name, is_attr = _extract_call_name(deco)
                out.append(ASTCallSiteInfo(deco.lineno, deco.col_offset, name, is_attr, is_decorator=True))
            continue
        if isinstance(node, ast.Lambda):
            for sub in ast.walk(node.body):
                if isinstance(sub, ast.Call):
                    name, is_attr = _extract_call_name(sub.func)
                    out.append(ASTCallSiteInfo(sub.lineno, sub.col_offset, name, is_attr))
            continue
        if isinstance(node, ast.Call):
            name, is_attr = _extract_call_name(node.func)
            out.append(ASTCallSiteInfo(node.lineno, node.col_offset, name, is_attr))
        pending.extend(reversed(list(ast.iter_child_nodes(node))))


def _collect_top_imports(tree: ast.Module, mod: str, is_pkg: bool) -> dict[str, str]:
    imports: dict[str, str] = {}
    stmts: list[ast.stmt] = list(tree.body)
    for top in tree.body:
        if isinstance(top, (ast.If, ast.Try)):
            for child in ast.iter_child_nodes(top):
                if isinstance(child, ast.stmt):
                    stmts.append(child)
    for stmt in stmts:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                root = alias.name.partition(".")[0]
                imports[alias.asname or root] = alias.name if alias.asname else root
        elif isinstance(stmt, ast.ImportFrom):
            base = resolve_relative_qualname(mod, is_pkg, stmt.module, stmt.level)
            if base:
                for alias in stmt.names:
                    if alias.name != "*":
                        imports[alias.asname or alias.name] = f"{base}.{alias.name}"
    return imports


def _dotted_expr(node: ast.expr) -> str | None:
    parts: list[str] = []
    cur: ast.expr = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        return ".".join(reversed(parts))
    return None


def build_project_symbol_map(project_root: str | Path) -> ProjectSymbolMap:
    """Discover all Python files and build canonical scope, class, and callsite indices."""
    root = Path(project_root).resolve()
    files = discover_project_py_files(str(root))
    loc = 0
    modules: set[str] = set()
    file_to_module: dict[str, str] = {}
    rel_to_module: dict[str, str] = {}
    for fp in files:
        p = Path(fp).resolve()
        loc += len(p.read_bytes().splitlines())
        mod = module_qualname_from_path(str(root), str(p))
        modules.add(mod)
        file_to_module[str(p)] = mod
        rel_to_module[p.relative_to(root).as_posix()] = mod

    src_alias_to_canonical: dict[str, str] = {}
    if "src" not in modules:
        for mod in sorted(modules):
            if mod.startswith("src."):
                alias = mod[4:]
                if alias and alias not in modules:
                    src_alias_to_canonical[alias] = mod
                    top_pkg = alias.partition(".")[0]
                    if top_pkg and top_pkg not in modules and f"src.{top_pkg}" not in src_alias_to_canonical.values():
                        src_alias_to_canonical.setdefault(top_pkg, f"src.{top_pkg}")

    all_scopes: set[str] = set(modules)
    classes: set[str] = set()
    functions: set[str] = set()
    class_bases_raw: dict[str, tuple[str, ...]] = {}
    class_methods: dict[str, dict[str, str]] = defaultdict(dict)
    scope_start_line: dict[str, int] = {}
    no_locals_to_canonical: dict[str, str] = {}
    module_imports: dict[str, dict[str, str]] = {}
    module_local_classes: dict[str, dict[str, str]] = {}
    class_short_buckets: dict[str, list[str]] = defaultdict(list)
    callsites_by_scope: dict[str, list[ASTCallSiteInfo]] = defaultdict(list)
    unparsed: list[str] = []

    for fp in files:
        p = Path(fp).resolve()
        mod = file_to_module[str(p)]
        scope_start_line[mod] = 1
        no_locals_to_canonical.setdefault(mod, mod)
        if mod.startswith("src.") and "src" not in modules:
            no_locals_to_canonical.setdefault(mod[4:], mod)
        try:
            with tokenize.open(p) as stream:
                source = stream.read()
            tree = ast.parse(source, filename=str(p))
        except (OSError, SyntaxError, UnicodeError, LookupError, ValueError):
            unparsed.append(p.relative_to(root).as_posix())
            continue

        is_pkg = p.name == "__init__.py"
        module_imports[mod] = _collect_top_imports(tree, mod, is_pkg)
        local_cls_map: dict[str, str] = {}
        _index_scope_calls(tree.body, callsites_by_scope[mod])

        stack: list[tuple[Sequence[ast.stmt], str, bool, str]] = [(tree.body, mod, False, "")]
        while stack:
            stmts, parent_scope, parent_is_fn, encl_cls = stack.pop()
            for node in stmts:
                if isinstance(node, ast.ClassDef):
                    qname = (
                        f"{parent_scope}.<locals>.{node.name}"
                        if parent_is_fn
                        else f"{parent_scope}.{node.name}"
                    )
                    rel_cls = qname.removeprefix(f"{mod}.")
                    local_cls_map[rel_cls] = qname
                    local_cls_map.setdefault(node.name, qname)
                    class_short_buckets[node.name].append(qname)
                    all_scopes.add(qname)
                    classes.add(qname)
                    scope_start_line[qname] = node.lineno
                    bases = tuple(b for base in node.bases if (b := _dotted_expr(base)) is not None)
                    class_bases_raw[qname] = bases
                    _register_no_locals_aliases(qname, mod, modules, no_locals_to_canonical)
                    _index_scope_calls(node.body, callsites_by_scope[qname])
                    stack.append((node.body, qname, False, qname))
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    qname = (
                        f"{parent_scope}.<locals>.{node.name}"
                        if parent_is_fn
                        else f"{parent_scope}.{node.name}"
                    )
                    all_scopes.add(qname)
                    functions.add(qname)
                    scope_start_line[qname] = node.lineno
                    if encl_cls and not parent_is_fn:
                        class_methods[encl_cls][node.name] = qname
                    _register_no_locals_aliases(qname, mod, modules, no_locals_to_canonical)
                    _index_scope_calls(node.body, callsites_by_scope[qname])
                    stack.append((node.body, qname, True, encl_cls))
                elif not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    child_stmts = [
                        c for c in ast.iter_child_nodes(node) if isinstance(c, ast.stmt)
                    ]
                    if child_stmts:
                        stack.append((child_stmts, parent_scope, parent_is_fn, encl_cls))

        module_local_classes[mod] = local_cls_map

    unique_cls = {k: v[0] for k, v in class_short_buckets.items() if len(v) == 1}
    return ProjectSymbolMap(
        project_root=root,
        discovered_files=files,
        loc=loc,
        modules=modules,
        file_to_module=file_to_module,
        rel_to_module=rel_to_module,
        src_alias_to_canonical=src_alias_to_canonical,
        all_scopes=all_scopes,
        classes=classes,
        functions=functions,
        class_bases_raw=class_bases_raw,
        class_methods=dict(class_methods),
        scope_start_line=scope_start_line,
        no_locals_to_canonical=no_locals_to_canonical,
        module_imports=module_imports,
        module_local_classes=module_local_classes,
        unique_class_by_short_name=unique_cls,
        callsites_by_scope=dict(callsites_by_scope),
        unparsed_files=unparsed,
    )


def _register_no_locals_aliases(
    qname: str, mod: str, modules: set[str], out: dict[str, str]
) -> None:
    out.setdefault(qname, qname)
    flat = qname.replace(".<locals>.", ".")
    out.setdefault(flat, qname)
    if mod.startswith("src.") and "src" not in modules:
        no_src = qname[4:]
        out.setdefault(no_src, qname)
        out.setdefault(no_src.replace(".<locals>.", "."), qname)


def stage_project_sources(
    sym_map: ProjectSymbolMap,
    stage_dir: Path,
    *,
    flatten_src_layout: bool = True,
) -> dict[str, str]:
    """Copy discovered Python sources into a clean scratch directory without touching the repo."""
    stage_dir.mkdir(parents=True, exist_ok=True)
    root = sym_map.project_root
    can_flatten = flatten_src_layout and bool(sym_map.src_alias_to_canonical) and "src" not in sym_map.modules
    if can_flatten:
        top_names = {Path(fp).resolve().relative_to(root).parts[0] for fp in sym_map.discovered_files}
        src_children = {
            Path(fp).resolve().relative_to(root).parts[1]
            for fp in sym_map.discovered_files
            if len(Path(fp).resolve().relative_to(root).parts) > 1
            and Path(fp).resolve().relative_to(root).parts[0] == "src"
        }
        if top_names & src_children:
            can_flatten = False

    staged_to_canonical_mod: dict[str, str] = {}
    for fp in sym_map.discovered_files:
        src_path = Path(fp).resolve()
        rel = src_path.relative_to(root)
        if can_flatten and len(rel.parts) > 1 and rel.parts[0] == "src":
            dst_rel = Path(*rel.parts[1:])
        else:
            dst_rel = rel
        dst_path = (stage_dir / dst_rel).resolve()
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_path, dst_path)
        staged_to_canonical_mod[str(dst_path)] = sym_map.file_to_module[str(src_path)]
    return staged_to_canonical_mod


def _remap_src_prefix(name: str, sym_map: ProjectSymbolMap) -> str:
    if not sym_map.src_alias_to_canonical:
        return name
    prefix = name
    while prefix:
        if prefix in sym_map.src_alias_to_canonical:
            target = sym_map.src_alias_to_canonical[prefix]
            return target + name[len(prefix) :]
        prefix = prefix.rpartition(".")[0]
    return name


def _strip_top_level_pkg_scratch_prefix(cleaned: str, sym_map: ProjectSymbolMap) -> str:
    if cleaned in sym_map.no_locals_to_canonical:
        return cleaned
    has_root_init = "__init__.py" in sym_map.rel_to_module or (sym_map.project_root / "__init__.py").is_file()
    if not has_root_init:
        return cleaned
    init_mod = sym_map.rel_to_module.get("__init__.py", sym_map.project_root.name)
    for scratch_pkg in ("repo", "stage", sym_map.project_root.name):
        if not scratch_pkg or scratch_pkg in sym_map.modules and scratch_pkg != init_mod:
            continue
        if any(m.startswith(f"{scratch_pkg}.") for m in sym_map.modules):
            continue
        if cleaned == scratch_pkg:
            return init_mod or cleaned
        if cleaned.startswith(f"{scratch_pkg}."):
            tail = cleaned[len(scratch_pkg) + 1 :]
            if init_mod and f"{init_mod}.{tail}" in sym_map.no_locals_to_canonical and tail not in sym_map.no_locals_to_canonical:
                return f"{init_mod}.{tail}"
            return tail
    return cleaned


def normalize_project_qualname(raw_name: str, sym_map: ProjectSymbolMap) -> tuple[str, bool]:
    """Normalize any external baseline callable string into PythonStAn canonical coordinates.

    Returns:
        (canonical_qualname, is_in_project)
    """
    cleaned = raw_name.strip()
    if not cleaned:
        return "", False
    if cleaned.startswith("Override[") and cleaned.endswith("]"):
        cleaned = cleaned[9:-1].strip()
    if cleaned.startswith("<builtin>."):
        cleaned = "builtins." + cleaned.removeprefix("<builtin>.")
    if "@decorated" in cleaned:
        cleaned = cleaned.replace("@decorated", "")
    cleaned = cleaned.replace(":", ".")
    for suffix in (".$toplevel", ".<module>", ".module_initializer"):
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)]
    if cleaned.endswith(".$class_toplevel"):
        cleaned = cleaned[: -len(".$class_toplevel")]
    cleaned = _strip_top_level_pkg_scratch_prefix(cleaned, sym_map)
    if cleaned.endswith("_class_initializer"):
        base_cand = cleaned[: -len("_class_initializer")].rstrip(".")
        if base_cand in sym_map.no_locals_to_canonical:
            cleaned = base_cand

    remapped = _remap_src_prefix(cleaned, sym_map)
    if remapped in sym_map.no_locals_to_canonical:
        canon = sym_map.no_locals_to_canonical[remapped]
        return canon, True
    if cleaned in sym_map.no_locals_to_canonical:
        canon = sym_map.no_locals_to_canonical[cleaned]
        return canon, True

    mod_part, dot, attr_part = remapped.rpartition(".")
    if dot and mod_part in sym_map.module_imports and attr_part in sym_map.module_imports[mod_part]:
        imported_target = _remap_src_prefix(sym_map.module_imports[mod_part][attr_part], sym_map)
        if imported_target in sym_map.no_locals_to_canonical:
            return sym_map.no_locals_to_canonical[imported_target], True

    if dot and mod_part in sym_map.no_locals_to_canonical:
        owner = sym_map.no_locals_to_canonical[mod_part]
        if owner in sym_map.classes:
            resolved_method = resolve_inherited_project_method(owner, attr_part, sym_map)
            if resolved_method is not None:
                return resolved_method, True
            return f"{owner}.{attr_part}", True

    check = remapped
    while check:
        if check in sym_map.modules:
            return remapped, True
        check = check.rpartition(".")[0]
    return remapped, False


def resolve_inherited_project_method(
    cls_qname: str, method_name: str, sym_map: ProjectSymbolMap
) -> str | None:
    """Resolve `method_name` along static project base classes of `cls_qname`."""
    queue = [cls_qname]
    visited: set[str] = set()
    while queue:
        cur = queue.pop(0)
        if cur in visited:
            continue
        visited.add(cur)
        methods = sym_map.class_methods.get(cur)
        if methods and method_name in methods:
            return methods[method_name]
        cur_mod = scope_owner_module(cur, sym_map)
        for raw_base in sym_map.class_bases_raw.get(cur, ()):
            resolved_base = _resolve_class_ref_in_module(raw_base, cur_mod, sym_map)
            if resolved_base is not None and resolved_base not in visited:
                queue.append(resolved_base)
    return None


def _resolve_class_ref_in_module(
    raw_ref: str, mod: str, sym_map: ProjectSymbolMap
) -> str | None:
    local_cls = sym_map.module_local_classes.get(mod, {})
    if raw_ref in local_cls:
        return local_cls[raw_ref]
    imports = sym_map.module_imports.get(mod, {})
    head, dot, tail = raw_ref.partition(".")
    if head in imports:
        cand = f"{imports[head]}.{tail}" if dot else imports[head]
        cand = _remap_src_prefix(cand, sym_map)
        if cand in sym_map.no_locals_to_canonical:
            target = sym_map.no_locals_to_canonical[cand]
            if target in sym_map.classes:
                return target
    remapped = _remap_src_prefix(raw_ref, sym_map)
    if remapped in sym_map.no_locals_to_canonical:
        target = sym_map.no_locals_to_canonical[remapped]
        if target in sym_map.classes:
            return target
    return None


def scope_owner_module(scope_qualname: str, sym_map: ProjectSymbolMap) -> str:
    """Find the longest matching project module prefix of `scope_qualname`."""
    cur = scope_qualname
    while cur:
        if cur in sym_map.modules:
            return cur
        cur = cur.rpartition(".")[0]
    return scope_qualname.partition(".")[0]


def expand_constructor_companions(
    caller_scope: str,
    callsite_line: int,
    callee_qname: str,
    sym_map: ProjectSymbolMap,
    *,
    is_explicit_dunder_init_call: bool = False,
) -> tuple[str, ...]:
    """Align constructor edges (`Cls` and `Cls.__init__`) identically with PythonStAn."""
    if is_explicit_dunder_init_call:
        return (callee_qname,)
    if callsite_line > 0:
        sites_on_line = [
            s for s in sym_map.callsites_by_scope.get(caller_scope, ()) if s.lineno == callsite_line
        ]
        if sites_on_line and all(s.call_name in ("__init__", "__new__") for s in sites_on_line):
            return (callee_qname,)

    if callee_qname in sym_map.classes:
        init_m = resolve_inherited_project_method(callee_qname, "__init__", sym_map)
        return (callee_qname, init_m) if init_m is not None else (callee_qname,)

    if callee_qname.endswith(".__init__"):
        cls_cand = callee_qname[: -len(".__init__")]
        if cls_cand in sym_map.classes:
            if caller_scope.endswith(".__init__") and callsite_line == 0:
                caller_sites = sym_map.callsites_by_scope.get(caller_scope, ())
                cls_short = cls_cand.rsplit(".", 1)[-1]
                if not any(s.call_name == cls_short for s in caller_sites) and any(
                    s.call_name == "__init__" for s in caller_sites
                ):
                    return (callee_qname,)
            return (cls_cand, callee_qname)

    return (callee_qname,)


def compute_callsite_fanout_summary(
    callsite_targets: Mapping[str, Iterable[str]],
    edges: Iterable[NormalizedCallEdge],
) -> dict[str, int]:
    """Compute #Call-Edges, #Mono-Calls (fanout == 1), and #Poly-Calls (fanout > 1) after companion folding."""
    mono = 0
    poly = 0
    for targets in callsite_targets.values():
        folded = fold_constructor_companions(targets)
        if len(folded) == 1:
            mono += 1
        elif len(folded) > 1:
            poly += 1
    distinct_pairs = {
        canonical_call_pair(edge.caller_scope, edge.callee_qualname) for edge in edges
    }
    return {
        "total_resolved_callsites": mono + poly,
        "mono_calls": mono,
        "poly_calls": poly,
        "call_edges": len(distinct_pairs),
    }


def serialize_edges(edges: Iterable[NormalizedCallEdge]) -> list[dict[str, object]]:
    """Deterministically sort and serialize NormalizedCallEdge items for normalized JSON export."""
    unique = sorted(
        set(edges),
        key=lambda e: (e.caller_module, e.caller_scope, e.callsite_line, e.callee_qualname),
    )
    return [
        {
            "caller_module": e.caller_module,
            "caller_scope": e.caller_scope,
            "callsite_line": e.callsite_line,
            "callee_qualname": e.callee_qualname,
            "provenance": e.provenance,
        }
        for e in unique
    ]


def write_normalized_baseline_json(
    out_path: str | Path,
    *,
    project_name: str,
    tool_receipt: ToolReceipt,
    cmd_result: CommandResult,
    loc: int,
    edges: Sequence[NormalizedCallEdge] = (),
    callsite_targets: Mapping[str, Sequence[str]] | None = None,
    types: Sequence[dict[str, object]] = (),
    extra_metadata: Mapping[str, object] | None = None,
) -> Path:
    """Write normalized static baseline evidence and resource/provenance receipts to JSON."""
    dst = Path(out_path).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    fanout = compute_callsite_fanout_summary(callsite_targets or {}, edges)
    adjacency: dict[str, list[str]] = defaultdict(list)
    for caller, callee in sorted(
        {canonical_call_pair(e.caller_scope, e.callee_qualname) for e in edges}
    ):
        adjacency[caller].append(callee)

    payload: dict[str, object] = {
        "schema_version": "s9_external_baseline_v1",
        "project_name": project_name,
        "tool_name": tool_receipt.tool_name,
        "status": cmd_result.status,
        "returncode": cmd_result.returncode,
        "loc": loc,
        "wall_time_sec": cmd_result.wall_time_sec,
        "cpu_time_sec": cmd_result.cpu_time_sec,
        "peak_rss_mb": cmd_result.peak_rss_mb,
        "tool_receipt": asdict(tool_receipt),
        "fanout_summary": fanout,
        "call_graph": dict(sorted(adjacency.items())),
        "edges": serialize_edges(edges),
        "callsite_targets": {
            k: list(fold_constructor_companions(v))
            for k, v in sorted((callsite_targets or {}).items())
            if v
        },
        "types": list(types),
    }
    if extra_metadata:
        payload.update(extra_metadata)
    dst.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return dst
