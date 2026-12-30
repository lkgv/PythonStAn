"""Index lexical symbols and resolve static re-exports without importing targets."""

from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from pythonstan.frontend.module_exports import (
    ImportEdgeSpec,
    ImportSiteFacts,
    IndexedStarImport,
    ModuleExportEvidence,
    ModuleExportTable,
    collect_all_scope_imports,
    collect_module_export_evidence,
    compute_package_submodule_links,
    import_site_facts,
    index_statement_owners,
    resolve_star_exports,
)
from pythonstan.graph.cfg_model import ControlFlowGraph, ScopeId, StmtId
from pythonstan.tcb_core.ir_nodes import (
    IRClassDef,
    IRFuncDef,
    IRImportStmt,
    IRScopeUnit,
    IRStmt,
    ScopeKind,
    stmt_write_vars,
)
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    AtomKind,
    SessionInternTable,
)
from pythonstan.tcb_core.protocols import SymbolIndexView


class StaticSymbolKind(Enum):
    """Lexical definition represented by a symbol entry."""

    MODULE = "module"
    CLASS = "class"
    FUNCTION = "function"
    GLOBAL_VAR = "global_var"


@dataclass(frozen=True, slots=True)
class StaticSymbolEntry:
    """Canonical name, abstract atom, and declaration scope."""

    canonical_qualname: str
    kind: StaticSymbolKind
    atom_id: AtomId
    defining_scope_id: ScopeId


def module_qualname_from_path(project_root: str, file_path: str) -> str:
    """Map a Python source path to its static module name.

    Raises:
        ValueError: The path is outside the project or is not Python source.
    """
    root = Path(project_root)
    source = Path(file_path)
    if source.is_relative_to(root):
        relative = source.relative_to(root)
    elif source.is_absolute():
        raise ValueError(f"Source is outside the project: {file_path}")
    else:
        relative = source
    if ".." in relative.parts or relative.suffix != ".py":
        raise ValueError(f"Invalid Python source path: {file_path}")
    parts = relative.with_suffix("").parts
    if parts[-1] == "__init__":
        return ".".join(parts[:-1]) or root.name or "__init__"
    return ".".join(parts)


def resolve_relative_qualname(
    cur_mod: str, is_package_init: bool, target_mod: str | None, level: int
) -> str | None:
    """Resolve a PEP 328 import using the importing module's package."""
    if level == 0:
        return target_mod or None
    if level < 0:
        return None
    parts = cur_mod.split(".") if cur_mod else []
    package_parts = parts if is_package_init else parts[:-1]
    if level > len(package_parts):
        return None
    base = ".".join(package_parts[: len(package_parts) - level + 1])
    return f"{base}.{target_mod}" if target_mod else base


def _scope_symbol_kind(kind: ScopeKind) -> tuple[StaticSymbolKind, AtomKind]:
    if kind is ScopeKind.MODULE:
        return StaticSymbolKind.MODULE, AtomKind.MODULE
    if kind is ScopeKind.CLASS:
        return StaticSymbolKind.CLASS, AtomKind.CLASS
    return StaticSymbolKind.FUNCTION, AtomKind.FUNCTION


def _canonical_scope_name(scope: IRScopeUnit) -> str:
    qualified = scope.qualname
    if scope.kind is ScopeKind.MODULE:
        return scope.module_qualname
    if qualified.startswith(f"{scope.module_qualname}."):
        return qualified
    return f"{scope.module_qualname}.{qualified}"


def _expand_alias(name: str, links: Mapping[str, set[str]]) -> tuple[str, set[str]]:
    prefix = name
    while prefix:
        if prefix in links:
            return prefix, {target + name[len(prefix) :] for target in links[prefix]}
        prefix = prefix.rpartition(".")[0]
    return "", set()


def _target_module(edge: ImportEdgeSpec) -> str | None:
    return resolve_relative_qualname(
        edge.importing_module, edge.is_package_init, edge.module_qualname, edge.relative_level
    )


def _import_target(edge: ImportEdgeSpec, source: str) -> str:
    if edge.imported_symbol is not None:
        return f"{source}.{edge.imported_symbol}"
    if edge.relative_level == 0 and edge.target_var == source.partition(".")[0]:
        return edge.target_var
    return source


