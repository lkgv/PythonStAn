"""Attribute read and write resolution for closed-entry overlays."""

from __future__ import annotations

from collections.abc import Callable
from types import MappingProxyType
from typing import Final, TypeAlias

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.backfill.closed_entry_state import (
    BUILTIN_NAMES,
    STDLIB_EXPORTS,
    AItem,
    AVal,
    OverlayRuntime,
    bind_descriptor_item,
    classify_member_desc,
    compute_mro,
    lookup_mro_attr,
)

InvokeItemFn: TypeAlias = Callable[[StmtId, AItem, list[AVal], dict[str, AVal]], AVal]

_CONST_BUILTINS: Final = MappingProxyType({
    "True": True,
    "False": False,
    "None": None,
    "NotImplemented": NotImplemented,
})
_OBJ_DUNDERS: Final = frozenset({"__setattr__", "__getattribute__", "__new__"})


def resolve_global_or_builtin(
    rt: OverlayRuntime, scope: ir.IRScopeUnit, name: str, init_mod: Callable[[str], None]
) -> AVal:
    """Look up module global or unshadowed builtin."""
    mod = rt.modules_by_qual.get(scope.module_qualname)
    if mod is not None:
        init_mod(mod.qualname)
        gval = rt.read_slot(mod.scope_id, "attr", name)
        if gval.items:
            return gval
        if gval.is_open:
            return gval
    if name in _CONST_BUILTINS:
        return AVal.const(_CONST_BUILTINS[name])
    if name in BUILTIN_NAMES:
        tag = "stdlib_cls" if name[0].isupper() else "stdlib"
        return AVal.exact((tag, f"builtins.{name}"))
    return AVal.bottom()


_SIMPLE_SPECIAL_ATTRS: Final = MappingProxyType({
    ("copied_ctx", "run"): ("ctx_run",),
    ("event_loop", "run_in_executor"): ("loop_exec",),
})


def _read_async_or_cvar_attr(it: AItem, attr: str) -> AVal | None:
    tag = str(it[0])
    fixed = _SIMPLE_SPECIAL_ATTRS.get((tag, attr))
    if fixed is not None:
        return AVal.exact(fixed)
    if tag == "cvar":
        return AVal.exact(("cvar_method", it[1], attr)) if attr in ("set", "get", "reset") else None
    if tag == "task":
        return AVal.exact(("task_add_cb", it[1])) if attr == "add_done_callback" else None
    return _read_stack_or_gen_attr(tag, it, attr)


def _read_stack_or_gen_attr(tag: str, it: AItem, attr: str) -> AVal | None:
    if tag == "exit_stack":
        return AVal.exact(("stack_enter", it[1], attr == "enter_async_context")) if attr in ("enter_context", "enter_async_context") else None
    if tag == "lazy_gen_fn":
        return AVal.exact(("gen_send", it[1], it[2])) if attr == "send" else None
    return None


def _read_func_item_attr(rt: OverlayRuntime, fn_sid: object, attr: str) -> AVal | None:
    if attr == "__name__":
        sc = rt.scopes_by_id.get(fn_sid)  # type: ignore[arg-type]
        return AVal.const(sc.qualname.rsplit(".", 1)[-1]) if sc is not None else None
    fval = rt.read_slot(("fn_meta", fn_sid), "attr", attr)
    return fval if fval.items else None


def _read_special_item_attr(rt: OverlayRuntime, it: AItem, attr: str) -> AVal | None:
    res = _read_async_or_cvar_attr(it, attr)
    if res is not None:
        return res
    tag = it[0]
    if tag == "singledispatch":
        return AVal.exact(("sd_register", it[2])) if attr == "register" else None
    if tag == "func":
        return _read_func_item_attr(rt, it[1], attr)
    if tag in ("const", "dict", "seq"):
        return AVal.exact(("prim_bound", it, attr))
    if tag == "prop":
        return AVal.exact(("prop_setter_dec", it[1])) if attr == "setter" else None
    return None


