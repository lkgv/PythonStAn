"""Higher-order combinators, custom binary operators, and async/ContextVar evaluators."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.backfill.closed_entry_state import (
    AItem,
    AVal,
    OverlayRuntime,
    eval_bound_primitive_method,
    is_subclass_id,
    lookup_mro_attr,
    unwrap_const,
    write_dict_subscr,
)
from pythonstan.tcb_core.backfill.closed_entry_stdlib import (
    AttrReadFn,
    AttrWriteFn,
    InvokeFn,
    eval_builtin_len,
    eval_callable,
    eval_closed_importlib,
    eval_isinstance,
    eval_issubclass,
    eval_reflection_call,
    eval_type_or_new_class,
    eval_zip_or_enum,
    item_classes,
    target_class_ids,
    unpack_kw_dict,
    unpack_seq_items,
)


def _eval_partial(pos: Sequence[AVal], kws: Mapping[str, AVal]) -> AVal:
    if not pos:
        return AVal.top()
    kw_tup = tuple(sorted(kws.items()))
    out = AVal.bottom()
    for fit in pos[0].items:
        out = out.join(AVal.exact(("partial", fit, tuple(pos[1:]), kw_tup)))
    return out


def _eval_reduce(rt: OverlayRuntime, pos: Sequence[AVal], site: StmtId, invoke: InvokeFn) -> AVal:
    seq = unpack_seq_items(rt, pos[1]) if 2 <= len(pos) <= 3 else None
    if seq is None:
        return AVal.top()
    acc = pos[2] if len(pos) == 3 else (seq[0] if seq else AVal.bottom())
    rest = seq if len(pos) == 3 else seq[1:]
    for elem in rest:
        nxt = AVal.bottom()
        for fit in pos[0].items:
            nxt = nxt.join(invoke(site, fit, [acc, elem], {}))
        acc = nxt
    return acc


def _eval_singledispatch(rt: OverlayRuntime, pos: Sequence[AVal]) -> AVal:
    if len(pos) != 1:
        return AVal.top()
    rid = rt.alloc_id(True)
    rt.sd_registries[rid] = {}
    out = AVal.bottom()
    for fit in pos[0].items:
        out = out.join(AVal.exact(("singledispatch", fit, rid)))
    return out


def _eval_methodcaller(pos: Sequence[AVal], kws: Mapping[str, AVal]) -> AVal:
    if not pos:
        return AVal.top()
    kw_tup = tuple(sorted(kws.items()))
    out = AVal.bottom()
    for nit in pos[0].items:
        ok, s = unwrap_const(nit)
        if ok and isinstance(s, str):
            out = out.join(AVal.exact(("methodcaller", s, tuple(pos[1:]), kw_tup)))
    return out if out.items else AVal.top()


def _eval_attrgetter(pos: Sequence[AVal], kws: Mapping[str, AVal]) -> AVal:
    if len(pos) != 1 or kws:
        return AVal.top()
    out = AVal.bottom()
    for nit in pos[0].items:
        ok, s = unwrap_const(nit)
        if ok and isinstance(s, str):
            out = out.join(AVal.exact(("attrgetter", s)))
    return out if out.items else AVal.top()


def _invoke_class_op(
    rt: OverlayRuntime, site: StmtId, cls_id: object | None, op_name: str,
    self_item: AItem, other_item: AItem, invoke: InvokeFn,
) -> AVal:
    if cls_id is None or isinstance(cls_id, str):
        return AVal.bottom()
    _, mval = lookup_mro_attr(rt, cls_id, op_name)
    out = AVal.bottom()
    for mit in mval.items:
        out = out.join(invoke(site, mit, [AVal.exact(self_item), AVal.exact(other_item)], {}))
    return out


def _rsub_priority(l0: object | None, r0: object | None, rt: OverlayRuntime) -> bool:
    if l0 is None or r0 is None or l0 == r0:
        return False
    return is_subclass_id(rt, r0, l0)


def _strip_not_impl(val: AVal) -> tuple[AVal, bool]:
    ni = ("const", NotImplemented)
    kept = frozenset(x for x in val.items if x != ni)
    needs_rhs = (not val.items) or (ni in val.items)
    return AVal(kept, val.is_open), needs_rhs


def _dunder_pair_step(
    rt: OverlayRuntime, site: StmtId, lit: AItem, rit: AItem, lop: str, rop: str, invoke: InvokeFn
) -> AVal:
    lcls, rcls = item_classes(rt, lit), item_classes(rt, rit)
    l0, r0 = (lcls[0] if lcls else None), (rcls[0] if rcls else None)
    if _rsub_priority(l0, r0, rt):
        rsub = _invoke_class_op(rt, site, r0, rop, rit, lit, invoke)
        if rsub.items:
            return rsub
    lres = _invoke_class_op(rt, site, l0, lop, lit, rit, invoke)
    clean_l, needs_rhs = _strip_not_impl(lres)
    if needs_rhs:
        return clean_l.join(_invoke_class_op(rt, site, r0, rop, rit, lit, invoke))
    return clean_l


def eval_dunder_binop(
    rt: OverlayRuntime, site: StmtId, lhs: AVal, rhs: AVal, lop: str, rop: str, invoke: InvokeFn
) -> AVal:
    """Evaluate custom binary operator protocols including subclass `__r*__` priority and `NotImplemented`."""
    acc = AVal.bottom()
    for lit in lhs.items:
        for rit in rhs.items:
            acc = acc.join(_dunder_pair_step(rt, site, lit, rit, lop, rop, invoke))
    return acc if acc.items else AVal.top()


def _eval_combinator_name(
    rt: OverlayRuntime, name: str, pos: Sequence[AVal], kws: Mapping[str, AVal], site: StmtId, invoke: InvokeFn
) -> AVal:
    if name == "functools.partial":
        return _eval_partial(pos, kws)
    if name == "functools.reduce":
        return _eval_reduce(rt, pos, site, invoke)
    if name == "functools.singledispatch":
        return _eval_singledispatch(rt, pos)
    if name == "functools.wraps" and len(pos) == 1:
        return AVal.exact(("wraps_dec", pos[0]))
    if name == "operator.methodcaller":
        return _eval_methodcaller(pos, kws)
    if name == "operator.attrgetter":
        return _eval_attrgetter(pos, kws)
    if name in ("operator.or_", "operator.add") and len(pos) == 2:
        lp, rp = ("__or__", "__ror__") if name.endswith("or_") else ("__add__", "__radd__")
        return eval_dunder_binop(rt, site, pos[0], pos[1], lp, rp, invoke)
    return AVal.top()


def _eval_cm_decorator(name: str, pos: Sequence[AVal]) -> AVal:
    if len(pos) != 1:
        return AVal.top()
    tag = "acm_factory" if name.endswith("asynccontextmanager") else "cm_factory"
    out = AVal.bottom()
    for fit in pos[0].items:
        if fit[0] == "func":
            out = out.join(AVal.exact((tag, fit[1])))
    return out


def _eval_async_name(
    rt: OverlayRuntime, name: str, pos: Sequence[AVal], kws: Mapping[str, AVal], site: StmtId, invoke: InvokeFn
) -> AVal:
    if name == "contextvars.ContextVar" and pos:
        cid = rt.alloc_id(True)
        if "default" in kws:
            rt.write_slot(cid, "cvar", "default", kws["default"])
        return AVal.exact(("cvar", cid))
    if name == "contextvars.copy_context":
        return AVal.exact(("copied_ctx",))
    if name in ("contextlib.contextmanager", "contextlib.asynccontextmanager"):
        return _eval_cm_decorator(name, pos)
    if name in ("contextlib.ExitStack", "contextlib.AsyncExitStack"):
        sid = rt.alloc_id(True)
        rt.seq_elems[sid] = []
        return AVal.exact(("exit_stack", sid, name.endswith("AsyncExitStack")))
    return _eval_asyncio_fn(rt, name, pos, kws, site, invoke)


def _eval_asyncio_fn(
    rt: OverlayRuntime, name: str, pos: Sequence[AVal], kws: Mapping[str, AVal], site: StmtId, invoke: InvokeFn
) -> AVal:
    if name == "asyncio.run" and len(pos) == 1:
        return pos[0]
    if name == "asyncio.to_thread" and pos:
        out = AVal.bottom()
        for fit in pos[0].items:
            out = out.join(invoke(site, fit, list(pos[1:]), dict(kws)))
        return out
    if name == "asyncio.create_task" and len(pos) == 1:
        tid = rt.alloc_id(True)
        rt.write_slot(tid, "task", "result", pos[0])
        return AVal.exact(("task", tid))
    if name == "asyncio.gather":
        tid = rt.alloc_id(True)
        rt.seq_elems[tid] = list(pos)
        rt.seq_mutable[tid] = True
        return AVal.exact(("seq", tid))
    if name in ("asyncio.get_running_loop", "asyncio.get_event_loop"):
        return AVal.exact(("event_loop",))
    return AVal.top()


def _eval_next_builtin(pos: Sequence[AVal]) -> AVal:
    if not (1 <= len(pos) <= 2):
        return AVal.top()
    out = AVal.bottom()
    for it in pos[0].items:
        if it[0] == "gen_items":
            elems: tuple[AVal, ...] = it[1]  # type: ignore[assignment]
            fb = pos[1] if len(pos) == 2 else AVal.bottom()
            out = out.join(elems[0] if elems else fb)
    return out if out.items else AVal.top()


def _eval_seq_ctor(rt: OverlayRuntime, name: str, pos: Sequence[AVal]) -> AVal:
    if len(pos) > 1:
        return AVal.top()
    items = unpack_seq_items(rt, pos[0]) if pos else []
    if items is None:
        return AVal.top()
    sid = rt.alloc_id(True)
    rt.seq_elems[sid] = list(items)
    rt.seq_mutable[sid] = name != "builtins.tuple"
    return AVal.exact(("seq", sid))


def _eval_dict_ctor(rt: OverlayRuntime, pos: Sequence[AVal]) -> AVal:
    if len(pos) > 1:
        return AVal.top()
    src = unpack_kw_dict(rt, pos[0]) if pos else {}
    if src is None:
        return AVal.top()
    did = rt.alloc_id(True)
    rt.dict_keys_order[did] = []
    for k, v in src.items():
        write_dict_subscr(rt, did, AVal.const(k), v)
    return AVal.exact(("dict", did))


def eval_stdlib_call(
    rt: OverlayRuntime, name: str, pos: Sequence[AVal], kws: Mapping[str, AVal],
    site: StmtId, invoke: InvokeFn, read_attr: AttrReadFn, write_attr: AttrWriteFn,
    init_mod: Callable[[str], None],
) -> AVal:
    """Dispatch stdlib and builtin calls in closed-entry evaluation."""
    if name == "builtins.isinstance":
        return eval_isinstance(rt, pos)
    if name == "builtins.issubclass":
        return eval_issubclass(rt, pos)
    if name == "builtins.callable":
        return eval_callable(rt, pos)
    if name in ("builtins.getattr", "builtins.setattr", "builtins.hasattr", "builtins.object.__setattr__", "builtins.object.__getattribute__"):
        return eval_reflection_call(name, pos, site, read_attr, write_attr)
    if name in ("builtins.type", "types.new_class"):
        return eval_type_or_new_class(rt, name, pos, site, invoke)
    if name.startswith(("functools.", "operator.")):
        return _eval_combinator_name(rt, name, pos, kws, site, invoke)
    if name.startswith(("contextvars.", "contextlib.", "asyncio.")):
        return _eval_async_name(rt, name, pos, kws, site, invoke)
    return _eval_other_builtin(rt, name, pos, site, invoke, init_mod)


def _eval_slice_builtin(pos: Sequence[AVal]) -> AVal:
    if not (1 <= len(pos) <= 3):
        return AVal.top()
    pts = [unwrap_const(next(iter(p.items)))[1] if (len(p.items) == 1 and not p.is_open) else None for p in pos]
    vals = [None, pts[0], None] if len(pts) == 1 else (pts + [None])[:3]
    return AVal.exact(("slice", vals[0], vals[1], vals[2]))


def _eval_range(rt: OverlayRuntime, pos: Sequence[AVal]) -> AVal:
    if not (1 <= len(pos) <= 3) or not all(len(p.items) == 1 and not p.is_open for p in pos):
        return AVal.top()
    vals = [unwrap_const(next(iter(p.items))) for p in pos]
    if not all(ok and isinstance(v, int) for ok, v in vals):
        return AVal.top()
    ints = [int(v) for _, v in vals]  # type: ignore[arg-type]
    r = range(*ints)
    if len(r) > 64:
        return AVal.top()
    sid = rt.alloc_id(True)
    rt.seq_elems[sid] = [AVal.const(i) for i in r]
    rt.seq_mutable[sid] = False
    return AVal.exact(("seq", sid))


def _eval_float_builtin(pos: Sequence[AVal]) -> AVal:
    if len(pos) != 1 or len(pos[0].items) != 1 or pos[0].is_open:
        return AVal.top()
    ok, cv = unwrap_const(next(iter(pos[0].items)))
    if not (ok and isinstance(cv, (int, float, str))):
        return AVal.top()
    try:
        return AVal.const(float(cv))
    except ValueError:
        return AVal.top()


def _eval_vars_builtin(pos: Sequence[AVal]) -> AVal:
    if len(pos) != 1:
        return AVal.top()
    its = frozenset(("vars_proxy", x) for x in pos[0].items if x[0] in ("inst", "cls"))
    return AVal(its, False) if its else AVal.top()


def _eval_other_builtin(
    rt: OverlayRuntime, name: str, pos: Sequence[AVal],
    site: StmtId, invoke: InvokeFn, init_mod: Callable[[str], None],
) -> AVal:
    if name in ("builtins.iter", "builtins.aiter") and len(pos) == 1:
        return pos[0]
    if name == "builtins.vars":
        return _eval_vars_builtin(pos)
    if name == "builtins.len":
        return eval_builtin_len(rt, site, pos, invoke)
    if name in ("builtins.zip", "builtins.enumerate"):
        return eval_zip_or_enum(rt, pos, name == "builtins.enumerate")
    if name == "importlib.import_module":
        return eval_closed_importlib(rt, pos, init_mod)
    if name in ("builtins.next", "builtins.anext"):
        return _eval_next_builtin(pos)
    prim_fn = {"builtins.float": _eval_float_builtin, "builtins.slice": _eval_slice_builtin}.get(name)
    if prim_fn is not None:
        return prim_fn(pos)
    if name == "builtins.range":
        return _eval_range(rt, pos)
    if name in ("builtins.list", "builtins.tuple", "builtins.set"):
        return _eval_seq_ctor(rt, name, pos)
    return _eval_dict_ctor(rt, pos) if name == "builtins.dict" else AVal.top()


def _cvar_reset(rt: OverlayRuntime, cid: int, tok_val: AVal) -> AVal:
    restored = AVal.bottom()
    for tit in tok_val.items:
        if tit[0] == "token" and tit[1] == cid:
            restored = restored.join(tit[2])  # type: ignore[arg-type]
    if restored.items:
        rt.write_slot(cid, "cvar", "active", restored)
    elif rt.ai_opts.enable_strong_updates:
        rt.heap.pop((cid, "cvar", "active"), None)
    return AVal.const(None)


def _eval_cvar_op(rt: OverlayRuntime, cid: int, op: str, pos: Sequence[AVal]) -> AVal:
    if op == "set" and len(pos) == 1:
        prev = rt.read_slot(cid, "cvar", "active")
        rt.write_slot(cid, "cvar", "active", pos[0])
        return AVal.exact(("token", cid, prev))
    if op == "get" and len(pos) <= 1:
        cur = rt.read_slot(cid, "cvar", "active")
        if cur.items:
            return cur
        return pos[0] if len(pos) == 1 else rt.read_slot(cid, "cvar", "default")
    return _cvar_reset(rt, cid, pos[0]) if (op == "reset" and len(pos) == 1) else AVal.top()


def _register_sd(rt: OverlayRuntime, rid: int, ctuple: Sequence[object], fn_val: AVal) -> AVal:
    for c in ctuple:
        for fit in fn_val.items:
            rt.sd_registries.setdefault(rid, {})[c] = fit
    return fn_val


def eval_special_method_item(
    rt: OverlayRuntime, item: AItem, pos: Sequence[AVal], kws: Mapping[str, AVal],
    site: StmtId, invoke: InvokeFn,
) -> AVal | None:
    """Evaluate synthetic method items on ContextVar, Task, EventLoop, ExitStack, and Singledispatch."""
    tag = item[0]
    if tag == "cvar_method":
        return _eval_cvar_op(rt, int(item[1]), str(item[2]), pos)  # type: ignore[arg-type]
    if tag == "prim_bound":
        return eval_bound_primitive_method(rt, item[1], str(item[2]), pos, site)  # type: ignore[arg-type]
    if tag == "sd_register" and pos:
        tcls = tuple(target_class_ids(rt, pos[0]) or ())
        return AVal.exact(("sd_reg_dec", int(item[1]), tcls)) if len(pos) == 1 else _register_sd(rt, int(item[1]), tcls, pos[1])  # type: ignore[arg-type]
    if tag == "sd_reg_dec" and len(pos) == 1:
        return _register_sd(rt, int(item[1]), item[2], pos[0])  # type: ignore[arg-type]
    return _eval_async_method_item(rt, item, pos, kws, site, invoke)


def _eval_async_method_item(
    rt: OverlayRuntime, item: AItem, pos: Sequence[AVal], kws: Mapping[str, AVal],
    site: StmtId, invoke: InvokeFn,
) -> AVal | None:
    tag = item[0]
    if tag == "ctx_run" and pos:
        out = AVal.bottom()
        for fit in pos[0].items:
            out = out.join(invoke(site, fit, list(pos[1:]), dict(kws)))
        return out
    if tag == "loop_exec" and len(pos) >= 2:
        out = AVal.bottom()
        for fit in pos[1].items:
            out = out.join(invoke(site, fit, list(pos[2:]), {}))
        return out
    if tag == "task_add_cb" and len(pos) == 1:
        for fit in pos[0].items:
            invoke(site, fit, [AVal.exact(("task", int(item[1])))], {})  # type: ignore[arg-type]
        return AVal.const(None)
    if tag == "stack_enter" and len(pos) == 1:
        sid = int(item[1])  # type: ignore[arg-type]
        rt.seq_elems.setdefault(sid, []).append(pos[0])
        return AVal.exact(("enter_cm_now", pos[0], bool(item[2])))
    return None
