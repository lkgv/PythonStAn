#!/usr/bin/env python3
"""Verify an atomic PythonStAn task in its isolated worktree."""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
from collections.abc import Iterable, Iterator, Sequence
from importlib.util import find_spec
from itertools import chain, pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Final, TypedDict, cast

if not TYPE_CHECKING and __package__:
    from scripts.lint_tcb_boundary import import_bindings, proved_default_constructors
else:
    from lint_tcb_boundary import import_bindings, proved_default_constructors

MANIFEST_NAME: Final = "06_Master_DAG_Config_and_Exit_Gates_Manifest.json"
_SUPPLIED_ARTIFACTS: Final = "PythonStAn_v2_1_Audit_Abstraction_Upgrade_and_Tuning_Artifacts"
MIN_LINE_PERCENT: Final = 90
MIN_BRANCH_PERCENT: Final = 85
REQUIRED_TOOLS: Final = ("ruff", "mypy", "pytest", "coverage")


class TaskSpec(TypedDict):
    """Task identifier and file paths permitted by the manifest."""

    task_id: str
    allowed_write_files: list[str]


class _CoverageSummary(TypedDict):
    covered_lines: int
    num_statements: int
    covered_branches: int
    num_branches: int


class _CoverageFile(TypedDict):
    summary: _CoverageSummary


class _CoverageReport(TypedDict):
    files: dict[str, _CoverageFile]


_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)
_LOG_CALLS = ("print", "debug", "info", "warning", "error", "log")
Fn = ast.FunctionDef | ast.AsyncFunctionDef
Names = dict[str, str]


def ast_name(node: ast.AST | None, env: Names) -> str:
    match node:
        case ast.Name(id=name):
            return env.get(name, name)
        case ast.Attribute(value=owner, attr=attr):
            return env.get(ast.unparse(node), f"{ast_name(owner, env)}.{attr}")
        case ast.Call(func=inner) | ast.Subscript(value=inner):
            return ast_name(inner, env)
        case ast.BinOp(left=inner, op=ast.BitOr()):
            return ast_name(inner, env)
        case _:
            return ""


def name_tail(name: str) -> str:
    return name.rpartition(".")[-1]


def scoped_functions(
    body: Sequence[ast.stmt], prefix: str, cls: ast.ClassDef | None = None
) -> Iterator[tuple[str, Fn, ast.ClassDef | None]]:
    for node in body:
        if isinstance(node, ast.ClassDef):
            yield from scoped_functions(node.body, f"{prefix}.{node.name}", node)
        elif isinstance(node, _DEFS):
            name = f"{prefix}.{node.name}"
            yield name, node, cls
            yield from scoped_functions(node.body, name)


def module_source_index(
    root: Path, path: Path
) -> tuple[str, str, ast.Module, Names, frozenset[str]]:
    rel = path.relative_to(root).as_posix()
    module = rel.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
    tree = ast.parse(path.read_bytes(), filename=rel)
    typed = set()
    for name, fn, _ in scoped_functions(tree.body, module):
        if fn.returns is not None and ast.unparse(fn.returns) not in ("None", "'None'"):
            typed.add(name)
    aliases = dict(import_bindings(body_nodes(tree.body)))
    for node in tree.body:
        if isinstance(node, (*_DEFS, ast.ClassDef)):
            aliases[node.name] = f"{module}.{node.name}"
    return rel, module, tree, aliases, frozenset(typed)


def body_nodes(body: Sequence[ast.stmt]) -> Iterator[ast.AST]:
    stack: list[ast.AST] = list(reversed(body))
    while stack:
        node = stack.pop()
        if not isinstance(node, (*_DEFS, ast.ClassDef)):
            yield node
            stack.extend(reversed(list(ast.iter_child_nodes(node))))


def _env(fn: Fn, base: Names, defaults: Names) -> Names:
    args = fn.args
    params = (*args.posonlyargs, *args.args, *args.kwonlyargs)
    env = base | {arg.arg: ast_name(arg.annotation, base) for arg in params if arg.annotation}
    env.update(defaults | dict(import_bindings(body_nodes(fn.body))))
    for node in body_nodes(fn.body):
        match node:
            case (
                ast.AnnAssign(target=target, annotation=hint)
                | ast.Assign(targets=[target], value=hint)
            ):
                env[ast.unparse(target)] = ast_name(hint, env)
    return env


