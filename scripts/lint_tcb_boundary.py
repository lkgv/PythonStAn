#!/usr/bin/env python3
"""Audit the static analyzer's import, execution, and code-size boundaries."""

from __future__ import annotations

import argparse
import ast
import json
import sys
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    import lint_surgical_redlines as _redlines
    from lint_surgical_redlines import LintViolation as LintViolation
else:
    if str(Path(__file__).resolve().parents[1]) not in sys.path:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts import lint_surgical_redlines as _redlines
    from scripts.lint_surgical_redlines import LintViolation as LintViolation

MAX_FILE_LOC: Final = 450
MAX_FUNC_LOC: Final = 60
_PENDING_TARGETS_REL: Final = "scripts/pending_surgical_targets.json"
_SIZE_CODES: Final = frozenset(("LOC001", "LOC002", "TCB_CC_EXCEEDED"))
DIRTY_ROOT_PATHS: Final = (
    "legacy", "legacy_archive", "configs", "docs/development/next", "docs/refactor/evidence",
    "05_Task_DAG_and_Review_Audit_Manifest.json", "CODE_STANDARD.txt", "stubs/stdlib/somelib.py",
)
_TCB: Final = "pythonstan.tcb_core"
_LOCAL_HTTP: Final = ("urllib.request", "urllib.error")
_TRANSPORTS: Final = (*_LOCAL_HTTP, "http.client", "socket", "httpx", "requests")
_LIVE_ADAPTER: Final = "pythonstan/untrusted_llm/live_api_adapter.py"
_LOOPS: Final = (ast.For, ast.AsyncFor, ast.While)
_DECISIONS: Final = (*_LOOPS, ast.If, ast.IfExp, ast.ExceptHandler, ast.match_case)
_SCOPES: Final = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_LEGACY_CC_DEBT_ALLOWLIST: Final[frozenset[tuple[str, str, int]]] = frozenset()
FORBIDDEN_NETWORK_PKGS: Final = frozenset(
    {"openai", "anthropic", "httpx", "requests", "aiohttp", "urllib.request"}
)
FORBIDDEN_EXEC_BUILTINS: Final = frozenset({"eval", "exec", "compile", "__import__"})
TRACER_REL_PATH: Final = "pythonstan/clients_and_eval/dynamic_truth_tracer.py"
_VERIFIER_REL_PATH: Final = "scripts/verify_task.py"
_SOUND_ABSTRACTION_GATE: Final = f"{_TCB}.gates.sound_abstraction_gate"
_LAYER_PACKAGES: Final[tuple[tuple[str, int], ...]] = (
    ("pythonstan.utils", 0), ("pythonstan.graph", 0),
    (f"{_TCB}.lattice", 1), ("pythonstan.frontend", 2),
    (f"{_TCB}.global_base", 3), (f"{_TCB}.local_refine", 4),
    (f"{_TCB}.smt_seal", 5), (f"{_TCB}.gates", 6), (f"{_TCB}.backfill", 6),
    ("pythonstan.untrusted_llm", 7), ("pythonstan.clients_and_eval", 8),
)
_SESSION_MODULES: Final = tuple(
    f"{_TCB}.{m}"
    for m in ("session_models", "session_refinement", "session_attr_window", "closed_loop_refiner")
)
_L1_MODS: Final = ("errors", "telemetry", "ir_nodes", "ir_ops", "options", "protocols")
_LAYER_MODULES: Final[tuple[tuple[str, int], ...]] = (
    (_TCB, 1), *((f"{_TCB}.{m}", 1) for m in _L1_MODS),
    (f"{_TCB}.orchestrator", 6), (f"{_TCB}.slice_telemetry_collector", 6),
    *((name, 6) for name in _SESSION_MODULES),
)
_MUTABLE_CONSTRUCTORS: Final = frozenset(
    {"dict", "list", "set", "bytearray", "collections.defaultdict", "collections.deque"}
)
Issue = tuple[str, str]

def _load_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

