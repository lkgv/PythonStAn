"""Verify project declaration evidence and emit synthetic entries in stable order."""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Final, Protocol

from pythonstan.frontend.pytest_protocol_discovery import PytestFixtureBinding, PytestParametrizeRow, discover_pytest_bindings
from pythonstan.frontend.symbol_index import ProjectSymbolIndex
from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.global_base.builtin_summaries import BuiltinSummaryRegistry, BuiltinTransferKind
from pythonstan.tcb_core.global_base.constraints_imports import _module_unit
from pythonstan.tcb_core.global_base.constraints_initializers import _ordinary_initializer_class, _passive_initializer_signature, _scope_bindings
from pythonstan.tcb_core.global_base.constraints_stmts import ConstraintKind, InclusionConstraint, _scope_name
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ConstantQuotientNormalizer, ProductLatticeVal
from pythonstan.tcb_core.protocols import SymbolIndexView

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.constraint_builder import _ScopeConstraints

_EXECUTOR_CLASSES: Final = frozenset(("Executor", "ThreadPoolExecutor", "ProcessPoolExecutor"))

class _EntryRoot(Protocol):
    @property
    def target_scope_id(self) -> ScopeId: ...
    @property
    def target_atom(self) -> ids.AtomId: ...
    @property
    def owner_cls_atom(self) -> ids.AtomId | None: ...
    @property
    def external_parameters(self) -> tuple[str, ...]: ...
    @property
    def open_caller(self) -> bool: ...
    @property
    def unittest_instance_hint(self) -> bool: ...

def _plain_identity_definition(stmt: ir.IRStmt) -> bool:
    if isinstance(stmt, ir.IRFuncDef):
        return not stmt.decorator_vars and not stmt.target_var.startswith("$")
    return isinstance(stmt, ir.IRClassDef) and (stmt.base_vars, stmt.metaclass_var, stmt.keyword_vars, stmt.decorator_vars) == ((), None, (), ())
def _only_internal_values(scope: ir.IRScopeUnit) -> bool:
    sig = scope.param_sig
    return sig is not None and (sig.posonly_params, sig.pos_or_kw_params, sig.kwonly_params, sig.vararg_name, sig.kwarg_name, scope.free_vars) == ((), (), (), None, None, frozenset())
def _passive_identity_body(scope: ir.IRScopeUnit) -> bool:
    if scope.kind is ir.ScopeKind.CLASS:
        return all(isinstance(s, ir.IRAssignConst) or (isinstance(s, ir.IRFuncDef) and _plain_identity_definition(s)) for s in scope.stmts)
    if scope.kind is not ir.ScopeKind.FUNCTION:
        return False
    internal_only = _only_internal_values(scope)
    return all(
        scope.global_vars.isdisjoint(ir.stmt_write_vars(s))
        and (isinstance(s, ir.IRAssignConst | ir.IRCopyVar | ir.IRReturnStmt) or (internal_only and isinstance(s, ir.IRAllocObj | ir.IRLoadSubscr)))
        for s in scope.stmts
    )
def _module_identity_definitions(module: ir.IRScopeUnit) -> frozenset[StmtId]:
    writes = Counter(name for stmt in module.stmts for name in ir.stmt_write_vars(stmt))
    defined_functions, births = set[str](), set[StmtId]()
    for stmt in module.stmts:
        if isinstance(stmt, ir.IRAssignConst | ir.IRCopyVar):
            continue
        if isinstance(stmt, ir.IRCallStmt):
            if stmt.func_var in defined_functions and not (stmt.pos_args or stmt.kw_args):
                continue
            return frozenset()
        if not _plain_identity_definition(stmt):
            return frozenset()
        assert isinstance(stmt, ir.IRFuncDef | ir.IRClassDef)
        if writes[stmt.target_var] == 1:
            births.add(stmt.stmt_id)
            if isinstance(stmt, ir.IRFuncDef):
                defined_functions.add(stmt.target_var)
    return frozenset(births)
def _inert_source_declaration(node: ast.AST) -> bool:
    match node:
        case ast.FunctionDef() | ast.AsyncFunctionDef(): return not node.decorator_list and node.returns is None and _passive_initializer_signature(node)
        case ast.ClassDef(): return _ordinary_initializer_class(node)
        case ast.AnnAssign(): return False
    return True
