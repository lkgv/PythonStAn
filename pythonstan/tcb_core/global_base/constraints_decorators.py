"""Recognize untampered functools.wraps/partial and build SSA slots for closed project decorator chains."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.global_base import constraints_imports as ci
from pythonstan.tcb_core.global_base.constraints_stmts import ConstraintKind, InclusionConstraint
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.protocols import SymbolIndexView

_STD_DECORATORS: Final = frozenset({"property", "classmethod", "staticmethod"})
_FT_ATTRS: Final = frozenset({"wraps", "partial"})


@dataclass(frozen=True, slots=True)
class ScopeDecoratorPlan:
    """Verified decorator sites and chain SSA slot rewrites for one scope."""

    ft_attr_atoms: Mapping[StmtId, str]
    wraps_factory_sites: frozenset[StmtId]
    wraps_apply_sites: Mapping[StmtId, str]
    wraps_dec_vars: frozenset[str]
    dec_def_slots: Mapping[StmtId, str]
    dec_call_slots: Mapping[StmtId, tuple[str, str | None]]


@dataclass(slots=True)
class _FunctoolsScanState:
    ft_vars: set[str] = field(default_factory=set)
    wraps_vars: set[str] = field(default_factory=set)
    dec_vars: set[str] = field(default_factory=set)
    ft_attrs: dict[StmtId, str] = field(default_factory=dict)
    factory_sites: set[StmtId] = field(default_factory=set)
    apply_sites: dict[StmtId, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _ChainContext:
    scope: ir.IRScopeUnit
    module: ir.IRScopeUnit
    sc_sw: Mapping[str, ir.IRStmt]
    mod_sw: Mapping[str, ir.IRStmt]
    shadowed: frozenset[str]
    wraps_decs: frozenset[str]
    index: SymbolIndexView
    intern: ids.SessionInternTable
    by_id: Mapping[ScopeId, ir.IRScopeUnit]
    by_qual: Mapping[str, ir.IRScopeUnit]


def _scope_param_names(scope: ir.IRScopeUnit) -> frozenset[str]:
    sig = scope.param_sig
    if sig is None:
        return frozenset()
    names = (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params, sig.vararg_name, sig.kwarg_name)
    return frozenset(n for n in names if n is not None)


def _shadowed_in_scope(scope: ir.IRScopeUnit, module: ir.IRScopeUnit) -> frozenset[str]:
    if scope.scope_id == module.scope_id:
        return frozenset()
    return scope.local_vars | _scope_param_names(scope) | scope.cell_vars | scope.free_vars


def _stmt_tampers_functools(st: ir.IRStmt) -> bool:
    if isinstance(st, ir.IRStoreAttr) and st.attr_name in _FT_ATTRS:
        return True
    return isinstance(st, ir.IRCallStmt) and st.func_var in ("setattr", "delattr") and st.subscript_delete is None


def _functools_untampered(index: SymbolIndexView) -> bool:
    if any(m.partition(".")[0] == "functools" for m in index.all_module_qualnames()):
        return False
    return not any(
        _stmt_tampers_functools(st)
        for sid in index.scope_ids_in_project()
        for st in index.get_scope_unit(sid).stmts
    )


class FunctoolsSnapshot:
    """One full-index check for one constraint build, never retained on the index."""

    __slots__ = ("_index", "_allowed")

    def __init__(self, index: SymbolIndexView) -> None:
        self._index = index
        self._allowed = _functools_untampered(index)

    def allows(self, index: SymbolIndexView) -> bool:
        if self._index is index:
            return self._allowed
        return _functools_untampered(index)


def _collect_functools_imports(
    unit: ir.IRScopeUnit, wcounts: Mapping[str, int], shadowed: frozenset[str], scan: _FunctoolsScanState,
) -> None:
    for st in unit.stmts:
        if not isinstance(st, ir.IRImportStmt) or st.relative_level != 0 or st.module_qualname != "functools":
            continue
        if wcounts.get(st.target_var, 0) != 1 or st.target_var in shadowed:
            continue
        if st.imported_symbol is None:
            scan.ft_vars.add(st.target_var)
        elif st.imported_symbol == "wraps":
            scan.wraps_vars.add(st.target_var)


def _has_wrapped_arg(stmt: ir.IRCallStmt) -> bool:
    if stmt.pos_args and not stmt.pos_args[0][1]:
        return True
    return any(k == "wrapped" for k, _ in stmt.kw_args)


def _step_ft_copy(st: ir.IRCopyVar, sc_wc: Mapping[str, int], scan: _FunctoolsScanState) -> None:
    if st.may_read_unbound or sc_wc.get(st.target, 0) != 1:
        return
    for group in (scan.ft_vars, scan.wraps_vars, scan.dec_vars):
        if st.source in group:
            group.add(st.target)


def _step_ft_load(st: ir.IRLoadAttr, sc_wc: Mapping[str, int], scan: _FunctoolsScanState) -> None:
    if sc_wc.get(st.target, 0) != 1 or st.base_var not in scan.ft_vars or st.attr_name not in _FT_ATTRS:
        return
    scan.ft_attrs[st.stmt_id] = f"functools.{st.attr_name}"
    if st.attr_name == "wraps":
        scan.wraps_vars.add(st.target)


def _step_ft_call(st: ir.IRCallStmt, sc_wc: Mapping[str, int], scan: _FunctoolsScanState) -> None:
    if st.subscript_delete is not None or st.generator_body is not None:
        return
    if st.target is not None and sc_wc.get(st.target, 0) == 1 and st.func_var in scan.wraps_vars and _has_wrapped_arg(st):
        scan.factory_sites.add(st.stmt_id)
        scan.dec_vars.add(st.target)
    elif st.func_var in scan.dec_vars and len(st.pos_args) == 1 and not st.pos_args[0][1] and not st.kw_args:
        scan.apply_sites[st.stmt_id] = st.pos_args[0][0]


def _scan_functools_sites(
    scope: ir.IRScopeUnit, module: ir.IRScopeUnit, index: SymbolIndexView, sc_wc: Mapping[str, int],
    snapshot: FunctoolsSnapshot | None = None,
) -> _FunctoolsScanState:
    scan = _FunctoolsScanState()
    if not (snapshot or FunctoolsSnapshot(index)).allows(index):
        return scan
    mod_wc = Counter(w for s in module.stmts for w in ir.stmt_write_vars(s))
    _collect_functools_imports(module, mod_wc, _shadowed_in_scope(scope, module), scan)
    if scope.scope_id != module.scope_id:
        _collect_functools_imports(scope, sc_wc, frozenset(), scan)
    for st in scope.stmts:
        if isinstance(st, ir.IRCopyVar):
            _step_ft_copy(st, sc_wc, scan)
        elif isinstance(st, ir.IRLoadAttr):
            _step_ft_load(st, sc_wc, scan)
        elif isinstance(st, ir.IRCallStmt):
            _step_ft_call(st, sc_wc, scan)
    return scan


def _single_writers(unit: ir.IRScopeUnit) -> dict[str, ir.IRStmt]:
    wc = Counter(w for s in unit.stmts for w in ir.stmt_write_vars(s))
    return {w: s for s in unit.stmts for w in ir.stmt_write_vars(s) if wc[w] == 1}


def _unwrap_copy(var: str, sw: Mapping[str, ir.IRStmt]) -> str:
    seen: set[str] = set()
    while var not in seen and isinstance(st := sw.get(var), ir.IRCopyVar) and not st.may_read_unbound:
        seen.add(var)
        var = st.source
    return var


def _scope_returns_non_none(unit: ir.IRScopeUnit) -> bool:
    if any(isinstance(s, (ir.IRYieldStmt, ops.IRYieldFromStmt)) for s in unit.stmts):
        return False
    none_vars = {s.target for s in unit.stmts if isinstance(s, ir.IRAssignConst) and s.lit_val is None}
    rets = [s for s in unit.stmts if isinstance(s, ir.IRReturnStmt)]
    return bool(rets) and all(r.value_var is not None and r.value_var not in none_vars for r in rets)


def _resolve_imported_func_scope(owner: ir.IRScopeUnit, imp: ir.IRImportStmt, ctx: _ChainContext) -> ir.IRScopeUnit | None:
    if not isinstance(ctx.index, ci._ImportIndex):
        return None
    atoms, complete, _ = ctx.index.resolve_import_site(owner.scope_id, imp)
    if not complete or len(atoms) != 1:
        return None
    desc = ctx.intern.get_atom(atoms[0])
    return ctx.by_qual.get(desc.qualname) if desc.kind is ids.AtomKind.FUNCTION else None


def _resolve_writer_func_scope(owner: ir.IRScopeUnit, st: ir.IRStmt | None, ctx: _ChainContext) -> ir.IRScopeUnit | None:
    if isinstance(st, ir.IRFuncDef) and not st.decorator_vars:
        return ctx.by_id.get(st.child_scope_id)
    return _resolve_imported_func_scope(owner, st, ctx) if isinstance(st, ir.IRImportStmt) else None


def _resolve_project_func_var(
    var: str, owner_sc: ir.IRScopeUnit, owner_sw: Mapping[str, ir.IRStmt], shadowed: frozenset[str], ctx: _ChainContext,
) -> ir.IRScopeUnit | None:
    v0 = _unwrap_copy(var, owner_sw)
    if (local := _resolve_writer_func_scope(owner_sc, owner_sw.get(v0), ctx)) is not None:
        return local
    if owner_sc.scope_id == ctx.module.scope_id or v0 in shadowed:
        return None
    return _resolve_writer_func_scope(ctx.module, ctx.mod_sw.get(_unwrap_copy(v0, ctx.mod_sw)), ctx)


def _factory_returns_returning_funcs(fac: ir.IRScopeUnit, by_id: Mapping[ScopeId, ir.IRScopeUnit]) -> bool:
    if any(isinstance(s, (ir.IRYieldStmt, ops.IRYieldFromStmt)) for s in fac.stmts):
        return False
    sw = _single_writers(fac)
    rets = [s for s in fac.stmts if isinstance(s, ir.IRReturnStmt)]
    if not rets:
        return False
    for r in rets:
        fdef = sw.get(_unwrap_copy(r.value_var or "", sw)) if r.value_var else None
        child = by_id.get(fdef.child_scope_id) if isinstance(fdef, ir.IRFuncDef) else None
        if child is None or not _scope_returns_non_none(child):
            return False
    return True


def _find_decorator_call_writer(v0: str, ctx: _ChainContext) -> tuple[ir.IRCallStmt, ir.IRScopeUnit, Mapping[str, ir.IRStmt], frozenset[str]] | None:
    wstmt = ctx.sc_sw.get(v0)
    owner_sc, owner_sw, sh = ctx.scope, ctx.sc_sw, ctx.shadowed
    if wstmt is None and ctx.scope.scope_id != ctx.module.scope_id and v0 not in ctx.shadowed:
        wstmt = ctx.mod_sw.get(_unwrap_copy(v0, ctx.mod_sw))
        owner_sc, owner_sw, sh = ctx.module, ctx.mod_sw, frozenset()
    if not isinstance(wstmt, ir.IRCallStmt) or wstmt.subscript_delete is not None or wstmt.generator_body is not None:
        return None
    return wstmt, owner_sc, owner_sw, sh


def _is_verified_returning_decorator(dec_var: str, ctx: _ChainContext) -> bool:
    v0 = _unwrap_copy(dec_var, ctx.sc_sw)
    if dec_var in ctx.wraps_decs or v0 in ctx.wraps_decs:
        return True
    if (direct := _resolve_project_func_var(v0, ctx.scope, ctx.sc_sw, ctx.shadowed, ctx)) is not None:
        return _scope_returns_non_none(direct)
    found = _find_decorator_call_writer(v0, ctx)
    if found is None:
        return False
    wstmt, owner_sc, owner_sw, sh = found
    fac = _resolve_project_func_var(wstmt.func_var, owner_sc, owner_sw, sh, ctx)
    return fac is not None and _factory_returns_returning_funcs(fac, ctx.by_id)


def _valid_chain_step(
    st: ir.IRStmt, dec_var: str, prev_var: str, target: str, is_last: bool, sc_wc: Mapping[str, int],
) -> str | None:
    if not isinstance(st, ir.IRCallStmt) or st.target is None:
        return None
    if (st.func_var, st.pos_args, st.kw_args, st.subscript_delete, st.generator_body) != (
        dec_var, ((prev_var, False),), (), None, None
    ):
        return None
    if is_last:
        return st.target if st.target == target else None
    return st.target if (st.target == target or sc_wc.get(st.target, 0) == 1) else None


def _matches_decorator_chain(stmts: Sequence[ir.IRStmt], idx: int, fdef: ir.IRFuncDef, sc_wc: Mapping[str, int]) -> bool:
    k, target = len(fdef.decorator_vars), fdef.target_var
    if idx + k >= len(stmts):
        return False
    prev_var, target_writes = target, 1
    for j in range(1, k + 1):
        nxt = _valid_chain_step(stmts[idx + j], fdef.decorator_vars[k - j], prev_var, target, j == k, sc_wc)
        if nxt is None:
            return False
        target_writes += int(nxt == target)
        prev_var = nxt
    return sc_wc.get(target, 0) == target_writes


def decorator_stage(definition: StmtId, index: int) -> str:
    """One private name per definition and unapplied stage in either lowering pass."""
    return f"$dec_chain:{definition}:{index}"


def _record_one_chain(
    idx: int, fdef: ir.IRFuncDef, sc_wc: Mapping[str, int], ctx: _ChainContext,
    def_slots: dict[StmtId, str], call_slots: dict[StmtId, tuple[str, str | None]],
) -> None:
    k, target = len(fdef.decorator_vars), fdef.target_var
    if target in ctx.scope.free_vars or not _matches_decorator_chain(ctx.scope.stmts, idx, fdef, sc_wc):
        return
    if not all(_is_verified_returning_decorator(d, ctx) for d in fdef.decorator_vars):
        return
    s0 = fdef.stmt_id
    def_slots[s0] = decorator_stage(s0, 0)
    for j in range(1, k + 1):
        call_st = ctx.scope.stmts[idx + j]
        call_slots[call_st.stmt_id] = (decorator_stage(s0, j - 1), decorator_stage(s0, j) if j < k else None)


def plan_scope_decorators(
    scope: ir.IRScopeUnit, module: ir.IRScopeUnit, index: SymbolIndexView, intern: ids.SessionInternTable,
    *, snapshot: FunctoolsSnapshot | None = None,
) -> ScopeDecoratorPlan:
    """Detect untampered functools.wraps/partial and plan virtual SSA slots for closed project decorator chains."""
    sc_wc = Counter(w for s in scope.stmts for w in ir.stmt_write_vars(s))
    scan = _scan_functools_sites(scope, module, index, sc_wc, snapshot)
    wraps_frozen = frozenset(scan.dec_vars)
    fdefs = [i for i, s in enumerate(scope.stmts) if isinstance(s, ir.IRFuncDef) and s.decorator_vars]
    if scope.kind not in (ir.ScopeKind.MODULE, ir.ScopeKind.FUNCTION) or not fdefs:
        return ScopeDecoratorPlan(scan.ft_attrs, frozenset(scan.factory_sites), scan.apply_sites, wraps_frozen, {}, {})
    by_id = {sid: index.get_scope_unit(sid) for sid in index.scope_ids_in_project()}
    ctx = _ChainContext(
        scope, module, _single_writers(scope), _single_writers(module),
        _shadowed_in_scope(scope, module), wraps_frozen, index, intern, by_id, {u.qualname: u for u in by_id.values()},
    )
    def_slots: dict[StmtId, str] = {}
    call_slots: dict[StmtId, tuple[str, str | None]] = {}
    for idx in fdefs:
        fdef = scope.stmts[idx]
        assert isinstance(fdef, ir.IRFuncDef)
        _record_one_chain(idx, fdef, sc_wc, ctx, def_slots, call_slots)
    return ScopeDecoratorPlan(scan.ft_attrs, frozenset(scan.factory_sites), scan.apply_sites, wraps_frozen, def_slots, call_slots)


def _is_known_decorator_var(dec: str, sw: Mapping[str, ir.IRStmt], wraps_decs: frozenset[str], known_names: set[str]) -> bool:
    u = _unwrap_copy(dec, sw)
    return dec in wraps_decs or u in wraps_decs or u in _STD_DECORATORS or u in known_names


def _make_decorator_port_constraint(
    unit: ir.IRScopeUnit, stmt: ir.IRFuncDef, by_id: Mapping[ScopeId, ir.IRScopeUnit], intern: ids.SessionInternTable,
) -> InclusionConstraint:
    child = by_id.get(stmt.child_scope_id)
    fn_atom = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.FUNCTION, child.qualname)) if child is not None else None
    port_desc = ids.OpenBoundaryPort(ids.OpenPortKind.OPEN_DECORATOR_CLOSURE, stmt.stmt_id, fn_atom)
    dst = intern.intern_slot(ids.make_var_slot_desc(unit.scope_id, stmt.target_var))
    return InclusionConstraint(ConstraintKind.BASE_FACT, stmt.stmt_id, unit.scope_id, None, dst, ProductLatticeVal.from_open_port(intern.intern_port(port_desc)))


def decorator_open_ports(
    unit: ir.IRScopeUnit, by_id: Mapping[ScopeId, ir.IRScopeUnit], known_names: set[str],
    intern: ids.SessionInternTable, sym_index: SymbolIndexView,
    *, snapshot: FunctoolsSnapshot | None = None,
) -> Iterator[InclusionConstraint]:
    """Emit OPEN_DECORATOR_CLOSURE only when at least one decorator is neither stdlib, wraps, nor project-known."""
    fdefs = [s for s in unit.stmts if isinstance(s, ir.IRFuncDef) and s.decorator_vars]
    if not fdefs:
        return
    sc_wc = Counter(w for s in unit.stmts for w in ir.stmt_write_vars(s))
    scan = _scan_functools_sites(unit, ci._module_unit(unit, sym_index), sym_index, sc_wc, snapshot)
    wraps_decs = frozenset(scan.dec_vars)
    sw = _single_writers(unit)
    for stmt in fdefs:
        if not all(_is_known_decorator_var(d, sw, wraps_decs, known_names) for d in stmt.decorator_vars):
            yield _make_decorator_port_constraint(unit, stmt, by_id, intern)