def source_contexts(
    module: str, tree: ast.Module, base: Names, calls: set[str] | None
) -> Iterator[tuple[str, Sequence[ast.stmt], Names]]:
    """Yield function bodies with the module and enclosing class name bindings."""
    yield module, tree.body, base
    locals_by_scope = {module: base}
    for name, fn, cls in scoped_functions(tree.body, module):
        owner = name.rpartition(".")[0]
        scope = locals_by_scope.get(owner, base)
        if cls is not None:
            scope = scope | {"self": owner, "cls": owner}
            for node in cls.body:
                if isinstance(node, ast.AnnAssign):
                    scope[f"self.{ast.unparse(node.target)}"] = ast_name(node.annotation, base)
        defaults = proved_default_constructors(fn, tree, base) if calls and name in calls else {}
        scope = _env(fn, scope, defaults)
        locals_by_scope[name] = scope
        if cls is not None and fn.name == "__init__":
            locals_by_scope[owner] = base | {
                k: v for k, v in scope.items() if k.startswith("self.")
            }
        yield name, fn.body, scope


def _read_context(node: ast.AST, env: Names) -> tuple[ast.expr, ...]:
    match node:
        case ast.If(test=part) | ast.IfExp(test=part) | ast.While(test=part):
            return (part,)
        case ast.Match(subject=part) | ast.match_case(guard=ast.expr() as part):
            return (part,)
        case ast.Call(args=args, keywords=kwargs, func=func) if (
            name_tail(ast_name(func, env)) not in _LOG_CALLS
        ):
            return (*args, *(kw.value for kw in kwargs))
    return ()


def _predicate_input(node: ast.expr | None) -> ast.expr | None:
    match node:
        case ast.Compare(left=operand) | ast.BoolOp(values=[operand, *_]):
            return _predicate_input(operand)
    return node


def _adjacent_option_operands(body: Sequence[ast.stmt]) -> Iterator[ast.Attribute]:
    """Follow captures into the first evaluated operand of the next predicate."""
    for binding, consumer in pairwise(body):
        match binding, consumer:
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.Attribute() as field), (
                ast.If(test=predicate)
                | ast.Return(value=(ast.BoolOp() | ast.Compare()) as predicate)
            ) if isinstance(first := _predicate_input(predicate), ast.Name) and first.id == name:
                yield field


def configuration_reads(
    contexts: Iterable[tuple[str, Sequence[ast.stmt], Names]], keys: tuple[str, ...]
) -> set[str]:
    """Collect live config fields appearing as condition or call operands."""
    result: set[str] = set()
    for _, body, env in contexts:
        exits = (i for i, stmt in enumerate(body, 1) if isinstance(stmt, (ast.Return, ast.Raise)))
        body = body[: next(exits, None)]
        operands = (item for node in body_nodes(body) for item in _read_context(node, env))
        for expr in chain(operands, _adjacent_option_operands(body)):
            attrs = (n for n in ast.walk(expr) if isinstance(n, ast.Attribute))
            result.update(n.attr for n in attrs if name_tail(ast_name(n.value, env)) in keys)
    return result


def _failure(message: str) -> bool:
    print(f"FAIL {message}", file=sys.stderr)
    return False


def run_step(label: str, cmd: list[str], cwd: Path) -> bool:
    """Run one verification command with explicit arguments and return its outcome."""
    print(f"==> [{label}] {' '.join(cmd)}", flush=True)
    result = subprocess.run(cmd, cwd=cwd, check=False)
    if result.returncode:
        return _failure(f"[{label}]: command exited with code {result.returncode}")
    return True


def json_object(value: object, label: str) -> dict[str, object]:
    """Validate one object read from a verification artifact."""
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ValueError(f"{label} must be a JSON object")
    return {str(key): item for key, item in value.items()}


def json_array(value: object, label: str) -> list[object]:
    """Validate one array read from a verification artifact."""
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a JSON array")
    return list(value)