def _pending_paths(raw: object) -> frozenset[str]:
    if isinstance(raw, dict):
        raw = next(filter(lambda v: isinstance(v, list), raw.values()), list(raw))
    if not isinstance(raw, list):
        return frozenset()
    out: set[str] = set()
    for item in raw:
        val = item.get("path") or item.get("file") if isinstance(item, dict) else item
        if isinstance(val, str) and val:
            out.add(val)
    return frozenset(out)

def _size_exemptions(repo_root: Path, rel_posix: str, ignore_pending: bool) -> tuple[int, set[str]]:
    cap, exempt, manifest = MAX_FILE_LOC, set[str](), repo_root / _redlines.FROZEN_MANIFEST_REL
    data = _load_json(manifest) if manifest.is_file() else None
    allow = data.get("frozen_monolith_loc_allowlist") if isinstance(data, dict) else None
    spec = allow.get(rel_posix) if isinstance(allow, dict) else None
    if type(spec) is int:
        cap = spec
    elif isinstance(spec, dict):
        raw = spec.get("exempt_codes")
        codes = set(map(str, raw)) & set(_SIZE_CODES) if isinstance(raw, list) else set()
        mloc = spec.get("max_file_loc")
        cap, exempt = (mloc, codes - {"LOC001"}) if type(mloc) is int else (cap, codes)
    pending = repo_root / _PENDING_TARGETS_REL
    if ignore_pending and pending.is_file() and rel_posix in _pending_paths(_load_json(pending)):
        exempt.update(_SIZE_CODES)
    return cap, exempt

def _in_package(name: str, package: str) -> bool:
    return name == package or name.startswith(f"{package}.")

def _module_layer(module_name: str) -> int:
    exact = dict((*_LAYER_MODULES, *_LAYER_PACKAGES)).get(module_name)
    if exact is not None:
        return exact
    return next((lv for pkg, lv in _LAYER_PACKAGES if _in_package(module_name, pkg)), -1)

def classify_layer(rel_posix: str) -> int:
    """Return the architecture layer, or -1 for paths outside the package."""
    return _module_layer(rel_posix.removesuffix(".py").removesuffix("/__init__").replace("/", "."))

def check_import_allowed(src_layer: int, imported_mod: str) -> str | None:
    """Return a diagnostic for an import crossing a layer boundary."""
    if 0 <= src_layer <= 6 and any(_in_package(imported_mod, p) for p in FORBIDDEN_NETWORK_PKGS):
        return f"Layer {src_layer} must never import network SDK '{imported_mod}'"
    if src_layer < 0 or not _in_package(imported_mod, "pythonstan"):
        return None
    if src_layer == 4 and _in_package(imported_mod, _SOUND_ABSTRACTION_GATE):
        return None
    if not 0 <= _module_layer(imported_mod) <= src_layer:
        return f"Layer {src_layer} must never import '{imported_mod}'"
    return None

def _import_targets(node: ast.Import | ast.ImportFrom) -> Iterator[str]:
    if isinstance(node, ast.Import):
        yield from (member.name for member in node.names)
    elif node.module and not node.level:
        for member in node.names:
            imported = f"{node.module}.{member.name}"
            if _module_layer(imported) < 0 and node.module != "pythonstan":
                yield node.module if _module_layer(node.module) >= 0 else imported
            else:
                yield imported

def import_bindings(nodes: Iterable[ast.AST]) -> Iterator[tuple[str, str]]:
    """Resolve absolute import aliases in the supplied lexical walk order."""
    for node in nodes:
        if isinstance(node, ast.Import):
            for member in node.names:
                root = member.name.partition(".")[0]
                yield member.asname or root, member.name if member.asname else root
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for member in node.names:
                yield member.asname or member.name, f"{node.module}.{member.name}"

def _qualified_name(node: ast.expr, aliases: Mapping[str, str]) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return ""
    parts.append(aliases.get(node.id, node.id))
    return ".".join(reversed(parts)).removeprefix("builtins.")

def _layer_six_issue(source: str, target: str) -> bool:
    session_module = target.endswith(".orchestrator") or target in _SESSION_MODULES
    if source.startswith("pythonstan/tcb_core/gates/"):
        return session_module or _in_package(target, f"{_TCB}.backfill")
    return session_module and source.startswith("pythonstan/tcb_core/backfill/")

