"""Statement transfer and class/function/subscript execution for closed-entry overlays."""

from __future__ import annotations

from collections.abc import Sequence

from pythonstan.graph.cfg_model import BlockId, ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.backfill.closed_entry_attr import (
    merge_opaque_dicts, read_attr_val, read_cls_getitem, resolve_global_or_builtin, slice_seq_items, write_attr_val,
)
from pythonstan.tcb_core.backfill.closed_entry_ops import (
    ScopeFrame,
    enter_cm_value,
    exec_op_stmt,
)
from pythonstan.tcb_core.backfill.closed_entry_state import (
    AItem,
    AVal,
    OverlayRuntime,
    compute_mro,
    is_subclass_id,
    lookup_mro_attr,
    read_dict_subscr,
    single_str,
    unwrap_const,
    write_dict_subscr,
)
from pythonstan.tcb_core.backfill.closed_entry_stdlib import (
    expand_call_args,
    unpack_seq_items,
)
def read_frame_var(fr: ScopeFrame, name: str) -> AVal:
    if name in fr.cells:
        cval = fr.rt.read_slot(("cell", fr.cells[name]), "val", 0)
        if cval.items or cval.is_open:
            return cval
    sc = fr.scope
    if sc.kind is ir.ScopeKind.MODULE or name in sc.global_vars:
        return resolve_global_or_builtin(fr.rt, sc, name, fr.init_mod)
    if sc.kind is ir.ScopeKind.CLASS:
        own = fr.rt.read_slot(sc.scope_id, "attr", name)
        return own if own.items else resolve_global_or_builtin(fr.rt, sc, name, fr.init_mod)
    return fr.locals_map[name] if name in fr.locals_map else resolve_global_or_builtin(fr.rt, sc, name, fr.init_mod)
def write_frame_var(fr: ScopeFrame, name: str, val: AVal) -> None:
    if name in fr.cells:
        fr.rt.write_slot(("cell", fr.cells[name]), "val", 0, val)
    sc = fr.scope
    if sc.kind is ir.ScopeKind.MODULE or name in sc.global_vars:
        mod = fr.rt.modules_by_qual.get(sc.module_qualname)
        if mod is not None:
            fr.rt.write_slot(mod.scope_id, "attr", name, val)
        return
    if sc.kind is ir.ScopeKind.CLASS:
        fr.rt.write_slot(sc.scope_id, "attr", name, val)
        return
    fr.locals_map[name] = val
def _eval_alloc(fr: ScopeFrame, stmt: ir.IRAllocObj) -> AVal:
    rt = fr.rt
    if stmt.alloc_kind == "slice":
        pts = [unwrap_const(next(iter(read_frame_var(fr, v).items)))[1] if len(read_frame_var(fr, v).items) == 1 else None for v in stmt.elem_vars]
        return AVal.exact(("slice", *(pts + [None, None, None])[:3]))
    if stmt.alloc_kind == "dict":
        did = rt.alloc_id(True)
        rt.dict_keys_order[did] = []
        for kv, vv in zip(stmt.key_vars, stmt.elem_vars, strict=False):
            write_dict_subscr(rt, did, read_frame_var(fr, kv), read_frame_var(fr, vv))
        res = AVal.exact(("dict", did))
    else:
        sid = rt.alloc_id(True)
        rt.seq_elems[sid] = [read_frame_var(fr, v) for v in stmt.elem_vars]
        rt.seq_mutable[sid] = stmt.alloc_kind in ("list", "set")
        res = AVal.exact(("seq", sid))
    rt.record_val(stmt.stmt_id, res)
    return res
