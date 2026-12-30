"""Recover named export and import metadata without evaluating project code."""

from __future__ import annotations

import ast
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import cast, get_args

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core.ir_nodes import IRImportStmt, IRScopeUnit, IRStmt
from pythonstan.tcb_core.lattice.intern_table import AtomId

ImportSiteFacts = tuple[tuple[AtomId, ...], bool, tuple[tuple[AtomId, str, AtomId], ...]]
_IR_STMT_TYPES = frozenset(get_args(IRStmt))


def index_statement_owners(
    scopes: Mapping[ScopeId, IRScopeUnit],
) -> Mapping[StmtId, ScopeId] | None:
    """Snapshot native statement ownership in scope order for the backward slicer."""
    if not all(type(scope_id) is int for scope_id in scopes):
        return None
    owners: dict[StmtId, ScopeId] = {}
    for scope_id, scope in sorted(scopes.items()):
        if type(scope) is not IRScopeUnit or type(scope.stmts) is not tuple:
            return None
        for stmt in scope.stmts:
            if type(stmt) not in _IR_STMT_TYPES or type(stmt.stmt_id) is not int:
                return None
            owners[stmt.stmt_id] = scope_id
    return MappingProxyType(owners)


@dataclass(frozen=True, slots=True)
class ModuleExportTable:
    """Statically declared names and registered child modules."""

    module_qualname: str
    explicit_all: tuple[str, ...] | None
    defined_public_names: tuple[str, ...]
    submodule_children: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class ImportEdgeSpec:
    """An import site and the package context of its lexical owner."""

    scope_id: ScopeId
    stmt_id: StmtId
    importing_module: str
    target_var: str
    module_qualname: str
    imported_symbol: str | None
    relative_level: int
    is_package_init: bool


def _literal_export_names(node: ast.expr) -> tuple[str, ...] | None:
    if not isinstance(node, (ast.List, ast.Tuple)):
        return None
    names = []
    for element in node.elts:
        if not isinstance(element, ast.Constant) or not isinstance(element.value, str):
            return None
        names.append(element.value)
    return tuple(names)


def _export_update(node: ast.stmt) -> tuple[ast.expr, str] | None:
    match node:
        case ast.Assign(targets=[ast.Name(id="__all__")], value=value):
            return value, "assign"
        case ast.AnnAssign(target=ast.Name(id="__all__"), value=ast.expr() as value):
            return value, "assign"
        case ast.AugAssign(target=ast.Name(id="__all__"), op=ast.Add(), value=value):
            return value, "append"
        case ast.Expr(
            value=ast.Call(
                func=ast.Attribute(value=ast.Name(id="__all__"), attr="extend"),
                args=[arg],
                keywords=[],
            )
        ):
            return arg, "extend"
    return None


def _can_change_exports(item: ast.AST, calls: bool) -> bool:
    match item:
        case (
            ast.Name(id="__all__")
            | ast.FunctionDef(name="__all__")
            | ast.AsyncFunctionDef(name="__all__")
            | ast.ClassDef(name="__all__")
            | ast.ExceptHandler(name="__all__")
            | ast.MatchAs(name="__all__")
            | ast.MatchStar(name="__all__")
            | ast.MatchMapping(rest="__all__")
        ):
            return True
        case ast.Call(func=ast.Name(id="exec" | "eval" | "globals" | "locals" | "vars")):
            return True
        case ast.Call():
            return calls
        case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
            return calls and bool(item.decorator_list)
        case ast.Import() | ast.ImportFrom():
            return any(
                (alias.asname or alias.name.partition(".")[0]) == "__all__" for alias in item.names
            )
    return False


def _may_reference_exports(node: ast.AST, *, deferred: bool = False, calls: bool = False) -> bool:
    pending = [node]
    while pending:
        item = pending.pop()
        if _can_change_exports(item, calls):
            return True
        children = ast.iter_child_nodes(item)
        if not deferred and isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            pending.extend(child for child in children if child not in item.body)
        elif not deferred and isinstance(item, ast.Lambda):
            pending.append(item.args)
        else:
            pending.extend(children)
    return False


def _has_deferred_export_effect(tree: ast.Module) -> bool:
    pending: list[ast.AST] = [tree]
    while pending:
        node = pending.pop()
        # Check each deferred subtree once, including its nested definitions.
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            pending.extend(ast.iter_child_nodes(node))
        elif _may_reference_exports(node, deferred=True):
            return True
    return False


def mentions_dunder_all(tree: ast.Module) -> bool:
    """Return whether module initialization may read or write its export declaration."""
    return _may_reference_exports(tree, calls=_has_deferred_export_effect(tree))


def extract_static_dunder_all(tree: ast.Module) -> tuple[str, ...] | None:
    """Read literal assignments, addition and list extension at module level."""
    return _scan_dunder_all(tree)[0]