def _transport_forbidden(target: str, path: str) -> bool:
    if path == _LIVE_ADAPTER and any(_in_package(target, name) for name in _LOCAL_HTTP):
        return False
    return any(_in_package(target, name) for name in _TRANSPORTS)

def _import_issues(
    node: ast.Import | ast.ImportFrom, rel_posix: str, layer: int
) -> Iterator[Issue]:
    if isinstance(node, ast.ImportFrom):
        if node.level:
            yield ("STY001", "Relative imports are forbidden")
        if any(member.name == "*" for member in node.names):
            yield ("STY001", "Wildcard imports are forbidden")
    for imported in _import_targets(node):
        if _in_package(imported, "subprocess") and rel_posix not in (
            TRACER_REL_PATH, _VERIFIER_REL_PATH
        ):
            yield ("TCB002", "subprocess is forbidden outside the tracer and verifier")
        error = (
            f"Forbidden network import '{imported}' outside the exact transport whitelist"
            if _transport_forbidden(imported, rel_posix)
            else check_import_allowed(layer, imported)
        )
        if error is not None:
            yield ("TCB001", error)
        elif layer == 6 and _layer_six_issue(rel_posix, imported):
            yield ("TCB001", f"Layer 6 module must never import '{imported}'")

def _is_mutable_expr(node: ast.expr, aliases: Mapping[str, str]) -> bool:
    pending = [node]
    while pending:
        expr = pending.pop()
        if isinstance(expr, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)):
            return True
        if isinstance(expr, ast.Call):
            if _qualified_name(expr.func, aliases) in _MUTABLE_CONSTRUCTORS:
                return True
        elif isinstance(expr, ast.Tuple):
            pending.extend(expr.elts)
    return False

def _module_statements(tree: ast.Module) -> Iterator[ast.stmt]:
    pending: list[ast.AST] = list(reversed(tree.body))
    while pending:
        node = pending.pop()
        if isinstance(node, ast.stmt):
            yield node
        if not isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.expr)):
            pending.extend(reversed(list(ast.iter_child_nodes(node))))

def _global_violations(
    tree: ast.Module, rel_posix: str, aliases: Mapping[str, str]
) -> Iterator[LintViolation]:
    for node in _module_statements(tree):
        if (
            isinstance(node, (ast.Assign, ast.AnnAssign))
            and node.value is not None
            and _is_mutable_expr(node.value, aliases)
        ):
            yield LintViolation(
                rel_posix, node.lineno, "GLOB001", "Module-level mutable state is forbidden"
            )

def _is_singleton(node: ast.ClassDef, aliases: Mapping[str, str]) -> bool:
    candidates = [*node.bases, *(item.value for item in node.keywords if item.arg == "metaclass")]
    return node.name == "Singleton" or any(
        _qualified_name(c, aliases).rsplit(".", 1)[-1] == "Singleton" for c in candidates
    )

def _function_issues(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda, aliases: Mapping[str, str]
) -> Iterator[Issue]:
    if not isinstance(node, ast.Lambda):
        span = (node.end_lineno or node.lineno) - node.lineno + 1
        if span > MAX_FUNC_LOC:
            yield ("LOC002", f"Function '{node.name}' has {span} LOC > {MAX_FUNC_LOC}")
    defaults = (*node.args.defaults, *node.args.kw_defaults)
    if any(expr is not None and _is_mutable_expr(expr, aliases) for expr in defaults):
        yield ("GLOB003", "Mutable default argument is forbidden")

def direct_argumentless_calls(tree: ast.Module) -> Iterator[ast.expr]:
    """Visit top-level calls that provide no positional or named inputs."""
    for node in tree.body:
        match node:
            case ast.Expr(value=ast.Call(func=target, args=[], keywords=[])):
                yield target