class ProjectSymbolIndex(SymbolIndexView):
    """Session-local symbol storage for modules and their static import aliases."""

    def __init__(self) -> None:
        """Create an empty index for one project."""
        self._scopes: dict[ScopeId, IRScopeUnit] = {}
        self._statement_owners: Mapping[StmtId, ScopeId] | None = None
        self._cfgs: dict[ScopeId, ControlFlowGraph] = {}
        self._direct_symbols: dict[str, StaticSymbolEntry] = {}
        self._intern: SessionInternTable | None = None
        self._reexport_aliases: dict[str, AtomId] = {}
        self._reexport_links: dict[str, set[str]] = {}
        self._module_bindings: dict[ScopeId, dict[str, IRStmt]] = {}
        self._exports: dict[ScopeId, ModuleExportEvidence] = {}
        self._dynamic_all: set[ScopeId] = set()
        self._scope_imports: dict[ScopeId, dict[str, set[str]]] = {}
        self._open_star_scopes: set[ScopeId] = set()
        self._star_aliases: set[str] = set()
        self._namespaces: dict[str, AtomId] = {}
        self._package_links: tuple[tuple[str, str, str], ...] = ()
        self._module_exports: dict[str, ModuleExportTable] = {}

    def register_module_units(
        self,
        scopes: Sequence[IRScopeUnit],
        cfgs: Sequence[ControlFlowGraph],
        intern: SessionInternTable,
        *,
        module_trees: Mapping[ScopeId, ast.Module] | None = None,
    ) -> None:
        """Index new IR units with optional export ASTs from the same source snapshot."""
        self._intern = intern
        ordered_scopes = sorted(scopes, key=lambda scope: scope.scope_id)
        replaced_ids = {
            scope.scope_id for scope in ordered_scopes if scope.scope_id in self._scopes
        }
        if replaced_ids:
            self._direct_symbols = {
                name: symbol
                for name, symbol in self._direct_symbols.items()
                if symbol.defining_scope_id not in replaced_ids
            }
        self._reexport_links.clear()
        self._reexport_aliases.clear()
        self._scope_imports.clear()
        self._open_star_scopes.clear()
        self._star_aliases.clear()
        self._namespaces.clear()
        self._package_links = ()
        self._module_exports.clear()
        for scope in ordered_scopes:
            self._scopes[scope.scope_id] = scope
            self._statement_owners = None
            qualname = _canonical_scope_name(scope)
            symbol_kind, atom_kind = _scope_symbol_kind(scope.kind)
            atom_id = intern.intern_atom(AtomDescriptor(atom_kind, qualname))
            self._direct_symbols[qualname] = StaticSymbolEntry(
                qualname, symbol_kind, atom_id, scope.scope_id
            )
        self._cfgs.update((cfg.scope_id, cfg) for cfg in cfgs)

        for scope in ordered_scopes:
            self._module_bindings.pop(scope.scope_id, None)
            self._exports.pop(scope.scope_id, None)
            self._dynamic_all.discard(scope.scope_id)
            if scope.kind is ScopeKind.MODULE:
                self._register_module_bindings(
                    scope, intern, (module_trees or {}).get(scope.scope_id)
                )

    def _register_module_bindings(
        self, scope: IRScopeUnit, intern: SessionInternTable, tree: ast.Module | None
    ) -> None:
        bindings = {
            name: stmt
            for stmt in scope.stmts
            for name in stmt_write_vars(stmt)
            if name.isidentifier()
        }
        self._module_bindings[scope.scope_id] = bindings
        exports = collect_module_export_evidence(scope, tree)
        self._exports[scope.scope_id] = exports
        # A module hook can provide a missing __all__ at import time.
        if exports.declared is None and (
            exports.mentions or {"__all__", "__getattr__"} & bindings.keys()
        ):
            self._dynamic_all.add(scope.scope_id)
        for target, stmt in sorted(bindings.items()):
            if not isinstance(stmt, (IRImportStmt, IRFuncDef, IRClassDef)):
                name = f"{scope.module_qualname}.{target}"
                atom_id = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, name))
                self._direct_symbols[name] = StaticSymbolEntry(
                    name, StaticSymbolKind.GLOBAL_VAR, atom_id, scope.scope_id
                )

    def _resolve_atoms(self, qualname: str) -> set[AtomId]:
        work: list[tuple[str, frozenset[str]]] = [(qualname, frozenset())]
        seen = set()
        candidates: set[AtomId] = set()
        while work:
            name, traversed = work.pop()
            # An exact alias has no inherited suffix, so all paths share its state.
            if name in self._reexport_links:
                traversed = frozenset()
            if (name, traversed) in seen:
                continue
            seen.add((name, traversed))
            direct = self._direct_symbols.get(name)
            prefix, targets = _expand_alias(name, self._reexport_links)
            if direct is not None:
                candidates.add(direct.atom_id)
                if prefix not in self._star_aliases:
                    continue
            namespace = self._namespaces.get(name)
            if namespace is not None and (not targets or prefix in self._star_aliases):
                candidates.add(namespace)
            if prefix not in traversed:
                work.extend((target, traversed | {prefix}) for target in targets)
        return candidates

    def _index_package_links(self) -> None:
        modules = self.all_module_qualnames()
        mod_set = set(modules)
        for mod in modules:
            if mod.startswith("src.") and "src" not in mod_set:
                alias_mod = mod[4:]
                if alias_mod and alias_mod not in mod_set:
                    self._reexport_links.setdefault(alias_mod, set()).add(mod)
                    for sym_name in tuple(self._direct_symbols):
                        if sym_name == mod or sym_name.startswith(mod + "."):
                            self._reexport_links.setdefault(sym_name[4:], set()).add(sym_name)
        self._package_links = compute_package_submodule_links(modules)
        if self._intern is None:
            return
        for parent in sorted({link[0] for link in self._package_links} - mod_set):
            self._namespaces[parent] = self._intern.intern_atom(
                AtomDescriptor(AtomKind.MODULE, parent)
            )

    def _index_import_sites(self) -> list[IndexedStarImport]:
        stars = []
        for edge in collect_all_scope_imports(tuple(self._scopes.values())):
            source = _target_module(edge)
            if source is None:
                if edge.imported_symbol == "*":
                    self._open_star_scopes.add(edge.scope_id)
                continue
            if edge.imported_symbol == "*":
                exports = self._exports.get(edge.scope_id)
                may_rebind = exports is None or edge.stmt_id not in exports.harmless_stmts
                stars.append((edge.scope_id, source, may_rebind))
                continue
            names = self._scope_imports.setdefault(edge.scope_id, {})
            target = _import_target(edge, source)
            names.setdefault(edge.target_var, set()).add(target)
            binding = self._module_bindings.get(edge.scope_id, {}).get(edge.target_var)
            if isinstance(binding, IRImportStmt) and binding.stmt_id == edge.stmt_id:
                self._reexport_links[f"{edge.importing_module}.{edge.target_var}"] = {target}
        return sorted(set(stars) | self._index_snapshot_stars())

    def _index_snapshot_stars(self) -> set[IndexedStarImport]:
        stars = set()
        for sid, exports in self._exports.items():
            scope = self._scopes[sid]
            package_init = Path(scope.file_path).name == "__init__.py"
            for occurrence in exports.direct_stars:
                imported_module, level, _, _ = occurrence
                source = resolve_relative_qualname(
                    scope.module_qualname, package_init, imported_module, level
                )
                if source is None:
                    self._open_star_scopes.add(sid)
                else:
                    stars.add((sid, source, occurrence not in exports.harmless_sources))
        return stars

    def _index_export_tables(
        self, stars: Sequence[IndexedStarImport]
    ) -> tuple[dict[str, set[str]], set[str]]:
        module_scopes = {self._scopes[sid].module_qualname: sid for sid in self._module_bindings}
        explicit = {name: self._exports[sid].declared for name, sid in module_scopes.items()}
        public = {
            name: {var for var in self._module_bindings[sid] if not var.startswith("_")}
            for name, sid in module_scopes.items()
        }
        module_stars = [
            (self._scopes[sid].module_qualname, source, may_rebind)
            for sid, source, may_rebind in stars
            if sid in self._module_bindings
        ]
        incomplete = self._dynamic_all | self._open_star_scopes
        opened = {name for name, sid in module_scopes.items() if sid in incomplete}
        exported, dynamic = resolve_star_exports(public, explicit, module_stars, opened)
        children: dict[str, list[tuple[str, str]]] = {}
        for parent, attribute, child in self._package_links:
            children.setdefault(parent, []).append((attribute, child))
        for name in public:
            self._module_exports[name] = ModuleExportTable(
                name, explicit[name], tuple(sorted(public[name])), tuple(children.get(name, ()))
            )
        return exported, dynamic

    def _expand_stars(self, stars: Sequence[IndexedStarImport]) -> None:
        exported, dynamic = self._index_export_tables(stars)
        for sid, source in sorted({(sid, source) for sid, source, _ in stars}):
            if source in dynamic or source not in exported:
                self._open_star_scopes.add(sid)
            names = self._scope_imports.setdefault(sid, {})
            for var in sorted(exported.get(source, ())):
                target = f"{source}.{var}"
                names.setdefault(var, set()).add(target)
                names.setdefault("*", set()).add(target)
                if sid in self._module_bindings:
                    module = self._scopes[sid].module_qualname
                    alias = f"{module}.{var}"
                    self._star_aliases.add(alias)
                    self._reexport_links.setdefault(alias, set()).add(target)

    def finalize_reexports(self) -> None:
        """Resolve explicit imports and finite star-export propagation."""
        self._reexport_links.clear()
        self._reexport_aliases.clear()
        self._scope_imports.clear()
        self._open_star_scopes.clear()
        self._star_aliases.clear()
        self._index_package_links()
        self._expand_stars(self._index_import_sites())
        for name in sorted(self._reexport_links):
            candidates = self._resolve_atoms(name)
            if len(candidates) == 1:
                self._reexport_aliases[name] = next(iter(candidates))
        self._open_star_scopes.update(
            sid
            for sid, names in self._scope_imports.items()
            if sid not in self._open_star_scopes
            and any(not self._resolve_atoms(source) for source in names.get("*", ()))
        )

    def resolve_scope_import(self, scope_id: ScopeId, target_var: str) -> tuple[AtomId, ...]:
        """Return statically resolved import candidates at a lexical binding."""
        sources = self._scope_imports.get(scope_id, {}).get(target_var, ())
        return tuple(sorted({atom for source in sources for atom in self._resolve_atoms(source)}))

    def has_open_star_import(self, scope_id: ScopeId) -> bool:
        """Return whether some stars have unknown names or unresolved targets."""
        return scope_id in self._open_star_scopes

    def get_package_submodule_links(self) -> tuple[tuple[str, str, str], ...]:
        """Return the parent, attribute, and module names registered at finalization."""
        return self._package_links

    def resolve_import_site(self, scope_id: ScopeId, stmt: IRImportStmt) -> ImportSiteFacts:
        """Report candidate atoms, requested-name resolution, and package fields for a site."""
        scope = self._scopes[scope_id]
        package_init = Path(scope.file_path).name == "__init__.py"
        source = resolve_relative_qualname(
            scope.module_qualname, package_init, stmt.module_qualname, stmt.relative_level
        )
        if source is None:
            return (), False, ()
        return import_site_facts(
            stmt, source, self.get_package_submodule_links(), self._resolve_atoms
        )

    def get_module_export_table(self, module_qualname: str) -> ModuleExportTable | None:
        """Return known exports and direct child-module names for a named scope."""
        return self._module_exports.get(module_qualname)

    def resolve_qualname(self, qual_spec: str) -> AtomId | None:
        """Return a unique atom for colon or dotted spelling, or None if unknown."""
        name = qual_spec.strip().replace(":", ".")
        alias = self._reexport_aliases.get(name)
        if alias is not None:
            return alias
        candidates = self._resolve_atoms(name)
        return next(iter(candidates)) if len(candidates) == 1 else None

    def get_scope_unit(self, scope_id: ScopeId) -> IRScopeUnit:
        """Return the scope, raising KeyError when not registered."""
        return self._scopes[scope_id]

    def get_cfg(self, scope_id: ScopeId) -> ControlFlowGraph:
        """Return the graph, raising KeyError when not registered."""
        return self._cfgs[scope_id]

    def all_module_qualnames(self) -> tuple[str, ...]:
        """Return all registered module names in lexicographic order."""
        scopes = self._scopes.values()
        names = {scope.module_qualname for scope in scopes if scope.kind is ScopeKind.MODULE}
        return tuple(sorted(names))

    def statement_owner_snapshot(self) -> Mapping[StmtId, ScopeId] | None:
        """Read a stable statement index for the currently registered native scopes."""
        if type(self) is ProjectSymbolIndex and self._statement_owners is None:
            self._statement_owners = index_statement_owners(self._scopes)
        return self._statement_owners

    def scope_ids_in_project(self) -> tuple[ScopeId, ...]:
        """Return all registered scope identifiers in ascending order."""
        return tuple(sorted(self._scopes))
