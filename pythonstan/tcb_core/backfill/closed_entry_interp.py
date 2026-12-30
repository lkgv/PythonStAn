"""Callable invocation, class instantiation, and partition-aware dispatch for closed-entry overlays."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Final, TypeAlias

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.backfill.closed_entry_attr import (
    InvokeItemFn,
    read_attr_val,
    write_attr_val,
)
from pythonstan.tcb_core.backfill.closed_entry_combinators import (
    eval_dunder_binop,
    eval_special_method_item,
    eval_stdlib_call,
)
from pythonstan.tcb_core.backfill.closed_entry_state import (
    AItem,
    AVal,
    OverlayRuntime,
    compute_mro,
    is_subclass_id,
    lookup_mro_attr,
)
from pythonstan.tcb_core.backfill.closed_entry_stdlib import (
    bind_pep570_frame,
    item_classes,
)

RunScopeFn: TypeAlias = Callable[
    ...,
    tuple[AVal, list[AVal], AVal | None],
]

_BUILTIN_DECORATORS: Final = frozenset({
    "builtins.property",
    "builtins.classmethod",
    "builtins.staticmethod",
    "dataclasses.dataclass",
    "functools.lru_cache",
})


def _instantiate_class_core(
    rt: OverlayRuntime, site: StmtId, cid: object, pos: list[AVal], kws: dict[str, AVal],
    invoke: InvokeItemFn,
) -> AVal:
    owner_n, new_v = lookup_mro_attr(rt, cid, "__new__")
    inst_val: AVal | None = None
    if new_v.items and owner_n != "builtins.object":
        acc = AVal.bottom()
        for nit in new_v.items:
            fn_it = nit[1] if nit[0] in ("staticmethod", "classmethod") else nit
            acc = acc.join(invoke(site, fn_it, [AVal.exact(("cls", cid)), *pos], kws))  # type: ignore[arg-type]
        inst_val = acc
    if inst_val is None:
        iid = rt.alloc_id(True)
        rt.inst_cls[iid] = {cid}
        rt.inst_site[iid] = site
        inst_val = AVal.exact(("inst", iid))
    rt.record_val(site, inst_val)
    for it in inst_val.items:
        if it[0] == "inst":
            rcids = rt.inst_cls.get(int(it[1]), set())  # type: ignore[arg-type]
            if any(is_subclass_id(rt, rc, cid) for rc in rcids):
                _run_init_or_dataclass(rt, site, cid, it, pos, kws, invoke)
    return inst_val


def _run_init_or_dataclass(
    rt: OverlayRuntime, site: StmtId, cid: object, inst_it: AItem,
    pos: list[AVal], kws: dict[str, AVal], invoke: InvokeItemFn,
) -> None:
    owner_i, init_v = lookup_mro_attr(rt, cid, "__init__")
    if init_v.items and owner_i != "builtins.object":
        for iit in init_v.items:
            invoke(site, ("bound", iit[1], inst_it) if iit[0] == "func" else iit, pos, kws)
        return
    dc_fields = rt.read_slot(cid, "meta", "$dc_fields")
    if not dc_fields.items:
        return
    fnames: tuple[str, ...] = next(iter(dc_fields.items))[1]  # type: ignore[assignment]
    iid = int(inst_it[1])  # type: ignore[arg-type]
    for fname, pv in zip(fnames, pos, strict=False):
        rt.write_slot(iid, "attr", fname, pv)
    for fname, kv in kws.items():
        if fname in fnames:
            rt.write_slot(iid, "attr", fname, kv)
    for pit in lookup_mro_attr(rt, cid, "__post_init__")[1].items:
        if pit[0] == "func":
            invoke(site, ("bound", pit[1], inst_it), [], {})


def _match_sd_target(rt: OverlayRuntime, reg: Mapping[object, AItem], ait: AItem) -> AItem | None:
    for cid in item_classes(rt, ait):
        for mcls in compute_mro(rt, cid):
            if mcls in reg:
                return reg[mcls]
    return None


def _invoke_singledispatch(
    rt: OverlayRuntime, site: StmtId, default_it: AItem, rid: int,
    pos: list[AVal], kws: dict[str, AVal], invoke: InvokeItemFn,
) -> AVal:
    if not pos or not pos[0].items:
        return invoke(site, default_it, pos, kws)
    reg = rt.sd_registries.get(rid, {})
    out = AVal.bottom()
    for ait in pos[0].items:
        matched = _match_sd_target(rt, reg, ait)
        out = out.join(invoke(site, matched or default_it, pos, kws))
    return out


def _invoke_operator_wrapper(
    site: StmtId, item: AItem, pos: list[AVal],
    rec_invoke: InvokeItemFn, read_cb: Callable[[StmtId, AVal, str, bool], AVal],
) -> AVal | None:
    if len(pos) != 1:
        return None
    if item[0] == "methodcaller":
        out = AVal.bottom()
        for mit in read_cb(site, pos[0], str(item[1]), False).items:
            out = out.join(rec_invoke(site, mit, list(item[2]), dict(item[3])))  # type: ignore[arg-type]
        return out
    cur = pos[0]
    for seg in str(item[1]).split("."):
        cur = read_cb(site, cur, seg, False)
    return cur


def _invoke_gen_send(rt: OverlayRuntime, item: AItem, pos: list[AVal], site: StmtId, run_scope: RunScopeFn) -> AVal:
    gsc = rt.scopes_by_id.get(item[1])  # type: ignore[arg-type]
    if gsc is None or len(pos) != 1:
        return AVal.top()
    _, ys, _ = run_scope(gsc, dict(item[2]), {"$sent_val": pos[0]}, site)  # type: ignore[arg-type]
    return ys[-1] if ys else AVal.const(None)


def _noop_mod_init(mod_name: str) -> None:
    del mod_name


def _invoke_inline_lambda(
    rt: OverlayRuntime, item: AItem, pos: list[AVal], site: StmtId, run_scope: RunScopeFn,
) -> AVal:
    from pythonstan.tcb_core.backfill.closed_entry_stmts import exec_nonjump_stmt, read_frame_var
    sc = rt.scopes_by_id.get(item[1])  # type: ignore[arg-type]
    if sc is None:
        return AVal.top()
    loc = dict(item[5])  # type: ignore[arg-type]
    if isinstance(item[3], str) and pos:
        loc[item[3]] = pos[0]
    from pythonstan.tcb_core.backfill.closed_entry_cfg import _make_frame, _allow_inline_expr_loop
    fr = _make_frame(rt, sc, loc, _noop_mod_init, _allow_inline_expr_loop)
    for bs in item[2]:  # type: ignore[union-attr]
        exec_nonjump_stmt(fr, bs)
    return read_frame_var(fr, str(item[4]))


def _invoke_wrapper_item(
    rt: OverlayRuntime, site: StmtId, item: AItem, pos: list[AVal], kws: dict[str, AVal],
    rec_invoke: InvokeItemFn, read_cb: Callable[[StmtId, AVal, str, bool], AVal],
    run_scope: RunScopeFn,
) -> AVal | None:
    tag = item[0]
    if tag == "partial":
        merged_kw = dict(item[3])  # type: ignore[arg-type]
        merged_kw.update(kws)
        return rec_invoke(site, item[1], [*item[2], *pos], merged_kw)  # type: ignore[arg-type, misc]
    if tag in ("methodcaller", "attrgetter"):
        return _invoke_operator_wrapper(site, item, pos, rec_invoke, read_cb)
    if tag == "singledispatch":
        return _invoke_singledispatch(rt, site, item[1], int(item[2]), pos, kws, rec_invoke)  # type: ignore[arg-type]
    if tag in ("cm_factory", "acm_factory"):
        rt.record_call(site, ("func", item[1]))
        return AVal.exact(("cm_inst", item[1], tuple(pos), tuple(sorted(kws.items())), tag == "acm_factory"))
    if tag == "inline_lambda":
        return _invoke_inline_lambda(rt, item, pos, site, run_scope)
    return _invoke_gen_send(rt, item, pos, site, run_scope) if tag == "gen_send" else None


def _extract_dc_field_names(cls_sc: ir.IRScopeUnit) -> tuple[str, ...]:
    consts = {s.target: s.lit_val for s in cls_sc.stmts if isinstance(s, ir.IRAssignConst)}
    names: list[str] = []
    for s in cls_sc.stmts:
        if isinstance(s, ir.IRCallStmt) and s.func_var == "$opaque_AnnotationStore" and s.pos_args:
            fn = consts.get(s.pos_args[0][0])
            if isinstance(fn, str):
                names.append(fn)
    return tuple(names)


def _apply_builtin_decorator(rt: OverlayRuntime, name: str, arg: AVal) -> AVal:
    if name == "functools.lru_cache":
        return arg
    if name == "builtins.property":
        pid = rt.alloc_id(True)
        for fit in arg.items:
            rt.prop_getters[pid] = fit
        return AVal.exact(("prop", pid))
    if name in ("builtins.classmethod", "builtins.staticmethod"):
        wtag = "classmethod" if name.endswith("classmethod") else "staticmethod"
        return AVal(frozenset((wtag, x) for x in arg.items), False)
    for cit in arg.items:
        if cit[0] == "cls" and isinstance(cit[1], int):
            sc = rt.scopes_by_id.get(cit[1])
            fnames = _extract_dc_field_names(sc) if sc is not None else ()
            rt.write_slot(cit[1], "meta", "$dc_fields", AVal.exact(("dc_fields", fnames)))
    return arg


def _invoke_decorator_helper(rt: OverlayRuntime, item: AItem, pos: list[AVal]) -> AVal | None:
    if len(pos) != 1:
        return None
    tag = item[0]
    if tag == "wraps_dec":
        for fit in pos[0].items:
            if fit[0] == "func":
                rt.write_slot(("fn_meta", fit[1]), "attr", "__wrapped__", item[1])  # type: ignore[arg-type]
        return pos[0]
    if tag == "prop_setter_dec":
        pid = int(item[1])  # type: ignore[arg-type]
        for fit in pos[0].items:
            rt.prop_setters[pid] = fit
        return AVal.exact(("prop", pid))
    if tag == "stdlib" and item[1] in _BUILTIN_DECORATORS:
        return _apply_builtin_decorator(rt, str(item[1]), pos[0])
    return None



def _eval_gen_next(rt: OverlayRuntime, pos: list[AVal], site: StmtId, run_scope: RunScopeFn) -> AVal | None:
    if not (1 <= len(pos) <= 2):
        return AVal.top()
    out = AVal.bottom()
    for it in pos[0].items:
        if it[0] == "lazy_gen_fn" and (gsc := rt.scopes_by_id.get(it[1])) is not None:  # type: ignore[arg-type]
            _, ys, _ = run_scope(gsc, dict(it[2]), {}, site)  # type: ignore[arg-type]
            if ys:
                out = out.join(ys[0])
        elif it[0] == "gen_items":
            elems = it[1]  # type: ignore[assignment]
            if elems:
                out = out.join(elems[0])  # type: ignore[index]
    return out if out.items else (pos[1] if len(pos) == 2 else None)


def _alloc_object_new(rt: OverlayRuntime, site: StmtId, cls_val: AVal) -> AVal:
    out = AVal.bottom()
    for cit in cls_val.items:
        if cit[0] == "cls":
            iid = rt.alloc_id(True)
            rt.inst_cls[iid] = {cit[1]}
            rt.inst_site[iid] = site
            out = out.join(AVal.exact(("inst", iid)))
    return out


def invoke_callable_item(
    rt: OverlayRuntime, site: StmtId, item: AItem, pos: list[AVal], kws: dict[str, AVal],
    run_scope: RunScopeFn, init_mod: Callable[[str], None],
) -> AVal:
    """Invoke one resolved abstract callable item at `site`."""
    if rt.call_depth > 24 or rt.steps > rt.max_steps:
        return AVal.top()
    rt.call_depth += 1
    try:
        return _dispatch_callable(rt, site, item, pos, kws, run_scope, init_mod)
    finally:
        rt.call_depth -= 1


def _dispatch_callable(
    rt: OverlayRuntime, site: StmtId, item: AItem, pos: list[AVal], kws: dict[str, AVal],
    run_scope: RunScopeFn, init_mod: Callable[[str], None],
) -> AVal:
    rec: InvokeItemFn = lambda s, it, p, k: invoke_callable_item(rt, s, it, p, k, run_scope, init_mod)
    rcb = lambda s, rv, a, rw: read_attr_val(rt, s, rv, a, rw, rec, init_mod)
    wcb = lambda s, rv, a, v, rw: write_attr_val(rt, s, rv, a, v, rw, rec)
    dec_res = _invoke_decorator_helper(rt, item, pos)
    if dec_res is not None:
        return dec_res
    spec_res = eval_special_method_item(rt, item, pos, kws, site, rec)
    if spec_res is not None:
        return spec_res
    wrap_res = _invoke_wrapper_item(rt, site, item, pos, kws, rec, rcb, run_scope)
    if wrap_res is not None:
        return wrap_res
    if item[0] == "stdlib":
        if item[1] == "builtins.object.__new__" and pos:
            return _alloc_object_new(rt, site, pos[0])
        if item[1] in ("builtins.next", "builtins.anext") and (gn := _eval_gen_next(rt, pos, site, run_scope)) is not None:
            return gn
        return eval_stdlib_call(rt, str(item[1]), pos, kws, site, rec, rcb, wcb, init_mod)
    return _invoke_user_target(rt, site, item, pos, kws, run_scope, rec)


def _invoke_callable_inst(
    rt: OverlayRuntime, site: StmtId, item: AItem, pos: list[AVal], kws: dict[str, AVal], rec: InvokeItemFn,
) -> AVal:
    out = AVal.bottom()
    for cid in tuple(rt.inst_cls.get(int(item[1]), ())):  # type: ignore[arg-type]
        for cit in lookup_mro_attr(rt, cid, "__call__")[1].items:
            bound_it = ("bound", cit[1], item) if cit[0] == "func" else cit
            out = out.join(rec(site, bound_it, pos, kws))
    return out


def _invoke_user_target(
    rt: OverlayRuntime, site: StmtId, item: AItem, pos: list[AVal], kws: dict[str, AVal],
    run_scope: RunScopeFn, rec: InvokeItemFn,
) -> AVal:
    tag = item[0]
    if tag == "stdlib_cls":
        iid = rt.alloc_id(True)
        rt.inst_cls[iid] = {item[1]}
        rt.inst_site[iid] = site
        return AVal.exact(("inst", iid))
    if tag == "cls":
        meta = rt.cls_meta.get(item[1])
        mc = lookup_mro_attr(rt, meta, "__call__")[1] if meta is not None else AVal.bottom()
        if mc.items:
            out = AVal.bottom()
            for mcit in mc.items:
                out = out.join(rec(site, mcit, [AVal.exact(item), *pos], kws))
            return out
        return _instantiate_class_core(rt, site, item[1], pos, kws, rec)
    if tag == "inst":
        return _invoke_callable_inst(rt, site, item, pos, kws, rec)
    return _invoke_func_or_bound(rt, site, item, pos, kws, run_scope)


def _read_snapshot_defaults(rt: OverlayRuntime, fn_sid: ScopeId) -> dict[str, AVal]:
    out: dict[str, AVal] = {}
    for it in rt.read_slot(("fn_defs", fn_sid), "meta", "defaults").items:
        if it[0] == "def_map":
            for k, v in it[1]:  # type: ignore[union-attr]
                out[k] = v
    return out


def _is_generator_scope(rt: OverlayRuntime, fn_sid: ScopeId, callee: ir.IRScopeUnit) -> bool:
    finfo = rt.func_defs.get(fn_sid)
    if finfo is not None and finfo[1].is_generator:
        return True
    return any(isinstance(s, ir.IRYieldStmt) for s in callee.stmts)


def _extract_item_cells_and_defs(rt: OverlayRuntime, item: AItem, fn_sid: ScopeId) -> tuple[dict[str, int] | None, dict[str, AVal]]:
    idx_c = 3 if item[0] == "bound" else 2
    fcells = dict(item[idx_c]) if len(item) > idx_c and item[idx_c] else None  # type: ignore[arg-type]
    idx_d = idx_c + 1
    snap_d = dict(item[idx_d]) if len(item) > idx_d and item[idx_d] else _read_snapshot_defaults(rt, fn_sid)  # type: ignore[arg-type]
    return fcells, snap_d


def _invoke_func_or_bound(
    rt: OverlayRuntime, site: StmtId, item: AItem, pos: list[AVal], kws: dict[str, AVal], run_scope: RunScopeFn,
) -> AVal:
    if item[0] not in ("func", "bound"):
        return AVal.top()
    rt.record_call(site, item)
    fn_sid: ScopeId = item[1]  # type: ignore[assignment]
    callee = rt.scopes_by_id.get(fn_sid)
    if callee is None:
        return AVal.top()
    full_pos = [AVal.exact(item[2]), *pos] if item[0] == "bound" else list(pos)  # type: ignore[arg-type]
    fcells, snap_d = _extract_item_cells_and_defs(rt, item, fn_sid)
    frame = bind_pep570_frame(rt, callee, full_pos, kws, snap_d)
    if frame is None:
        return AVal.top()
    is_gen = _is_generator_scope(rt, fn_sid, callee)
    if is_gen and not callee.is_comprehension:
        return AVal.exact(("lazy_gen_fn", fn_sid, tuple(sorted(frame.items()))))
    ret, yields, unc = run_scope(callee, frame, {}, site, fcells)
    if unc is not None:
        rt.pending_exc = unc
    return AVal.exact(("gen_items", tuple(yields))) if is_gen else ret


def eval_custom_binop(
    rt: OverlayRuntime, site: StmtId, op_val: str, lhs: AVal, rhs: AVal, invoke: InvokeItemFn,
) -> AVal | None:
    """Dispatch custom binary dunder operators when either operand is a project instance."""
    if not any(x[0] == "inst" for x in (*lhs.items, *rhs.items)):
        return None
    op_map = {"+": ("__add__", "__radd__"), "|": ("__or__", "__ror__"), "/": ("__truediv__", "__rtruediv__"), "==": ("__eq__", "__eq__")}
    pair = op_map.get(op_val)
    return eval_dunder_binop(rt, site, lhs, rhs, pair[0], pair[1], invoke) if pair is not None else None
