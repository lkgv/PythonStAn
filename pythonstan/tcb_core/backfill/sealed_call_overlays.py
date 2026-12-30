'Sealed-module call target overlays and signature-based candidate pruning.'
from __future__ import annotations
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TypeAlias
from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.intern_table import AtomDescriptor, AtomId, AtomKind, OpenPortKind, PortId, SessionInternTable, SlotDescriptor, SlotId, SlotKind, make_call_target_slot_desc, make_var_slot_desc
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.protocols import PointsToGraphView, SymbolIndexView, TamperIndexView
from pythonstan.tcb_core.smt_seal.hop_heap_causality import encode_pep570_binding
from pythonstan.utils.immutable_map import ImmutableMap
_CODE_ATTRS = frozenset({'*', '__code__', '__defaults__', '__kwdefaults__'})
_OBJ_INIT_SIG = ir.ParamSigSpec(('self',), (), None, (), None, ())
_NONCALLABLE_PRIM = frozenset((AtomKind.CONST_INT, AtomKind.CONST_STR, AtomKind.CONST_FLOAT, AtomKind.CONST_BOOL, AtomKind.CONST_NONE, AtomKind.CONST_BYTES, AtomKind.INT_TOP, AtomKind.STR_TOP, AtomKind.FLOAT_TOP, AtomKind.MODULE, AtomKind.GENERATOR, AtomKind.COROUTINE, AtomKind.DICT_VIEW))
_NONCALLABLE_INST = frozenset({'list', 'builtins.list', 'dict', 'builtins.dict', 'tuple', 'builtins.tuple', 'set', 'builtins.set', 'frozenset', 'builtins.frozenset', 'bytes', 'builtins.bytes', 'bytearray', 'builtins.bytearray'})
_DEC_PORTS = frozenset((OpenPortKind.OPEN_DECORATOR_CLOSURE, OpenPortKind.UNRESOLVED_PARAM, OpenPortKind.OPEN_STAR_KWARG, OpenPortKind.EXT_OPEN_TOP))
_SUBSCR_PORTS = frozenset((OpenPortKind.OPEN_CONTAINER_LOOKUP, OpenPortKind.UNRESOLVED_PARAM))
_Scope: TypeAlias = ir.IRScopeUnit
_Val: TypeAlias = ProductLatticeVal
_Constructor: TypeAlias = tuple[StmtId, AtomId, SlotId, AtomId]
_Idx: TypeAlias = tuple[Mapping[ScopeId, _Scope], Mapping[str, _Scope], Mapping[str, ScopeId], Mapping[ScopeId, tuple[_Scope, ir.IRFuncDef]], Mapping[ScopeId, tuple[_Scope, ir.IRClassDef]], SymbolIndexView, PointsToGraphView, SessionInternTable, TamperIndexView, Mapping[str, frozenset[str]]]
@dataclass(frozen=True, slots=True)
class ModeACallOverlay:
    """Record a consumer-local call overlay backed by live module/allocation guards."""
    anchor: SlotId; scope_id: ScopeId; raw: _Val; local: _Val; tamper_epoch: int
    selected: frozenset[str]; excluded: frozenset[str]
    allocations: tuple[_Constructor, ...] = (); constructors: tuple[_Constructor, ...] = ()
    def matches_allocations(self, values: ImmutableMap[StmtId, _Val]) -> bool: return all((values.get(site) == _Val.from_exact_atom(atom) for site, atom, _, _ in self.allocations))
    def matches_constructors(self, view: PointsToGraphView) -> bool: return all((view.get_slot_val(anc) == _Val.from_exact_atom(atom) for _, _, anc, atom in self.constructors))
ModeAOverlays: TypeAlias = ImmutableMap[StmtId, ModeACallOverlay]
def lexical_slot_desc(scope: _Scope, msid: ScopeId, name: str) -> SlotDescriptor:
    """Resolve a lexical variable name to its cell, parameter, global, or local slot."""
    for var, cell in (*scope.cell_bindings, *scope.free_bindings):
        if var == name: return SlotDescriptor(SlotKind.CELL, cell, '')
    s = scope.param_sig
    if s is not None and name in (*s.posonly_params, *s.pos_or_kw_params, *s.kwonly_params, s.vararg_name, s.kwarg_name): return SlotDescriptor(SlotKind.PARAM, scope.scope_id, name)
    return make_var_slot_desc(msid if name in scope.global_vars else scope.scope_id, name)
def _is_module_unsealed(tamper: TamperIndexView, mod: str) -> bool: return tamper.has_pep562_hook(mod) or tamper.has_escaped_globals(mod) or tamper.has_sys_modules_write(mod)
def _is_attr_del(st: ir.IRStmt) -> bool: return isinstance(st, ir.IRCallStmt) and st.subscript_delete is None and (st.func_var == '$opaque_Delete' and bool(st.pos_args) or st.func_var == 'delattr')
def _index_unit_defs(u: _Scope, fdefs: dict[ScopeId, tuple[_Scope, ir.IRFuncDef]], cdefs: dict[ScopeId, tuple[_Scope, ir.IRClassDef]], sattrs: dict[str, set[str]]) -> None:
    for st in u.stmts:
        if isinstance(st, ir.IRFuncDef): fdefs[st.child_scope_id] = (u, st)
        elif isinstance(st, ir.IRClassDef): cdefs[st.child_scope_id] = (u, st)
        elif isinstance(st, ir.IRStoreAttr): sattrs.setdefault(u.module_qualname, set()).add(st.attr_name)
        elif _is_attr_del(st): sattrs.setdefault(u.module_qualname, set()).add('*')
def _build_sig_index(units: Sequence[_Scope], symbols: SymbolIndexView, view: PointsToGraphView, intern: SessionInternTable, tamper: TamperIndexView) -> _Idx:
    by_id, by_qual, mod_sid = ({u.scope_id: u for u in units}, {u.qualname: u for u in units}, {u.module_qualname: u.scope_id for u in units if u.kind is ir.ScopeKind.MODULE})
    fdefs, cdefs, sattrs = (dict[ScopeId, tuple[_Scope, ir.IRFuncDef]](), dict[ScopeId, tuple[_Scope, ir.IRClassDef]](), dict[str, set[str]]())
    for u in units: _index_unit_defs(u, fdefs, cdefs, sattrs)
    return (by_id, by_qual, mod_sid, fdefs, cdefs, symbols, view, intern, tamper, {k: frozenset(v) for k, v in sattrs.items()})