def proved_default_constructors(
    node: ast.FunctionDef | ast.AsyncFunctionDef, tree: ast.Module, names: Mapping[str, str]
) -> dict[str, str]:
    """Bind a no-input function call's fully defaulted local constructor parameters."""
    args = node.args
    positional = (*args.posonlyargs, *args.args)
    if node.decorator_list or len(positional) != len(args.defaults) or None in args.kw_defaults:
        return {}
    local_cls = {
        s.name for s in tree.body if isinstance(s, ast.ClassDef) and s.lineno < node.lineno
    }
    pairs = zip((*positional, *args.kwonlyargs), (*args.defaults, *args.kw_defaults), strict=True)
    return {
        param.arg: names[val.func.id]
        for param, val in pairs
        if isinstance(val, ast.Call) and isinstance(val.func, ast.Name) and val.func.id in local_cls
    }

def compute_function_mccabe(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    """Count branch decisions in one function, excluding nested scope bodies."""
    score = 1
    pending: list[ast.AST] = list(fn_node.body)
    while pending:
        node = pending.pop()
        if isinstance(node, _SCOPES):
            continue
        score += int(isinstance(node, _DECISIONS))
        if isinstance(node, ast.BoolOp):
            score += len(node.values) - 1
        elif isinstance(node, ast.comprehension):
            score += 1 + len(node.ifs)
        pending.extend(ast.iter_child_nodes(node))
    return score

def _complexity_violations(tree: ast.Module, path: str) -> Iterator[LintViolation]:
    debt = {name: cap for file, name, cap in _LEGACY_CC_DEBT_ALLOWLIST if file == path}
    pending: list[tuple[ast.AST, str]] = [(tree, "")]
    while pending:
        node, prefix = pending.pop()
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            prefix = f"{prefix}.{node.name}" if prefix else node.name
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and (score := compute_function_mccabe(node)) > debt.get(prefix, 12)
        ):
            msg = f"{prefix} has CC={score} > 12"
            yield LintViolation(path, node.lineno, "TCB_CC_EXCEEDED", msg)
        pending.extend((child, prefix) for child in ast.iter_child_nodes(node))

def _call_issue(node: ast.Call, rel_posix: str, aliases: Mapping[str, str]) -> Issue | None:
    callee = _qualified_name(node.func, aliases)
    if callee in FORBIDDEN_EXEC_BUILTINS or callee in {"os.system", "os.popen"}:
        return ("TCB003", f"Forbidden execution call '{callee}()'")
    if _in_package(callee, "subprocess") and rel_posix not in (TRACER_REL_PATH, _VERIFIER_REL_PATH):
        return ("TCB002", "subprocess is forbidden outside the tracer and verifier")
    if callee == "id":
        return ("DET001", "Runtime memory address id() is forbidden")
    if callee == "copy.deepcopy" or callee.endswith(".deepcopy"):
        return ("PERF01", "copy.deepcopy() is forbidden")
    if callee == "importlib.import_module" or callee.endswith(".import_module"):
        return ("TCB004", "Dynamic import_module() is forbidden")
    return None

def _handler_issue(node: ast.ExceptHandler, aliases: Mapping[str, str]) -> Issue | None:
    if node.type is None:
        return ("ERR001", "Bare 'except:' is forbidden")
    types = node.type.elts if isinstance(node.type, ast.Tuple) else (node.type,)
    names = {_qualified_name(exc, aliases).rsplit(".", 1)[-1] for exc in types}
    if "TCBInvariantViolationError" in names:
        return ("ERR002", "Never catch TCBInvariantViolationError")
    if "Exception" in names and len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
        return ("ERR003", "Silent 'except Exception: pass' is forbidden")
    return None

def _node_issues(
    node: ast.AST, rel_posix: str, layer: int, aliases: Mapping[str, str]
) -> Iterator[Issue]:
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        yield from _import_issues(node, rel_posix, layer)
    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        yield from _function_issues(node, aliases)
    elif isinstance(node, ast.ClassDef) and _is_singleton(node, aliases):
        yield ("GLOB002", "Singleton pattern is forbidden")
    elif isinstance(node, ast.Call) and (hit := _call_issue(node, rel_posix, aliases)) is not None:
        yield hit
    elif isinstance(node, ast.ExceptHandler) and (h := _handler_issue(node, aliases)) is not None:
        yield h