def _load_inst_subscr(fr: ScopeFrame, iid: int, idx: AVal, site: StmtId) -> AVal:
    out = AVal.bottom()
    for cid in tuple(fr.rt.inst_cls.get(iid, ())):
        _, gi = lookup_mro_attr(fr.rt, cid, "__getitem__")
        if gi.items:
            for git in gi.items:
                out = out.join(fr.inv_cb(site, git, [AVal.exact(("inst", iid)), idx], {}))
        elif is_subclass_id(fr.rt, cid, "builtins.dict"):
            got = read_dict_subscr(fr.rt, iid, idx)
            if got.items:
                out = out.join(got)
            else:
                for mit in lookup_mro_attr(fr.rt, cid, "__missing__")[1].items:
                    out = out.join(fr.inv_cb(site, mit, [AVal.exact(("inst", iid)), idx], {}))
    return out
def _read_seq_subscr(rt: OverlayRuntime, sid: int, idx: AVal) -> AVal:
    elems = rt.seq_elems.get(sid, [])
    out = AVal.bottom()
    for iit in idx.items:
        if iit[0] == "slice":
            out = out.join(slice_seq_items(rt, elems, iit))
        elif iit[0] == "const" and isinstance(iit[1], int) and -len(elems) <= iit[1] < len(elems):
            out = out.join(elems[iit[1]])
    return out
def _slice_str(s: str, idx: AVal) -> AVal:
    out = AVal.bottom()
    for iit in idx.items:
        if iit[0] == "slice":
            out = out.join(AVal.const(s[slice(iit[1], iit[2], iit[3])]))  # type: ignore[arg-type]
        elif iit[0] == "const" and isinstance(iit[1], int) and -len(s) <= iit[1] < len(s):
            out = out.join(AVal.const(s[iit[1]]))
    return out

def _load_subscr_item(fr: ScopeFrame, site: StmtId, bit: AItem, idx: AVal) -> AVal:
    tag = bit[0]
    if tag == "const" and isinstance(bit[1], str):
        return _slice_str(bit[1], idx)
    if tag == "dict":
        got = read_dict_subscr(fr.rt, int(bit[1]), idx)  # type: ignore[arg-type]
        if not got.items and idx.is_closed():
            fr.active_exc = AVal.exact(("stdlib_cls", "builtins.KeyError"))
        return got
    if tag in ("seq", "zip_seq"):
        return _read_seq_subscr(fr.rt, int(bit[1]), idx)  # type: ignore[arg-type]
    if tag == "vars_proxy":
        k = single_str(idx)
        return read_attr_val(fr.rt, site, AVal.exact(bit[1]), k, True, fr.inv_cb, fr.init_mod) if k is not None else AVal.top()  # type: ignore[arg-type]
    if tag == "cls":
        return read_cls_getitem(fr.rt, site, bit[1], idx, fr.inv_cb)
    return _load_inst_subscr(fr, int(bit[1]), idx, site) if tag == "inst" else AVal.bottom()  # type: ignore[arg-type]
def _eval_load_subscr(fr: ScopeFrame, stmt: ir.IRLoadSubscr) -> AVal:
    base, idx = read_frame_var(fr, stmt.base_var), read_frame_var(fr, stmt.index_var)
    out = AVal.bottom()
    for bit in base.items:
        out = out.join(_load_subscr_item(fr, stmt.stmt_id, bit, idx))
    fr.rt.record_val(stmt.stmt_id, out)
    return out
def _eval_store_subscr(fr: ScopeFrame, stmt: ir.IRStoreSubscr) -> None:
    base, idx, val = read_frame_var(fr, stmt.base_var), read_frame_var(fr, stmt.index_var), read_frame_var(fr, stmt.value_var)
    for bit in base.items:
        tag = bit[0]
        if tag == "dict":
            write_dict_subscr(fr.rt, int(bit[1]), idx, val)  # type: ignore[arg-type]
        elif tag == "vars_proxy" and (k := single_str(idx)) is not None:
            write_attr_val(fr.rt, stmt.stmt_id, AVal.exact(bit[1]), k, val, True, fr.inv_cb)  # type: ignore[arg-type]
        elif tag == "inst":
            _store_inst_subscr(fr, stmt.stmt_id, bit, idx, val)
