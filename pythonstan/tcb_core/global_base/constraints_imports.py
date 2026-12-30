"""Install lexical imports, star bindings, and demand-scoped stdlib stub module closures."""

from __future__ import annotations

from collections import deque
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from sys import stdlib_module_names
from typing import TYPE_CHECKING, Final, Protocol, runtime_checkable

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.global_base.builtin_summaries import BuiltinTransferKind
from pythonstan.tcb_core.global_base.constraints_initializers import (
    _BUILTINS_MODULES,
    _NAMESPACE_ACCESS,
)
from pythonstan.tcb_core.global_base.constraints_stmts import ConstraintKind
from pythonstan.tcb_core.global_base.stdlib_stub_loader import (
    StdlibStubCatalog,
    StubCallable,
    StubClass,
    load_stdlib_stub_catalog,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.adaptive_bitset import AdaptiveBitSet
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.options import StdlibSummaryTier
from pythonstan.tcb_core.protocols import SymbolIndexView

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.constraint_builder import _ScopeConstraints


@runtime_checkable
class _ImportIndex(Protocol):
    """Lexical import operations offered by the v2.1 symbol index."""

    def resolve_scope_import(
        self, scope_id: ScopeId, target_var: str
    ) -> tuple[ids.AtomId, ...]: ...

    def has_open_star_import(self, scope_id: ScopeId) -> bool: ...

    def resolve_import_site(
        self, scope_id: ScopeId, stmt: ir.IRImportStmt
    ) -> tuple[tuple[ids.AtomId, ...], bool, tuple[tuple[ids.AtomId, str, ids.AtomId], ...]]: ...


@dataclass(frozen=True, slots=True)
class _ProjectImportCache:
    """Session-local cache of module scope owners and referenced stdlib stub closure."""

    tier: StdlibSummaryTier
    scope_total: int
    module_scopes: Mapping[str, ScopeId]
    referenced_stubs: frozenset[str]


_DECLARED_MODULES: Final[frozenset[str]] = frozenset({"builtins", "importlib", "os", "sys"})
_CACHE_ATTR: Final[str] = "_session_import_closure_cache"


def _module_prefixes(qualname: str) -> Iterator[str]:
    cursor = qualname
    while cursor:
        yield cursor
        cursor = cursor.rpartition(".")[0]


def _stmt_stub_candidates(stmt: ir.IRImportStmt) -> Iterator[str]:
    yield from _module_prefixes(stmt.module_qualname)
    sym = stmt.imported_symbol
    if sym is not None and sym != "*":
        yield f"{stmt.module_qualname}.{sym}"


def _direct_imported_stub_seeds(
    scopes: Sequence[ir.IRScopeUnit],
    stub_modules: frozenset[str],
    shadowed: frozenset[str],
) -> set[str]:
    allowed = stub_modules - shadowed
    if not allowed:
        return set()
    seeds: set[str] = set()
    for scope in scopes:
        for stmt in scope.stmts:
            if isinstance(stmt, ir.IRImportStmt) and stmt.relative_level == 0:
                seeds.update(c for c in _stmt_stub_candidates(stmt) if c in allowed)
    return seeds


def _symbol_target_owners(sym: StubClass | StubCallable) -> tuple[str, ...]:
    if isinstance(sym, StubClass):
        return sym.bases
    return sym.return_constructors


def _stub_symbol_dependencies(
    module: str, catalog: StdlibStubCatalog, allowed: frozenset[str]
) -> set[str]:
    deps = {p for p in _module_prefixes(module.rpartition(".")[0]) if p in allowed}
    prefix = f"{module}."
    for qualname, sym in catalog.symbols.items():
        if qualname.startswith(prefix):
            for target in _symbol_target_owners(sym):
                deps.update(c for c in _module_prefixes(target.rpartition(".")[0]) if c in allowed)
    return deps


def compute_referenced_stdlib_stub_closure(
    scopes: Sequence[ir.IRScopeUnit],
    catalog: StdlibStubCatalog,
    shadowed_modules: Collection[str] = (),
) -> frozenset[str]:
    """Expand only the transitive stdlib stub dependency closure actually imported by project source."""
    shadowed = frozenset(shadowed_modules)
    seeds = _direct_imported_stub_seeds(scopes, catalog.stub_modules, shadowed)
    if not seeds:
        return frozenset()
    allowed = catalog.stub_modules - shadowed
    closure = set(seeds)
    queue = deque(sorted(seeds))
    while queue:
        for dep in _stub_symbol_dependencies(queue.popleft(), catalog, allowed):
            if dep not in closure:
                closure.add(dep)
                queue.append(dep)
    return frozenset(closure)


def _get_project_import_cache(self: _ScopeConstraints) -> _ProjectImportCache:
    tier = self.options.stdlib_summary_tier
    sids = self.index.scope_ids_in_project()
    for holder in (self.index, self):
        cached = getattr(holder, _CACHE_ATTR, None)
        if isinstance(cached, _ProjectImportCache) and (cached.tier, cached.scope_total) == (tier, len(sids)):
            return cached
    loaded = [self.index.get_scope_unit(sid) for sid in sids]
    module_scopes = {u.module_qualname: u.scope_id for u in loaded if u.kind is ir.ScopeKind.MODULE}
    shadowed = frozenset(self.index.all_module_qualnames()) | frozenset(module_scopes)
    all_scopes = (*loaded, self.scope) if self.scope.scope_id not in sids else loaded
    closure = compute_referenced_stdlib_stub_closure(all_scopes, load_stdlib_stub_catalog(tier), shadowed)
    built = _ProjectImportCache(tier, len(sids), module_scopes, closure)
    if hasattr(self.index, "__dict__"):
        setattr(self.index, _CACHE_ATTR, built)
    setattr(self, _CACHE_ATTR, built)
    return built


def _module_unit(scope: ir.IRScopeUnit, index: SymbolIndexView) -> ir.IRScopeUnit:
    cursor = scope
    visited: set[ScopeId] = set()
    while cursor.parent_scope_id is not None and cursor.kind is not ir.ScopeKind.MODULE:
        parent = cursor.parent_scope_id
        if parent in visited:
            break
        visited.add(parent)
        try:
            cursor = index.get_scope_unit(parent)
        except KeyError:
            break
    return cursor if cursor.kind is ir.ScopeKind.MODULE else scope


def _uses_builtin_namespace(stmt: ir.IRStmt) -> bool:
    if isinstance(stmt, ir.IRImportStmt):
        return (
            stmt.module_qualname in _BUILTINS_MODULES
            or stmt.imported_symbol == "*"
            or (stmt.module_qualname == "sys" and stmt.imported_symbol == "modules")
        )
    if isinstance(stmt, ir.IRLoadAttr) and stmt.attr_name in ("__dict__", "f_builtins", "modules"):
        return True
    if isinstance(stmt, ir.IRStoreAttr) and stmt.attr_name in ("object", "__builtins__"):
        return True
    names = (*ir.stmt_read_vars(stmt), *ir.stmt_write_vars(stmt))
    return not _NAMESPACE_ACCESS.isdisjoint(names)


def _object_binding_available(scopes: Sequence[ir.IRScopeUnit]) -> bool:
    return all(
        scope.module_qualname not in _BUILTINS_MODULES
        and not any(_uses_builtin_namespace(stmt) for stmt in scope.stmts)
        and not (
            scope.kind is not ir.ScopeKind.MODULE
            and "object" in scope.global_vars
            and any("object" in ir.stmt_write_vars(stmt) for stmt in scope.stmts)
        )
        for scope in scopes
    )


def _read_object_builtin(self: _ScopeConstraints, stmt_id: StmtId, slot: ids.SlotId) -> None:
    if slot in self.builtin_facts:
        return
    if self.evidence.builtin_object and "object" not in self.locals:
        self._atom(stmt_id, slot, ids.AtomDescriptor(ids.AtomKind.CLASS, "builtins.object"))
    else:
        self._open(stmt_id, slot)
    self.builtin_facts.add(slot)


def _record_import(self: _ScopeConstraints, stmt: ir.IRImportStmt) -> None:
    target = self._var(stmt.target_var)
    if stmt.imported_symbol == "*" or self._lexical_import(stmt, target):
        return
    if stmt.relative_level == 0:
        module = stmt.module_qualname
        if stmt.imported_symbol is None and module in _DECLARED_MODULES:
            self._atom(stmt.stmt_id, target, ids.AtomDescriptor(ids.AtomKind.MODULE, module))
            return
        qualname = f"{module}.{stmt.imported_symbol}"
        if self.builtins.lookup(qualname).kind is not BuiltinTransferKind.UNMODELED_NATIVE_EXT:
            self._atom(stmt.stmt_id, target, ids.AtomDescriptor(ids.AtomKind.BUILTIN_FUNC, qualname))
            return
        cache = _get_project_import_cache(self)
        if (
            stmt.imported_symbol is None
            and (module in stdlib_module_names or module in cache.referenced_stubs)
            and self.index.resolve_qualname(module) is None
        ):
            # The ordinary module identity is possible even when import hooks are opaque.
            atom = self.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.MODULE, module))
            self._fact(stmt.stmt_id, target, ProductLatticeVal(v_heur=AdaptiveBitSet.singleton(atom)))
    port = self.intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.UNRESOLVED_CONFIG, stmt.stmt_id))
    self._fact(stmt.stmt_id, target, ProductLatticeVal.from_open_port(port))