def _canon_scope(sc: _Scope) -> str: return f"{sc.module_qualname}:{sc.qualname.removeprefix(sc.module_qualname + '.')}"
def _mod_clean(mod: str, idx: _Idx) -> bool: return not _is_module_unsealed(idx[8], mod) and (not idx[8].get_dyn_attr_write_sites(mod))
def _single_wmap(sc: _Scope) -> dict[str, ir.IRStmt]:
    counts = Counter((w for s in sc.stmts for w in ir.stmt_write_vars(s)))
    return {w: s for s in sc.stmts for w in ir.stmt_write_vars(s) if counts[w] == 1}
def _desc_cls_unit(desc: AtomDescriptor, idx: _Idx) -> _Scope | None:
    u = idx[1].get((desc.class_qualname or desc.qualname).replace(':', '.'))
    return u if u is not None and u.kind is ir.ScopeKind.CLASS else None
def _resolve_base_units(parent: _Scope, bvar: str, idx: _Idx) -> tuple[tuple[_Scope, ...], bool]:
    if bvar == 'object' and 'object' not in parent.local_vars: return ((), True)
    bslot = idx[7]._slot_map.get(lexical_slot_desc(parent, idx[2].get(parent.module_qualname, parent.scope_id), bvar))
    bval, sym = (idx[6].get_slot_val(bslot) if bslot is not None else _Val.bottom(), idx[5].resolve_qualname(f'{parent.module_qualname}.{bvar}'))
    aids = tuple(map(AtomId, bval.all_known_atoms())) or ((sym,) if sym is not None else ())
    units = tuple((u for a in aids if (u := _desc_cls_unit(idx[7].get_atom(a), idx)) is not None))
    return (units, bval.is_closed_exact() and len(bval.v_exact) == 1 and (len(units) == 1))
def _cdef_clean(cls_u: _Scope, cdef: ir.IRClassDef, idx: _Idx, allow_new: bool) -> bool:
    plain_hdr = (cdef.metaclass_var, cdef.keyword_vars, cdef.decorator_vars, cdef.is_dataclass, cdef.is_enum) == (None, (), (), False, False)
    return _mod_clean(cls_u.module_qualname, idx) and plain_hdr and (allow_new or not any(('__new__' in ir.stmt_write_vars(s) for s in cls_u.stmts)))
def _step_bases(cur: _Scope, idx: _Idx, allow_new: bool) -> tuple[list[_Scope], bool]:
    if (info := idx[4].get(cur.scope_id)) is None: return ([], False)
    ok, nxt = (_cdef_clean(cur, info[1], idx, allow_new) and len(info[1].base_vars) <= 1, list[_Scope]())
    for bvar in info[1].base_vars:
        bunits, bok = _resolve_base_units(info[0], bvar, idx)
        ok, _ = (ok and bok, nxt.extend(bunits))
    return (nxt, ok)
def _class_lineage(cls_unit: _Scope, idx: _Idx, *, allow_new: bool=False) -> tuple[tuple[_Scope, ...], bool]:
    order, seen, plain, stack = (list[_Scope](), set[ScopeId](), True, [cls_unit])
    while stack:
        if (cur := stack.pop(0)).scope_id not in seen:
            seen.add(cur.scope_id); order.append(cur)
            nxt, bok = _step_bases(cur, idx, allow_new)
            plain, stack[0:0] = (plain and bok, nxt)
    return (tuple(order), plain)
def _class_hook_targets(cls_unit: _Scope, idx: _Idx) -> set[str]:
    lineage, plain = _class_lineage(cls_unit, idx)
    out = {_canon_scope(cls_unit)}
    for hook in ('__new__', '__init__'):
        for base in lineage:
            if (sym := idx[5].resolve_qualname(f'{base.qualname}.{hook}')) is not None:
                ms = idx[1].get(idx[7].get_atom(sym).qualname.replace(':', '.'))
                out.add(_canon_scope(ms) if ms is not None else idx[7].get_atom(sym).qualname)
                if plain: break
    return out
def _cls_intercepts_attr(cls_u: _Scope, attr: str, has_def: bool, idx: _Idx) -> bool:
    if {'*', attr} & idx[9].get(cls_u.module_qualname, frozenset()): return True
    hooks = {'__getattribute__'} if has_def else {'__getattr__', '__getattribute__'}
    return any((hooks & set(ir.stmt_write_vars(s)) for s in cls_u.stmts))
def _inst_call_scope(desc: AtomDescriptor, idx: _Idx) -> tuple[_Scope | None, bool]:
    if (desc.class_qualname or desc.qualname) in _NONCALLABLE_INST: return (None, True)
    if (c := _desc_cls_unit(desc, idx)) is None or not (lin := _class_lineage(c, idx, allow_new=True))[1] or any((_cls_intercepts_attr(b, '__call__', True, idx) for b in lin[0])): return (None, False)
    for b in lin[0]:
        if (sym := idx[5].resolve_qualname(f'{b.qualname}.__call__')) is not None: return (idx[1].get(idx[7].get_atom(sym).qualname.replace(':', '.')), True)
    return (None, True)
def _atom_targets(desc: AtomDescriptor, idx: _Idx) -> set[str] | None:
    if desc.kind in _NONCALLABLE_PRIM: return set()
    if desc.kind in (AtomKind.INSTANCE, AtomKind.CLASS_REP):
        csc, known = _inst_call_scope(desc, idx)
        return None if not known else {_canon_scope(csc)} if csc is not None else set()
    if desc.kind in (AtomKind.FUNCTION, AtomKind.BOUND_METHOD, AtomKind.BUILTIN_FUNC):
        m = idx[1].get(desc.qualname.replace(':', '.')) if desc.kind is not AtomKind.BUILTIN_FUNC else None
        return {_canon_scope(m)} if m is not None and m.kind is ir.ScopeKind.FUNCTION else {desc.qualname}
    c = _desc_cls_unit(desc, idx) if desc.kind is AtomKind.CLASS else None
    return _class_hook_targets(c, idx) if c is not None else None