def _store_inst_subscr(fr: ScopeFrame, site: StmtId, bit: AItem, idx: AVal, val: AVal) -> None:
    iid = int(bit[1])  # type: ignore[arg-type]
    for cid in tuple(fr.rt.inst_cls.get(iid, ())):
        _, si = lookup_mro_attr(fr.rt, cid, "__setitem__")
        if si.items:
            for sit in si.items:
                fr.inv_cb(site, sit, [AVal.exact(bit), idx, val], {})
        elif is_subclass_id(fr.rt, cid, "builtins.dict"):
            write_dict_subscr(fr.rt, iid, idx, val)
def _eval_import(fr: ScopeFrame, stmt: ir.IRImportStmt) -> AVal:
    mname = stmt.module_qualname
    if stmt.imported_symbol is None:
        if mname in fr.rt.modules_by_qual:
            fr.init_mod(mname)
        return AVal.exact(("mod", mname))
    full_sub = f"{mname}.{stmt.imported_symbol}"
    if full_sub in fr.rt.modules_by_qual:
        fr.init_mod(full_sub)
        return AVal.exact(("mod", full_sub))
    return read_attr_val(fr.rt, stmt.stmt_id, AVal.exact(("mod", mname)), stmt.imported_symbol, False, fr.inv_cb, fr.init_mod)
def _resolve_cls_bases(fr: ScopeFrame, base_vars: Sequence[str]) -> list[object]:
    out: list[object] = []
    for bv in base_vars:
        for bit in read_frame_var(fr, bv).items:
            if bit[0] in ("cls", "stdlib_cls"):
                out.append(bit[1])
            elif bit[0] == "stdlib" and str(bit[1]).startswith("builtins."):
                out.append(bit[1])
    return out
def _snapshot_class_ns_dict(rt: OverlayRuntime, cid: ScopeId) -> int:
    did = rt.alloc_id(True)
    rt.dict_keys_order[did] = []
    for st in rt.scopes_by_id[cid].stmts:
        for w in ir.stmt_write_vars(st):
            val = rt.read_slot(cid, "attr", w) if w.isidentifier() else AVal.bottom()
            if val.items:
                write_dict_subscr(rt, did, AVal.const(w), val)
    return did
def _invoke_meta_hooks(fr: ScopeFrame, stmt: ir.IRClassDef, cid: ScopeId, bases: Sequence[object], meta_cid: int, cls_kws: dict[str, AVal]) -> AVal:
    rt, cls_val = fr.rt, AVal.exact(("cls", cid))
    ndid, btid = _snapshot_class_ns_dict(rt, cid), rt.alloc_id(True)
    rt.seq_elems[btid] = [AVal.exact(("cls", b)) for b in bases if not isinstance(b, str)]
    margs = [AVal.const(stmt.target_var), AVal.exact(("seq", btid)), AVal.exact(("dict", ndid))]
    rt.active_meta_target = cid
    own_n, mn_val = lookup_mro_attr(rt, meta_cid, "__new__")
    if own_n != "builtins.object":
        for mnit in mn_val.items:
            cls_val = fr.inv_cb(stmt.stmt_id, mnit, [AVal.exact(("cls", meta_cid)), *margs], cls_kws)
    own_i, mi_val = lookup_mro_attr(rt, meta_cid, "__init__")
    if own_i != "builtins.object":
        for miit in mi_val.items:
            fr.inv_cb(stmt.stmt_id, miit, [cls_val, *margs], cls_kws)
    return cls_val
def _run_metaclass_or_init_sub(
    fr: ScopeFrame, stmt: ir.IRClassDef, cid: ScopeId, bases: Sequence[object],
    meta_cid: object | None, cls_kws: dict[str, AVal],
) -> AVal:
    rt, cls_val = fr.rt, AVal.exact(("cls", cid))
    if isinstance(meta_cid, int):
        return _invoke_meta_hooks(fr, stmt, cid, bases, meta_cid, cls_kws)
    for b in compute_mro(rt, cid)[1:]:
        hooks = rt.read_slot(b, "attr", "__init_subclass__") if not isinstance(b, str) else AVal.bottom()
        if hooks.items:
            for hit in hooks.items:
                fn_it = hit[1] if hit[0] in ("classmethod", "staticmethod") else hit
                fr.inv_cb(stmt.stmt_id, fn_it, [cls_val], cls_kws)  # type: ignore[arg-type]
            break
    return cls_val