def nonnegative_count(value: object, label: str) -> int:
    """Parse a nonnegative measurement from a JSON integer or CSV field."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"{label} must be a nonnegative integer")
    result = int(value)
    if result < 0:
        raise ValueError(f"{label} must be a nonnegative integer")
    return result


def _git_output(repo: Path, *args: str) -> str | None:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        errors="surrogateescape",
        check=False,
    )
    if result.returncode:
        _failure(f"[Git Status]: {result.stderr.strip()}")
        return None
    return result.stdout


def _status_paths(entries: str) -> set[str]:
    items = iter(entries.rstrip("\0").split("\0"))
    paths: set[str] = set()
    for entry in items:
        if entry:
            paths.add(entry[3:])
            if "R" in entry[:2] or "C" in entry[:2]:
                paths.add(next(items))
    return paths


def _diff_paths(entries: str) -> set[str]:
    items = iter(entries.rstrip("\0").split("\0"))
    paths: set[str] = set()
    for status in items:
        if status:
            paths.add(next(items))
            if status.startswith(("R", "C")):
                paths.add(next(items))
    return paths


def verify_write_allowlist(repo_root: Path, allowed_writes: set[str]) -> bool:
    """Check tracked and untracked changes, including both names of a rename."""
    status = _git_output(repo_root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    if status is None:
        return False
    diff = _git_output(repo_root, "diff", "--name-status", "-z", "--")
    if diff is None:
        return False
    illegal = sorted((_status_paths(status) | _diff_paths(diff)) - allowed_writes)
    if illegal:
        return _failure(f"[Write-Lock Violation]: illegal modified files {illegal}")
    return True


def load_task_spec(manifest_path: Path, task_id: str) -> TaskSpec:
    """Find the requested task in the JSON manifest or raise KeyError."""
    data = cast("dict[str, list[TaskSpec]]", json.loads(manifest_path.read_text(encoding="utf-8")))
    for task in data["tasks"]:
        if task["task_id"] == task_id:
            return task
    raise KeyError(f"Unknown task ID {task_id!r} in {manifest_path}")


def _check_tools() -> bool:
    missing = [tool for tool in REQUIRED_TOOLS if find_spec(tool) is None]
    label = ", ".join(missing)
    return not missing or _failure(f"[Missing Tools]: install the dev dependencies for {label}")


def _check_coverage(report_path: Path, targets: list[str]) -> bool:
    report = cast("_CoverageReport", json.loads(report_path.read_text(encoding="utf-8")))
    passed = True
    for target in targets:
        file_report = report["files"].get(target)
        if file_report is None:
            passed = _failure(f"[Coverage]: missing data for {target}")
            continue
        summary = file_report["summary"]
        for metric, covered, total, threshold in (
            ("line", summary["covered_lines"], summary["num_statements"], MIN_LINE_PERCENT),
            ("branch", summary["covered_branches"], summary["num_branches"], MIN_BRANCH_PERCENT),
        ):
            percent = 100 * covered / total if total else 100.0
            print(f"==> [Coverage] {target} {metric} {percent:.2f}% (minimum {threshold}%)")
            if percent < threshold:
                passed = _failure(f"[Coverage]: {target} {metric} coverage is below {threshold}%")
    return passed


def _run_tests(repo_root: Path, sources: list[str], tests: list[str]) -> bool:
    targets = [path for path in sources if not path.endswith("/__init__.py")]
    pytest = ["-m", "pytest", "-q", "-p", "no:cacheprovider", *tests]
    if not targets:
        return run_step("Pytest-Micro-Suite", [sys.executable, *pytest], repo_root)

    modules = ",".join(path.removesuffix(".py").replace("/", ".") for path in targets)
    with TemporaryDirectory(prefix="pythonstan-task-") as tmp:
        data_path = Path(tmp) / ".coverage"
        report_path = Path(tmp) / "coverage.json"
        config_path = Path(tmp) / ".coveragerc"
        config_path.write_text(
            "[report]\nexclude_also =\n    if TYPE_CHECKING:\n", encoding="utf-8"
        )
        coverage = [sys.executable, "-m", "coverage"]
        rcfile, data = f"--rcfile={config_path}", f"--data-file={data_path}"
        run = [*coverage, "run", rcfile, data, f"--source={modules}", "--branch", *pytest]
        export = [*coverage, "json", rcfile, data, "-o", str(report_path)]
        return (
            run_step("Pytest-Micro-Suite", run, repo_root)
            and run_step("Coverage-JSON", export, repo_root)
            and _check_coverage(report_path, targets)
        )


def _static_gates(
    root: Path, manifest: Path | None, sources: list[str], targets: list[str]
) -> bool:
    boundary = [sys.executable, "scripts/lint_tcb_boundary.py"]
    if manifest is None:
        boundary.extend(sources)
    if not run_step("TCB-AST-Lint", boundary, root):
        return False
    if manifest is not None:
        wiring = [sys.executable, "scripts/lint_algorithm_wiring.py", "--full-repo"]
        if not run_step("Algorithm-Wiring", [*wiring, "--manifest", str(manifest)], root):
            return False
    steps = (
        ("Ruff-Lint", ["ruff", "check", *targets]),
        ("Ruff-Format", ["ruff", "format", "--check", *targets]),
        (
            "Mypy-Strict",
            ["mypy", "--strict", *(sources if manifest is None else ["pythonstan", "scripts"])],
        ),
    )
    return all(run_step(label, [sys.executable, "-m", *args], root) for label, args in steps)


def _deliverables_exist(root: Path, writes: list[str]) -> bool:
    for path in writes:
        if not (root / path).is_file():
            return _failure(f"[Missing Deliverable]: expected file {path!r}")
    return True


def _preflight(root: Path, writes: list[str], v21: bool) -> bool:
    allowed = set(writes)
    if v21:
        return verify_write_allowlist(root, allowed) and _deliverables_exist(root, writes)
    return _deliverables_exist(root, writes) and verify_write_allowlist(root, allowed)


def _verify_task(repo_root: Path, task: TaskSpec, manifest: Path | None = None) -> bool:
    writes = task["allowed_write_files"]
    if not _preflight(repo_root, writes, manifest is not None) or not _check_tools():
        return False
    targets = [path for path in writes if path.endswith(".py")]
    sources = [path for path in targets if not path.startswith("tests/")]
    return _static_gates(repo_root, manifest, sources, targets) and _task_tests(
        repo_root, sources, [path for path in targets if path.startswith("tests/")]
    )


def _task_tests(root: Path, sources: list[str], tests: list[str]) -> bool:
    probes = [path for path in tests if path.startswith("tests/golden_probes/test_probe_")]
    micro = [path for path in tests if path not in probes]
    return _run_tests(root, sources, micro or probes) and (
        not probes
        or run_step("Golden-Probes", [sys.executable, "-m", "pytest", "-q", *probes], root)
    )


def _manifest_path(repo_root: Path, explicit: Path | None) -> Path:
    if explicit is not None:
        return repo_root / explicit
    for folder in (repo_root, repo_root / "docs/specs"):
        candidate = folder / MANIFEST_NAME
        if candidate.exists() or candidate.is_symlink():
            return candidate

    # Git lists the main checkout first, including when invoked from a linked worktree.
    worktrees = _git_output(repo_root, "worktree", "list", "--porcelain", "-z")
    field, _, details = (worktrees or "").partition("\0")
    kind, _, checkout = field.partition(" ")
    primary = Path(checkout)
    if kind == "worktree" and primary.is_absolute() and not details.startswith("bare\0"):
        candidate = primary / _SUPPLIED_ARTIFACTS / MANIFEST_NAME
        if candidate.exists() or candidate.is_symlink():
            return candidate
    raise FileNotFoundError(
        f"{MANIFEST_NAME} not found at the checkout root, docs/specs, "
        "or the supplied artifact path in the main Git checkout"
    )


def main() -> int:
    """Verify the files, static checks, tests, and coverage for one task card."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task-id", required=True, help="Task ID such as TASK-V21-01")
    parser.add_argument("--manifest", type=Path, help="Explicit path to the JSON task manifest")
    args = parser.parse_args()
    repo_root = Path.cwd()
    try:
        manifest = _manifest_path(repo_root, args.manifest)
        task = load_task_spec(manifest, args.task_id)
        if not _verify_task(
            repo_root, task, manifest if args.task_id.startswith("TASK-V21-") else None
        ):
            return 1
    except (KeyError, OSError, ValueError) as error:
        _failure(f"[Verification Error]: {error}")
        return 1
    print(f"SUCCESS: {args.task_id} passed all task verification gates.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