def _native_key_definitions(scopes: Sequence[ir.IRScopeUnit], trees: Mapping[ScopeId, ast.Module] | None, available: bool) -> frozenset[StmtId]:
    if not available or trees is None or len(modules := [s for s in scopes if s.kind is ir.ScopeKind.MODULE]) != 1:
        return frozenset()
    module, births = modules[0], _module_identity_definitions(modules[0])
    if not births or any(not _passive_identity_body(s) for s in scopes if s is not module):
        return frozenset()
    return births if (tree := trees.get(module.scope_id)) is not None and all(map(_inert_source_declaration, ast.walk(tree))) else frozenset()
def _iterator_declarations_inert(scopes: Sequence[ir.IRScopeUnit], trees: Mapping[ScopeId, ast.Module] | None, available: bool) -> bool:
    if not available or trees is None:
        return False
    modules = {scope.scope_id for scope in scopes if scope.kind is ir.ScopeKind.MODULE}
    return bool(modules) and modules == trees.keys() and all(_inert_source_declaration(n) for t in trees.values() for n in ast.walk(t))

def _entry_site(scope_id: ScopeId) -> StmtId:
    return StmtId(-2 - scope_id)
def _entry_signature(scope: ir.IRScopeUnit, symbols: SymbolIndexView) -> ir.ParamSigSpec | None:
    if scope.kind is not ir.ScopeKind.CLASS:
        return scope.param_sig
    init = next((c for c in scope.stmts if isinstance(c, ir.IRFuncDef) and c.target_var == "__init__"), None)
    return None if init is None else symbols.get_scope_unit(init.child_scope_id).param_sig
def _object_base_snapshots(scope: ir.IRScopeUnit) -> Iterator[ScopeId]:
    if scope.kind is not ir.ScopeKind.MODULE or "object" in _scope_bindings(scope):
        return
    for offset, stmt in enumerate(scope.stmts):
        if isinstance(stmt, ir.IRClassDef) and len(stmt.base_vars) == 1:
            (base,) = stmt.base_vars
            if base == "object" or (offset and _is_object_snapshot(scope, offset, base)):
                yield stmt.child_scope_id
def _is_object_snapshot(scope: ir.IRScopeUnit, offset: int, base: str) -> bool:
    snap = scope.stmts[offset - 1]
    return isinstance(snap, ir.IRCopyVar) and (snap.target, snap.source) == (base, "object") and all(s is snap or base not in ir.stmt_write_vars(s) for s in scope.stmts)
def _entry_class_def(owner: ir.IRScopeUnit, symbols: SymbolIndexView) -> ir.IRClassDef | None:
    if owner.kind is not ir.ScopeKind.CLASS or owner.parent_scope_id is None:
        return None
    return next((s for s in symbols.get_scope_unit(owner.parent_scope_id).stmts if isinstance(s, ir.IRClassDef) and s.child_scope_id == owner.scope_id), None)
def _plain_entry_class(owner: ir.IRScopeUnit, symbols: SymbolIndexView, object_based: frozenset[ScopeId]) -> bool:
    if (d := _entry_class_def(owner, symbols)) is None or (d.keyword_vars, d.decorator_vars, d.metaclass_var) != ((), (), None):
        return False
    return (not d.base_vars or owner.scope_id in object_based) and not any("__new__" in ir.stmt_write_vars(s) for s in owner.stmts)
def _entry_receiver(root: _EntryRoot, scope: ir.IRScopeUnit, symbols: SymbolIndexView, intern: ids.SessionInternTable, object_based: frozenset[ScopeId]) -> ProductLatticeVal | None:
    if root.owner_cls_atom is None or scope.parent_scope_id is None:
        return None
    owner = symbols.get_scope_unit(scope.parent_scope_id)
    if not any(isinstance(s, ir.IRFuncDef) and s.child_scope_id == scope.scope_id and not s.decorator_vars for s in owner.stmts):
        return None
    exact = _plain_entry_class(owner, symbols, object_based)
    if not exact and getattr(root, "unittest_instance_hint", False) is not True:
        return None
    desc = intern.get_atom(root.owner_cls_atom)
    if desc.kind is not ids.AtomKind.CLASS:
        return None
    receiver = ProductLatticeVal.from_exact_atom(intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, desc.qualname, _entry_site(owner.scope_id), desc.qualname)))
    return receiver if exact else ProductLatticeVal(v_heur=receiver.v_exact)
