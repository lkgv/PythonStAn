"""Monotonic static and late-arriving evidence of module tampering."""

from __future__ import annotations

from bisect import bisect_left
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import cache
from itertools import chain, repeat
from operator import itemgetter
from typing import Final

from pythonstan.frontend.symbol_index import resolve_relative_qualname
from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.lattice.intern_table import AtomDescriptor, AtomKind
from pythonstan.tcb_core.protocols import TamperIndexView


@dataclass(frozen=True, slots=True)
class ModuleTamperRecord:
    """Known reasons a module cannot be treated as sealed."""

    escaped_globals: bool = False
    dyn_attr_write_sites: tuple[StmtId, ...] = ()
    sys_mod_replaced: bool = False
    has_pep562_hook: bool = False


_EMPTY_RECORD: Final[ModuleTamperRecord] = ModuleTamperRecord()
_TRACKED_HOOKS: Final = (
    frozenset({"__bool__", "__len__"})
    | {"__eq__", "__ne__", "__lt__", "__le__", "__gt__", "__ge__"}
    | {"__getattr__", "__getattribute__", "__setattr__"}
    | {"__get__", "__set__", "__delete__", "__set_name__"}
    | {"__instancecheck__", "__subclasscheck__"}
    | {"__call__", "__enter__", "__exit__"}
)
_ScopeKey = tuple[str, ScopeId]
_Scopes = dict[_ScopeKey, ir.IRScopeUnit]
_Writes = dict[str, list[tuple[int, ir.IRStmt]]]
_Value = str | ir.IRAssignConst | None
_Lookup = Callable[[str, int | None], set[_Value]]
_NAMESPACE_CALLS: Final = frozenset({"globals", "exec", "eval"})
_MODULE_ROOTS: Final = _NAMESPACE_CALLS | {"sys", "sys.modules"}
_REGISTRY_ARITIES: Final = (
    ("sys.modules.clear", "sys.modules.popitem"),
    ("sys.modules.pop", "sys.modules.setdefault", "sys.modules.__delitem__", "sys.modules.__ior__"),
    ("sys.modules.pop", "sys.modules.setdefault", "sys.modules.__setitem__"),
)


def _escapes_globals(stmt: ir.IRStmt, lookup: _Lookup) -> bool:
    if isinstance(stmt, ir.IRCallStmt):
        return any(
            isinstance(name, str) and name.removeprefix("builtins.") in _NAMESPACE_CALLS
            for name in lookup(stmt.func_var, None)
        )
    return isinstance(stmt, ir.IRLoadAttr) and stmt.attr_name == "__dict__"


def _registry_mutators(stmt: ir.IRCallStmt) -> set[str]:
    fixed = sum(not star for _, star in stmt.pos_args)
    upper = fixed + 1 if fixed == len(stmt.pos_args) else len(_REGISTRY_ARITIES)
    arities = () if any(key is not None for key, _ in stmt.kw_args) else _REGISTRY_ARITIES
    names: set[str] = set().union(*arities[fixed:upper])
    if fixed <= 1 and len(stmt.pos_args) + len(stmt.kw_args) > 0:
        names.update(("sys.modules.update", "sys.modules.__init__"))
    return names


def _fresh_empty_dict(stmt: ir.IRStmt | None, target: str) -> bool:
    match stmt:
        case ir.IRAllocObj(alloc_kind="dict", target=name, elem_vars=(), key_vars=()):
            return name == target and target.startswith("$ir_")
    return False


def _writes_sys_modules(
    stmt: ir.IRStmt, lookup: _Lookup, index: int, previous: ir.IRStmt | None
) -> bool:
    match stmt:
        case ir.IRCallStmt(subscript_delete=ir.SubscriptDeleteOperands(receiver_var=receiver)):
            return "sys.modules" in lookup(receiver, index)
        case ir.IRCallStmt(func_var=name):
            return not _registry_mutators(stmt).isdisjoint(lookup(name, index))
        case ops.IRAugAssign(op=ops.BinOpKind.BIT_OR, base_var=base, rhs_var=rhs):
            return not _fresh_empty_dict(previous, rhs) and "sys.modules" in lookup(base, index)
        case ir.IRStoreSubscr(base_var=base):
            return "sys.modules" in lookup(base, None)
        case ir.IRStoreAttr(attr_name="modules", base_var=base):
            return "sys" in lookup(base, None)
    return False