def _lexical_import(self: _ScopeConstraints, stmt: ir.IRImportStmt, target: ids.SlotId) -> bool:
    if self.import_index is None:
        if self.scope.kind is not ir.ScopeKind.MODULE:
            return False
        atom = self.index.resolve_qualname(f"{self.scope.module_qualname}.{stmt.target_var}")
        return atom is not None and self._import_atom(stmt.stmt_id, target, atom)
    atoms, complete, fields = self.import_index.resolve_import_site(self.scope.scope_id, stmt)
    for owner, name, child in fields:
        slot = self._field(owner, ids.SlotKind.FIELD_CONST, name)
        self._fact(stmt.stmt_id, slot, ProductLatticeVal.from_exact_atom(child))
    return self._bind_import_atoms(stmt.stmt_id, target, atoms) and complete


def _bind_import_atoms(
    self: _ScopeConstraints, site: StmtId, target: ids.SlotId, atoms: tuple[ids.AtomId, ...]
) -> bool:
    resolved = False
    for atom in atoms:
        resolved = self._import_atom(site, target, atom) or resolved
    return resolved


def _import_atom(self: _ScopeConstraints, site: StmtId, target: ids.SlotId, atom: ids.AtomId) -> bool:
    descriptor = self.intern.get_atom(atom)
    if descriptor.kind is ids.AtomKind.INSTANCE:
        module, _, name = descriptor.qualname.rpartition(".")
        scope_id = _get_project_import_cache(self).module_scopes.get(module)
        if scope_id is not None:
            source = self.intern.intern_slot(ids.make_var_slot_desc(scope_id, name))
            self._emit(site, ConstraintKind.COPY, source, target)
        self._open(site, target)
        return False
    self._fact(site, target, ProductLatticeVal.from_exact_atom(atom))
    return True


def _star_binding(self: _ScopeConstraints, site: StmtId, name: str, target: ids.SlotId) -> bool:
    if self.import_index is None or not self.has_stars or not name.isidentifier():
        return False
    if self.scope.kind is not ir.ScopeKind.MODULE and name not in self.scope.global_vars:
        return False
    if name not in self.checked_stars:
        self.checked_stars[name] = self._load_star_candidates(site, name, target)
    return self.checked_stars[name]


def _load_star_candidates(self: _ScopeConstraints, site: StmtId, name: str, target: ids.SlotId) -> bool:
    assert self.import_index is not None
    scope_id = self.module.scope_id
    atoms = self.import_index.resolve_scope_import(scope_id, name)
    if self.import_index.has_open_star_import(scope_id):
        self._open(site, target)
    return self._bind_import_atoms(site, target, atoms)