def _entry_arguments(root: _EntryRoot, scope: ir.IRScopeUnit, symbols: SymbolIndexView, intern: ids.SessionInternTable, argument: Callable[[str, ProductLatticeVal | None], ids.SlotId], object_based: frozenset[ScopeId]) -> tuple[tuple[tuple[ids.SlotId, bool], ...], tuple[tuple[str | None, ids.SlotId], ...]]:
    if (sig := _entry_signature(scope, symbols)) is None:
        return (), ()
    names = (*sig.posonly_params, *sig.pos_or_kw_params)
    names = names[1:] if scope.kind is ir.ScopeKind.CLASS else names
    receiver = _entry_receiver(root, scope, symbols, intern, object_based)
    return tuple((argument(n, receiver if i == 0 else None), False) for i, n in enumerate(names)), tuple((n, argument(n, None)) for n in sig.kwonly_params)
def _entry_captures(scope: ir.IRScopeUnit, parameters: tuple[str, ...]) -> Iterator[ids.SlotDescriptor]:
    if (sig := scope.param_sig) is None:
        return
    cells = dict(scope.cell_bindings)
    for name in filter(None, (sig.vararg_name, sig.kwarg_name)):
        if name in parameters:
            yield ids.SlotDescriptor(ids.SlotKind.PARAM, scope.scope_id, name) if (cell := cells.get(name)) is None else ids.SlotDescriptor(ids.SlotKind.CELL, cell, "")
def _scope_var_slot(unit: ir.IRScopeUnit, name: str, symbols: SymbolIndexView, intern: ids.SessionInternTable) -> ids.SlotId:
    if (cell := dict((*unit.cell_bindings, *unit.free_bindings)).get(name)) is not None:
        return intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.CELL, cell, ""))
    if (sig := unit.param_sig) is not None and name in (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params, sig.vararg_name, sig.kwarg_name):
        return intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.PARAM, unit.scope_id, name))
    owner = _module_unit(unit, symbols).scope_id if name in unit.global_vars else unit.scope_id
    return intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.VAR, owner, name))
def _fixture_channels(fix_unit: ir.IRScopeUnit, is_yield: bool) -> tuple[str, ...]:
    if any(isinstance(s, ir.IRYieldStmt | ops.IRYieldFromStmt) for s in fix_unit.stmts):
        return ("yield",)
    return ("yield", "return") if is_yield and not any(isinstance(s, ir.IRReturnStmt) and s.value_var is not None for s in fix_unit.stmts) else ("return",)
def _emit_fixture_edges(root: _EntryRoot, scope: ir.IRScopeUnit, fixtures: Sequence[PytestFixtureBinding], symbols: ProjectSymbolIndex, intern: ids.SessionInternTable, out: list[InclusionConstraint]) -> None:
    if not (matched := [b for b in fixtures if b.consumer_scope == scope.scope_id]):
        return
    site = _entry_site(scope.scope_id)
    open_val = ProductLatticeVal.from_open_port(intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.UNRESOLVED_PARAM, site, root.target_atom)))
    for b in matched:
        dst = _scope_var_slot(scope, b.param_name, symbols, intern)
        out.append(InclusionConstraint(ConstraintKind.BASE_FACT, site, scope.scope_id, None, dst, open_val))
        for fix_sid in b.fixture_scopes:
            for ch in _fixture_channels(symbols.get_scope_unit(fix_sid), b.is_yield_fixture):
                out.append(InclusionConstraint(ConstraintKind.COPY, site, scope.scope_id, intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.RET, fix_sid, ch)), dst))
def _copy_param_span(scope: ir.IRScopeUnit, pname: str, expr_sid: StmtId, owners: Mapping[StmtId, ScopeId], symbols: ProjectSymbolIndex, intern: ids.SessionInternTable) -> InclusionConstraint | None:
    if (owner_sid := owners.get(expr_sid)) is None:
        return None
    owner_unit = symbols.get_scope_unit(owner_sid)
    stmt = next((s for s in owner_unit.stmts if s.stmt_id == expr_sid), None)
    if not (written := ir.stmt_write_vars(stmt) if stmt is not None else ()):
        return None
    return InclusionConstraint(ConstraintKind.COPY, expr_sid, scope.scope_id, _scope_var_slot(owner_unit, written[0], symbols, intern), _scope_var_slot(scope, pname, symbols, intern))
