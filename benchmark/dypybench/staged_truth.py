"""Convert verified archived DyPyBench graph rows into project-local PythonStAn truth."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import tokenize
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import TypedDict, cast

from pythonstan.clients_and_eval.dynamic_truth_tracer import DynamicTraceBundle
from pythonstan.frontend.symbol_index import module_qualname_from_path

_PROJECT_PREFIX = re.compile(r"^\.?DyPyBench\.temp\.project\d+\.")
_INLINE_COMPREHENSIONS = frozenset({"<listcomp>", "<dictcomp>", "<setcomp>"})


@dataclass(frozen=True, slots=True)
class TraceDenominators:
    """Raw archive and normalized in-project edge counts for an evidence row."""

    raw_caller_count: int
    raw_callee_observation_count: int
    raw_distinct_edge_count: int
    foreign_caller_count: int
    foreign_caller_callee_observations: int
    malformed_callee_observations: int
    unresolved_caller_observations: int
    unresolved_or_nonproject_callee_observations: int
    accepted_in_project_callee_observations: int
    in_project_distinct_edge_count: int
    exact_caller_in_project_distinct_edge_count: int
    accepted_caller_line_fallback_observations: int
    unparsed_source_files: tuple[str, ...]
    runtime_type_observation_count: int = 0
    tests_executed_from_archive: int | None = None


@dataclass(frozen=True, slots=True)
class StagedProjectTruth:
    """One verified source snapshot and its observed project-local call edges."""

    project_id: int
    source_root: Path
    artifact_path: Path
    truth: DynamicTraceBundle
    denominators: TraceDenominators


@dataclass(frozen=True, slots=True)
class _Scope:
    name: str
    path: str
    start: int
    end: int
    is_module: bool


def _join(*parts: str) -> str:
    return ".".join(part for part in parts if part)


def _scope_key(name: str) -> str:
    """Normalize explicit module markers and PEP 709 non-scope frames."""
    key: list[str] = []
    for part in name.replace(":", ".", 1).split("."):
        if part in _INLINE_COMPREHENSIONS:
            if key and key[-1] == "<locals>":
                key.pop()
        elif part not in ("", "<module>"):
            key.append(part)
    return ".".join(key)


def _definitions(
    tree: ast.AST,
) -> Iterator[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef]]:
    pending = [(tree, "", False)]
    while pending:
        node, parent, function_parent = pending.pop()
        children: Sequence[ast.AST]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            parent = _join(parent, "<locals>" if function_parent else "", node.name)
            function_parent = not isinstance(node, ast.ClassDef)
            yield parent, node
            children = node.body
        else:
            children = tuple(ast.iter_child_nodes(node))
        pending.extend((child, parent, function_parent) for child in reversed(children))


def _call_label(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _class_call_lines(
    node: ast.ClassDef, source_lines: Sequence[bytes]
) -> tuple[set[int], dict[int, set[str]]]:
    """Index direct class calls and disambiguate explicit targets on lambda lines."""
    first = node.body[0]
    start = first.lineno
    if source_lines[start - 1][: first.col_offset].strip():
        # A one-line suite shares this source coordinate with its class header.
        start += 1
    calls: set[int] = set()
    direct_labels: dict[int, set[str]] = defaultdict(set)
    excluded: set[int] = set()
    lambda_lines: set[int] = set()
    lambda_labels: dict[int, set[str]] = defaultdict(set)
    pending: list[ast.AST] = list(node.body)
    while pending:
        current = pending.pop()
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            first_line = min([current.lineno, *(deco.lineno for deco in current.decorator_list)])
            excluded.update(range(first_line, (current.end_lineno or current.lineno) + 1))
            continue
        if isinstance(current, ast.Lambda):
            lambda_lines.update(range(current.lineno, (current.end_lineno or current.lineno) + 1))
            for child in ast.walk(current):
                if isinstance(child, ast.Call):
                    lines = range(child.lineno, (child.end_lineno or child.lineno) + 1)
                    label = _call_label(child)
                    if label is None:
                        excluded.update(lines)
                    else:
                        for line in lines:
                            lambda_labels[line].add(label)
            continue
        if isinstance(current, (ast.GeneratorExp, ast.ListComp, ast.DictComp, ast.SetComp)):
            excluded.update(range(current.lineno, (current.end_lineno or current.lineno) + 1))
            continue
        if isinstance(current, ast.Call):
            calls.update(
                range(max(start, current.lineno), (current.end_lineno or current.lineno) + 1)
            )
            label = _call_label(current)
            if current.lineno >= start and label is not None:
                direct_labels[current.lineno].add(label)
        pending.extend(ast.iter_child_nodes(current))
    labelled = {
        line: direct_labels[line] - lambda_labels[line]
        for line in lambda_lines - excluded
        if line in direct_labels
    }
    return calls - excluded - lambda_lines, labelled


class _GraphMetadata(TypedDict):
    materialized_path: str
    sha256: str
    caller_count: int
    recorded_callee_count: int


class _ProjectRow(TypedDict):
    project_id: int
    project_name: str
    source_root: str
    call_graph_truth: _GraphMetadata


class _Manifest(TypedDict):
    projects: list[_ProjectRow]


class _StaticNames:
    def __init__(self, root: Path) -> None:
        self.aliases: dict[str, set[_Scope]] = defaultdict(set)
        self.scopes_by_path: dict[str, list[_Scope]] = {}
        self.class_calls: dict[tuple[str, int], set[str]] = defaultdict(set)
        self.labelled_class_calls: dict[tuple[str, int, str], set[str]] = defaultdict(set)
        unparsed: list[str] = []
        for file in sorted(root.rglob("*.py")):
            if file.is_symlink():
                continue
            relative = file.relative_to(root).as_posix()
            module = module_qualname_from_path(str(root), str(file))
            package = file.name == "__init__.py"
            without_src = module.removeprefix("src.")
            module_names = {module, without_src}
            if package:
                module_names.update({f"{module}.__init__", f"{without_src}.__init__"})
            else:
                module_names.add(file.stem)
            scopes = [_Scope(module, relative, 1, 0, True)]
            for alias in module_names:
                self.aliases[alias].add(scopes[0])
            self.scopes_by_path[relative] = scopes
            try:
                with tokenize.open(file) as stream:
                    source = stream.read()
                    tree = ast.parse(source, filename=relative)
            except (OSError, SyntaxError, UnicodeError, LookupError):
                unparsed.append(relative)
                continue
            source_lines = tuple(line.encode("utf-8") for line in source.split("\n"))
            for name, definition in _definitions(tree):
                start = definition.lineno
                current = _Scope(
                    _join(module, name), relative, start, definition.end_lineno or start, False
                )
                if isinstance(definition, ast.ClassDef):
                    direct, labelled = _class_call_lines(definition, source_lines)
                    for line in direct:
                        self.class_calls[relative, line].add(current.name)
                    for line, labels in labelled.items():
                        for label in labels:
                            self.labelled_class_calls[relative, line, label].add(current.name)
                scopes.append(current)
                aliases = {_join(alias, name) for alias in module_names}
                aliases.update(alias.replace(".<locals>.", ".") for alias in tuple(aliases))
                for alias in aliases:
                    self.aliases[alias].add(current)
        self.unparsed = tuple(unparsed)

    def caller(
        self, raw_name: str, path: str | None, line: int, raw_callee: str = ""
    ) -> tuple[str | None, bool]:
        matches = self.aliases.get(_scope_key(raw_name), set())
        if path is not None and path in self.scopes_by_path:
            file_matches = {match.name for match in matches if match.path == path}
            if len(file_matches) == 1:
                (caller,) = file_matches
                if caller == self.scopes_by_path[path][0].name:
                    class_callers = self.class_calls.get((path, line), set())
                    if not class_callers and raw_callee:
                        label = _scope_key(raw_callee).rpartition(".")[2]
                        class_callers = self.labelled_class_calls.get((path, line, label), set())
                    if len(class_callers) == 1:
                        return next(iter(class_callers)), True
                return caller, False
            enclosing = [
                scope
                for scope in self.scopes_by_path[path]
                if path not in self.unparsed
                and (scope.is_module or scope.start <= line <= scope.end)
            ]
            if enclosing:
                inner = max(
                    enclosing, key=lambda scope: (scope.name.count("."), scope.start, scope.name)
                )
                return inner.name, True
        names = {match.name for match in matches}
        if len(names) == 1:
            return next(iter(names)), False
        return None, False

    def callee(self, raw_name: str, own_prefix: str) -> str | None:
        if raw_name.startswith(own_prefix):
            raw_name = raw_name.removeprefix(own_prefix)
        elif _PROJECT_PREFIX.match(raw_name):
            return None
        key = _scope_key(raw_name)
        matches = {match.name for match in self.aliases.get(key, ()) if not match.is_module}
        if len(matches) == 1:
            return next(iter(matches))
        return None


def _file_hint(raw_path: str, project_id: int) -> str | None:
    on_host = PurePosixPath(raw_path)
    if on_host.is_absolute():
        prefix = PurePosixPath(f"/DyPyBench/temp/project{project_id}")
        if not on_host.is_relative_to(prefix):
            return None
        on_host = on_host.relative_to(prefix)
    if ".." in on_host.parts:
        return None
    hint = on_host.as_posix().removesuffix(".orig")
    return hint if hint.endswith(".py") else None


def _read_graph(path: Path, metadata: _GraphMetadata) -> dict[str, list[str]]:
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != metadata["sha256"]:
        raise ValueError(f"Graph checksum mismatch for {path}")
    graph = json.loads(data)
    if not isinstance(graph, dict) or not all(
        isinstance(edges, list) and all(isinstance(edge, str) for edge in edges)
        for edges in graph.values()
    ):
        raise ValueError(f"Invalid DynaPyt adjacency graph at {path}")
    if (
        len(graph) != metadata["caller_count"]
        or sum(map(len, graph.values())) != metadata["recorded_callee_count"]
    ):
        raise ValueError(f"Graph count mismatch for {path}")
    return cast("dict[str, list[str]]", graph)


def _inside(root: Path, relative: str) -> Path:
    path = (root / relative).resolve()
    if path == root or not path.is_relative_to(root):
        raise ValueError(f"Artifact path escapes staged cohort root: {relative}")
    return path


def _convert(root: Path, row: _ProjectRow) -> StagedProjectTruth:
    project_id = row["project_id"]
    project_root = _inside(root, row["source_root"])
    metadata = row["call_graph_truth"]
    artifact = _inside(root, metadata["materialized_path"])
    graph = _read_graph(artifact, metadata)
    known = _StaticNames(project_root)
    own_prefix = f".DyPyBench.temp.project{project_id}."
    edges: set[tuple[str, str]] = set()
    exact_caller_edges: set[tuple[str, str]] = set()
    foreign_callers = foreign_rows = malformed = caller_missing = callee_missing = accepted = 0
    line_fallback = 0
    raw_distinct_edges: set[tuple[str, str]] = set()
    for caller, observations in sorted(graph.items()):
        raw_distinct_edges.update((caller, raw.rsplit("###", 2)[0]) for raw in observations)
        if not caller.startswith(own_prefix):
            foreign_callers += 1
            foreign_rows += len(observations)
            continue
        raw_name = caller.removeprefix(own_prefix)
        for raw in observations:
            parts = raw.rsplit("###", 2)
            if len(parts) != 3 or not parts[2].isdecimal():
                malformed += 1
                continue
            raw_callee, path, line = parts
            source, inferred_frame = known.caller(
                raw_name, _file_hint(path, project_id), int(line), raw_callee
            )
            if source is None:
                caller_missing += 1
                continue
            target = known.callee(raw_callee, own_prefix)
            if target is None:
                callee_missing += 1
                continue
            accepted += 1
            line_fallback += int(inferred_frame)
            edges.add((source, target))
            if not inferred_frame:
                exact_caller_edges.add((source, target))
    raw_rows = sum(map(len, graph.values()))
    assert raw_rows == foreign_rows + malformed + caller_missing + callee_missing + accepted
    truth = DynamicTraceBundle(row["project_name"], frozenset(edges), {}, 0, False)
    counts = TraceDenominators(
        len(graph),
        raw_rows,
        len(raw_distinct_edges),
        foreign_callers,
        foreign_rows,
        malformed,
        caller_missing,
        callee_missing,
        accepted,
        len(edges),
        len(exact_caller_edges),
        line_fallback,
        known.unparsed,
    )
    return StagedProjectTruth(project_id, project_root, artifact, truth, counts)


def iter_staged_truth(
    cohort_root: str | Path, project_ids: frozenset[int] | None = None
) -> Iterator[StagedProjectTruth]:
    """Yield verified graph-only bundles, in deployment ID order, for registered projects."""
    root = Path(cohort_root).resolve()
    manifest = cast(_Manifest, json.loads((root / "manifest.json").read_text(encoding="utf-8")))
    rows = sorted(manifest["projects"], key=lambda row: row["project_id"])
    known_ids = {row["project_id"] for row in rows}
    if project_ids is not None and not project_ids.issubset(known_ids):
        raise ValueError(f"IDs outside staged PASS cohort: {sorted(project_ids - known_ids)}")
    for row in rows:
        if project_ids is None or row["project_id"] in project_ids:
            yield _convert(root, row)


def main() -> None:
    """Emit an auditable normalized trace denominator table without running any target."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--project-id", type=int, action="append")
    args = parser.parse_args()
    ids = None if args.project_id is None else frozenset(args.project_id)
    rows = [
        {
            "project_id": project.project_id,
            "project_name": project.truth.project_name,
            **asdict(project.denominators),
        }
        for project in iter_staged_truth(args.root, ids)
    ]
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