def _first_init_sig(mro: Sequence[_Scope], idx: _Idx) -> tuple[ir.ParamSigSpec | None, bool]:
    for b in mro:
        if any((isinstance(s, (ir.IRGoto, ir.IRJumpCond)) for s in b.stmts)): return (None, False)
        if (inits := [s for s in b.stmts if '__init__' in ir.stmt_write_vars(s)]):
            if len(inits) != 1 or not isinstance((fdef := inits[0]), ir.IRFuncDef) or fdef.decorator_vars: return (None, False)
            isc = idx[0].get(fdef.child_scope_id)
            return (isc.param_sig, True) if isc is not None and isc.param_sig is not None else (None, False)
    return (_OBJ_INIT_SIG, True)
def _class_pep570_ok(stmt: ir.IRCallStmt, desc: AtomDescriptor, idx: _Idx) -> bool:
    if (c := _desc_cls_unit(desc, idx)) is None or not (lin := _class_lineage(c, idx))[1]: return True
    sig, ok = _first_init_sig(lin[0], idx)
    return True if not ok or sig is None else encode_pep570_binding(stmt, sig, True, None, None)[0]
def _uncond_mro_def(mro: Sequence[_Scope], attr: str) -> _Scope | None:
    return None if any((isinstance(s, (ir.IRGoto, ir.IRJumpCond)) for b in mro for s in b.stmts)) else next((b for b in mro if any((attr in ir.stmt_write_vars(s) for s in b.stmts))), None)
def _bound_mro_units(desc: AtomDescriptor, owner: _Scope | None, idx: _Idx) -> tuple[tuple[_Scope, ...], str, _Scope | None] | None:
    rid, attr = (desc.receiver_atom, desc.qualname.rpartition('.')[2])
    rc = _desc_cls_unit(idx[7].get_atom(rid), idx) if rid is not None and 0 <= rid < idx[7].atom_count() else None
    cls_u = rc if rc is not None else owner if owner is not None and owner.kind is ir.ScopeKind.CLASS else None
    if cls_u is None or not (lin := _class_lineage(cls_u, idx, allow_new=True))[1]: return None
    first = _uncond_mro_def(lin[0], attr)
    return (lin[0], attr, first) if not any((_cls_intercepts_attr(b, attr, first is not None, idx) for b in lin[0])) else None
def _not_mro_shadowed(desc: AtomDescriptor, owner: _Scope | None, from_super: bool, idx: _Idx) -> bool:
    rid = desc.receiver_atom
    is_inst = not from_super and rid is not None and (0 <= rid < idx[7].atom_count()) and (idx[7].get_atom(rid).kind is AtomKind.INSTANCE)
    if not is_inst or (info := _bound_mro_units(desc, owner, idx)) is None or info[2] is None: return True
    return desc.qualname.replace(':', '.') == f'{info[2].qualname}.{info[1]}'
def _fn_sig_info(desc: AtomDescriptor, idx: _Idx) -> tuple[ir.ParamSigSpec, _Scope] | None:
    m = idx[1].get(desc.qualname.replace(':', '.'))
    if m is None or m.param_sig is None or idx[8].has_sys_modules_write(m.module_qualname): return None
    if _CODE_ATTRS & idx[9].get(m.module_qualname, frozenset()) or (desc.kind is AtomKind.BOUND_METHOD and (not _mod_clean(m.module_qualname, idx))): return None
    finfo = idx[3].get(m.scope_id)
    return None if finfo is None or finfo[1].decorator_vars else (m.param_sig, finfo[0])
def _bound_pep570(desc: AtomDescriptor, owner: _Scope, ok_t: bool, ok_f: bool, from_super: bool, fn_quals: set[str], idx: _Idx) -> bool:
    if not _not_mro_shadowed(desc, owner, from_super, idx): return False
    if _bound_mro_units(desc, owner, idx) is None: return True
    dual = desc.qualname in fn_quals or desc.receiver_atom is None or idx[7].get_atom(desc.receiver_atom).kind is not AtomKind.INSTANCE
    return ok_t or ok_f if dual else ok_t
def _inst_pep570_ok(stmt: ir.IRCallStmt, desc: AtomDescriptor, idx: _Idx) -> bool:
    csc, known = _inst_call_scope(desc, idx)
    if not known: return True
    if csc is None: return False
    finfo = idx[3].get(csc.scope_id)
    return True if csc.param_sig is None or finfo is None or finfo[1].decorator_vars else encode_pep570_binding(stmt, csc.param_sig, True, None, None)[0]
def _pep570_ok(stmt: ir.IRCallStmt, desc: AtomDescriptor, from_load: bool, from_super: bool, skip_arity: bool, fn_quals: set[str], idx: _Idx) -> bool:
    if desc.kind is AtomKind.BOUND_METHOD and (not _not_mro_shadowed(desc, None, from_super, idx)): return False
    if skip_arity: return True
    if desc.kind is AtomKind.CLASS: return _class_pep570_ok(stmt, desc, idx)
    if desc.kind in (AtomKind.INSTANCE, AtomKind.CLASS_REP): return _inst_pep570_ok(stmt, desc, idx)
    if desc.kind not in (AtomKind.FUNCTION, AtomKind.BOUND_METHOD) or (sinfo := _fn_sig_info(desc, idx)) is None: return True
    ok_t, ok_f = (encode_pep570_binding(stmt, sinfo[0], True, None, None)[0], encode_pep570_binding(stmt, sinfo[0], False, None, None)[0])
    if desc.kind is AtomKind.BOUND_METHOD: return _bound_pep570(desc, sinfo[1], ok_t, ok_f, from_super, fn_quals, idx)
    return ok_t or ok_f if from_load or sinfo[1].kind is ir.ScopeKind.CLASS else ok_f
def _closed_call_fns(site: StmtId, idx: _Idx) -> list[_Scope] | None:
    anc = idx[7]._slot_map.get(make_call_target_slot_desc(site))
    val = idx[6].get_slot_val(anc) if anc is not None else _Val.bottom()
    if not val.v_exact or not val.is_closed_exact(): return None
    scs = [sc for a in val.v_exact if (d := idx[7].get_atom(AtomId(a))).kind in (AtomKind.FUNCTION, AtomKind.BOUND_METHOD) and (sc := idx[1].get(d.qualname.replace(':', '.'))) is not None]
    return scs if len(scs) == len(val.v_exact) else None