def _notify_set_name(fr: ScopeFrame, site: StmtId, cid: ScopeId) -> None:
    for st in fr.rt.scopes_by_id[cid].stmts:
        for w in ir.stmt_write_vars(st):
            for it in fr.rt.read_slot(cid, "attr", w).items:
                if it[0] == "inst":
                    for dcid in fr.rt.inst_cls.get(int(it[1]), ()):  # type: ignore[arg-type]
                        for sn in lookup_mro_attr(fr.rt, dcid, "__set_name__")[1].items:
                            fr.inv_cb(site, sn, [AVal.exact(it), AVal.exact(("cls", cid)), AVal.const(w)], {})
def _eval_class_def(fr: ScopeFrame, stmt: ir.IRClassDef) -> None:
    rt, cid = fr.rt, stmt.child_scope_id
    bases = _resolve_cls_bases(fr, stmt.base_vars)
    rt.cls_bases[cid] = tuple(bases)
    meta_cid: object | None = None
    if (mvar := stmt.metaclass_var or dict(stmt.keyword_vars).get("metaclass")) is not None:
        meta_cid = next((m[1] for m in read_frame_var(fr, mvar).items if m[0] == "cls"), None)
    if meta_cid is None:
        meta_cid = next((rt.cls_meta[b] for b in bases if rt.cls_meta.get(b) is not None), None)
    rt.cls_meta[cid] = meta_cid
    cls_kws = {k: read_frame_var(fr, v) for k, v in stmt.keyword_vars if k != "metaclass"}
    fr.run_cfg(rt, rt.scopes_by_id[cid], {}, fr.init_mod, fr.loop_gate)
    _notify_set_name(fr, stmt.stmt_id, cid)
    write_frame_var(fr, stmt.target_var, _run_metaclass_or_init_sub(fr, stmt, cid, bases, meta_cid, cls_kws))
def _eval_delete_call(fr: ScopeFrame, stmt: ir.IRCallStmt) -> None:
    if stmt.subscript_delete is None:
        return
    recv = read_frame_var(fr, stmt.subscript_delete.receiver_var)
    idx = read_frame_var(fr, stmt.subscript_delete.index_var)
    for rit in recv.items:
        if rit[0] == "dict" and fr.rt.can_strong_write(int(rit[1]), len(idx.items) == 1):  # type: ignore[arg-type]
            ok, kv = unwrap_const(next(iter(idx.items)))
            if ok:
                did = int(rit[1])  # type: ignore[arg-type]
                fr.rt.heap.pop((did, "dkey", kv), None)
                if kv in fr.rt.dict_keys_order.get(did, []):
                    fr.rt.dict_keys_order[did].remove(kv)
        elif rit[0] == "inst":
            for cid in tuple(fr.rt.inst_cls.get(int(rit[1]), ())):  # type: ignore[arg-type]
                for dit in lookup_mro_attr(fr.rt, cid, "__delitem__")[1].items:
                    fr.inv_cb(stmt.stmt_id, dit, [AVal.exact(rit), idx], {})
def _find_comp_body(fr: ScopeFrame, stmt: ir.IRCallStmt) -> tuple[list[ir.IRStmt], str | None]:
    body: list[ir.IRStmt] = []
    for s in fr.scope.stmts:
        if s.span.start_line == stmt.span.start_line and s.stmt_id < stmt.stmt_id and s.span.start_col >= stmt.span.start_col:
            body.append(s)
    written = {w for s in body for w in ir.stmt_write_vars(s)}
    loop_var: str | None = None
    for s in body:
        for r in ir.stmt_read_vars(s):
            if r not in written and r not in fr.locals_map:
                loop_var = r
                break
    return body, loop_var