def scan_ast_module_tamper_clues(scope: ir.IRScopeUnit) -> tuple[bool, bool, bool]:
    """Report top-level namespace escape, module replacement, and a PEP 562 hook."""
    if scope.kind is not ir.ScopeKind.MODULE:
        return False, False, False
    key = scope.module_qualname, scope.scope_id
    bindings = _ClassBindings({key: scope})

    @cache
    def lookup(name: str, before: int | None) -> set[_Value]:
        assumptions = _MODULE_ROOTS if before is None else frozenset()
        return bindings.resolve(_Reference(key, name, before), assumptions)

    escaped = any(_escapes_globals(stmt, lookup) for stmt in scope.stmts)
    # The private allocation can reach the next statement only by straight-line fallthrough.
    predecessors = repeat(None) if key in bindings._branched else chain((None,), scope.stmts)
    replaced = any(
        _writes_sys_modules(stmt, lookup, index, previous)
        for index, (stmt, previous) in enumerate(zip(scope.stmts, predecessors, strict=False))
    )
    pep562 = any(isinstance(s, ir.IRFuncDef) and s.target_var == "__getattr__" for s in scope.stmts)
    return escaped, replaced, pep562


def _imported_names(scope: ir.IRScopeUnit, stmt: ir.IRImportStmt) -> tuple[str | None, ...]:
    package = scope.file_path.replace("\\", "/").endswith("/__init__.py")
    module = resolve_relative_qualname(
        scope.module_qualname, package, stmt.module_qualname, stmt.relative_level
    )
    if module is None:
        return (None,)
    if stmt.imported_symbol is not None:
        return (f"{module}.{stmt.imported_symbol}",)
    root = module.partition(".")[0]
    # The IR does not distinguish 'import p.sub' from 'import p.sub as p'.
    return (root, module) if root != module and stmt.target_var == root else (module,)


@dataclass(frozen=True, slots=True)
class _Reference:
    scope: _ScopeKey
    name: str
    before: int | None
    attribute: str = ""


_Source = _Reference | _Value


def _qualify(value: _Value, suffix: str) -> _Value:
    if isinstance(value, str):
        return value + suffix
    return None if suffix else value