def _read_module_attr(
    rt: OverlayRuntime, mname: str, attr: str, site: StmtId,
    invoke: InvokeItemFn, init_mod: Callable[[str], None],
) -> AVal:
    exports = STDLIB_EXPORTS.get(mname)
    if exports is not None and attr in exports:
        return AVal.exact(("stdlib", f"{mname}.{attr}"))
    mod = rt.modules_by_qual.get(mname)
    if mod is None:
        return AVal.top()
    init_mod(mname)
    direct = rt.read_slot(mod.scope_id, "attr", attr)
    if direct.items:
        return direct
    out = AVal.bottom()
    for git in rt.read_slot(mod.scope_id, "attr", "__getattr__").items:
        out = out.join(invoke(site, git, [AVal.const(attr)], {}))
    return out


def _super_mro_lookup(
    rt: OverlayRuntime, tail_mro: tuple[object, ...], recv: AItem, r_cid: object,
    attr: str, site: StmtId, invoke: InvokeItemFn,
) -> AVal:
    out = AVal.bottom()
    inst_arg = recv if recv[0] == "inst" else None
    for base in tail_mro:
        if isinstance(base, str):
            if base == "builtins.object" and attr in ("__init__", "__new__", "__init_subclass__"):
                out = out.join(AVal.exact(("stdlib", f"builtins.object.{attr}")))
            continue
        mval = rt.read_slot(base, "attr", attr)
        if mval.items:
            for mit in mval.items:
                out = out.join(bind_descriptor_item(rt, mit, inst_arg, r_cid, site, invoke))
            break
    return out


def _read_super_attr(
    rt: OverlayRuntime, def_cls: object, recv: AItem, attr: str, site: StmtId, invoke: InvokeItemFn,
) -> AVal:
    r_cids = (recv[1],) if recv[0] == "cls" else tuple(rt.inst_cls.get(int(recv[1]), ()))  # type: ignore[arg-type]
    out = AVal.bottom()
    for r_cid in r_cids:
        mro = compute_mro(rt, r_cid)
        if def_cls in mro:
            tail = mro[mro.index(def_cls) + 1 :]
            out = out.join(_super_mro_lookup(rt, tail, recv, r_cid, attr, site, invoke))
    return out


def _read_class_attr(
    rt: OverlayRuntime, cid: object, attr: str, site: StmtId, invoke: InvokeItemFn,
) -> AVal:
    meta = rt.cls_meta.get(cid)
    if meta is not None:
        for mit in lookup_mro_attr(rt, meta, attr)[1].items:
            if classify_member_desc(rt, mit) == "data":
                return bind_descriptor_item(rt, mit, ("cls", cid), meta, site, invoke)
    out = AVal.bottom()
    for mit in lookup_mro_attr(rt, cid, attr)[1].items:
        out = out.join(bind_descriptor_item(rt, mit, None, cid, site, invoke))
    if out.items or meta is None:
        return out
    for mit in lookup_mro_attr(rt, meta, attr)[1].items:
        out = out.join(bind_descriptor_item(rt, mit, ("cls", cid), meta, site, invoke))
    return out


def _bind_class_members(
    rt: OverlayRuntime, items: frozenset[AItem], inst_it: AItem, cid: object,
    site: StmtId, invoke: InvokeItemFn,
) -> AVal:
    out = AVal.bottom()
    for x in items:
        out = out.join(bind_descriptor_item(rt, x, inst_it, cid, site, invoke))
    return out


def _read_inst_standard(
    rt: OverlayRuntime, iid: int, cid: object, attr: str, site: StmtId, invoke: InvokeItemFn, raw: bool,
) -> AVal:
    inst_it: AItem = ("inst", iid)
    _, mval = lookup_mro_attr(rt, cid, attr)
    if not raw:
        data_items = frozenset(x for x in mval.items if classify_member_desc(rt, x) == "data")
        if data_items:
            return _bind_class_members(rt, data_items, inst_it, cid, site, invoke)
    wild = rt.read_slot(iid, "attr_any", "*")
    own = rt.read_slot(iid, "attr", attr)
    if own.items or wild.is_open or wild.items:
        return own.join(wild)
    if mval.items:
        return _bind_class_members(rt, mval.items, inst_it, cid, site, invoke)
    if raw:
        return AVal.bottom()
    out = AVal.bottom()
    for fit in lookup_mro_attr(rt, cid, "__getattr__")[1].items:
        out = out.join(invoke(site, fit, [AVal.exact(inst_it), AVal.const(attr)], {}))
    return out