def _eval_dict_comp(fr: ScopeFrame, stmt: ir.IRCallStmt) -> AVal:
    if len(stmt.pos_args) != 3 or not fr.loop_gate(fr.rt, fr.scope, BlockId(-stmt.stmt_id), fr.locals_map):
        return AVal.top()
    seq = unpack_seq_items(fr.rt, read_frame_var(fr, stmt.pos_args[0][0]))
    if seq is None:
        return AVal.top()
    body, loop_var = _find_comp_body(fr, stmt)
    did = fr.rt.alloc_id(True)
    fr.rt.dict_keys_order[did] = []
    for elem in seq:
        if loop_var is not None:
            fr.locals_map[loop_var] = elem
        for bs in body:
            exec_nonjump_stmt(fr, bs)
        write_dict_subscr(fr.rt, did, read_frame_var(fr, stmt.pos_args[1][0]), read_frame_var(fr, stmt.pos_args[2][0]))
    return AVal.exact(("dict", did))
def _eval_joined_str(fr: ScopeFrame, stmt: ir.IRCallStmt) -> AVal:
    buf: list[str] = []
    for a, _ in stmt.pos_args:
        s = single_str(read_frame_var(fr, a))
        if s is None:
            return AVal.top()
        buf.append(s)
    return AVal.const("".join(buf))
def _eval_fmt_val(fr: ScopeFrame, stmt: ir.IRCallStmt) -> AVal:
    v = read_frame_var(fr, stmt.pos_args[0][0]) if stmt.pos_args else AVal.top()
    if len(v.items) != 1 or v.is_open:
        return AVal.top()
    ok, cv = unwrap_const(next(iter(v.items)))
    return AVal.const(str(cv)) if ok else AVal.top()
def _eval_opaque_str_or_dict(fr: ScopeFrame, stmt: ir.IRCallStmt, fn: str) -> AVal | None:
    if fn == "$opaque_Dict":
        return merge_opaque_dicts(fr.rt, [read_frame_var(fr, a) for a, _ in stmt.pos_args])
    if fn == "$opaque_FormattedValue":
        return _eval_fmt_val(fr, stmt)
    return _eval_joined_str(fr, stmt) if fn == "$opaque_JoinedStr" else None
def _eval_opaque_call(fr: ScopeFrame, stmt: ir.IRCallStmt) -> AVal:
    fn = stmt.func_var
    sd = _eval_opaque_str_or_dict(fr, stmt, fn)
    if sd is not None:
        return sd
    if fn == "$opaque_unpack" and stmt.pos_args:
        return read_frame_var(fr, stmt.pos_args[0][0])
    if fn == "$opaque_Delete":
        _eval_delete_call(fr, stmt)
        return AVal.const(None)
    if fn == "$opaque_GeneratorExp" and stmt.generator_body is not None:
        return AVal.exact(("lazy_gen_exp", stmt.generator_body, read_frame_var(fr, stmt.pos_args[0][0])))
    if fn == "$opaque_Lambda" and stmt.pos_args:
        body, lvar = _find_comp_body(fr, stmt)
        return AVal.exact(("inline_lambda", fr.scope.scope_id, tuple(body), lvar, stmt.pos_args[0][0], tuple(fr.locals_map.items())))
    return _eval_dict_comp(fr, stmt) if fn == "$opaque_DictComp" else AVal.const(None)
def _resolve_zero_arg_super(fr: ScopeFrame) -> AVal:
    par = fr.rt.scopes_by_id.get(fr.scope.parent_scope_id) if fr.scope.parent_scope_id is not None else None
    sig = fr.scope.param_sig
    params = (*sig.posonly_params, *sig.pos_or_kw_params) if sig is not None else ()
    if par is None or par.kind is not ir.ScopeKind.CLASS or not params:
        return AVal.top()
    out = AVal.bottom()
    for rit in read_frame_var(fr, params[0]).items:
        if rit[0] == "cls" and is_subclass_id(fr.rt, par.scope_id, "builtins.type"):
            out = out.join(AVal.exact(("type_super",)))
        elif rit[0] in ("inst", "cls"):
            out = out.join(AVal.exact(("super", par.scope_id, rit)))
    return out
