"""Discover project entry scopes from static exports and framework bindings."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Literal

from pythonstan.frontend.symbol_index import ProjectSymbolIndex
from pythonstan.graph.cfg_model import ScopeId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.options import EntryPointDiscoveryMode, PointerAnalysisOptions

_Reason = Literal["module_main", "public_function", "public_method", "framework_route", "test_case"]
_Definition = ir.IRFuncDef | ir.IRClassDef
_PROTOCOLS = frozenset(("__init__", "__call__", "__enter__", "__exit__", "__iter__", "__next__", "__getitem__", "__setitem__", "__delitem__"))
_FRAMEWORK_MODULES = frozenset(("flask", "fastapi", "click", "pluggy", "unittest", "pytest", "django", "_pytest"))
_TEST_BASES = frozenset(("unittest.TestCase", "unittest.case.TestCase", "django.test.TestCase", "django.test.SimpleTestCase", "django.test.TransactionTestCase"))
_TEST_NAMESPACES = frozenset(("unittest", "unittest.case", "django.test"))
_TEST_IMPORTS = _TEST_BASES | _TEST_NAMESPACES
_TEST_RECEIVER_HOOKS = _PROTOCOLS | {"__new__", "__getattribute__", "__getattr__", "__setattr__", "run", "_callTestMethod", "_callSetUp", "_callTearDown"}
_ROUTERS = frozenset(("flask.Flask", "flask.Blueprint", "fastapi.FastAPI", "fastapi.APIRouter"))
_ROUTER_METHODS = frozenset(("route", "api_route", "get", "post", "put", "patch", "delete", "head", "options", "websocket"))
_CLICK = frozenset(("click.command", "click.group"))
_PYTEST_FIXTURES = frozenset(("pytest.fixture", "pytest.yield_fixture", "_pytest.fixtures.fixture"))
_NAMESPACES = _FRAMEWORK_MODULES | {"unittest.case", "pytest.mark", "django.test", "_pytest.fixtures"}
_SAFE_TEST_CLASS_DECORATORS = frozenset(("django.test.override_settings", "django.test.modify_settings", "unittest.skip", "unittest.skipIf", "unittest.skipUnless"))

@dataclass(frozen=True, slots=True)
class SyntheticEntryRoot:
    """A source scope that can receive a call from outside the analyzed graph."""

    target_scope_id: ScopeId
    target_atom: ids.AtomId
    owner_cls_atom: ids.AtomId | None
    reason: _Reason
    external_parameters: tuple[str, ...] = ()
    unittest_instance_hint: bool = False

    @property
    def open_caller(self) -> bool:
        """Report whether external callers can supply unknown arguments."""
        return self.reason != "module_main"

def _external_parameters(sig: ir.ParamSigSpec | None) -> tuple[str, ...]:
    if sig is None:
        return ()
    return (*sig.posonly_params, *sig.pos_or_kw_params, *filter(None, (sig.vararg_name,)), *sig.kwonly_params, *filter(None, (sig.kwarg_name,)))

def _canonical(scope: ir.IRScopeUnit) -> str:
    name, module = scope.qualname, scope.module_qualname
    return name if name == module or name.startswith(f"{module}.") else f"{module}.{name}"

def _atom(scope: ir.IRScopeUnit, intern: ids.SessionInternTable) -> ids.AtomId:
    kind = ids.AtomKind.MODULE if scope.kind is ir.ScopeKind.MODULE else (ids.AtomKind.CLASS if scope.kind is ir.ScopeKind.CLASS else ids.AtomKind.FUNCTION)
    return intern.intern_atom(ids.AtomDescriptor(kind, _canonical(scope)))

def _decorated_binding(stmt: ir.IRStmt, definition: _Definition) -> bool:
    return isinstance(stmt, ir.IRCallStmt) and stmt.func_var in definition.decorator_vars and stmt.span.start_line < definition.span.start_line

def _declarations(scope: ir.IRScopeUnit) -> dict[str, _Definition]:
    visible: dict[str, _Definition] = {}
    for stmt in scope.stmts:
        if isinstance(stmt, ir.IRFuncDef | ir.IRClassDef):
            visible[stmt.target_var] = stmt
        elif isinstance(stmt, ir.IRCopyVar) and stmt.source in visible:
            if stmt.target.isidentifier():
                visible[stmt.target] = visible[stmt.source]
        else:
            for name in ir.stmt_write_vars(stmt):
                if (prior := visible.get(name)) is not None and not _decorated_binding(stmt, prior):
                    del visible[name]
    return visible

def _pytest_file(scope: ir.IRScopeUnit) -> bool:
    name = PurePath(scope.file_path).stem
    return name in ("test", "tests") or name.startswith("test_") or name.endswith("_test")

def _pytest_class(definition: ir.IRClassDef, scope: ir.IRScopeUnit, marks: frozenset[str] = frozenset()) -> bool:
    if not definition.target_var.startswith("Test") or not set(definition.decorator_vars).issubset(marks) or definition.keyword_vars or definition.metaclass_var is not None:
        return False
    excluded = {"__init__", "__new__", "__test__"}
    return all(excluded.isdisjoint(ir.stmt_write_vars(stmt)) for stmt in scope.stmts)

def _test_module(scope: ir.IRScopeUnit) -> bool:
    namespace = scope.module_qualname.split(".")
    return _pytest_file(scope) or PurePath(scope.file_path).stem == "conftest" or "tests" in namespace or "test" in namespace

@dataclass(frozen=True, slots=True)
class _Binding:
    name: str
    kind: Literal["import", "instance", "decorator", "function", "test_class"] = "import"
    scope_id: ScopeId | None = None

@dataclass(slots=True)
class _TestMemberEvidence:
    """Track observed test-member writes for ordinary module namespaces."""

    rebound: dict[str, _Binding | None] = field(default_factory=dict)
    redirected: set[str] = field(default_factory=set)

    def read(self, owner: str, value: _Binding | None) -> _Binding | None:
        return None if owner in self.redirected or value is None else self.rebound.get(value.name, value)

    def record(self, stmt: ir.IRStmt, bindings: Mapping[str, _Binding]) -> None:
        if not isinstance(stmt, ir.IRStoreAttr):
            return
        owner = bindings.get(stmt.base_var)
        if owner is None or owner.name not in _TEST_NAMESPACES:
            return
        if stmt.attr_name == "__class__":
            self.redirected.add(owner.name)
        elif owner.name not in self.redirected and (member := f"{owner.name}.{stmt.attr_name}") in _TEST_IMPORTS:
            self.rebound[member] = bindings.get(stmt.value_var)

def _framework_import(stmt: ir.IRImportStmt, project: frozenset[str]) -> _Binding | None:
    module, top = stmt.module_qualname, stmt.module_qualname.partition(".")[0]
    if stmt.relative_level or top not in _FRAMEWORK_MODULES or top in project:
        return None
    if stmt.imported_symbol is None:
        return _Binding(module) if "." not in module or stmt.target_var != top else None
    return None if stmt.imported_symbol == "*" else _Binding(f"{module}.{stmt.imported_symbol}")

def _framework_attribute(base: _Binding | None, member: str) -> _Binding | None:
    if base is None:
        return None
    if base.kind == "import" and base.name in _NAMESPACES:
        return _Binding(f"{base.name}.{member}")
    if base.kind != "instance":
        return None
    if base.name in _ROUTERS and member in _ROUTER_METHODS:
        return _Binding(f"{base.name}.{member}", "decorator")
    return _Binding(f"click.{member}", "decorator") if base.name == "click.Group" and member in ("command", "group") else None

def _decorator_application(stmt: ir.IRCallStmt, bindings: Mapping[str, _Binding]) -> bool:
    if len(stmt.pos_args) != 1 or stmt.kw_args:
        return False
    name, spread = stmt.pos_args[0]
    return not spread and (b := bindings.get(name)) is not None and b.kind == "function"

def _is_registration(binding: _Binding) -> bool:
    return binding.kind == "decorator" or binding.name in _CLICK or binding.name in _PYTEST_FIXTURES

def _framework_call(stmt: ir.IRCallStmt, bindings: Mapping[str, _Binding]) -> _Binding | None:
    callee = bindings.get(stmt.func_var)
    if callee is None:
        return None
    if callee.kind == "import" and callee.name in _ROUTERS:
        return _Binding(callee.name, "instance")
    if callee == _Binding("pluggy.HookimplMarker"):
        return _Binding(callee.name, "decorator")
    if callee.name.startswith("pytest.mark."):
        return _Binding("", "function") if _decorator_application(stmt, bindings) else _Binding(callee.name)
    if _is_registration(callee):
        if _decorator_application(stmt, bindings):
            return _Binding("click.Group", "instance") if callee.name == "click.group" else _Binding("", "function")
        return _Binding(callee.name, "decorator")
    return None

def _safe_test_decorators(stmt: ir.IRClassDef, bindings: Mapping[str, _Binding]) -> bool:
    return all((b := bindings.get(dv)) is not None and (b.name in _SAFE_TEST_CLASS_DECORATORS or b.name.startswith("pytest.mark.")) for dv in stmt.decorator_vars)

def _unittest_class(stmt: ir.IRClassDef, bindings: Mapping[str, _Binding]) -> bool:
    bases = (bindings[name] for name in stmt.base_vars if name in bindings)
    return _safe_test_decorators(stmt, bindings) and any(base.name in _TEST_BASES or base.kind == "test_class" for base in bases)

def _framework_value(stmt: ir.IRStmt, bindings: Mapping[str, _Binding], project: frozenset[str], test_members: _TestMemberEvidence | None = None) -> _Binding | None:
    match stmt:
        case ir.IRImportStmt(): value, owner = _framework_import(stmt, project), (stmt.module_qualname if stmt.imported_symbol else "")
        case ir.IRCopyVar(source=source): return bindings.get(source)
        case ir.IRLoadAttr(base_var=base, attr_name=name):
            ns = bindings.get(base)
            value, owner = _framework_attribute(ns, name), (ns.name if ns is not None else "")
        case ir.IRCallStmt(): return _framework_call(stmt, bindings)
        case ir.IRFuncDef(): return _Binding("", "function")
        case ir.IRClassDef() if _unittest_class(stmt, bindings): return _Binding("", "test_class", stmt.child_scope_id)
        case _: return None
    return value if test_members is None else test_members.read(owner, value)

def _registered_reason(stmt: ir.IRFuncDef, bindings: Mapping[str, _Binding]) -> _Reason | None:
    decs = [b for name in stmt.decorator_vars if (b := bindings.get(name)) is not None and _is_registration(b)]
    return None if not decs else ("test_case" if any(b.name in _PYTEST_FIXTURES for b in decs) else "framework_route")

def _invalidates_namespace(stmt: ir.IRStmt, bindings: Mapping[str, _Binding], value: _Binding | None) -> bool:
    if isinstance(stmt, ir.IRStoreAttr | ir.IRStoreSubscr):
        return True
    if isinstance(stmt, ir.IRImportStmt):
        return stmt.imported_symbol == "*"
    if isinstance(stmt, ir.IRCallStmt) and value is None:
        callee = bindings.get(stmt.func_var)
        return callee is None or not (_is_registration(callee) or callee.name.startswith("pytest.mark."))
    return False

def _test_candidates_after_effect(stmt: ir.IRStmt, bindings: Mapping[str, _Binding]) -> dict[str, _Binding]:
    return {} if isinstance(stmt, ir.IRImportStmt) else {n: b for n, b in bindings.items() if b.name in _TEST_IMPORTS or b.kind == "test_class"}

def _direct_unittest_receiver(module: ir.IRScopeUnit, stmt: ir.IRClassDef, bindings: Mapping[str, _Binding]) -> bool:
    if module.kind is not ir.ScopeKind.MODULE or not stmt.base_vars or stmt.metaclass_var is not None or stmt.keyword_vars or not _safe_test_decorators(stmt, bindings):
        return False
    if len(stmt.base_vars) == 1:
        return (base := bindings.get(stmt.base_vars[0])) is not None and base.name in _TEST_BASES
    return any((b := bindings.get(bv)) is not None and (b.name in _TEST_BASES or b.kind == "test_class") for bv in stmt.base_vars)

def _record_test_class_rebind(stmt: ir.IRStmt, bindings: Mapping[str, _Binding], rebound: dict[ScopeId, set[str]]) -> None:
    owner, attr = None, "*"
    if isinstance(stmt, ir.IRStoreAttr):
        owner, attr = bindings.get(stmt.base_var), stmt.attr_name
    elif isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "setattr" and stmt.pos_args and not stmt.pos_args[0][1]:
        owner = bindings.get(stmt.pos_args[0][0])
    if owner is not None and owner.kind == "test_class" and owner.scope_id is not None:
        rebound.setdefault(owner.scope_id, set()).add(attr)

def _bind_targets(stmt: ir.IRStmt, value: _Binding | None, bindings: dict[str, _Binding], marks: set[str]) -> None:
    for name in ir.stmt_write_vars(stmt):
        if value is None:
            bindings.pop(name, None)
        else:
            bindings[name] = value
            if value.name.startswith("pytest.mark."):
                marks.add(name)

def _framework_definitions(scope: ir.IRScopeUnit, project: frozenset[str]) -> tuple[tuple[tuple[ScopeId, _Reason, bool, frozenset[str]], ...], frozenset[str]]:
    bindings, test_members = dict[str, _Binding](), _TestMemberEvidence()
    found, rebound, marks = list[tuple[ScopeId, _Reason, bool]](), dict[ScopeId, set[str]](), set[str]()
    for stmt in scope.stmts:
        if isinstance(stmt, ir.IRJumpCond | ir.IRGoto | ir.IRCatchExc | ir.IRRaiseStmt):
            break
        _record_test_class_rebind(stmt, bindings, rebound)
        value = _framework_value(stmt, bindings, project, test_members)
        if isinstance(stmt, ir.IRFuncDef) and (reason := _registered_reason(stmt, bindings)) is not None:
            found.append((stmt.child_scope_id, reason, False))
        elif isinstance(stmt, ir.IRClassDef) and value is not None and value.kind == "test_class":
            found.append((stmt.child_scope_id, "test_case", _direct_unittest_receiver(scope, stmt, bindings)))
        if _invalidates_namespace(stmt, bindings, value):
            test_members.record(stmt, bindings)
            bindings = _test_candidates_after_effect(stmt, bindings)
        _bind_targets(stmt, value, bindings, marks)
    return tuple((sid, r, inst, frozenset(rebound.get(sid, ()))) for sid, r, inst in found), frozenset(marks)

def _class_allows_hint(scope: ir.IRScopeUnit, unittest_instance: bool, rebound: frozenset[str]) -> bool:
    if not unittest_instance or "*" in rebound or not _TEST_RECEIVER_HOOKS.isdisjoint(rebound):
        return False
    return not any(_TEST_RECEIVER_HOOKS.intersection(ir.stmt_write_vars(stmt)) for stmt in scope.stmts)

def _method_allows_hint(class_ok: bool, name: str, stmt: ir.IRFuncDef, rebound: frozenset[str]) -> bool:
    if not class_ok or name in rebound or name in ("setUpClass", "tearDownClass"):
        return False
    return not (stmt.decorator_vars or stmt.is_async or stmt.is_generator)

@dataclass(slots=True)
class _Discovery:
    symbols: ProjectSymbolIndex
    intern: ids.SessionInternTable
    units: Mapping[ScopeId, ir.IRScopeUnit]
    by_name: Mapping[str, ir.IRScopeUnit]
    roots: dict[ScopeId, SyntheticEntryRoot]

    def add(self, unit: ir.IRScopeUnit, reason: _Reason, *, unittest_instance: bool = False) -> None:
        parent = self.units.get(unit.parent_scope_id) if unit.parent_scope_id is not None else None
        owner = _atom(parent, self.intern) if parent and parent.kind is ir.ScopeKind.CLASS else None
        self.roots[unit.scope_id] = SyntheticEntryRoot(unit.scope_id, _atom(unit, self.intern), owner, reason, _external_parameters(unit.param_sig), unittest_instance)

    def public(self, module: ir.IRScopeUnit) -> None:
        if (table := self.symbols.get_module_export_table(module.module_qualname)) is None:
            return
        names = table.explicit_all if table.explicit_all is not None else table.defined_public_names
        declarations = _declarations(module)
        for name in names:
            if (unit := self.exported_unit(module.module_qualname, name, declarations.get(name))) is None:
                continue
            self.add(unit, "public_function")
            if unit.kind is ir.ScopeKind.CLASS:
                for member, stmt in _declarations(unit).items():
                    if isinstance(stmt, ir.IRFuncDef) and (not member.startswith("_") or member in _PROTOCOLS):
                        self.add(self.units[stmt.child_scope_id], "public_method")

    def exported_unit(self, module: str, name: str, declaration: _Definition | None) -> ir.IRScopeUnit | None:
        if declaration is not None:
            return self.units.get(declaration.child_scope_id)
        if (atom := self.symbols.resolve_qualname(f"{module}.{name}")) is None:
            return None
        desc = self.intern.get_atom(atom)
        return self.by_name.get(desc.qualname) if desc.kind in (ids.AtomKind.CLASS, ids.AtomKind.FUNCTION) else None

    def framework(self, scope: ir.IRScopeUnit, project: frozenset[str]) -> None:
        unittest_classes: set[ScopeId] = set()
        defs, marks = _framework_definitions(scope, project)
        for sid, reason, instance, rebound in defs:
            unit = self.units[sid]
            if reason == "test_case" and unit.kind is ir.ScopeKind.CLASS:
                unittest_classes.add(sid)
                self.tests(unit, fixtures=True, unittest_instance=instance, rebound=rebound)
            else:
                self.add(unit, reason)
        if scope.kind is ir.ScopeKind.MODULE and _pytest_file(scope):
            self.tests(scope)
            for definition in _declarations(scope).values():
                if isinstance(definition, ir.IRClassDef) and (owner := self.units[definition.child_scope_id]).scope_id not in unittest_classes:
                    if _pytest_class(definition, owner, marks):
                        self.tests(owner)

    def tests(self, scope: ir.IRScopeUnit, *, fixtures: bool = False, unittest_instance: bool = False, rebound: frozenset[str] = frozenset()) -> None:
        names = {"setUp", "tearDown", "setUpClass", "tearDownClass"} if fixtures else set()
        class_ok = _class_allows_hint(scope, unittest_instance, rebound)
        for name, stmt in _declarations(scope).items():
            if isinstance(stmt, ir.IRFuncDef) and (name.startswith("test_") or name in names):
                self.add(self.units[stmt.child_scope_id], "test_case", unittest_instance=_method_allows_hint(class_ok, name, stmt, rebound))

def discover_entry_roots(
    mode: PointerAnalysisOptions | EntryPointDiscoveryMode, sym_index: ProjectSymbolIndex, intern: ids.SessionInternTable
) -> tuple[SyntheticEntryRoot, ...]:
    """Return deterministic, open-call roots for the selected discovery mode."""
    if isinstance(mode, PointerAnalysisOptions):
        return discover_entry_roots(mode.entry_point_discovery, sym_index, intern)
    units = {s.scope_id: s for s in map(sym_index.get_scope_unit, sym_index.scope_ids_in_project())}
    by_name, modules = {_canonical(scope): scope for scope in units.values()}, sym_index.all_module_qualnames()
    project = frozenset(name.partition(".")[0] for name in modules)
    discovery = _Discovery(sym_index, intern, units, by_name, {})
    for name in modules:
        module = by_name[name]
        discovery.add(module, "module_main")
        if mode is not EntryPointDiscoveryMode.MODULE_TOP_ONLY and not _test_module(module):
            discovery.public(module)
    if mode is EntryPointDiscoveryMode.FRAMEWORK_AWARE_ROOTS:
        for scope in units.values():
            discovery.framework(scope, project)
    return tuple(discovery.roots[sid] for sid in sorted(discovery.roots))