def _is_identity_dec(f_sc: _Scope, idx: _Idx) -> bool:
    pos = (*f_sc.param_sig.posonly_params, *f_sc.param_sig.pos_or_kw_params) if f_sc.param_sig is not None else ()
    if not pos or not _mod_clean(f_sc.module_qualname, idx) or any((pos[0] in ir.stmt_write_vars(s) for s in f_sc.stmts)): return False
    rets = [s for s in f_sc.stmts if isinstance(s, ir.IRReturnStmt)]
    return bool(rets) and all((r.value_var == pos[0] for r in rets))
def _stmt_prefix(stmts: Sequence[ir.IRStmt], sid: StmtId) -> Sequence[ir.IRStmt]:
    for idx_i, st in enumerate(stmts):
        if st.stmt_id == sid: return stmts[:idx_i]
    return ()
def _is_nonlocal_var(sc: _Scope, var: str) -> bool: return var in (sc.cell_vars | sc.free_vars | (frozenset() if sc.kind is ir.ScopeKind.MODULE else sc.global_vars))
def _is_loop_or_nonlocal(sc: _Scope, site: StmtId, var: str, idx: _Idx) -> bool:
    if _is_nonlocal_var(sc, var): return True
    g = idx[5].get_cfg(sc.scope_id)
    eb = g.get_block(g.entry_block)
    return False if not eb.is_loop_header and site in eb.stmts else any((b.is_loop_header for b in g.blocks))
def _unwrap_straight_fdef(cs_sc: _Scope, cs_st: ir.IRCallStmt, cur_var: str, idx: _Idx) -> int | None:
    if _is_loop_or_nonlocal(cs_sc, cs_st.stmt_id, cur_var, idx): return None
    prior = [s for s in _stmt_prefix(cs_sc.stmts, cs_st.stmt_id) if cur_var in ir.stmt_write_vars(s)]
    if len(prior) != 1 or not isinstance(prior[0], ir.IRFuncDef) or (c_sc := idx[0].get(prior[0].child_scope_id)) is None: return None
    aid = idx[7]._atom_map.get(AtomDescriptor(AtomKind.FUNCTION, c_sc.qualname)) or idx[5].resolve_qualname(c_sc.qualname)
    return int(aid) if aid is not None else None
def _factory_inner_fns(f_sc: _Scope, idx: _Idx) -> list[_Scope] | None:
    if not _mod_clean(f_sc.module_qualname, idx) or not (rets := [s for s in f_sc.stmts if isinstance(s, ir.IRReturnStmt)]): return None
    sw = _single_wmap(f_sc)
    out = [sc for r in rets if isinstance(fd := sw.get(r.value_var or ''), ir.IRFuncDef) and (sc := idx[0].get(fd.child_scope_id)) is not None]
    return out if len(out) == len(rets) else None
def _resolve_dec_call_fns(ws: ir.IRCallStmt, sw: Mapping[str, ir.IRStmt], idx: _Idx) -> list[_Scope] | None:
    if (direct := _closed_call_fns(ws.stmt_id, idx)) is not None: return direct
    fcall = sw.get(ws.func_var)
    outers = _closed_call_fns(fcall.stmt_id, idx) if isinstance(fcall, ir.IRCallStmt) else None
    inners = [_factory_inner_fns(o, idx) for o in (outers or ())]
    return [c for sub in inners if sub for c in sub] if (inners and None not in inners) else None
def _step_identity_call(ws: ir.IRStmt | None, sw: Mapping[str, ir.IRStmt], idx: _Idx) -> str | None:
    if not isinstance(ws, ir.IRCallStmt) or len(ws.pos_args) != 1 or ws.pos_args[0][1] or ws.kw_args: return None
    scs = _resolve_dec_call_fns(ws, sw, idx)
    return ws.pos_args[0][0] if (scs and all(_is_identity_dec(c, idx) for c in scs)) else None
def _var_slot_exact(sc: _Scope, var: str, idx: _Idx, closed_only: bool) -> set[int] | None:
    cslot = idx[7]._slot_map.get(lexical_slot_desc(sc, idx[2].get(sc.module_qualname, sc.scope_id), var))
    cval = idx[6].get_slot_val(cslot) if cslot is not None else _Val.bottom()
    return None if cval.relies_on_heuristic() or (closed_only and not (cval.v_exact and cval.is_closed_exact())) else set(cval.v_exact)
def _caller_arg0_atoms(cs_sc: _Scope, cs_st: ir.IRCallStmt, idx: _Idx, *, closed_only: bool = True) -> tuple[set[int], SlotId] | None:
    if len(cs_st.pos_args) != 1 or cs_st.pos_args[0][1] or cs_st.kw_args: return None
    cur_var = cs_st.pos_args[0][0]
    if (aslot := idx[7]._slot_map.get(lexical_slot_desc(cs_sc, idx[2].get(cs_sc.module_qualname, cs_sc.scope_id), cur_var))) is None: return None
    sw = _single_wmap(cs_sc)
    for _ in range(4):
        if (nxt := _step_identity_call(sw.get(cur_var), sw, idx)) is None: break
        cur_var = nxt
    if (faid := _unwrap_straight_fdef(cs_sc, cs_st, cur_var, idx)) is not None: return ({faid}, aslot)
    return (ex, aslot) if (ex := _var_slot_exact(cs_sc, cur_var, idx, closed_only)) is not None else None
def _cell_has_writes(var: str, cid: int, scopes: Iterable[_Scope]) -> bool:
    holders = [u for u in scopes if (var, cid) in (*u.cell_bindings, *u.free_bindings)]
    return any((var in ir.stmt_write_vars(s) for u in holders for s in u.stmts))
def _outer_cell_param0(scope: _Scope, var: str, idx: _Idx) -> tuple[_Scope, SlotId] | None:
    if (cid := dict(scope.free_bindings).get(var)) is None: return None
    outers = [u for u in idx[0].values() if (var, cid) in u.cell_bindings]
    if len(outers) != 1 or outers[0].param_sig is None or (not _mod_clean(outers[0].module_qualname, idx)): return None
    pos, cslot = ((*outers[0].param_sig.posonly_params, *outers[0].param_sig.pos_or_kw_params), idx[7]._slot_map.get(SlotDescriptor(SlotKind.CELL, cid, '')))
    return None if pos[:1] != (var,) or cslot is None or _cell_has_writes(var, cid, idx[0].values()) else (outers[0], cslot)