def _unwrap_call_ret(fr: ScopeFrame, site: StmtId, res: AVal) -> AVal:
    out = AVal(frozenset(), res.is_open)
    for it in res.items:
        part = enter_cm_value(fr, site, it[1], bool(it[2]), None) if it[0] == "enter_cm_now" else AVal.exact(it)  # type: ignore[arg-type]
        out = out.join(part)
    return out
def _eval_call_stmt(fr: ScopeFrame, stmt: ir.IRCallStmt) -> AVal:
    if stmt.func_var.startswith("$opaque_"):
        return _eval_opaque_call(fr, stmt)
    if stmt.func_var == "super" and not stmt.pos_args and "super" not in fr.scope.local_vars:
        return _resolve_zero_arg_super(fr)
    callees = read_frame_var(fr, stmt.func_var)
    if ("type_super_new",) in callees.items:
        return AVal.exact(("cls", fr.rt.active_meta_target))
    from pythonstan.tcb_core.backfill.closed_entry_ops import init_iterator
    def _arg_reader(n: str) -> AVal:
        v = read_frame_var(fr, n)
        if len(v.items) == 1 and next(iter(v.items))[0] == 'lazy_gen_exp':
            it_v = init_iterator(fr, stmt.stmt_id, v, False)
            return AVal.exact(('gen_items', tuple(fr.rt.seq_elems.get(int(next(iter(it_v.items))[1]), ()))))
        return v
    expanded = expand_call_args(fr.rt, _arg_reader, stmt)
    if expanded is None or not callees.items:
        return AVal.top()
    out = AVal.bottom()
    for cit in callees.items:
        out = out.join(_unwrap_call_ret(fr, stmt.stmt_id, fr.inv_cb(stmt.stmt_id, cit, expanded[0], expanded[1])))
    fr.rt.record_val(stmt.stmt_id, out)
    return out
def exec_nonjump_stmt(fr: ScopeFrame, stmt: ir.IRStmt) -> tuple[str, AVal | None]:
    """Execute one non-branch statement; return ('ok'|'ret'|'yield'|'raise', payload)."""
    fr.rt.steps += 1
    if isinstance(stmt, (ir.IRAssignConst, ir.IRCopyVar, ir.IRAllocObj, ir.IRImportStmt)):
        _exec_simple_assign(fr, stmt)
        return "ok", None
    if isinstance(stmt, (ir.IRLoadAttr, ir.IRStoreAttr, ir.IRLoadSubscr, ir.IRStoreSubscr)):
        return _exec_mem_access(fr, stmt)
    if isinstance(stmt, ir.IRFuncDef):
        _exec_func_def(fr, stmt)
        return "ok", None
    if isinstance(stmt, ir.IRClassDef):
        _eval_class_def(fr, stmt)
        return "ok", None
    return exec_op_stmt(fr, stmt, read_frame_var, write_frame_var) if isinstance(stmt, ops.IROpStmt) else _exec_flow_stmt(fr, stmt)
def _exec_func_def(fr: ScopeFrame, stmt: ir.IRFuncDef) -> None:
    callee = fr.rt.scopes_by_id.get(stmt.child_scope_id)
    pairs: tuple[tuple[str, AVal], ...] = ()
    if callee is not None and callee.param_sig is not None and callee.param_sig.default_init_vars:
        pairs = tuple((p, read_frame_var(fr, dv)) for p, dv in callee.param_sig.default_init_vars)
        fr.rt.write_slot(("fn_defs", stmt.child_scope_id), "meta", "defaults", AVal.exact(("def_map", pairs)))
    clos = tuple((fn, fr.cells[fn]) for fn, _ in (callee.free_bindings if callee else ()) if fn in fr.cells)
    item: AItem = ("func", stmt.child_scope_id, clos, pairs) if (clos or pairs) else ("func", stmt.child_scope_id)
    write_frame_var(fr, stmt.target_var, AVal.exact(item))