def inspect_module_exports(tree: ast.Module) -> tuple[tuple[str, ...] | None, bool]:
    """Find the final static list and whether initialization mentions exports."""
    if (
        type(tree) is ast.Module
        and tree._fields == ("body", "type_ignores")
        and type(tree.body) is list
        and type(tree.type_ignores) is list
        and not tree.type_ignores
    ):
        return _scan_dunder_all(tree)
    return extract_static_dunder_all(tree), mentions_dunder_all(tree)


def _eager_export_annotation(stmt: ast.stmt, tree: ast.Module, calls: bool) -> bool:
    if not isinstance(stmt, ast.AnnAssign):
        return False
    if not _may_reference_exports(stmt.annotation, calls=calls):
        return False
    return not any(
        (node.level, node.module, alias.name) == (0, "__future__", "annotations")
        for node in tree.body
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    )


def _scan_dunder_all(tree: ast.Module) -> tuple[tuple[str, ...] | None, bool]:
    result: tuple[str, ...] | None = None
    mutable = False
    mentioned = False
    # Calls can reach deferred bodies through local aliases and wrappers.
    calls = _has_deferred_export_effect(tree)
    for stmt in tree.body:
        update = _export_update(stmt)
        if update is None:
            if _may_reference_exports(stmt, calls=calls):
                result = None
                mentioned = True
            continue
        mentioned = True
        expression, operation = update
        names = _literal_export_names(expression)
        if operation == "assign":
            mutable = isinstance(expression, ast.List)
            result = None if _eager_export_annotation(stmt, tree, calls) else names
        elif result is None or names is None:
            result = None
        elif mutable or (operation == "append" and isinstance(expression, ast.Tuple)):
            result += names
        else:
            result = None
    return result, mentioned


_SourceStar = tuple[str, int, int, int]
IndexedStarImport = tuple[ScopeId, str, bool]
_ModuleStar = tuple[str, str, bool]


@dataclass(frozen=True, slots=True)
class ModuleExportEvidence:
    """Retain source order alongside observed export names and import effects."""

    declared: tuple[str, ...] | None = None
    mentions: bool = False
    direct_stars: tuple[_SourceStar, ...] = ()
    harmless_sources: frozenset[_SourceStar] = frozenset()
    harmless_stmts: frozenset[StmtId] = frozenset()


def _source_star(node: ast.AST) -> _SourceStar | None:
    if not isinstance(node, ast.ImportFrom) or not any(alias.name == "*" for alias in node.names):
        return None
    return (
        node.module or "",
        node.level,
        getattr(node, "lineno", 0),
        getattr(node, "col_offset", -1),
    )


def _stars_in(statements: Sequence[ast.stmt]) -> frozenset[_SourceStar]:
    return frozenset(
        star
        for stmt in statements
        for node in ast.walk(stmt)
        if (star := _source_star(node)) is not None and star[2] > 0
    )


_SCALAR_LITERAL_TYPES = (bool, int, float, complex, str, bytes, type(None))


def _literal_truth(node: ast.expr) -> bool | None:
    if isinstance(node, ast.Constant) and type(node.value) in _SCALAR_LITERAL_TYPES:
        return bool(node.value)
    return None


def _dead_star_sites(tree: ast.Module) -> frozenset[_SourceStar]:
    result: set[_SourceStar] = set()
    pending: list[ast.AST] = list(tree.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.If) and (truth := _literal_truth(node.test)) is not None:
            live, dead = (node.body, node.orelse) if truth else (node.orelse, node.body)
            result.update(_stars_in(dead))
            pending.extend(live)
        else:
            pending.extend(ast.iter_child_nodes(node))
    return frozenset(result)


def _before_literal_reset(tree: ast.Module) -> frozenset[_SourceStar]:
    for offset, stmt in reversed(tuple(enumerate(tree.body))):
        update = _export_update(stmt)
        if (
            isinstance(stmt, ast.Assign)
            and update is not None
            and _literal_export_names(update[0]) is not None
        ):
            return _stars_in(tree.body[:offset])
    return frozenset()


def _source_export_evidence(scope: IRScopeUnit, tree: ast.Module) -> ModuleExportEvidence:
    declared, mentions = inspect_module_exports(tree)
    direct = tuple(star for node in tree.body if (star := _source_star(node)) is not None)
    imports = tuple(
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, IRImportStmt) and stmt.imported_symbol == "*"
    )
    if not (imports or direct):
        return ModuleExportEvidence(declared, mentions)
    harmless = _dead_star_sites(tree)
    if declared is not None:
        harmless |= _before_literal_reset(tree)
    stmt_ids = frozenset(
        stmt.stmt_id
        for stmt in imports
        if (stmt.module_qualname, stmt.relative_level, stmt.span.start_line, stmt.span.start_col)
        in harmless
    )
    return ModuleExportEvidence(declared, mentions, direct, harmless, stmt_ids)