def _emit_parametrize_edges(root: _EntryRoot, scope: ir.IRScopeUnit, rows: Sequence[PytestParametrizeRow], symbols: ProjectSymbolIndex, intern: ids.SessionInternTable, out: list[InclusionConstraint]) -> None:
    if not (matched := [r for r in rows if r.consumer_scope == scope.scope_id]):
        return
    site, owners = _entry_site(scope.scope_id), symbols.statement_owner_snapshot() or {}
    open_val = ProductLatticeVal.from_open_port(intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.OPEN_STAR_KWARG, site, root.target_atom)))
    for row in matched:
        for pname in row.param_names:
            out.append(InclusionConstraint(ConstraintKind.BASE_FACT, site, scope.scope_id, None, _scope_var_slot(scope, pname, symbols, intern), open_val))
        if len(row.row_expr_spans) == len(row.param_names):
            for pname, expr_sid in zip(row.param_names, row.row_expr_spans, strict=True):
                if (c := _copy_param_span(scope, pname, expr_sid, owners, symbols, intern)) is not None:
                    out.append(c)
def _entry_opened_value(root: _EntryRoot, site: StmtId, intern: ids.SessionInternTable) -> ProductLatticeVal:
    opened = ProductLatticeVal.from_open_port(intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.UNRESOLVED_PARAM, site, root.target_atom)))
    if getattr(root, "reason", "") in {"pytest_test", "pytest_fixture", "click_command", "unittest_method"}:
        dec = ProductLatticeVal.from_open_port(intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.OPEN_DECORATOR_CLOSURE, site, root.target_atom)))
        opened = opened.join(dec, ConstantQuotientNormalizer(intern))
    return opened

def _entry_call_constraints(root: _EntryRoot, symbols: SymbolIndexView, intern: ids.SessionInternTable, object_based: frozenset[ScopeId]) -> list[InclusionConstraint]:
    scope = symbols.get_scope_unit(root.target_scope_id)
    site, caller = _entry_site(scope.scope_id), ScopeId(_entry_site(scope.scope_id))
    constraints, opened = list[InclusionConstraint](), _entry_opened_value(root, site, intern)
    def fact(slot: ids.SlotId, value: ProductLatticeVal) -> None:
        constraints.append(InclusionConstraint(ConstraintKind.BASE_FACT, site, caller, None, slot, value))
    def argument(name: str, candidate: ProductLatticeVal | None = None) -> ids.SlotId:
        slot = intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.PRODUCER_ANCHOR, site, f"argument:{name}"))
        open_src = intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.VERSIONED_PROD, site, f"open_arg:{name}"))
        fact(open_src, opened if candidate is None else replace(candidate, omega_open=opened.omega_open))
        constraints.append(InclusionConstraint(ConstraintKind.COPY, site, caller, open_src, slot, anchor_slot=slot))
        return slot
    callee = intern.intern_slot(ids.make_call_target_slot_desc(site))
    target = ProductLatticeVal.from_exact_atom(root.target_atom)
    fact(callee, replace(target, omega_open=target.omega_open.add(intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, site, root.target_atom)))))
    pos, kw = _entry_arguments(root, scope, symbols, intern, argument, object_based)
    for capture in _entry_captures(scope, root.external_parameters):
        fact(intern.intern_slot(capture), opened)
    constraints.append(InclusionConstraint(ConstraintKind.CALL, site, caller, callee, None, pos_arg_slots=pos, kw_arg_slots=kw, synthetic_entry=True))
    if isinstance(symbols, ProjectSymbolIndex):
        fixtures, rows = discover_pytest_bindings(symbols)
        _emit_fixture_edges(root, scope, fixtures, symbols, intern, constraints)
        _emit_parametrize_edges(root, scope, rows, symbols, intern, constraints)
    return constraints