def _callsite_stmt(sc: _Scope | None, site: StmtId) -> ir.IRCallStmt | None:
    st = next((s for s in (sc.stmts if sc is not None else ()) if s.stmt_id == site), None)
    return st if isinstance(st, ir.IRCallStmt) else None
def _is_ext_anchor(d: SlotDescriptor) -> bool: return d.kind is SlotKind.CALL_TARGET_ANCHOR or (d.kind is SlotKind.PRODUCER_ANCHOR and d.owner_id < 0)
def _non_anchor_producers(slot: SlotId, idx: _Idx) -> set[SlotId]: return {p for p in idx[6].incoming_producers(slot) if p != slot and not _is_ext_anchor(idx[7].get_slot(p))}
def _cell_allowed_atoms(scope: _Scope, stmt: ir.IRCallStmt, idx: _Idx, *, closed_only: bool = True) -> set[int] | None:
    if (oc := _outer_cell_param0(scope, stmt.func_var, idx)) is None or not (callers := idx[6].callers_of_scope(oc[0].scope_id)): return None
    allowed, aslots = (set[int](), set[SlotId]())
    for cs_sid, cs_site in callers:
        cs_sc = idx[0].get(cs_sid)
        if cs_sc is None or (cs_st := _callsite_stmt(cs_sc, cs_site)) is None or (pair := _caller_arg0_atoms(cs_sc, cs_st, idx, closed_only=closed_only)) is None: return None
        allowed.update(pair[0]); aslots.add(pair[1])
    return allowed if _non_anchor_producers(oc[1], idx) <= aslots else None
def _cell_wrapper_filter(scope: _Scope, stmt: ir.IRCallStmt, active: list[tuple[AtomId, AtomDescriptor]], idx: _Idx) -> list[tuple[AtomId, AtomDescriptor]]:
    if (allowed := _cell_allowed_atoms(scope, stmt, idx, closed_only=True)) is None: return active
    return [p for p in active if p[1].kind is not AtomKind.FUNCTION or int(p[0]) in allowed] or active
def cell_wrapper_callees(scope: _Scope, stmt: ir.IRCallStmt, idx: _Idx) -> set[str] | None:
    if (allowed := _cell_allowed_atoms(scope, stmt, idx, closed_only=False)) is None: return None
    tsets = [_atom_targets(idx[7].get_atom(AtomId(a)), idx) for a in allowed]
    return None if (not tsets or None in tsets) else {t for s in tsets if s for t in s}
def _effective_pos_params(f_sc: _Scope, idx: _Idx) -> tuple[str, ...]:
    if f_sc.param_sig is None: return ()
    parent = idx[0].get(f_sc.parent_scope_id) if f_sc.parent_scope_id is not None else None
    return (*f_sc.param_sig.posonly_params, *f_sc.param_sig.pos_or_kw_params)[int(parent is not None and parent.kind is ir.ScopeKind.CLASS):]
def _wmap_all(sc: _Scope) -> dict[str, list[ir.IRStmt]]:
    out: dict[str, list[ir.IRStmt]] = {}
    for s in sc.stmts:
        for w in ir.stmt_write_vars(s): out.setdefault(w, []).append(s)
    return out
def _unwrap_copy_var(var: str, wm: Mapping[str, list[ir.IRStmt]]) -> str:
    while len(ws := wm.get(var, ())) == 1 and isinstance(ws[0], ir.IRCopyVar) and (not ws[0].may_read_unbound): var = ws[0].source
    return var
def _min_req_pos(d_sc: _Scope) -> int:
    if (s := d_sc.param_sig) is None: return 0
    defs = dict(s.default_init_vars)
    return sum((1 for p in (*s.posonly_params, *s.pos_or_kw_params) if p not in defs))
def _inner_fdef_map(f_sc: _Scope, wm: Mapping[str, list[ir.IRStmt]], idx: _Idx) -> dict[str, tuple[int, _Scope]]:
    out: dict[str, tuple[int, _Scope]] = {}
    for s in f_sc.stmts:
        if isinstance(s, ir.IRFuncDef) and (not s.decorator_vars) and (len(wm.get(s.target_var, ())) == 1) and ((csc := idx[0].get(s.child_scope_id)) is not None):
            if (aid := (idx[7]._atom_map.get(AtomDescriptor(AtomKind.FUNCTION, csc.qualname)) or idx[5].resolve_qualname(csc.qualname))) is not None: out[s.target_var] = (int(aid), csc)
    return out
def _ret_leaf_stmts(var: str | None, wm: Mapping[str, list[ir.IRStmt]]) -> list[ir.IRStmt] | None:
    if not var: return None
    pend, seen, out = ([var], set[str](), list[ir.IRStmt]())
    while pend:
        if (cur := pend.pop()) in seen: continue
        seen.add(cur)
        if not (ws := wm.get(cur)): return None
        for st in ws:
            if isinstance(st, ir.IRCopyVar) and st.may_read_unbound: return None
            pend.append(st.source) if isinstance(st, ir.IRCopyVar) else out.append(st)
    return out
def _default_is_none(f_sc: _Scope, p0: str, idx: _Idx) -> bool:
    dvar, p_sc = (dict(f_sc.param_sig.default_init_vars).get(p0) if f_sc.param_sig is not None else None, idx[3].get(f_sc.scope_id))
    return dvar is not None and p_sc is not None and any((isinstance(s, ir.IRAssignConst) and s.target == dvar and (s.lit_val is None) for s in p_sc[0].stmts))
def _dead_zero_arg_direct(f_sc: _Scope, avar: str, wm: Mapping[str, list[ir.IRStmt]], idx: _Idx) -> bool:
    avar, vname = (_unwrap_copy_var(avar, wm), f_sc.param_sig.vararg_name if f_sc.param_sig else None)
    if len(ws := wm.get(avar, ())) == 1 and isinstance(ws[0], ir.IRLoadSubscr): return vname == ws[0].base_var and vname not in wm
    pos = _effective_pos_params(f_sc, idx)
    if avar in wm or not pos or avar != pos[0] or (not _default_is_none(f_sc, pos[0], idx)): return False
    return any((isinstance(s, ir.IRJumpCond) and pos[0] in (s.cond_var, *s.pred_operands) for s in f_sc.stmts))