def _read_inst_attr(
    rt: OverlayRuntime, iid: int, attr: str, site: StmtId, raw: bool, invoke: InvokeItemFn,
) -> AVal:
    out = AVal.bottom()
    for cid in tuple(rt.inst_cls.get(iid, ())):
        if not raw:
            owner_c, ga = lookup_mro_attr(rt, cid, "__getattribute__")
            if ga.items and owner_c != "builtins.object":
                for git in ga.items:
                    out = out.join(invoke(site, git, [AVal.exact(("inst", iid)), AVal.const(attr)], {}))
                continue
        out = out.join(_read_inst_standard(rt, iid, cid, attr, site, invoke, raw))
    return out


def _read_single_item_attr(
    rt: OverlayRuntime, site: StmtId, it: AItem, attr: str, raw: bool,
    invoke: InvokeItemFn, init_mod: Callable[[str], None],
) -> AVal:
    spec = _read_special_item_attr(rt, it, attr)
    if spec is not None:
        return spec
    tag = it[0]
    if tag == "mod":
        return _read_module_attr(rt, str(it[1]), attr, site, invoke, init_mod)
    if tag == "super":
        return _read_super_attr(rt, it[1], it[2], attr, site, invoke)  # type: ignore[arg-type]
    if tag == "cls":
        return _read_class_attr(rt, it[1], attr, site, invoke)
    if tag == "inst":
        return _read_inst_attr(rt, int(it[1]), attr, site, raw, invoke)  # type: ignore[arg-type]
    if tag == "stdlib" and it[1] == "builtins.object" and attr in _OBJ_DUNDERS:
        return AVal.exact(("stdlib", f"builtins.object.{attr}"))
    return AVal.bottom()


def read_attr_val(
    rt: OverlayRuntime, site: StmtId, recv: AVal, attr: str, raw: bool,
    invoke: InvokeItemFn, init_mod: Callable[[str], None],
) -> AVal:
    """Resolve `recv.attr` across modules, classes, instances, super proxies, and primitives."""
    if not recv.items:
        return AVal.top() if recv.is_open else AVal.bottom()
    acc = AVal(frozenset(), recv.is_open)
    for it in recv.items:
        acc = acc.join(_read_single_item_attr(rt, site, it, attr, raw, invoke, init_mod))
    rt.record_val(site, acc)
    return acc


def _try_descriptor_set(
    rt: OverlayRuntime, site: StmtId, iid: int, mit: AItem, val: AVal, invoke: InvokeItemFn,
) -> bool:
    if mit[0] == "prop":
        setter = rt.prop_setters.get(int(mit[1]))  # type: ignore[arg-type]
        if setter is not None:
            invoke(site, setter, [AVal.exact(("inst", iid)), val], {})
            return True
        return False
    if mit[0] != "inst":
        return False
    for dcid in rt.inst_cls.get(int(mit[1]), ()):  # type: ignore[arg-type]
        for ds in lookup_mro_attr(rt, dcid, "__set__")[1].items:
            invoke(site, ds, [AVal.exact(mit), AVal.exact(("inst", iid)), val], {})
            return True
    return False


def _try_intercept_inst_store(
    rt: OverlayRuntime, site: StmtId, iid: int, cid: object, attr: str, val: AVal, invoke: InvokeItemFn,
) -> bool:
    owner_s, sa = lookup_mro_attr(rt, cid, "__setattr__")
    if sa.items and owner_s != "builtins.object":
        for sit in sa.items:
            invoke(site, sit, [AVal.exact(("inst", iid)), AVal.const(attr), val], {})
        return True
    for mit in lookup_mro_attr(rt, cid, attr)[1].items:
        if _try_descriptor_set(rt, site, iid, mit, val, invoke):
            return True
    return False