class _ClassBindings:
    def __init__(self, scopes: _Scopes) -> None:
        self._scopes = scopes
        self.classes: dict[_ScopeKey, str] = {}
        self.declared_hooks: dict[str, set[str]] = {}
        self._modules: dict[str, _ScopeKey] = {}
        self._writes: dict[_ScopeKey, _Writes] = {}
        self._branched: set[_ScopeKey] = set()
        self._global_writes: set[tuple[str, str]] = set()
        for key, scope in scopes.items():
            self._index_scope(key, scope)
        self._qualifier_depth = max((name.count(".") for name in self.classes.values()), default=2)

    def _index_scope(self, key: _ScopeKey, scope: ir.IRScopeUnit) -> None:
        writes = self._writes[key] = {}
        for index, stmt in enumerate(scope.stmts):
            if isinstance(stmt, (ir.IRGoto, ir.IRJumpCond)):
                self._branched.add(key)
            for name in ir.stmt_write_vars(stmt):
                writes.setdefault(name, []).append((index, stmt))
        if scope.kind is ir.ScopeKind.MODULE:
            self._modules[scope.module_qualname] = key
        else:
            self._global_writes.update((key[0], name) for name in writes.keys() & scope.global_vars)
        if scope.kind is ir.ScopeKind.CLASS:
            prefix, qualified = scope.module_qualname + ".", scope.qualname
            name = qualified if qualified.startswith(prefix) else prefix + qualified
            self.classes[key] = name
            local = writes.keys() - scope.global_vars
            self.declared_hooks.setdefault(name, set()).update(local & _TRACKED_HOOKS)

    def _outer(self, scope: ir.IRScopeUnit, name: str) -> _ScopeKey | None:
        if scope.kind is not ir.ScopeKind.MODULE and name in scope.global_vars:
            return self._modules.get(scope.module_qualname)
        parent = scope.parent_scope_id
        while parent is not None:
            key = (scope.module_qualname, parent)
            outer = self._scopes.get(key)
            if outer is None or outer.kind is not ir.ScopeKind.CLASS:
                return key
            parent = outer.parent_scope_id
        return None

    def _produced(self, ref: _Reference, index: int, stmt: ir.IRStmt) -> tuple[_Source, ...]:
        key, before = ref.scope, index if ref.before is not None else None
        match stmt:
            case ir.IRClassDef(child_scope_id=child):
                return (self.classes.get((key[0], child)),)
            case ir.IRCopyVar(source=source):
                return (_Reference(key, source, before),)
            case ir.IRLoadAttr(base_var=base, attr_name=name):
                return (_Reference(key, base, before, "." + name),)
            case ir.IRImportStmt():
                return _imported_names(self._scopes[key], stmt)
            case ir.IRAssignConst():
                return (stmt,)
            case ops.IRAugAssign(op=ops.BinOpKind.BIT_OR, base_var=base) if not self.classes:
                return (_Reference(key, base, before), None)
        return (None,)

    def _sources(self, ref: _Reference) -> tuple[_Source, ...]:
        scope = self._scope_for_reference(ref)
        if scope is None:
            return (None,)
        branched = ref.scope in self._branched
        writes: Sequence[tuple[int, ir.IRStmt]] = self._writes[ref.scope].get(ref.name, ())
        if ref.before is not None and not branched:
            end = bisect_left(writes, ref.before, key=itemgetter(0))
            # Module scans follow the last visible straight-line binding.
            writes = writes[:end] if self.classes else writes[max(0, end - 1) : end]
        values = tuple(
            value for index, stmt in writes for value in self._produced(ref, index, stmt)
        )
        if values:
            return _branch_bindings(values, scope.kind, ref.name, branched)
        return self._outer_source(scope, ref.name)

    def _scope_for_reference(self, ref: _Reference) -> ir.IRScopeUnit | None:
        scope = self._scopes.get(ref.scope)
        if scope is None:
            return None
        shared = scope.kind is ir.ScopeKind.MODULE or ref.name in scope.global_vars
        return None if shared and (ref.scope[0], ref.name) in self._global_writes else scope

    def _outer_source(self, scope: ir.IRScopeUnit, name: str) -> tuple[_Source, ...]:
        if scope.kind is ir.ScopeKind.FUNCTION and name in scope.local_vars:
            return (None,)
        if (parent := self._outer(scope, name)) is not None:
            return (_Reference(parent, name, None),)
        return (f"builtins.{name}",) if name in {"object", "setattr"} else (None,)

    def base_names(self, key: _ScopeKey, index: int, stmt: ir.IRClassDef) -> set[_Value]:
        parents: set[_Value] = {None} if stmt.metaclass_var is not None else set()
        return parents.union(
            *(self.resolve(_Reference(key, name, index)) for name in stmt.base_vars)
        )

    def resolve(self, ref: _Reference, assumptions: frozenset[str] = frozenset()) -> set[_Value]:
        pending = [(ref, frozenset[_Reference]())]
        resolved: set[_Value] = set()
        while pending:
            binding, seen = pending.pop()
            suffix = binding.attribute
            if binding.name in assumptions:
                resolved.add(binding.name + suffix)
            if binding in seen or suffix.count(".") > self._qualifier_depth:
                resolved.add(None)
                continue
            for source in self._sources(binding):
                if isinstance(source, _Reference):
                    extended = replace(source, attribute=source.attribute + suffix)
                    pending.append((extended, seen | {binding}))
                else:
                    resolved.add(_qualify(source, suffix))
        return resolved