def collect_module_export_evidence(
    scope: IRScopeUnit, tree: ast.Module | None
) -> ModuleExportEvidence:
    """Snapshot originals once and retain legacy IR-only metadata when necessary."""
    if tree is not None:
        return _source_export_evidence(scope, tree)
    exported: object = getattr(scope, "exported_all", None)
    if isinstance(exported, tuple) and all(isinstance(item, str) for item in exported):
        return ModuleExportEvidence(cast("tuple[str, ...]", exported))
    return ModuleExportEvidence()


def collect_all_scope_imports(scopes: Sequence[IRScopeUnit]) -> tuple[ImportEdgeSpec, ...]:
    """Collect import sites in stable lexical scope and statement order."""
    sites = []
    for scope in sorted(scopes, key=lambda unit: unit.scope_id):
        package_init = Path(scope.file_path).name == "__init__.py"
        for stmt in scope.stmts:
            if isinstance(stmt, IRImportStmt):
                sites.append(
                    ImportEdgeSpec(
                        scope.scope_id,
                        stmt.stmt_id,
                        scope.module_qualname,
                        stmt.target_var,
                        stmt.module_qualname,
                        stmt.imported_symbol,
                        stmt.relative_level,
                        package_init,
                    )
                )
    return tuple(sites)


def compute_package_submodule_links(
    all_modules: Sequence[str],
) -> tuple[tuple[str, str, str], ...]:
    """Return unique parent-attribute-child links including implied namespace parents."""
    links = set()
    for module in all_modules:
        child = module
        while "." in child:
            parent, _, attribute = child.rpartition(".")
            links.add((parent, attribute, child))
            child = parent
    return tuple(sorted(links))


def import_site_facts(
    stmt: IRImportStmt,
    module: str,
    links: Sequence[tuple[str, str, str]],
    resolve: Callable[[str], set[AtomId]],
) -> ImportSiteFacts:
    """Resolve the requested import separately from other sites using the same alias."""
    imported = module if stmt.imported_symbol is None else f"{module}.{stmt.imported_symbol}"
    own = resolve(imported)
    head, dot, _ = module.partition(".")
    candidates = own
    if (
        stmt.imported_symbol is None
        and stmt.relative_level == 0
        and dot
        and stmt.target_var == head
    ):
        # The IR cannot distinguish an unaliased import from an explicit alias equal to the head.
        candidates = own | resolve(head)
    fields = _imported_package_fields(imported, links, resolve)
    return tuple(sorted(candidates)), len(own) == 1, fields


def _imported_package_fields(
    imported: str,
    links: Sequence[tuple[str, str, str]],
    resolve: Callable[[str], set[AtomId]],
) -> tuple[tuple[AtomId, str, AtomId], ...]:
    fields = []
    for parent, name, child in links:
        if child != imported and not imported.startswith(f"{child}."):
            continue
        parents, children = resolve(parent), resolve(child)
        if len(parents) == len(children) == 1:
            fields.append((next(iter(parents)), name, next(iter(children))))
    return tuple(fields)


def propagate_star_exports(
    visible: dict[str, set[str]],
    explicit: Mapping[str, tuple[str, ...] | None],
    stars: Sequence[tuple[str, str]],
) -> dict[str, set[str]]:
    """Propagate public names monotonically, even through cyclic re-exports."""
    exported = {name: set(declared) for name, declared in explicit.items() if declared is not None}
    changed = True
    while changed:
        changed = False
        for parent, source in stars:
            admitted = exported.get(source, visible.get(source, set()))
            new = {name for name in admitted if not name.startswith("_")} - visible[parent]
            if new:
                visible[parent].update(new)
                changed = True
    return visible | exported


def propagate_open_exports(
    exported: Mapping[str, set[str]],
    open_modules: set[str],
    stars: Sequence[tuple[str, str]],
    *,
    explicit: Mapping[str, tuple[str, ...] | None] | None = None,
) -> set[str]:
    """Carry unknown or hook-dependent star exports to downstream modules."""
    if explicit is not None:
        open_modules.update(
            parent
            for parent, source in stars
            if explicit.get(parent) is None and "__getattr__" in exported.get(source, ())
        )
    while True:
        downstream = {
            parent for parent, source in stars if source in open_modules or source not in exported
        }
        if downstream.issubset(open_modules):
            return open_modules
        open_modules.update(downstream)


def resolve_star_exports(
    visible: dict[str, set[str]],
    explicit: dict[str, tuple[str, ...] | None],
    links: Sequence[_ModuleStar],
    opened: set[str],
) -> tuple[dict[str, set[str]], set[str]]:
    """Invalidate literals that a later star could replace, preserving known candidates."""
    stars = tuple(sorted({(parent, source) for parent, source, _ in links}))
    exported = propagate_star_exports(visible, explicit, stars)
    opened.update(
        parent
        for parent, source, may_rebind in links
        if may_rebind and "__all__" in exported.get(source, ())
    )
    dynamic = propagate_open_exports(exported, opened, stars, explicit=explicit)
    for parent, source, may_rebind in links:
        if may_rebind and (
            source in dynamic or source not in exported or "__all__" in exported[source]
        ):
            explicit[parent] = None
    return exported, dynamic