def _dead_direct_branch(f_sc: _Scope, st: ir.IRCallStmt, d_sc: _Scope, n_pos: int, has_g: bool, wm: Mapping[str, list[ir.IRStmt]], idx: _Idx) -> bool:
    if st.kw_args: return False
    vname = f_sc.param_sig.vararg_name if f_sc.param_sig else None
    if vname is not None and st.pos_args == ((vname, True),): return vname not in wm and (not _effective_pos_params(f_sc, idx)) and (_min_req_pos(d_sc) > n_pos)
    if len(st.pos_args) != 1 or st.pos_args[0][1]: return False
    return has_g or (n_pos == 0 and _dead_zero_arg_direct(f_sc, st.pos_args[0][0], wm, idx))
def _dual_dec_header_ok(f_sc: _Scope, empty_pos: bool, idx: _Idx, depth: int) -> bool:
    if depth > 2 or f_sc.param_sig is None or (not _mod_clean(f_sc.module_qualname, idx)) or ((not empty_pos) and 'callable' in f_sc.local_vars): return False
    pos = _effective_pos_params(f_sc, idx)
    return not (empty_pos and pos and (dict(f_sc.param_sig.default_init_vars).get(pos[0]) is None))
def _delegated_zero_arg_fns(st: ir.IRCallStmt, idx: _Idx) -> list[_Scope] | None: return None if st.pos_args or any((k is None for k, _ in st.kw_args)) else _closed_call_fns(st.stmt_id, idx)
def _dual_leaf_inners(f_sc: _Scope, st: ir.IRStmt, fdefs: Mapping[str, tuple[int, _Scope]], n_pos: int, has_g: bool, wm: Mapping[str, list[ir.IRStmt]], idx: _Idx, depth: int) -> set[int] | None:
    if isinstance(st, ir.IRFuncDef) and st.target_var in fdefs: return {fdefs[st.target_var][0]}
    if not isinstance(st, ir.IRCallStmt): return None
    if st.func_var in fdefs and _dead_direct_branch(f_sc, st, fdefs[st.func_var][1], n_pos, has_g, wm, idx): return set()
    if not (scs := _delegated_zero_arg_fns(st, idx)): return None
    subs = [_dual_factory_inners(c, 0, idx, depth + 1) for c in scs]
    return None if None in subs else set[int]().union(*(s for s in subs if s is not None))
def _collect_ret_leaves(rets: Sequence[ir.IRReturnStmt], wm: Mapping[str, list[ir.IRStmt]]) -> list[ir.IRStmt] | None:
    if not rets: return None
    out: list[ir.IRStmt] = []
    for r in rets:
        if not (lf := _ret_leaf_stmts(r.value_var, wm)): return None
        out.extend(lf)
    return out
def _dual_factory_inners(f_sc: _Scope, n_pos: int, idx: _Idx, depth: int=0) -> set[int] | None:
    wm = _wmap_all(f_sc)
    if not _dual_dec_header_ok(f_sc, n_pos == 0, idx, depth) or not (fdefs := _inner_fdef_map(f_sc, wm, idx)): return None
    if not (leaves := _collect_ret_leaves([s for s in f_sc.stmts if isinstance(s, ir.IRReturnStmt)], wm)): return None
    has_g, acc = (any((isinstance(s, ir.IRCallStmt) and s.func_var == 'callable' for s in f_sc.stmts)), set[int]())
    for st in leaves:
        if (part := _dual_leaf_inners(f_sc, st, fdefs, n_pos, has_g, wm, idx, depth)) is None: return None
        acc.update(part)
    return acc or None
def _kw_conflicts_pos0(ws: ir.IRCallStmt, pos: tuple[str, ...]) -> bool: return any((k is None or (bool(pos) and k == pos[0]) for k, _ in ws.kw_args))
def _noncallable_pos0(scope: _Scope, ws: ir.IRCallStmt, f_sc: _Scope, idx: _Idx) -> bool:
    if _kw_conflicts_pos0(ws, _effective_pos_params(f_sc, idx)): return False
    if not ws.pos_args: return True
    if any((sp for _, sp in ws.pos_args)): return False
    sl = idx[7]._slot_map.get(lexical_slot_desc(scope, idx[2].get(scope.module_qualname, scope.scope_id), ws.pos_args[0][0]))
    av = idx[6].get_slot_val(sl) if sl is not None else _Val.bottom()
    return bool(av.v_exact) and av.is_closed_exact() and all((idx[7].get_atom(AtomId(a)).kind in _NONCALLABLE_PRIM for a in av.v_exact))
def _single_call_writer(scope: _Scope, var: str, wm: Mapping[str, list[ir.IRStmt]]) -> ir.IRCallStmt | None:
    ws = () if _is_nonlocal_var(scope, var) else wm.get(_unwrap_copy_var(var, wm), ())
    return ws[0] if len(ws) == 1 and isinstance(ws[0], ir.IRCallStmt) and (not any((sp for _, sp in ws[0].pos_args))) else None
def _factory_target_atoms(scope: _Scope, stmt: ir.IRCallStmt, idx: _Idx) -> set[int] | None:
    if (ws := _single_call_writer(scope, stmt.func_var, _wmap_all(scope))) is None: return None
    if not (scs := _closed_call_fns(ws.stmt_id, idx)) or not all((_noncallable_pos0(scope, ws, f, idx) for f in scs)): return None
    parts = [_dual_factory_inners(f, len(ws.pos_args), idx) for f in scs]
    return None if None in parts else set[int]().union(*(s for s in parts if s is not None))
def _has_alloc_witness(desc: AtomDescriptor, allocs: ImmutableMap[StmtId, _Val], idx: _Idx) -> bool:
    if (rid := desc.receiver_atom) is None or not 0 <= rid < idx[7].atom_count(): return False
    recv = idx[7].get_atom(rid)
    aval = allocs.get(recv.alloc_stmt_id) if recv.kind is AtomKind.INSTANCE and recv.alloc_stmt_id is not None else None
    owner, member = (idx[1].get(str(recv.class_qualname)), idx[1].get(desc.qualname))
    return aval is not None and owner is not None and (member is not None) and (member.parent_scope_id == owner.scope_id) and aval.is_closed_exact() and aval.v_exact.contains(rid)
