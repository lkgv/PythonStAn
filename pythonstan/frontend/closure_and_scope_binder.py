"""Resolve lexical bindings and cell ownership from the TAC module."""

from __future__ import annotations

import ast
import symtable
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from keyword import iskeyword
from typing import TypeGuard

from pythonstan.frontend.ast_loader import LoadedSourceFile, load_python_ast
from pythonstan.graph.cfg_model import ScopeId
from pythonstan.tcb_core.errors import FrontendSyntaxIsolationError
from pythonstan.utils.ast_helpers import RenameTransformer
from pythonstan.utils.immutable_map import ImmutableMap, immutable_map_from_pairs

_TYPE_PARAMETERS = ".<type_parameters>"
_FIRST_SCOPE_ID = ScopeId(0)
_CLASS_CELLS = frozenset(
    ("__class__", "__classdict__") if sys.version_info >= (3, 12) else ("__class__",)
)


@dataclass(frozen=True, slots=True)
class LexicalBindingPlan:
    """The names and cell origins of one lexical scope.

    A class can forward a free cell while having a class-body local with the
    same name. If a class both owns and reads a same-named cell, cell_origins
    records the free origin for its own accesses. cell_vars identifies the
    cells it owns for descendants.
    """

    scope_id: ScopeId
    local_vars: frozenset[str]
    cell_vars: frozenset[str]
    free_vars: frozenset[str]
    global_vars: frozenset[str]
    cell_origins: ImmutableMap[str, ScopeId]
    injects_dunder_class: bool
    source_line: int = 0
    symbol_free_vars: frozenset[str] = frozenset()
    source_kind: str = ""
    source_name: str = ""
    source_parent_scope: ScopeId | None = None


@dataclass(frozen=True, slots=True)
class _ScopeFacts:
    qualified: str
    name: str
    kind: str
    parent: int | None
    local: frozenset[str]
    free: frozenset[str]
    global_: frozenset[str]
    source_line: int