def _branch_bindings(
    values: tuple[_Source, ...], kind: ir.ScopeKind, name: str, branched: bool
) -> tuple[_Source, ...]:
    # Class namespaces can fall back to outer names when a binding was skipped.
    if branched and kind is ir.ScopeKind.CLASS:
        values += (None,)
    if branched and kind is not ir.ScopeKind.FUNCTION and name == "setattr":
        values += ("builtins.setattr",)
    return values


def _record_hook_write(
    hooks: dict[str, set[str]], attributes: frozenset[str], targets: set[_Value]
) -> None:
    for name in hooks if None in targets else targets:
        if isinstance(name, str) and name in hooks:
            hooks[name].update(attributes)


def _hook_attributes(values: set[_Value]) -> frozenset[str]:
    literals = [value.lit_val for value in values if isinstance(value, ir.IRAssignConst)]
    if len(literals) != len(values):
        return _TRACKED_HOOKS
    return _TRACKED_HOOKS.intersection(name for name in literals if isinstance(name, str))


def _reflective_write(
    stmt: ir.IRCallStmt, function: _Reference, bindings: _ClassBindings, hooks: dict[str, set[str]]
) -> None:
    if any(keyword is not None for keyword, _ in stmt.kw_args):
        return
    packed = any(star for _, star in stmt.pos_args)
    if not packed and len(stmt.pos_args) != 3:
        return
    if "builtins.setattr" not in bindings.resolve(function):
        return
    if packed:
        _record_hook_write(hooks, _TRACKED_HOOKS, {None})
        return
    (receiver, _), (name, _), _ = stmt.pos_args
    attributes = _hook_attributes(bindings.resolve(replace(function, name=name)))
    targets = bindings.resolve(replace(function, name=receiver))
    _record_hook_write(hooks, attributes, targets)


def _class_declarations(
    scopes: _Scopes, bindings: _ClassBindings
) -> tuple[dict[str, set[str]], dict[str, set[_Value]]]:
    hooks = bindings.declared_hooks
    bases: dict[str, set[_Value]] = {}
    for key, scope in scopes.items():
        for index, stmt in enumerate(scope.stmts):
            if isinstance(stmt, ir.IRClassDef):
                child = bindings.classes.get((scope.module_qualname, stmt.child_scope_id))
                if child is not None:
                    bases.setdefault(child, set()).update(bindings.base_names(key, index, stmt))
            elif isinstance(stmt, ir.IRStoreAttr) and stmt.attr_name in _TRACKED_HOOKS:
                targets = bindings.resolve(_Reference(key, stmt.base_var, index))
                _record_hook_write(hooks, frozenset({stmt.attr_name}), targets)
            elif isinstance(stmt, ir.IRCallStmt):
                _reflective_write(stmt, _Reference(key, stmt.func_var, index), bindings, hooks)
    return hooks, bases


def _inherit_hooks(scopes: _Scopes) -> dict[str, frozenset[str]]:
    bindings = _ClassBindings(scopes)
    if not bindings.classes:
        return {}
    hooks, bases = _class_declarations(scopes, bindings)
    children: dict[str, set[str]] = {}
    for name, direct in hooks.items():
        for parent in bases.get(name, {None}):
            if isinstance(parent, str) and parent in hooks:
                children.setdefault(parent, set()).add(name)
            elif parent != "builtins.object":
                direct.update(_TRACKED_HOOKS)
    _propagate_hooks(hooks, children)
    return {name: frozenset(names) for name, names in hooks.items()}


def _propagate_hooks(hooks: dict[str, set[str]], children: dict[str, set[str]]) -> None:
    pending = deque(hooks)
    while pending:
        parent = pending.popleft()
        for child in children.get(parent, ()):
            if growth := hooks[parent] - hooks[child]:
                hooks[child].update(growth)
                pending.append(child)