@dataclass(slots=True)
class _CallbackEnv:
    tags: dict[str, str] = field(default_factory=dict)
    strs: dict[str, str] = field(default_factory=dict)
    allocs: dict[str, ir.IRAllocObj] = field(default_factory=dict)
    threads: dict[str, tuple[str, str | None, str | None]] = field(default_factory=dict)
    starts: dict[str, tuple[str, str | None, str | None]] = field(default_factory=dict)
    executors: set[str] = field(default_factory=set)
    submits: dict[str, int] = field(default_factory=dict)

def _concurrency_import(stmt: ir.IRImportStmt, shadowed: frozenset[str]) -> str | None:
    top, sym = stmt.module_qualname.partition(".")[0], stmt.imported_symbol
    if stmt.relative_level or top in shadowed or top not in ("threading", "concurrent"):
        return None
    if top == "threading":
        return "threading" if sym is None else (f"threading.{sym}" if sym in ("Thread", "Timer") else None)
    if sym is None:
        return "concurrent.futures" if stmt.module_qualname == "concurrent.futures" and stmt.target_var != "concurrent" else "concurrent"
    return "concurrent.futures" if sym == "futures" else ("concurrent.futures.Executor" if sym in _EXECUTOR_CLASSES else None)
def _concurrency_attr(base_tag: str | None, attr: str) -> str | None:
    if base_tag == "threading" and attr in ("Thread", "Timer"):
        return f"threading.{attr}"
    if base_tag == "concurrent" and attr == "futures":
        return "concurrent.futures"
    return "concurrent.futures.Executor" if base_tag == "concurrent.futures" and attr in _EXECUTOR_CLASSES else None
def _pos_arg(stmt: ir.IRCallStmt, idx: int) -> str | None:
    return stmt.pos_args[idx][0] if len(stmt.pos_args) > idx and not stmt.pos_args[idx][1] else None
def _thread_spec(ftag: str, stmt: ir.IRCallStmt) -> tuple[str, str | None, str | None] | None:
    kw = dict(pair for pair in stmt.kw_args if pair[0] is not None)  # type: ignore[arg-type]
    key, a_idx, k_idx = ("target", 3, 4) if ftag == "threading.Thread" else ("function", 2, 3)
    fn_v = kw.get(key) or _pos_arg(stmt, 1)
    return None if fn_v is None else (fn_v, kw.get("args") or _pos_arg(stmt, a_idx), kw.get("kwargs") or _pos_arg(stmt, k_idx))
def _thread_call_args(unit: ir.IRScopeUnit, args_v: str | None, kw_v: str | None, env: _CallbackEnv, symbols: SymbolIndexView, intern: ids.SessionInternTable) -> tuple[tuple[tuple[ids.SlotId, bool], ...], tuple[tuple[str | None, ids.SlotId], ...]]:
    slot = lambda name: _scope_var_slot(unit, name, symbols, intern)
    pos: tuple[tuple[ids.SlotId, bool], ...] = ()
    if args_v is not None:
        alloc = env.allocs.get(args_v)
        pos = tuple((slot(e), False) for e in alloc.elem_vars) if alloc and alloc.alloc_kind in ("tuple", "list") else ((slot(args_v), True),)
    kw: tuple[tuple[str | None, ids.SlotId], ...] = ()
    if kw_v is not None:
        alloc = env.allocs.get(kw_v)
        kw = tuple((env.strs.get(k), slot(v)) for k, v in zip(alloc.key_vars, alloc.elem_vars, strict=True)) if alloc and alloc.alloc_kind == "dict" and len(alloc.key_vars) == len(alloc.elem_vars) else ((None, slot(kw_v)),)
    return pos, kw
