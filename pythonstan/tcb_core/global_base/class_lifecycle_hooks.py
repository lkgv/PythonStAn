"""Stage-1 inclusion constraints for decorator isolation and class lifecycle hooks."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Final

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.global_base.async_stdlib_hooks import (
    HookIndex,
    emit_async_and_reflection_bridges,
    emit_synthetic_func_call,
    hook_const_strs,
    hook_copy_aliases,
    hook_var_slot,
    resolve_hook_tag,
)
from pythonstan.tcb_core.global_base.constraints_decorators import decorator_stage
from pythonstan.tcb_core.global_base.constraints_stmts import (
    ConstraintKind,
    InclusionConstraint,
    _scope_name,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.protocols import SymbolIndexView

_BUILTIN_CLASS_DECS: Final = frozenset({"property", "classmethod", "staticmethod"})
_IDENTITY_STDLIB_DECS: Final = frozenset({
    "dataclasses.dataclass", "functools.lru_cache", "functools.singledispatch",
})
_ISOLATED_STDLIB_DECS: Final = _IDENTITY_STDLIB_DECS | frozenset({
    "contextlib.contextmanager", "contextlib.asynccontextmanager", "functools.wraps",
})
_RewriteInfo = tuple[ids.SlotId, ids.SlotId, ids.SlotId, str]


def _build_hook_index(
    scopes: Sequence[ir.IRScopeUnit], symbols: SymbolIndexView, intern: ids.SessionInternTable
) -> HookIndex:
    by_id = {u.scope_id: u for u in scopes}
    by_qual = {u.qualname: u for u in scopes}
    mods = {u.module_qualname: u for u in scopes if u.kind is ir.ScopeKind.MODULE}
    idx = HookIndex(by_id, by_qual, mods, symbols, intern)
    for u in scopes:
        for st in u.stmts:
            if isinstance(st, ir.IRImportStmt) and st.relative_level == 0:
                q = st.module_qualname if st.imported_symbol is None else f"{st.module_qualname}.{st.imported_symbol}"
                idx.imports[(u.scope_id, st.target_var)] = q
            elif isinstance(st, (ir.IRFuncDef, ir.IRClassDef)) and st.child_scope_id in by_id:
                idx.defs[(u.scope_id, st.target_var)] = by_id[st.child_scope_id]
    return idx


def _dec_step_kind(
    unit: ir.IRScopeUnit, st: ir.IRStmt, target_var: str, aliases: Mapping[str, str],
    loads: Mapping[str, tuple[str, str]], calls_by_tgt: Mapping[str, ir.IRCallStmt], idx: HookIndex,
) -> str | None:
    if not isinstance(st, ir.IRCallStmt) or st.target != target_var or st.pos_args != ((target_var, False),) or st.kw_args:
        return None
    tag = resolve_hook_tag(unit, st.func_var, aliases, loads, idx)
    if tag is None and (fcall := calls_by_tgt.get(aliases.get(st.func_var, st.func_var))) is not None:
        tag = resolve_hook_tag(unit, fcall.func_var, aliases, loads, idx)
    return tag if (tag is not None and (tag.startswith("project:") or tag in _ISOLATED_STDLIB_DECS)) else None


def _register_acm_def(
    unit: ir.IRScopeUnit, fdef: ir.IRFuncDef, idx: HookIndex, extra: list[InclusionConstraint]
) -> None:
    child = idx.by_id.get(fdef.child_scope_id)
    if child is None:
        return
    mgr_atom = idx.intern.intern_atom(
        ids.AtomDescriptor(ids.AtomKind.INSTANCE, f"{child.qualname}.$acm", fdef.stmt_id, "contextlib._AsyncGeneratorContextManager")
    )
    idx.acms[(unit.module_qualname, fdef.target_var)] = (child, mgr_atom)
    y_ret = idx.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.RET, child.scope_id, "yield"))
    y_fld = idx.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.FIELD_CONST, mgr_atom, "$acm_yield"))
    extra.append(InclusionConstraint(ConstraintKind.COPY, fdef.stmt_id, unit.scope_id, y_ret, y_fld))


def _record_one_dec_chain(
    unit: ir.IRScopeUnit, defn: ir.IRFuncDef | ir.IRClassDef, chain: Sequence[ir.IRStmt],
    kinds: Sequence[str], def_slots: dict[StmtId, ids.SlotId],
    call_rewrites: dict[StmtId, _RewriteInfo], extra: list[InclusionConstraint], idx: HookIndex,
) -> None:
    k = len(kinds)
    orig = hook_var_slot(unit, defn.target_var, idx)
    # A definition may have already been separated from its decorated binding.
    # Its consumers may then read that intermediate slot instead of orig.
    steps = [idx.intern.intern_slot(ids.make_var_slot_desc(unit.scope_id, decorator_stage(defn.stmt_id, j)))
             for j in range(k)]
    def_slots[defn.stmt_id] = steps[0]
    for j, (c, kind) in enumerate(zip(chain, kinds, strict=True)):
        assert isinstance(c, ir.IRCallStmt)
        in_s, out_s = steps[j], (orig if j == k - 1 else steps[j + 1])
        call_rewrites[c.stmt_id] = (orig, in_s, out_s, kind)
        if kind in _IDENTITY_STDLIB_DECS:
            anc = idx.intern.intern_slot(ids.make_anchor_slot_desc(c.stmt_id))
            extra.append(InclusionConstraint(ConstraintKind.COPY, c.stmt_id, unit.scope_id, in_s, anc))
        if kind == "contextlib.asynccontextmanager" and isinstance(defn, ir.IRFuncDef):
            _register_acm_def(unit, defn, idx, extra)


def _match_decorated_def(
    unit: ir.IRScopeUnit, st: ir.IRStmt, tail: Sequence[ir.IRStmt], aliases: Mapping[str, str],
    loads: Mapping[str, tuple[str, str]], calls_by_tgt: Mapping[str, ir.IRCallStmt], idx: HookIndex,
) -> tuple[ir.IRFuncDef | ir.IRClassDef, Sequence[ir.IRStmt], list[str]] | None:
    if not isinstance(st, (ir.IRFuncDef, ir.IRClassDef)) or not st.decorator_vars:
        return None
    if not set(st.decorator_vars).isdisjoint(_BUILTIN_CLASS_DECS):
        return None
    chain = tail[: len(st.decorator_vars)]
    if len(chain) != len(st.decorator_vars):
        return None
    kinds: list[str] = []
    for c in chain:
        kd = _dec_step_kind(unit, c, st.target_var, aliases, loads, calls_by_tgt, idx)
        if kd is None:
            return None
        kinds.append(kd)
    return st, chain, kinds


def _collect_dec_chains(
    unit: ir.IRScopeUnit, idx: HookIndex, def_slots: dict[StmtId, ids.SlotId],
    call_rewrites: dict[StmtId, _RewriteInfo], extra: list[InclusionConstraint],
) -> None:
    if unit.kind not in (ir.ScopeKind.MODULE, ir.ScopeKind.CLASS):
        return
    aliases = hook_copy_aliases(unit)
    loads = {s.target: (s.base_var, s.attr_name) for s in unit.stmts if isinstance(s, ir.IRLoadAttr)}
    calls_by_tgt = {s.target: s for s in unit.stmts if isinstance(s, ir.IRCallStmt) and s.target is not None}
    stmts = unit.stmts
    for i, st in enumerate(stmts):
        matched = _match_decorated_def(unit, st, stmts[i + 1 :], aliases, loads, calls_by_tgt, idx)
        if matched is not None:
            _record_one_dec_chain(unit, matched[0], matched[1], matched[2], def_slots, call_rewrites, extra, idx)


def _apply_one_rewrite(
    c: InclusionConstraint, def_slots: Mapping[StmtId, ids.SlotId],
    call_rewrites: Mapping[StmtId, _RewriteInfo], intern: ids.SessionInternTable,
) -> InclusionConstraint:
    if c.stmt_id in def_slots and c.kind is ConstraintKind.BASE_FACT:
        return replace(c, dst_slot=def_slots[c.stmt_id])
    rw = call_rewrites.get(c.stmt_id)
    if rw is None:
        return c
    orig, in_s, out_s, _ = rw
    if c.kind is ConstraintKind.COPY and c.dst_slot == orig and c.src_slot == intern.intern_slot(ids.make_anchor_slot_desc(c.stmt_id)):
        return replace(c, dst_slot=out_s)
    if c.kind is ConstraintKind.CALL and c.pos_arg_slots == ((orig, False),):
        return replace(c, pos_arg_slots=((in_s, False),))
    return c


def _rewrite_decorator_constraints(
    constraints: Sequence[InclusionConstraint], scopes: Sequence[ir.IRScopeUnit], idx: HookIndex
) -> tuple[list[InclusionConstraint], list[InclusionConstraint]]:
    def_slots: dict[StmtId, ids.SlotId] = {}
    call_rewrites: dict[StmtId, _RewriteInfo] = {}
    extra: list[InclusionConstraint] = []
    for u in scopes:
        _collect_dec_chains(u, idx, def_slots, call_rewrites, extra)
    if not def_slots and not call_rewrites:
        return list(constraints), extra
    return [_apply_one_rewrite(c, def_slots, call_rewrites, idx.intern) for c in constraints], extra


def _wraps_targets(unit: ir.IRScopeUnit, aliases: Mapping[str, str], loads: Mapping[str, tuple[str, str]], idx: HookIndex) -> dict[str, str]:
    out: dict[str, str] = {}
    for st in unit.stmts:
        if isinstance(st, ir.IRCallStmt) and st.target is not None and len(st.pos_args) == 1 and not st.pos_args[0][1]:
            if resolve_hook_tag(unit, st.func_var, aliases, loads, idx) == "functools.wraps":
                out[st.target] = st.pos_args[0][0]
    return out


def _link_one_wraps(
    unit: ir.IRScopeUnit, st: ir.IRFuncDef, child: ir.IRScopeUnit, raw_var: str,
    nxt: ir.IRStmt | None, idx: HookIndex, out: list[InclusionConstraint],
) -> None:
    fn_atom = idx.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.FUNCTION, child.qualname))
    wfld = idx.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.FIELD_CONST, fn_atom, "__wrapped__"))
    out.append(InclusionConstraint(ConstraintKind.COPY, st.stmt_id, unit.scope_id, hook_var_slot(unit, raw_var, idx), wfld))
    if isinstance(nxt, ir.IRCallStmt) and nxt.target == st.target_var:
        anc = idx.intern.intern_slot(ids.make_anchor_slot_desc(nxt.stmt_id))
        out.append(InclusionConstraint(ConstraintKind.BASE_FACT, nxt.stmt_id, unit.scope_id, None, anc, ProductLatticeVal.from_exact_atom(fn_atom)))


def _emit_wraps_links(unit: ir.IRScopeUnit, idx: HookIndex, out: list[InclusionConstraint]) -> None:
    aliases = hook_copy_aliases(unit)
    loads = {s.target: (s.base_var, s.attr_name) for s in unit.stmts if isinstance(s, ir.IRLoadAttr)}
    wraps_arg = _wraps_targets(unit, aliases, loads, idx)
    if not wraps_arg:
        return
    for i, st in enumerate(unit.stmts):
        if not isinstance(st, ir.IRFuncDef) or not st.decorator_vars:
            continue
        child = idx.by_id.get(st.child_scope_id)
        if child is None:
            continue
        nxt = unit.stmts[i + 1] if i + 1 < len(unit.stmts) else None
        for d in st.decorator_vars:
            if (raw_var := wraps_arg.get(aliases.get(d, d))) is not None:
                _link_one_wraps(unit, st, child, raw_var, nxt, idx, out)


def _direct_base_units(
    parent: ir.IRScopeUnit, base_vars: Sequence[str], aliases: Mapping[str, str],
    loads: Mapping[str, tuple[str, str]], idx: HookIndex,
) -> list[ir.IRScopeUnit]:
    out: list[ir.IRScopeUnit] = []
    for bvar in base_vars:
        tag = resolve_hook_tag(parent, bvar, aliases, loads, idx)
        if tag and tag.startswith("project:") and (bu := idx.by_qual.get(tag.removeprefix("project:"))) is not None:
            out.append(bu)
    return out


def _parent_class_bases(cls_unit: ir.IRScopeUnit, idx: HookIndex) -> list[ir.IRScopeUnit]:
    p_unit = idx.by_id.get(cls_unit.parent_scope_id) if cls_unit.parent_scope_id is not None else None
    cdef = next((s for s in (p_unit.stmts if p_unit else ()) if isinstance(s, ir.IRClassDef) and s.child_scope_id == cls_unit.scope_id), None)
    if p_unit is None or cdef is None:
        return []
    p_al = hook_copy_aliases(p_unit)
    p_ld = {s.target: (s.base_var, s.attr_name) for s in p_unit.stmts if isinstance(s, ir.IRLoadAttr)}
    return _direct_base_units(p_unit, cdef.base_vars, p_al, p_ld, idx)


def _find_ancestor_hook(
    parent: ir.IRScopeUnit, base_vars: Sequence[str], hook: str,
    aliases: Mapping[str, str], loads: Mapping[str, tuple[str, str]], idx: HookIndex,
) -> ir.IRScopeUnit | None:
    queue = _direct_base_units(parent, base_vars, aliases, loads, idx)
    seen: set[ScopeId] = set()
    while queue:
        cur = queue.pop(0)
        if cur.scope_id in seen or cur.kind is not ir.ScopeKind.CLASS:
            continue
        seen.add(cur.scope_id)
        for st in cur.stmts:
            if isinstance(st, ir.IRFuncDef) and st.target_var == hook and (hu := idx.by_id.get(st.child_scope_id)) is not None:
                return hu
        queue.extend(_parent_class_bases(cur, idx))
    return None


def _emit_set_name_hooks(
    cls_unit: ir.IRScopeUnit, cls_slot: ids.SlotId, idx: HookIndex, out: list[InclusionConstraint]
) -> None:
    c_al = hook_copy_aliases(cls_unit)
    c_ld = {s.target: (s.base_var, s.attr_name) for s in cls_unit.stmts if isinstance(s, ir.IRLoadAttr)}
    for st in cls_unit.stmts:
        if not (isinstance(st, ir.IRCallStmt) and st.target and st.target.isidentifier()):
            continue
        sn = _find_ancestor_hook(cls_unit, (st.func_var,), "__set_name__", c_al, c_ld, idx)
        if sn is not None:
            syn_site = StmtId(-400_000 - abs(int(st.stmt_id)))
            nslot = idx.intern.intern_slot(ids.make_var_slot_desc(cls_unit.scope_id, f"@set_name:{st.stmt_id}"))
            natom = idx.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_STR, repr(st.target), const_val=st.target))
            out.append(InclusionConstraint(ConstraintKind.BASE_FACT, syn_site, cls_unit.scope_id, None, nslot, ProductLatticeVal.from_exact_atom(natom)))
            anc = idx.intern.intern_slot(ids.make_anchor_slot_desc(st.stmt_id))
            emit_synthetic_func_call(st.stmt_id, cls_unit.scope_id, sn, ((anc, False), (cls_slot, False), (nslot, False)), (), None, idx, out)


def _emit_class_def_hooks(
    unit: ir.IRScopeUnit, cdef: ir.IRClassDef, aliases: Mapping[str, str],
    loads: Mapping[str, tuple[str, str]], idx: HookIndex, out: list[InclusionConstraint],
) -> None:
    cls_unit = idx.by_id.get(cdef.child_scope_id)
    if cls_unit is None:
        return
    cls_slot = hook_var_slot(unit, cdef.target_var, idx)
    if (hook_u := _find_ancestor_hook(unit, cdef.base_vars, "__init_subclass__", aliases, loads, idx)) is not None:
        kws = tuple((k, hook_var_slot(unit, v, idx)) for k, v in cdef.keyword_vars)
        emit_synthetic_func_call(cdef.stmt_id, unit.scope_id, hook_u, ((cls_slot, False),), kws, None, idx, out)
    _emit_set_name_hooks(cls_unit, cls_slot, idx, out)
    has_dc = cdef.is_dataclass or any(resolve_hook_tag(unit, d, aliases, loads, idx) == "dataclasses.dataclass" for d in cdef.decorator_vars)
    post = next((idx.by_id.get(s.child_scope_id) for s in cls_unit.stmts if isinstance(s, ir.IRFuncDef) and s.target_var == "__post_init__"), None)
    if has_dc and post is not None:
        syn_site = StmtId(-450_000 - abs(int(cdef.stmt_id)))
        inst = idx.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, cls_unit.qualname, syn_site, cls_unit.qualname))
        islot = idx.intern.intern_slot(ids.make_var_slot_desc(cls_unit.scope_id, f"@dc_self:{cdef.stmt_id}"))
        out.append(InclusionConstraint(ConstraintKind.BASE_FACT, syn_site, cls_unit.scope_id, None, islot, ProductLatticeVal.from_exact_atom(inst)))
        emit_synthetic_func_call(cdef.stmt_id, cls_unit.scope_id, post, ((islot, False),), (), None, idx, out)


def _copy_new_class_exec_ns(
    unit: ir.IRScopeUnit, st: ir.IRCallStmt, cls_atom: ids.AtomId, cls_qual: str,
    b_vars: Sequence[str], aliases: Mapping[str, str], loads: Mapping[str, tuple[str, str]],
    idx: HookIndex, out: list[InclusionConstraint],
) -> None:
    syn_site = StmtId(-500_000 - abs(int(st.stmt_id)))
    ns_atom = idx.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, f"{cls_qual}.$ns", syn_site, "builtins.dict"))
    ns_slot = idx.intern.intern_slot(ids.make_var_slot_desc(unit.scope_id, f"@new_cls_ns:{st.stmt_id}"))
    out.append(InclusionConstraint(ConstraintKind.BASE_FACT, syn_site, unit.scope_id, None, ns_slot, ProductLatticeVal.from_exact_atom(ns_atom)))
    if len(st.pos_args) >= 4:
        eb_slot = hook_var_slot(unit, st.pos_args[3][0], idx)
        out.append(InclusionConstraint(ConstraintKind.CALL, st.stmt_id, unit.scope_id, eb_slot, None, pos_arg_slots=((ns_slot, False),)))
        for sc in idx.by_id.values():
            sc_strs = hook_const_strs(sc)
            for s2 in sc.stmts:
                if isinstance(s2, ir.IRStoreSubscr) and (k := sc_strs.get(s2.index_var)) is not None:
                    src_f = idx.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.FIELD_CONST, ns_atom, repr(k)))
                    dst_f = idx.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.FIELD_CONST, cls_atom, k))
                    out.append(InclusionConstraint(ConstraintKind.COPY, st.stmt_id, unit.scope_id, src_f, dst_f))
    if (hook_u := _find_ancestor_hook(unit, b_vars, "__init_subclass__", aliases, loads, idx)) is not None:
        cslot = idx.intern.intern_slot(ids.make_var_slot_desc(unit.scope_id, f"@dyn_cls_ref:{st.stmt_id}"))
        out.append(InclusionConstraint(ConstraintKind.BASE_FACT, syn_site, unit.scope_id, None, cslot, ProductLatticeVal.from_exact_atom(cls_atom)))
        kw_arg = ((None, hook_var_slot(unit, st.pos_args[2][0], idx)),) if len(st.pos_args) >= 3 else ()
        emit_synthetic_func_call(st.stmt_id, unit.scope_id, hook_u, ((cslot, False),), kw_arg, None, idx, out)


def _copy_dict_ns_fields(
    unit: ir.IRScopeUnit, site: StmtId, cls_atom: ids.AtomId, ns: ir.IRAllocObj | None,
    strs: Mapping[str, str], idx: HookIndex, out: list[InclusionConstraint],
) -> None:
    if ns is None or ns.alloc_kind != "dict":
        return
    for kv, ev in zip(ns.key_vars, ns.elem_vars, strict=False):
        if (kstr := strs.get(kv)) is not None:
            fld = idx.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.FIELD_CONST, cls_atom, kstr))
            out.append(InclusionConstraint(ConstraintKind.COPY, site, unit.scope_id, hook_var_slot(unit, ev, idx), fld))


def _is_dyn_type_call(unit: ir.IRScopeUnit, st: ir.IRCallStmt, tag: str | None) -> tuple[bool, bool]:
    is_t3 = st.func_var == "type" and "type" not in unit.local_vars and len(st.pos_args) == 3 and not st.kw_args
    is_nc = tag == "types.new_class" and 2 <= len(st.pos_args) <= 4
    return (is_t3, is_nc) if st.target is not None else (False, False)


def _emit_dynamic_type_call(
    unit: ir.IRScopeUnit, st: ir.IRCallStmt, tag: str | None, allocs: Mapping[str, ir.IRAllocObj],
    strs: Mapping[str, str], aliases: Mapping[str, str], loads: Mapping[str, tuple[str, str]],
    idx: HookIndex, out: list[InclusionConstraint],
) -> None:
    is_type3, is_new_cls = _is_dyn_type_call(unit, st, tag)
    if not (is_type3 or is_new_cls):
        return
    cls_qual = f"{_scope_name(unit)}.{strs.get(st.pos_args[0][0], f'DynType_{st.stmt_id}')}"
    cls_atom = idx.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, cls_qual, st.stmt_id))
    anc = idx.intern.intern_slot(ids.make_anchor_slot_desc(st.stmt_id))
    out.append(InclusionConstraint(ConstraintKind.BASE_FACT, st.stmt_id, unit.scope_id, None, anc, ProductLatticeVal.from_exact_atom(cls_atom)))
    b_alloc = allocs.get(aliases.get(st.pos_args[1][0], st.pos_args[1][0]))
    b_vars = b_alloc.elem_vars if b_alloc and b_alloc.alloc_kind in ("tuple", "list") else ()
    for i, bv in enumerate(b_vars):
        bs = hook_var_slot(unit, bv, idx)
        out.append(InclusionConstraint(ConstraintKind.COPY, st.stmt_id, unit.scope_id, bs, idx.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.FIELD_CONST, cls_atom, "__bases__"))))
        out.append(InclusionConstraint(ConstraintKind.COPY, st.stmt_id, unit.scope_id, bs, idx.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.TUPLE_IDX, cls_atom, f"tuple#{i}"))))
    if is_type3:
        _copy_dict_ns_fields(unit, st.stmt_id, cls_atom, allocs.get(aliases.get(st.pos_args[2][0], st.pos_args[2][0])), strs, idx, out)
    if is_new_cls:
        _copy_new_class_exec_ns(unit, st, cls_atom, cls_qual, b_vars, aliases, loads, idx, out)


def _emit_scope_class_hooks(unit: ir.IRScopeUnit, idx: HookIndex, out: list[InclusionConstraint]) -> None:
    aliases, strs = hook_copy_aliases(unit), hook_const_strs(unit)
    loads = {s.target: (s.base_var, s.attr_name) for s in unit.stmts if isinstance(s, ir.IRLoadAttr)}
    allocs = {s.target: s for s in unit.stmts if isinstance(s, ir.IRAllocObj)}
    for st in unit.stmts:
        if isinstance(st, ir.IRClassDef):
            _emit_class_def_hooks(unit, st, aliases, loads, idx, out)
        elif isinstance(st, ir.IRCallStmt):
            tag = resolve_hook_tag(unit, st.func_var, aliases, loads, idx)
            _emit_dynamic_type_call(unit, st, tag, allocs, strs, aliases, loads, idx, out)


def apply_lifecycle_and_protocol_hooks(
    source: Sequence[InclusionConstraint],
    scopes: Sequence[ir.IRScopeUnit],
    sym_index: SymbolIndexView,
    intern: ids.SessionInternTable,
) -> tuple[InclusionConstraint, ...]:
    """Isolate in-place decorator rebindings and emit class/async lifecycle constraints."""
    idx = _build_hook_index(scopes, sym_index, intern)
    rewritten, extra = _rewrite_decorator_constraints(source, scopes, idx)
    ordered = sorted(scopes, key=lambda u: u.scope_id)
    for unit in ordered:
        _emit_wraps_links(unit, idx, extra)
        _emit_scope_class_hooks(unit, idx, extra)
        emit_async_and_reflection_bridges(unit, idx, extra)
    return tuple((*rewritten, *extra))
