"""Deterministic single-scope AST and directed graph operations."""

from __future__ import annotations

import ast
import hashlib
import heapq
from collections.abc import Callable, Iterator, Mapping, Sequence
from types import EllipsisType
from typing import Literal, TypeAlias

VarAccessMode: TypeAlias = Literal["load", "store", "del"]
_AstScalar: TypeAlias = str | bytes | int | float | complex | EllipsisType | None
_AstField: TypeAlias = ast.AST | _AstScalar | list[ast.AST | _AstScalar]


class TempVarGenerator:
    """Allocate distinct temporary names within one lowering pass."""

    def __init__(self, prefix: str = "$tmp_") -> None:
        self._prefix = prefix
        self._counter = 0

    def next_name(self) -> str:
        """Allocate the next name in this generator's sequence."""
        name = f"{self._prefix}{self._counter}"
        self._counter += 1
        return name

    def next_load_store_pair(self, span_src: ast.AST) -> tuple[ast.Name, ast.Name]:
        """Allocate load and store nodes sharing a name and source span."""
        name = self.next_name()
        load = ast.copy_location(ast.Name(id=name, ctx=ast.Load()), span_src)
        store = ast.copy_location(ast.Name(id=name, ctx=ast.Store()), span_src)
        return load, store


class VarCollector(ast.NodeVisitor):
    """Collect names evaluated or bound in the current scope."""

    def __init__(self) -> None:
        self._context: type[ast.expr_context] = ast.Load
        self._names: set[str] = set()

    def collect(self, node: ast.AST, mode: VarAccessMode) -> frozenset[str]:
        """Return names in the selected access context."""
        contexts = {"load": ast.Load, "store": ast.Store, "del": ast.Del}
        self._context = contexts[mode]
        self._names.clear()
        self.visit(node)
        return frozenset(self._names)

    def visit_Name(self, node: ast.Name) -> None:
        """Record a name when its access context matches."""
        if isinstance(node.ctx, self._context):
            self._names.add(node.id)

    def visit_alias(self, node: ast.alias) -> None:
        """Record the local binding introduced by an explicit import."""
        if node.name != "*":
            self._bind(node.asname or node.name.partition(".")[0])

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        """Collect declaration bindings, decorators, and argument defaults."""
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        """Collect asynchronous function declarations in the enclosing scope."""
        self._visit_function(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        """Collect class bindings and evaluated header expressions."""
        self._bind(node.name)
        for expression in (*node.decorator_list, *node.bases, *node.keywords):
            self.visit(expression)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        """Collect defaults evaluated at lambda creation."""
        self._visit_defaults(node.args)

    def _bind(self, name: str) -> None:
        if self._context is ast.Store:
            self._names.add(name)

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self._bind(node.name)
        for decorator in node.decorator_list:
            self.visit(decorator)
        self._visit_defaults(node.args)

    def _visit_defaults(self, arguments: ast.arguments) -> None:
        for default in (*arguments.defaults, *arguments.kw_defaults):
            if default is not None:
                self.visit(default)


class RenameTransformer(ast.NodeTransformer):
    """Rewrite name references on a structurally independent AST."""

    def __init__(self, mapping: Mapping[str, str]) -> None:
        self._mapping = dict(mapping)

    def rewrite(self, node: ast.AST) -> ast.AST:
        """Copy the AST and replace mapped name identifiers."""
        return self.visit(node)

    def visit(self, node: ast.AST) -> ast.AST:
        """Clone the node and visit its fields before constructing the result."""
        fields: dict[str, _AstField] = {}
        for name, value in ast.iter_fields(node):
            if isinstance(value, ast.AST):
                fields[name] = self.visit(value)
            elif isinstance(value, list):
                fields[name] = [
                    self.visit(item) if isinstance(item, ast.AST) else item for item in value
                ]
            else:
                fields[name] = value
        if isinstance(node, ast.Name):
            fields["id"] = self._mapping.get(node.id, node.id)
        return ast.copy_location(type(node)(**fields), node)


def canonical_ast_sha256(node: ast.AST) -> str:
    """Hash the structured AST independently of source locations."""
    source = ast.dump(node, annotate_fields=True, include_attributes=False)
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def tarjan_scc(
    nodes: Sequence[int], succ_fn: Callable[[int], Sequence[int]]
) -> tuple[tuple[int, ...], ...]:
    """Return sorted strongly connected components in reverse topological order."""
    vertices = set(nodes)
    indices: dict[int, int] = {}
    lowlinks: dict[int, int] = {}
    open_vertices: set[int] = set()
    component_stack: list[int] = []
    calls: list[tuple[int, Iterator[int]]] = []
    components: list[tuple[int, ...]] = []

    def enter(vertex: int) -> None:
        indices[vertex] = lowlinks[vertex] = len(indices)
        open_vertices.add(vertex)
        component_stack.append(vertex)
        calls.append((vertex, iter(succ_fn(vertex))))

    for root in sorted(vertices):
        if root in indices:
            continue
        enter(root)
        while calls:
            vertex, successors = calls[-1]
            neighbor = next(successors, None)
            if neighbor is not None:
                if neighbor not in vertices:
                    continue
                if neighbor not in indices:
                    enter(neighbor)
                elif neighbor in open_vertices:
                    lowlinks[vertex] = min(lowlinks[vertex], indices[neighbor])
                continue
            calls.pop()
            if calls:
                parent = calls[-1][0]
                lowlinks[parent] = min(lowlinks[parent], lowlinks[vertex])
            if lowlinks[vertex] == indices[vertex]:
                components.append(_pop_component(vertex, component_stack, open_vertices))
    return tuple(components)


def _pop_component(
    root: int, component_stack: list[int], open_vertices: set[int]
) -> tuple[int, ...]:
    component = []
    while True:
        member = component_stack.pop()
        component.append(member)
        open_vertices.remove(member)
        if member == root:
            return tuple(sorted(component))


def toposort_dag(nodes: Sequence[int], succ_fn: Callable[[int], Sequence[int]]) -> tuple[int, ...]:
    """Perform stable Kahn topological sorting over the given vertices."""
    indegrees = dict.fromkeys(nodes, 0)
    successors = {
        vertex: tuple(v for v in succ_fn(vertex) if v in indegrees) for vertex in indegrees
    }
    for neighbors in successors.values():
        for neighbor in neighbors:
            indegrees[neighbor] += 1

    ready = [vertex for vertex, indegree in indegrees.items() if indegree == 0]
    heapq.heapify(ready)
    result: list[int] = []
    while ready:
        vertex = heapq.heappop(ready)
        result.append(vertex)
        for neighbor in successors[vertex]:
            indegrees[neighbor] -= 1
            if indegrees[neighbor] == 0:
                heapq.heappush(ready, neighbor)
    if len(result) != len(indegrees):
        raise ValueError("Cycle detected in DAG")
    return tuple(result)


def is_destructurable_ast(node: ast.AST) -> bool:
    """Return whether a list or tuple node can hold unpacking targets."""
    return isinstance(node, (ast.Tuple, ast.List))