def _exec_simple_assign(fr: ScopeFrame, stmt: ir.IRAssignConst | ir.IRCopyVar | ir.IRAllocObj | ir.IRImportStmt) -> None:
    if isinstance(stmt, ir.IRAssignConst):
        write_frame_var(fr, stmt.target, AVal.const(stmt.lit_val))
    elif isinstance(stmt, ir.IRCopyVar):
        write_frame_var(fr, stmt.target, read_frame_var(fr, stmt.source))
    elif isinstance(stmt, ir.IRAllocObj):
        write_frame_var(fr, stmt.target, _eval_alloc(fr, stmt))
    else:
        write_frame_var(fr, stmt.target_var, _eval_import(fr, stmt))
def _exec_mem_access(fr: ScopeFrame, stmt: ir.IRLoadAttr | ir.IRStoreAttr | ir.IRLoadSubscr | ir.IRStoreSubscr) -> tuple[str, AVal | None]:
    if isinstance(stmt, ir.IRLoadAttr):
        recv = read_frame_var(fr, stmt.base_var)
        is_tsn = ("type_super",) in recv.items and stmt.attr_name == "__new__"
        val = AVal.exact(("type_super_new",)) if is_tsn else read_attr_val(fr.rt, stmt.stmt_id, recv, stmt.attr_name, False, fr.inv_cb, fr.init_mod)
        write_frame_var(fr, stmt.target, val)
    elif isinstance(stmt, ir.IRStoreAttr):
        write_attr_val(fr.rt, stmt.stmt_id, read_frame_var(fr, stmt.base_var), stmt.attr_name, read_frame_var(fr, stmt.value_var), False, fr.inv_cb)
    elif isinstance(stmt, ir.IRLoadSubscr):
        write_frame_var(fr, stmt.target, _eval_load_subscr(fr, stmt))
        if fr.active_exc is not None:
            return "raise", fr.active_exc
    else:
        _eval_store_subscr(fr, stmt)
    return "ok", None
def _exec_raise_or_catch(fr: ScopeFrame, stmt: ir.IRRaiseStmt | ir.IRCatchExc) -> tuple[str, AVal | None]:
    if isinstance(stmt, ir.IRCatchExc):
        if stmt.target_var is not None and fr.active_exc is not None:
            write_frame_var(fr, stmt.target_var, fr.active_exc)
        fr.active_exc = None
        return "ok", None
    if stmt.exc_var is not None and stmt.exc_var in fr.suppressed_vars:
        return "ok", None
    ev = read_frame_var(fr, stmt.exc_var) if stmt.exc_var is not None else (fr.active_exc or AVal.top())
    fr.active_exc = ev
    return "raise", ev
def _exec_flow_stmt(fr: ScopeFrame, stmt: ir.IRStmt) -> tuple[str, AVal | None]:
    if isinstance(stmt, ir.IRCallStmt):
        res = _eval_call_stmt(fr, stmt)
        if fr.rt.pending_exc is not None:
            fr.active_exc, fr.rt.pending_exc = fr.rt.pending_exc, None
        if stmt.target is not None and fr.active_exc is None:
            write_frame_var(fr, stmt.target, res)
        return ("raise", fr.active_exc) if fr.active_exc is not None else ("ok", None)
    if isinstance(stmt, ir.IRReturnStmt):
        return "ret", (read_frame_var(fr, stmt.value_var) if stmt.value_var is not None else AVal.const(None))
    if isinstance(stmt, ir.IRYieldStmt):
        yval = read_frame_var(fr, stmt.yielded_var)
        fr.yields.append(yval)
        if stmt.target is not None:
            write_frame_var(fr, stmt.target, fr.locals_map.get("$sent_val", AVal.const(None)))
        return "yield", yval
    return _exec_raise_or_catch(fr, stmt) if isinstance(stmt, (ir.IRRaiseStmt, ir.IRCatchExc)) else ("ok", None)