def _already_projected(local: _Val | None, closed: _Val, coarse: _Val, allocs: ImmutableMap[StmtId, _Val], idx: _Idx) -> bool:
    if local is None or local != closed: return False
    lkinds, ckinds = ({idx[7].get_atom(AtomId(a)).kind for a in local.v_exact}, {idx[7].get_atom(AtomId(a)).kind for a in coarse.all_known_atoms()})
    if coarse.is_closed_exact() and lkinds == {AtomKind.FUNCTION} and (ckinds == {AtomKind.FUNCTION}): return True
    if AtomKind.BOUND_METHOD not in lkinds or not lkinds | ckinds <= {AtomKind.FUNCTION, AtomKind.BOUND_METHOD}: return False
    return all((_has_alloc_witness(idx[7].get_atom(AtomId(a)), allocs, idx) for a in local.v_exact if idx[7].get_atom(AtomId(a)).kind is AtomKind.BOUND_METHOD))
def _is_closed_subscr_func(scope: _Scope, var: str, idx: _Idx) -> bool:
    if _is_nonlocal_var(scope, var): return False
    wm = _wmap_all(scope)
    ws = wm.get(_unwrap_copy_var(var, wm), ())
    if len(ws) != 1 or not isinstance((ld := ws[0]), ir.IRLoadSubscr): return False
    bw = wm.get(ld.base_var, ())
    if len(bw) != 1 or not isinstance(bw[0], ir.IRAllocObj) or _is_nonlocal_var(scope, ld.base_var): return False
    if any((isinstance(s, (ir.IRStoreSubscr, ir.IRLoadAttr)) and s.base_var == ld.base_var for s in scope.stmts)): return False
    bslot = idx[7]._slot_map.get(lexical_slot_desc(scope, idx[2].get(scope.module_qualname, scope.scope_id), ld.base_var))
    return bslot is not None and bool((bv := idx[6].get_slot_val(bslot)).v_exact) and bv.is_closed_exact()
def _coarse_ok(scope: _Scope, stmt: ir.IRCallStmt, coarse: _Val, local: _Val | None, fatoms: set[int] | None, idx: _Idx) -> bool:
    if coarse.relies_on_heuristic(): return False
    if coarse.is_closed_exact() or _is_closed_subset(local, coarse): return True
    pks = {idx[7].get_port(PortId(p)).kind for p in coarse.omega_open}
    if pks <= {OpenPortKind.OPEN_CONTAINER_LOOKUP} or (bool(fatoms) and pks <= _DEC_PORTS): return True
    return pks <= _SUBSCR_PORTS and _is_closed_subscr_func(scope, stmt.func_var, idx)
def _coarse_call_cands(scope: _Scope, stmt: ir.IRCallStmt, coarse: _Val, local: _Val | None, fatoms: set[int] | None, idx: _Idx) -> tuple[list[tuple[AtomId, AtomDescriptor]], frozenset[str]] | None:
    if not _coarse_ok(scope, stmt, coarse, local, fatoms, idx) or len(coarse.v_exact) < 2: return None
    cdescs = [(AtomId(a), idx[7].get_atom(AtomId(a))) for a in coarse.v_exact]
    raw_sets = [_atom_targets(d, idx) for _, d in cdescs]
    if None in raw_sets or not any(raw_sets): return None
    return ([(a, d) for (a, d), s in zip(cdescs, raw_sets) if s], frozenset[str]().union(*(s for s in raw_sets if s)))
def _is_closed_subset(local: _Val | None, coarse: _Val) -> bool: return local is not None and bool(local.v_exact) and local.is_closed_exact() and local.v_exact.issubset(coarse.v_exact) and (len(local.v_exact) < len(coarse.v_exact))
def _witness_filter_cands(active: list[tuple[AtomId, AtomDescriptor]], allocs: ImmutableMap[StmtId, _Val], idx: _Idx) -> list[tuple[AtomId, AtomDescriptor]]:
    return active if not any((d.kind is AtomKind.BOUND_METHOD and _has_alloc_witness(d, allocs, idx) for _, d in active)) else [p for p in active if p[1].kind is not AtomKind.BOUND_METHOD or _has_alloc_witness(p[1], allocs, idx)]
def _apply_fatoms(active: list[tuple[AtomId, AtomDescriptor]], fatoms: set[int] | None) -> list[tuple[AtomId, AtomDescriptor]]: return ([p for p in active if int(p[0]) in fatoms] or active) if fatoms else active
def _narrow_active_cands(scope: _Scope, stmt: ir.IRCallStmt, active: list[tuple[AtomId, AtomDescriptor]], coarse: _Val, local: _Val | None, fatoms: set[int] | None, allocs: ImmutableMap[StmtId, _Val], idx: _Idx) -> tuple[list[tuple[AtomId, AtomDescriptor]], bool]:
    active, csub = (_cell_wrapper_filter(scope, stmt, _apply_fatoms(active, fatoms), idx), _is_closed_subset(local, coarse))
    return ([p for p in active if local.v_exact.contains(p[0])] or active, True) if csub and local is not None else (_witness_filter_cands(active, allocs, idx), False)
def _filter_call_cands(scope: _Scope, stmt: ir.IRCallStmt, active: list[tuple[AtomId, AtomDescriptor]], coarse: _Val, local: _Val | None, flags: tuple[bool, bool, bool], fatoms: set[int] | None, allocs: ImmutableMap[StmtId, _Val], idx: _Idx) -> list[tuple[AtomId, AtomDescriptor]] | None:
    active, csub = _narrow_active_cands(scope, stmt, active, coarse, local, fatoms, allocs, idx)
    fqs = {d.qualname for _, d in active if d.kind is AtomKind.FUNCTION}
    return [p for p in active if _pep570_ok(stmt, p[1], flags[0], flags[1], flags[2], fqs, idx)] or (active if csub else None)