class GlobalTamperIndexer(TamperIndexView):
    """Accumulate a project-local upper bound on tampered modules."""

    def __init__(self) -> None:
        """Start with no known tampering and epoch zero."""
        self._records: dict[str, ModuleTamperRecord] = {}
        self._epoch = 0
        self._scopes: dict[_ScopeKey, ir.IRScopeUnit] = {}
        self._class_dunders: dict[str, frozenset[str]] = {}
        self._classes_by_hooks: dict[frozenset[str], set[str]] = {}

    def ingest_initial_scopes(self, scopes: Sequence[ir.IRScopeUnit]) -> None:
        """Record module clues and index magic hooks on registered classes."""
        self._scopes.update(((scope.module_qualname, scope.scope_id), scope) for scope in scopes)
        for scope in scopes:
            if scope.kind is not ir.ScopeKind.MODULE:
                continue
            old = self._records.get(scope.module_qualname, _EMPTY_RECORD)
            escaped, replaced, pep562 = scan_ast_module_tamper_clues(scope)
            self._records[scope.module_qualname] = replace(
                old,
                escaped_globals=old.escaped_globals or escaped,
                sys_mod_replaced=old.sys_mod_replaced or replaced,
                has_pep562_hook=old.has_pep562_hook or pep562,
            )
        self._class_dunders = _inherit_hooks(self._scopes)
        classes_by_hooks: dict[frozenset[str], set[str]] = {}
        for name in self._class_dunders:
            hooks = self.get_class_custom_dunders(name)
            classes_by_hooks.setdefault(hooks, set()).add(name)
        self._classes_by_hooks = classes_by_hooks

    def get_class_custom_dunders(self, cls_qualname: str) -> frozenset[str]:
        """Return possible tracked hooks, including hooks inherited from bases."""
        return self._class_dunders.get(cls_qualname, frozenset())

    def all_custom_hook_classes(self, hook_names: frozenset[str]) -> frozenset[str]:
        """Return registered classes that may have at least one requested hook."""
        matching = (names for hooks, names in self._classes_by_hooks.items() if hooks & hook_names)
        return frozenset[str]().union(*matching)

    def notify_points_to_delta(
        self,
        stmt_id: StmtId,
        is_dyn_setattr_target: bool,
        is_external_escape_arg: bool,
        newly_reached_atoms: Sequence[AtomDescriptor],
    ) -> tuple[str, ...]:
        """Mark reached modules and advance the epoch once per changed module."""
        if not is_dyn_setattr_target and not is_external_escape_arg:
            return ()
        modules = {atom.qualname for atom in newly_reached_atoms if atom.kind is AtomKind.MODULE}
        return tuple(
            name
            for name in sorted(modules)
            if self._record_delta(name, stmt_id, is_dyn_setattr_target, is_external_escape_arg)
        )

    def _record_delta(self, module: str, site: StmtId, writes_attr: bool, escapes: bool) -> bool:
        previous = self._records.get(module, _EMPTY_RECORD)
        writes = previous.dyn_attr_write_sites
        if writes_attr and site not in writes:
            writes = tuple(sorted((*writes, site)))
        added = replace(
            previous,
            escaped_globals=previous.escaped_globals or escapes,
            dyn_attr_write_sites=writes,
        )
        if added == previous:
            return False
        self._records[module] = added
        self._epoch += 1
        return True

    def has_escaped_globals(self, mod_qual: str) -> bool:
        """Return whether module globals may have escaped."""
        return self._records.get(mod_qual, _EMPTY_RECORD).escaped_globals

    def get_dyn_attr_write_sites(self, mod_qual: str) -> tuple[StmtId, ...]:
        """Return known dynamic module-write sites in ascending order."""
        return self._records.get(mod_qual, _EMPTY_RECORD).dyn_attr_write_sites

    def has_sys_modules_write(self, mod_qual: str) -> bool:
        """Return whether the module can replace a sys.modules binding."""
        return self._records.get(mod_qual, _EMPTY_RECORD).sys_mod_replaced

    def has_pep562_hook(self, mod_qual: str) -> bool:
        """Return whether the module declares a PEP 562 hook."""
        return self._records.get(mod_qual, _EMPTY_RECORD).has_pep562_hook

    def current_epoch(self) -> int:
        """Return the number of late module tamper growth events."""
        return self._epoch