def audit_python_file(
    file_path: Path, repo_root: Path, *, ignore_pending: bool = False
) -> list[LintViolation]:
    """Check one Python file without executing its source."""
    rel_posix = file_path.relative_to(repo_root).as_posix()
    source = file_path.read_text(encoding="utf-8")
    lines = len(source.splitlines())
    cap, exempt = _size_exemptions(repo_root, rel_posix, ignore_pending)
    violations: list[LintViolation] = []
    if "LOC001" not in exempt and lines > cap:
        msg = f"File has {lines} LOC > {cap}"
        violations.append(LintViolation(rel_posix, lines, "LOC001", msg))
    try:
        tree = ast.parse(source, filename=rel_posix)
    except SyntaxError as error:
        return [*violations, LintViolation(rel_posix, error.lineno or 1, "SYN001", error.msg)]
    layer, aliases = classify_layer(rel_posix), dict(import_bindings(ast.walk(tree)))
    violations.extend(_global_violations(tree, rel_posix, aliases))
    if "TCB_CC_EXCEEDED" not in exempt:
        violations.extend(_complexity_violations(tree, rel_posix))
    for node in ast.walk(tree):
        violations.extend(
            LintViolation(rel_posix, getattr(node, "lineno", 1), code, msg)
            for code, msg in _node_issues(node, rel_posix, layer, aliases)
            if code not in exempt
        )
    violations.extend(_redlines.check_benchmark_coupling_ast(tree, rel_posix, layer))
    violations.extend(_redlines.check_heur_laundering_ast(tree, rel_posix, layer))
    violations.extend(_redlines.check_fake_llm_simulator_ast(tree, rel_posix))
    return sorted(violations, key=lambda v: (v.line, v.code))

def check_clean_repo_root(repo_root: Path) -> list[LintViolation]:
    """Reject archived paths, including dangling symlinks."""
    return [
        LintViolation(path, 1, "DIRTY_REPO_ROOT", "Archived path has reappeared")
        for path in DIRTY_ROOT_PATHS
        if (repo_root / path).exists() or (repo_root / path).is_symlink()
    ]

def _default_targets(repo_root: Path) -> list[Path]:
    roots = ("pythonstan", "scripts", "eval_closed_loop")
    return sorted(
        p for name in roots if (repo_root / name).is_dir() for p in (repo_root / name).rglob("*.py")
    )

def main(argv: Sequence[str] | None = None) -> int:
    repo_root = Path.cwd()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", nargs="+", type=Path)
    parser.add_argument("--ignore-pending-targets", action="store_true")
    parser.add_argument("paths", nargs="*", type=Path)
    args = parser.parse_args(argv)
    manifest = repo_root / _redlines.FROZEN_MANIFEST_REL
    violations = [
        *check_clean_repo_root(repo_root),
        *_redlines.check_frozen_file_hashes(repo_root, manifest),
    ]
    if repo_root.resolve() == Path(__file__).resolve().parents[1]:
        violations.extend(_redlines.check_provenance_suite(repo_root))
    targets = args.only or args.paths
    if not targets:
        targets = _default_targets(repo_root)
        if not targets and not violations:
            print("No pythonstan/ directory found; skipping scan.")
            return 0
    for target in targets:
        file_path = repo_root / target
        if file_path.is_file() and file_path.suffix == ".py":
            violations.extend(
                audit_python_file(file_path, repo_root, ignore_pending=args.ignore_pending_targets)
            )
        elif args.only:
            violations.append(LintViolation(str(target), 1, "PATH001", "Expected a Python file"))
    for v in violations:
        print(f"{v.file_path}:{v.line}: [{v.code}] {v.message}", file=sys.stderr)
    if violations:
        print(f"FAILED: {len(violations)} architectural/style violation(s).", file=sys.stderr)
        return 1
    print(f"PASSED: {len(targets)} file(s) passed TCB boundary audit.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