def _string_fields(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        for _, value in ast.iter_fields(node):
            if isinstance(value, str):
                names.add(value)
            elif isinstance(value, list):
                names.update(item for item in value if isinstance(item, str))
    return names


def _has_synthetic_name(node: ast.AST) -> TypeGuard[ast.Name]:
    return isinstance(node, ast.Name) and (not node.id.isidentifier() or iskeyword(node.id))


def _source(tree: ast.Module) -> tuple[str, dict[str, str]]:
    # TAC introduces synthetic identifiers as Name nodes. Symtable reads source,
    # so give these names collision-free spellings before unparsing.
    synthetic = sorted({node.id for node in ast.walk(tree) if _has_synthetic_name(node)})
    if not synthetic:
        return ast.unparse(tree), {}
    taken = _string_fields(tree)
    prefix = "_pythonstan_lexical_"
    while any(value.startswith(prefix) for value in taken):
        prefix += "x_"
    aliases = {original: f"{prefix}{index}" for index, original in enumerate(synthetic)}
    renamed = RenameTransformer(aliases).rewrite(tree)
    return ast.unparse(renamed), {alias: name for name, alias in aliases.items()}


def _label(table: symtable.SymbolTable) -> str:
    name = table.get_name()
    return f"<{name}>" if name == "lambda" or ".0" in table.get_identifiers() else name


def _qualified(module: str, parent: _ScopeFacts | None, name: str, kind: str, label: str) -> str:
    if parent is None:
        return module
    if parent.kind == "type parameter" and name == parent.name:
        base = parent.qualified.partition(_TYPE_PARAMETERS)[0]
    else:
        separator = ".<locals>." if parent.kind == "function" else "."
        base = f"{parent.qualified}{separator}{label}"
    return f"{base}{_TYPE_PARAMETERS}" if kind == "type parameter" else base


def _scope_facts(
    key: str, table: symtable.SymbolTable, parent: int | None, restored: dict[str, str], kind: str
) -> _ScopeFacts:
    symbols = [(restored.get(s.get_name(), s.get_name()), s) for s in table.get_symbols()]
    identity = key, table.get_name(), kind, parent
    return _ScopeFacts(
        *identity,
        frozenset(name for name, symbol in symbols if symbol.is_local()),
        frozenset(name for name, symbol in symbols if symbol.is_free()),
        frozenset(name for name, symbol in symbols if symbol.is_global()),
        table.get_lineno(),
    )


def _collect(
    module: str, root: symtable.SymbolTable, restored: dict[str, str]
) -> list[_ScopeFacts]:
    todo: list[tuple[int | None, symtable.SymbolTable]] = [(None, root)]
    scopes: list[_ScopeFacts] = []
    occurrences: dict[str, int] = {}
    while todo:
        parent_idx, table = todo.pop()
        parent = scopes[parent_idx] if parent_idx is not None else None
        kind = str(table.get_type()).replace("type parameters", "type parameter")
        base = _qualified(module, parent, table.get_name(), kind, _label(table))
        occurrence = occurrences.get(base, 0) + 1
        occurrences[base] = occurrence
        qualified = base if occurrence == 1 else f"{base}#{occurrence}"
        index = len(scopes)
        scopes.append(_scope_facts(qualified, table, parent_idx, restored, kind))
        todo.extend((index, child) for child in reversed(table.get_children()))
    return scopes


def _cell_candidates(scope: _ScopeFacts) -> frozenset[str]:
    if scope.kind == "module":
        return frozenset()
    if scope.kind == "class":
        return _CLASS_CELLS
    return scope.local


def _forward(
    index: int,
    scope: _ScopeFacts,
    pending: dict[str, set[int]],
    requests: list[dict[str, set[int]]],
) -> None:
    required = scope.free | pending.keys()
    if scope.parent is None:
        if required:
            unresolved = ", ".join(sorted(required))
            raise RuntimeError(f"Unresolved lexical cell in {scope.qualified}: {unresolved}")
        return
    parent = requests[scope.parent]
    for name in required:
        consumers = parent.setdefault(name, set())
        consumers.update(pending.get(name, ()))
        consumers.add(index)


def _bind_cells(scopes: list[_ScopeFacts]) -> tuple[list[frozenset[str]], list[dict[str, int]]]:
    requests: list[dict[str, set[int]]] = [{} for _ in scopes]
    origins: list[dict[str, int]] = [{} for _ in scopes]
    owned = [frozenset[str]() for _ in scopes]
    for index in reversed(range(len(scopes))):
        scope = scopes[index]
        pending = requests[index]
        owned[index] = _cell_candidates(scope) & pending.keys()
        for name in owned[index]:
            for consumer in pending.pop(name):
                origins[consumer][name] = index
        _forward(index, scope, pending, requests)
    return owned, origins


def _uses_class_cell(
    scope: _ScopeFacts, owned: frozenset[str], free: dict[str, int], scopes: list[_ScopeFacts]
) -> bool:
    if scope.kind == "class":
        return "__class__" in owned
    owner = free.get("__class__")
    return owner is not None and scopes[owner].kind == "class"


def _plan(
    scopes: list[_ScopeFacts],
    index: int,
    cells: frozenset[str],
    free: dict[str, int],
    first: ScopeId,
) -> LexicalBindingPlan:
    scope = scopes[index]
    scope_id = ScopeId(first + index)
    cell_origins = {name: scope_id for name in cells}
    cell_origins.update({name: ScopeId(first + owner) for name, owner in free.items()})
    lexical = scope.local, cells, frozenset(free), scope.global_
    return LexicalBindingPlan(
        scope_id,
        *lexical,
        immutable_map_from_pairs(cell_origins.items()),
        _uses_class_cell(scope, cells, free, scopes),
        scope.source_line,
        scope.free,
        scope.kind,
        scope.name,
        ScopeId(first + scope.parent) if scope.parent is not None else None,
    )


def _statement_regions(tree: ast.Module) -> Iterator[tuple[ast.AST, bool, bool]]:
    pending: list[tuple[ast.AST, bool, bool]] = [(tree, False, False)]
    while pending:
        node, function, loop = pending.pop()
        yield node, function, loop
        match node:
            case ast.FunctionDef(body=body) | ast.AsyncFunctionDef(body=body):
                pending.extend((child, True, False) for child in reversed(body))
            case ast.ClassDef(body=body):
                pending.extend((child, False, False) for child in reversed(body))
            case (
                ast.While(body=body, orelse=otherwise)
                | ast.For(body=body, orelse=otherwise)
                | ast.AsyncFor(body=body, orelse=otherwise)
            ):
                pending.extend((child, function, loop) for child in reversed(otherwise))
                pending.extend((child, function, True) for child in reversed(body))
            case _:
                children = reversed(tuple(ast.iter_child_nodes(node)))
                pending.extend((child, function, loop) for child in children)


def _validate_control_context(tree: ast.Module, file_path: str) -> None:
    # The parser and symbol table do not reject these invalid statement placements.
    for node, function, loop in _statement_regions(tree):
        if isinstance(node, ast.Return) and not function:
            message = "'return' outside function"
        elif isinstance(node, (ast.Break, ast.Continue)) and not loop:
            message = f"'{type(node).__name__.lower()}' outside loop"
        else:
            continue
        raise SyntaxError(message, (file_path, node.lineno, node.col_offset + 1, None))


def load_lexically_validated_source(file_path: str, module_qualname: str) -> LoadedSourceFile:
    """Read source and reject compiler scope errors before building any project IR."""
    loaded = load_python_ast(file_path, module_qualname)
    try:
        symtable.symtable(loaded.source_code, file_path, "exec")
        _validate_control_context(loaded.ast_tree, file_path)
    except (SyntaxError, ValueError) as error:
        raise FrontendSyntaxIsolationError("SYNTAX_ERROR", file_path, str(error)) from error
    return loaded


def build_module_lexical_plans(
    module_qual: str,
    tac_tree: ast.Module | None,
    *,
    first_scope_id: ScopeId = _FIRST_SCOPE_ID,
    source_text: str | None = None,
    filename: str | None = None,
) -> dict[str, LexicalBindingPlan]:
    """Collect CPython symbol facts and resolve cells from inner scopes outward.

    Keys are module-qualified lexical names. Repeated definitions use a
    numbered suffix after the first occurrence. Scope IDs follow lexical
    traversal order from first_scope_id, which callers can reserve per module.
    Supply original source_text to preserve lexical declarations erased by TAC
    and obtain source_line coordinates from the file rather than from unparse.
    symbol_free_vars records directly visible free names before cell forwarding.
    """
    if source_text is None and tac_tree is not None:
        source, restored = _source(tac_tree)
    elif source_text is not None:
        source, restored = source_text, {}
    else:
        raise TypeError("A TAC tree or original source is required")
    path = f"{module_qual}.py" if filename is None else filename
    root = symtable.symtable(source, path, "exec")
    scopes = _collect(module_qual, root, restored)
    owned, origins = _bind_cells(scopes)
    return {
        scope.qualified: _plan(scopes, index, owned[index], origins[index], first_scope_id)
        for index, scope in enumerate(scopes)
    }


def resolve_cell_owner_scope(plan: LexicalBindingPlan, name: str) -> ScopeId | None:
    """Return the scope defining the cell referenced in this binding plan."""
    return plan.cell_origins.get(name)