def _rebind_inst_class(rt: OverlayRuntime, iid: int, val: AVal, strong: bool) -> None:
    new_cids = {x[1] for x in val.items if x[0] == "cls"}
    if not new_cids:
        return
    if rt.can_strong_write(iid, strong):
        rt.inst_cls[iid] = set(new_cids)
    else:
        rt.inst_cls.setdefault(iid, set()).update(new_cids)


def _store_inst_attr(
    rt: OverlayRuntime, site: StmtId, iid: int, attr: str, val: AVal,
    raw: bool, strong: bool, invoke: InvokeItemFn,
) -> None:
    if attr == "__class__":
        _rebind_inst_class(rt, iid, val, strong)
        return
    if not raw:
        for cid in tuple(rt.inst_cls.get(iid, ())):
            if _try_intercept_inst_store(rt, site, iid, cid, attr, val, invoke):
                return
    rt.write_slot(iid, "attr", attr, val, strong_ok=strong)


def write_attr_val(
    rt: OverlayRuntime, site: StmtId, recv: AVal, attr: str, val: AVal,
    raw: bool, invoke: InvokeItemFn,
) -> None:
    """Store `recv.attr = val` respecting `__setattr__`, data descriptors, and strong updates."""
    strong = len(recv.items) == 1 and (not recv.is_open)
    for it in recv.items:
        tag = it[0]
        if tag == "inst":
            _store_inst_attr(rt, site, int(it[1]), attr, val, raw, strong, invoke)  # type: ignore[arg-type]
        elif tag == "cls":
            rt.write_slot(it[1], "attr", attr, val, strong_ok=strong)
        elif tag == "func":
            rt.write_slot(("fn_meta", it[1]), "attr", attr, val, strong_ok=strong)
        elif tag == "mod":
            mod = rt.modules_by_qual.get(str(it[1]))
            if mod is not None:
                rt.write_slot(mod.scope_id, "attr", attr, val, strong_ok=strong)


def read_cls_getitem(
    rt: OverlayRuntime, site: StmtId, cid: object, idx: AVal, invoke: InvokeItemFn
) -> AVal:
    """Evaluate `Cls[idx]` via PEP-560 `__class_getitem__` lookup."""
    out = AVal.bottom()
    for cgi in lookup_mro_attr(rt, cid, "__class_getitem__")[1].items:
        fn_it = cgi[1] if cgi[0] in ("classmethod", "staticmethod") else cgi
        out = out.join(invoke(site, fn_it, [AVal.exact(("cls", cid)), idx], {}))  # type: ignore[arg-type]
    return out


def merge_opaque_dicts(rt: OverlayRuntime, vals: list[AVal]) -> AVal:
    """Evaluate `{**d1, **d2}` dictionary merge preserving strong key overwrites."""
    from pythonstan.tcb_core.backfill.closed_entry_state import write_dict_subscr
    did = rt.alloc_id(True)
    rt.dict_keys_order[did] = []
    for dv in vals:
        if len(dv.items) != 1 or dv.is_open:
            return AVal.top()
        it = next(iter(dv.items))
        if it[0] != "dict":
            return AVal.top()
        sdid = int(it[1])  # type: ignore[arg-type]
        for nk in rt.dict_keys_order.get(sdid, ()):
            write_dict_subscr(rt, did, AVal.const(nk), rt.read_slot(sdid, "dkey", nk))
    return AVal.exact(("dict", did))


def slice_seq_items(rt: OverlayRuntime, elems: list[AVal], s_item: AItem) -> AVal:
    """Evaluate tuple/list slicing `seq[lo:hi:step]`."""
    nid = rt.alloc_id(True)
    rt.seq_elems[nid] = list(elems[slice(s_item[1], s_item[2], s_item[3])])  # type: ignore[arg-type]
    rt.seq_mutable[nid] = False
    return AVal.exact(("seq", nid))