def _narrow_sealed_call(scope: _Scope, stmt: ir.IRCallStmt, anchor: SlotId, coarse: _Val, local: _Val | None, flags: tuple[bool, bool, bool], allocs: ImmutableMap[StmtId, _Val], epoch: int, idx: _Idx) -> ModeACallOverlay | None:
    fatoms = _factory_target_atoms(scope, stmt, idx) if len(coarse.v_exact) >= 2 else None
    if (init := _coarse_call_cands(scope, stmt, coarse, local, fatoms, idx)) is None or (kept := _filter_call_cands(scope, stmt, init[0], coarse, local, flags, fatoms, allocs, idx)) is None: return None
    selected = frozenset[str]().union(*(_atom_targets(d, idx) or () for _, d in kept))
    excluded = init[1] - selected
    if not selected or (not excluded and len(kept) >= len(coarse.v_exact)): return None
    closed_local = _Val(v_exact=bitset_from_ints((a for a, _ in kept)))
    return None if _already_projected(local, closed_local, coarse, allocs, idx) else ModeACallOverlay(anchor, scope.scope_id, coarse, closed_local, epoch, selected, excluded)
def _has_super_atom(scope: _Scope, var: str, idx: _Idx) -> bool:
    slot = idx[7]._slot_map.get(lexical_slot_desc(scope, idx[2].get(scope.module_qualname, scope.scope_id), var))
    return slot is not None and any((idx[7].get_atom(AtomId(a)).qualname.startswith('$super:') for a in idx[6].get_slot_val(slot).v_exact))
def _is_type_probe_edge(e: object, exit_blk: object) -> bool:
    ns = getattr(e, 'caught_exc_names', ())
    return getattr(e, 'channel').value == 'Exc' and getattr(e, 'dst') != exit_blk and (not ns or any((n.endswith(('TypeError', 'Exception')) for n in ns)))
def _cfg_probe_stmts(scope: _Scope, idx: _Idx) -> set[StmtId]:
    g = idx[5].get_cfg(scope.scope_id)
    return {st for b in g.blocks if any((_is_type_probe_edge(e, g.uncaught_exc_exit_block) for e in g.succs(b.block_id))) for st in b.stmts}
def _is_partial_var(scope: _Scope, var: str, lmap: Mapping[str, tuple[str, str]], wm: Mapping[str, list[ir.IRStmt]], idx: _Idx) -> bool:
    fslot = idx[7]._slot_map.get(lexical_slot_desc(scope, idx[2].get(scope.module_qualname, scope.scope_id), var))
    if fslot is not None and any((idx[7].get_atom(AtomId(a)).kind is AtomKind.PARTIAL_CALLABLE for a in idx[6].get_slot_val(fslot).all_known_atoms())): return True
    if (ws := _single_call_writer(scope, var, wm)) is None: return False
    if ws.func_var == 'partial' or ((lp := lmap.get(ws.func_var)) is not None and lp[1] == 'partial'): return True
    anc = idx[7]._slot_map.get(make_call_target_slot_desc(ws.stmt_id))
    return anc is not None and any((idx[7].get_atom(AtomId(a)).qualname.endswith('.partial') for a in idx[6].get_slot_val(anc).all_known_atoms()))
def _scope_skip_arity(scope: _Scope, lmap: Mapping[str, tuple[str, str]], idx: _Idx) -> set[StmtId]:
    arities, sites, skip, wm = (dict[tuple[str, str], set[tuple[int, bool, frozenset[str | None]]]](), dict[tuple[str, str], list[StmtId]](), _cfg_probe_stmts(scope, idx), _wmap_all(scope))
    for s in scope.stmts:
        if isinstance(s, ir.IRCallStmt) and _is_partial_var(scope, s.func_var, lmap, wm, idx): skip.add(s.stmt_id)
        if isinstance(s, ir.IRCallStmt) and (key := lmap.get(s.func_var)) is not None:
            arities.setdefault(key, set()).add((len(s.pos_args), any((sp for _, sp in s.pos_args)), frozenset((k for k, _ in s.kw_args))))
            sites.setdefault(key, []).append(s.stmt_id)
    return skip | {sid for key, sids in sites.items() if len(arities[key]) > 1 for sid in sids}
def scope_skip_pep570(scope: _Scope, loads: dict[str, ir.IRLoadAttr], idx: _Idx) -> set[StmtId]:
    for s in scope.stmts:
        if isinstance(s, ir.IRCopyVar) and s.source in loads and (s.target not in loads): loads[s.target] = loads[s.source]
    return _scope_skip_arity(scope, {v: (ld.base_var, ld.attr_name) for v, ld in loads.items()}, idx)
def _scope_load_vars(scope: _Scope, idx: _Idx) -> tuple[set[str], set[str], set[StmtId]]:
    lmap = {s.target: (s.base_var, s.attr_name) for s in scope.stmts if isinstance(s, ir.IRLoadAttr)}
    sup = {s.target for s in scope.stmts if isinstance(s, ir.IRLoadAttr) and _has_super_atom(scope, s.base_var, idx)}
    for s in scope.stmts:
        if isinstance(s, ir.IRCopyVar) and s.source in lmap and (s.target not in lmap): lmap[s.target] = lmap[s.source]
        if isinstance(s, ir.IRCopyVar) and s.source in sup: sup.add(s.target)
    return (set(lmap), sup, _scope_skip_arity(scope, lmap, idx))
def publish_sealed_overlays(units: Sequence[_Scope], symbols: SymbolIndexView, view: PointsToGraphView, intern: SessionInternTable, tamper: TamperIndexView, contextual: frozenset[StmtId], allocs: ImmutableMap[StmtId, _Val], epoch: int, targets: ImmutableMap[StmtId, _Val], overlays: dict[StmtId, ModeACallOverlay]) -> ImmutableMap[StmtId, _Val]:
    """Synthesize sound Mode-A call overlays for sealed callsites."""
    idx = _build_sig_index(units, symbols, view, intern, tamper)
    for sc in units:
        if _is_module_unsealed(tamper, sc.module_qualname): continue
        loads, sup, skip = _scope_load_vars(sc, idx)
        for st in sc.stmts:
            if isinstance(st, ir.IRCallStmt) and (not st.func_var.startswith('$opaque_')) and (st.stmt_id not in contextual) and (st.stmt_id not in overlays):
                anc = intern._slot_map.get(make_call_target_slot_desc(st.stmt_id))
                flags = (st.func_var in loads, st.func_var in sup, st.stmt_id in skip)
                rec = None if anc is None else _narrow_sealed_call(sc, st, anc, view.get_slot_val(anc), targets.get(st.stmt_id), flags, allocs, epoch, idx)
                if rec is not None: overlays[st.stmt_id] = rec; targets = targets.put(st.stmt_id, rec.local)
    return targets