def _step_callback_call(unit: ir.IRScopeUnit, stmt: ir.IRCallStmt, env: _CallbackEnv, symbols: SymbolIndexView, intern: ids.SessionInternTable) -> InclusionConstraint | None:
    ftag = env.tags.get(stmt.func_var)
    if ftag in ("threading.Thread", "threading.Timer") and stmt.target is not None:
        if (spec := _thread_spec(ftag, stmt)) is not None:
            env.threads[stmt.target] = spec
    elif ftag == "concurrent.futures.Executor" and stmt.target is not None:
        env.executors.add(stmt.target)
    elif (spec := env.starts.get(stmt.func_var)) is not None:
        pos, kw = _thread_call_args(unit, spec[1], spec[2], env, symbols, intern)
        return InclusionConstraint(ConstraintKind.CALL, stmt.stmt_id, unit.scope_id, _scope_var_slot(unit, spec[0], symbols, intern), None, pos_arg_slots=pos, kw_arg_slots=kw)
    elif (off := env.submits.get(stmt.func_var)) is not None and (fn_name := _pos_arg(stmt, off)) is not None:
        slot = lambda name: _scope_var_slot(unit, name, symbols, intern)
        return InclusionConstraint(ConstraintKind.CALL, stmt.stmt_id, unit.scope_id, slot(fn_name), None, pos_arg_slots=tuple((slot(n), s) for n, s in stmt.pos_args[off + 1 :]), kw_arg_slots=tuple((k, slot(n)) for k, n in stmt.kw_args))
    return None
def _step_callback_attr(stmt: ir.IRLoadAttr, env: _CallbackEnv, allow_open_submit: bool) -> str | None:
    if stmt.attr_name in ("start", "run") and stmt.base_var in env.threads:
        env.starts[stmt.target] = env.threads[stmt.base_var]
    elif stmt.attr_name == "submit":
        if env.tags.get(stmt.base_var) == "concurrent.futures.Executor":
            env.submits[stmt.target] = 1
        elif stmt.base_var in env.executors or allow_open_submit:
            env.submits[stmt.target] = 0
    return _concurrency_attr(env.tags.get(stmt.base_var), stmt.attr_name)
def _step_callback_stmt(unit: ir.IRScopeUnit, stmt: ir.IRStmt, env: _CallbackEnv, shadowed: frozenset[str], allow_open_submit: bool, symbols: SymbolIndexView, intern: ids.SessionInternTable, out: list[InclusionConstraint]) -> str | None:
    match stmt:
        case ir.IRImportStmt(): return _concurrency_import(stmt, shadowed)
        case ir.IRCopyVar():
            if stmt.source in env.threads: env.threads[stmt.target] = env.threads[stmt.source]
            if stmt.source in env.executors: env.executors.add(stmt.target)
            return env.tags.get(stmt.source)
        case ir.IRAssignConst(lit_kind=ir.LiteralKind.STR, lit_val=str() as val): env.strs[stmt.target] = val
        case ir.IRAllocObj(): env.allocs[stmt.target] = stmt
        case ops.IRWithEnter(ctx_var=ctx, as_target=str() as dst) if ctx in env.executors: env.executors.add(dst)
        case ir.IRLoadAttr(): return _step_callback_attr(stmt, env, allow_open_submit)
        case ir.IRCallStmt() if (c := _step_callback_call(unit, stmt, env, symbols, intern)) is not None: out.append(c)
    return None
def _scan_callbacks(unit: ir.IRScopeUnit, base_tags: Mapping[str, str], shadowed: frozenset[str], allow_open_submit: bool, symbols: SymbolIndexView, intern: ids.SessionInternTable) -> tuple[list[InclusionConstraint], dict[str, str]]:
    env, out = _CallbackEnv(tags=dict(base_tags)), list[InclusionConstraint]()
    for stmt in unit.stmts:
        tag = _step_callback_stmt(unit, stmt, env, shadowed, allow_open_submit, symbols, intern, out)
        for var in ir.stmt_write_vars(stmt):
            if tag is not None: env.tags[var] = tag
            elif not isinstance(stmt, ir.IRCopyVar): env.tags.pop(var, None)
    return out, env.tags
def _has_concurrency_import(unit: ir.IRScopeUnit, roots: tuple[str, ...]) -> bool:
    return any(isinstance(s, ir.IRImportStmt) and s.module_qualname.partition(".")[0] in roots for s in unit.stmts)
def _allow_open_submit(index: SymbolIndexView, shadowed: frozenset[str], mod_unit: ir.IRScopeUnit, target_unit: ir.IRScopeUnit) -> bool:
    if "concurrent" in shadowed or not (_has_concurrency_import(mod_unit, ("concurrent",)) or _has_concurrency_import(target_unit, ("concurrent",))):
        return False
    return not any(isinstance(s, ir.IRFuncDef) and s.target_var == "submit" for sid in index.scope_ids_in_project() for s in index.get_scope_unit(sid).stmts)
def _emit_scope_callbacks(self: _ScopeConstraints, target_unit: ir.IRScopeUnit, mod_unit: ir.IRScopeUnit | None = None) -> None:
    if BuiltinSummaryRegistry(self.options).lookup("threading.Thread").kind is not BuiltinTransferKind.CALLBACK_DISPATCH:
        return
    mod = mod_unit or self.module
    if not (_has_concurrency_import(mod, ("threading", "concurrent")) or _has_concurrency_import(target_unit, ("threading", "concurrent"))):
        return
    shadowed = frozenset(m.partition(".")[0] for m in self.index.all_module_qualnames())
    allow_open = _allow_open_submit(self.index, shadowed, mod, target_unit)
    mod_calls, mod_tags = _scan_callbacks(mod, {}, shadowed, allow_open, self.index, self.intern)
    self.constraints.extend(mod_calls if target_unit.scope_id == mod.scope_id else _scan_callbacks(target_unit, mod_tags, shadowed, allow_open, self.index, self.intern)[0])
def _emit_defless_module_callbacks(self: _ScopeConstraints) -> None:
    sids = sorted(self.index.scope_ids_in_project())
    if next((sid for sid in sids if any(isinstance(s, ir.IRFuncDef | ir.IRClassDef) for s in self.index.get_scope_unit(sid).stmts)), None) != self.scope.scope_id:
        return
    for sid in sids:
        unit = self.index.get_scope_unit(sid)
        if unit.kind is ir.ScopeKind.MODULE and not any(isinstance(s, ir.IRFuncDef | ir.IRClassDef) for s in unit.stmts):
            _emit_scope_callbacks(self, unit, unit)

def encode_tuple_index_key(idx: int) -> str:
    """Encode a nonnegative concrete tuple position as a slot label."""
    if idx < 0:
        raise ValueError("Tuple slot index must be nonnegative")
    return f"tuple#{idx}"

def _record_definition(self: _ScopeConstraints, stmt: ir.IRFuncDef | ir.IRClassDef) -> None:
    separator = ".<locals>." if self.scope.kind is ir.ScopeKind.FUNCTION else "."
    kind = ids.AtomKind.CLASS if isinstance(stmt, ir.IRClassDef) else ids.AtomKind.FUNCTION
    dst_var = self.dec_plan.dec_def_slots.get(stmt.stmt_id, stmt.target_var)
    atom, target = self.intern.intern_atom(ids.AtomDescriptor(kind, f"{_scope_name(self.scope)}{separator}{stmt.target_var}")), self._var(dst_var)
    self._emit(
        stmt.stmt_id, ConstraintKind.BASE_FACT, None, target,
        base_val=ProductLatticeVal.from_exact_atom(atom),
        native_key_identity=stmt.stmt_id in self.evidence.native_keys,
        source_passive_class_namespace=self.evidence.passive_namespaces.get(stmt.child_scope_id),
        source_class_calls=self.evidence.class_calls.get(stmt.child_scope_id),
    )
    if isinstance(stmt, ir.IRClassDef):
        for i, base_name in enumerate(stmt.base_vars):
            base = self._read(stmt.stmt_id, base_name)
            self._emit(stmt.stmt_id, ConstraintKind.COPY, base, self._field(atom, ids.SlotKind.FIELD_CONST, "__bases__"))
            self._emit(stmt.stmt_id, ConstraintKind.COPY, base, self._field(atom, ids.SlotKind.TUPLE_IDX, encode_tuple_index_key(i)))
        if stmt.metaclass_var is not None:
            self._metaclass_calls(stmt.stmt_id, self._read(stmt.stmt_id, stmt.metaclass_var), target)
    if next((s for s in self.scope.stmts if isinstance(s, ir.IRFuncDef | ir.IRClassDef)), None) is stmt:
        if self.scope.kind is ir.ScopeKind.MODULE:
            _emit_scope_callbacks(self, self.scope)
        _emit_defless_module_callbacks(self)
    try:
        child = self.index.get_scope_unit(stmt.child_scope_id)
    except KeyError:
        return
    _emit_scope_callbacks(self, child)
