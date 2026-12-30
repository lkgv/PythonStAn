"""PEP-570 binding and builtin reflection/type/collection summaries for closed-entry overlays."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from types import MappingProxyType
from typing import Final, TypeAlias

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.backfill.closed_entry_state import (
    AItem,
    AVal,
    OverlayRuntime,
    is_subclass_id,
    lookup_mro_attr,
    single_str,
    unwrap_const,
    write_dict_subscr,
)

InvokeFn: TypeAlias = Callable[[StmtId, AItem, list[AVal], dict[str, AVal]], AVal]
AttrReadFn: TypeAlias = Callable[[StmtId, AVal, str, bool], AVal]
AttrWriteFn: TypeAlias = Callable[[StmtId, AVal, str, AVal, bool], None]
_CLOSED_BOOL_PAIR: Final = AVal(frozenset((("const", True), ("const", False))), False)
_BUILTIN_TYPE_QUALS: Final = frozenset({"builtins.bool", "builtins.int", "builtins.float", "builtins.str", "builtins.bytes", "builtins.list", "builtins.tuple", "builtins.dict", "builtins.set", "builtins.object", "builtins.type"})
_CALLABLE_TAGS: Final = frozenset({
    "func", "bound", "cls", "stdlib_cls", "stdlib", "partial",
    "methodcaller", "attrgetter", "singledispatch", "acm_factory", "cm_factory",
})
_PRIM_TYPE_MAP: Final = MappingProxyType({
    bool: ("builtins.bool", "builtins.int"),
    int: ("builtins.int",),
    float: ("builtins.float",),
    str: ("builtins.str",),
    bytes: ("builtins.bytes",),
})


def unpack_seq_items(rt: OverlayRuntime, val: AVal) -> list[AVal] | None:
    if len(val.items) != 1 or val.is_open:
        return None
    it = next(iter(val.items))
    if it[0] in ("seq", "zip_seq"):
        return list(rt.seq_elems.get(int(it[1]), ()))  # type: ignore[arg-type]
    if it[0] == "gen_items":
        return list(it[1])  # type: ignore[arg-type]
    return None


def unpack_kw_dict(rt: OverlayRuntime, val: AVal) -> dict[str, AVal] | None:
    if len(val.items) != 1 or val.is_open:
        return None
    it = next(iter(val.items))
    if it[0] != "dict":
        return None
    did = int(it[1])  # type: ignore[arg-type]
    if rt.read_slot(did, "dkey_any", "*").items:
        return None
    out: dict[str, AVal] = {}
    for nk in rt.dict_keys_order.get(did, ()):
        if not isinstance(nk, str):
            return None
        out[nk] = rt.read_slot(did, "dkey", nk)
    return out


def expand_call_args(
    rt: OverlayRuntime, read_var: Callable[[str], AVal], stmt: ir.IRCallStmt
) -> tuple[list[AVal], dict[str, AVal]] | None:
    """Evaluate positional `*args` and keyword `**kwargs` operands."""
    pos: list[AVal] = []
    for vname, starred in stmt.pos_args:
        val = read_var(vname)
        if not starred:
            pos.append(val)
        elif (seq := unpack_seq_items(rt, val)) is not None:
            pos.extend(seq)
        else:
            return None
    kws: dict[str, AVal] = {}
    for key, vname in stmt.kw_args:
        val = read_var(vname)
        if key is not None:
            kws[key] = val
        elif (unpacked := unpack_kw_dict(rt, val)) is not None:
            kws.update(unpacked)
        else:
            return None
    return pos, kws


def _apply_keywords(
    rt: OverlayRuntime, sig: ir.ParamSigSpec, frame: dict[str, AVal], kws: Mapping[str, AVal]
) -> bool:
    kw_accept = set((*sig.pos_or_kw_params, *sig.kwonly_params))
    extras: dict[str, AVal] = {}
    for k, v in kws.items():
        if k in kw_accept:
            if k in frame:
                return False
            frame[k] = v
        elif sig.kwarg_name is not None:
            extras[k] = v
        else:
            return False
    if sig.kwarg_name is not None:
        did = rt.alloc_id(True)
        rt.dict_keys_order[did] = []
        for k, v in extras.items():
            write_dict_subscr(rt, did, AVal.const(k), v)
        frame[sig.kwarg_name] = AVal.exact(("dict", did))
    return True


def _fill_frame_defaults(
    rt: OverlayRuntime, callee: ir.IRScopeUnit, sig: ir.ParamSigSpec,
    frame: dict[str, AVal], defaults: Mapping[str, AVal],
) -> dict[str, AVal] | None:
    def_vars = dict(sig.default_init_vars)
    parent = rt.scopes_by_id.get(callee.parent_scope_id) if callee.parent_scope_id is not None else None
    for p in (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params):
        if p in frame:
            continue
        if p in defaults:
            frame[p] = defaults[p]
            continue
        dvar = def_vars.get(p)
        dval = rt.read_slot(parent.scope_id, "attr", dvar) if (dvar is not None and parent is not None) else AVal.bottom()
        if not dval.items:
            return None
        frame[p] = dval
    return frame


def bind_pep570_frame(
    rt: OverlayRuntime, callee: ir.IRScopeUnit, pos: Sequence[AVal],
    kws: Mapping[str, AVal], defaults: Mapping[str, AVal],
) -> dict[str, AVal] | None:
    """Bind evaluated positional and keyword values following PEP-570 (including `/` isolation)."""
    sig = callee.param_sig
    if sig is None:
        return {}
    pos_names = (*sig.posonly_params, *sig.pos_or_kw_params)
    if len(pos) > len(pos_names) and sig.vararg_name is None:
        return None
    frame = dict(zip(pos_names, pos, strict=False))
    if sig.vararg_name is not None:
        tid = rt.alloc_id(True)
        rt.seq_elems[tid] = list(pos[len(pos_names) :])
        rt.seq_mutable[tid] = False
        frame[sig.vararg_name] = AVal.exact(("seq", tid))
    if not _apply_keywords(rt, sig, frame, kws):
        return None
    return _fill_frame_defaults(rt, callee, sig, frame, defaults)


def item_classes(rt: OverlayRuntime, item: AItem) -> tuple[object, ...]:
    tag = item[0]
    if tag == "inst":
        return tuple(rt.inst_cls.get(int(item[1]), ()))  # type: ignore[arg-type]
    if tag in ("dict", "vars_proxy"):
        return ("builtins.dict",)
    if tag == "seq":
        return ("builtins.list" if rt.seq_mutable.get(int(item[1]), False) else "builtins.tuple",)  # type: ignore[arg-type]
    if tag == "nan":
        return ("builtins.float",)
    if tag == "const":
        return _PRIM_TYPE_MAP.get(type(item[1]), ())
    return ()


def target_class_ids(rt: OverlayRuntime, target_val: AVal) -> list[object] | None:
    if target_val.is_open or not target_val.items:
        return None
    out: list[object] = []
    for it in target_val.items:
        if it[0] in ("cls", "stdlib_cls") or (it[0] == "stdlib" and it[1] in _BUILTIN_TYPE_QUALS):
            out.append(it[1])
        elif it[0] == "seq":
            for ev in rt.seq_elems.get(int(it[1]), ()):  # type: ignore[arg-type]
                sub = target_class_ids(rt, ev)
                if sub is None:
                    return None
                out.extend(sub)
        else:
            return None
    return out


def _has_virtual_protocol_hook(rt: OverlayRuntime, tc: object) -> bool:
    if not isinstance(tc, int):
        return False
    cls_sc = rt.scopes_by_id.get(tc)
    cdef = rt.class_defs.get(tc)
    if cdef is not None and len(rt.cls_bases.get(tc, ())) < len(cdef[1].base_vars):
        return True
    meta = rt.cls_meta.get(tc)
    if isinstance(meta, int) and any(lookup_mro_attr(rt, meta, h)[1].items for h in ("__instancecheck__", "__subclasscheck__")):
        return True
    return cls_sc is not None and any(lookup_mro_attr(rt, tc, h)[1].items for h in ("__subclasshook__",))


def eval_isinstance(rt: OverlayRuntime, pos: Sequence[AVal]) -> AVal:
    tcls = target_class_ids(rt, pos[1]) if (len(pos) == 2 and pos[0].is_closed()) else None
    if tcls is None or any(_has_virtual_protocol_hook(rt, tc) for tc in tcls):
        return _CLOSED_BOOL_PAIR
    out = AVal.bottom()
    for it in pos[0].items:
        hit = any(is_subclass_id(rt, c, tc) for c in item_classes(rt, it) for tc in tcls)
        out = out.join(AVal.const(hit))
    return out


def eval_issubclass(rt: OverlayRuntime, pos: Sequence[AVal]) -> AVal:
    tcls = target_class_ids(rt, pos[1]) if (len(pos) == 2 and pos[0].is_closed()) else None
    if tcls is None or any(_has_virtual_protocol_hook(rt, tc) for tc in tcls):
        return _CLOSED_BOOL_PAIR
    out = AVal.bottom()
    for it in pos[0].items:
        if it[0] not in ("cls", "stdlib_cls"):
            return _CLOSED_BOOL_PAIR
        out = out.join(AVal.const(any(is_subclass_id(rt, it[1], tc) for tc in tcls)))
    return out


def _is_item_callable(rt: OverlayRuntime, it: AItem) -> bool:
    if it[0] in _CALLABLE_TAGS:
        return True
    if it[0] != "inst":
        return False
    return any(bool(lookup_mro_attr(rt, cid, "__call__")[1].items) for cid in rt.inst_cls.get(int(it[1]), ()))  # type: ignore[arg-type]


def eval_callable(rt: OverlayRuntime, pos: Sequence[AVal]) -> AVal:
    if len(pos) != 1 or not pos[0].items:
        return _CLOSED_BOOL_PAIR
    return AVal(frozenset(("const", _is_item_callable(rt, x)) for x in pos[0].items), False)


def _eval_getattr(pos: Sequence[AVal], site: StmtId, raw: bool, read_attr: AttrReadFn) -> AVal:
    if not (2 <= len(pos) <= 3):
        return AVal.top()
    acc = AVal.bottom()
    for nit in pos[1].items:
        ok, s = unwrap_const(nit)
        if not (ok and isinstance(s, str)):
            return AVal.top()
        got = read_attr(site, pos[0], s, raw)
        if got.items:
            acc = acc.join(got)
        elif len(pos) == 3:
            acc = acc.join(pos[2])
    return acc


def _eval_setattr(pos: Sequence[AVal], site: StmtId, raw: bool, write_attr: AttrWriteFn) -> AVal:
    if len(pos) != 3:
        return AVal.top()
    for nit in pos[1].items:
        ok, s = unwrap_const(nit)
        if ok and isinstance(s, str):
            write_attr(site, pos[0], s, pos[2], raw)
    return AVal.const(None)


def _eval_hasattr(pos: Sequence[AVal], site: StmtId, read_attr: AttrReadFn) -> AVal:
    if len(pos) != 2 or not pos[0].items:
        return _CLOSED_BOOL_PAIR
    acc = AVal.bottom()
    for oit in pos[0].items:
        for nit in pos[1].items:
            ok, s = unwrap_const(nit)
            if not (ok and isinstance(s, str)):
                return _CLOSED_BOOL_PAIR
            acc = acc.join(AVal.const(bool(read_attr(site, AVal.exact(oit), s, False).items)))
    return acc if acc.items else _CLOSED_BOOL_PAIR


def eval_reflection_call(
    name: str, pos: Sequence[AVal], site: StmtId, read_attr: AttrReadFn, write_attr: AttrWriteFn
) -> AVal:
    if name in ("builtins.getattr", "builtins.object.__getattribute__"):
        return _eval_getattr(pos, site, name.endswith("__getattribute__"), read_attr)
    if name in ("builtins.setattr", "builtins.object.__setattr__"):
        return _eval_setattr(pos, site, name.endswith("__setattr__"), write_attr)
    return _eval_hasattr(pos, site, read_attr)


def _populate_dyn_cls_ns(
    rt: OverlayRuntime, dcid: int, is_type3: bool, pos: Sequence[AVal], site: StmtId, invoke: InvokeFn
) -> dict[str, AVal]:
    if is_type3:
        for k, v in (unpack_kw_dict(rt, pos[2]) or {}).items():
            rt.write_slot(dcid, "attr", k, v)
        return {}
    ns_did = rt.alloc_id(True)
    rt.dict_keys_order[ns_did] = []
    if len(pos) >= 4:
        for ebit in pos[3].items:
            invoke(site, ebit, [AVal.exact(("dict", ns_did))], {})
    for k, v in (unpack_kw_dict(rt, AVal.exact(("dict", ns_did))) or {}).items():
        rt.write_slot(dcid, "attr", k, v)
    return (unpack_kw_dict(rt, pos[2]) or {}) if len(pos) >= 3 else {}


def _synthesize_dyn_class(
    rt: OverlayRuntime, is_type3: bool, pos: Sequence[AVal], site: StmtId, invoke: InvokeFn
) -> AVal:
    dcid = -rt.alloc_id(True)
    rt.cls_qual[dcid] = single_str(pos[0]) or f"dyn_cls:{-dcid}"
    bases = target_class_ids(rt, pos[1]) or []
    rt.cls_bases[dcid] = tuple(bases)
    cls_kw = _populate_dyn_cls_ns(rt, dcid, is_type3, pos, site, invoke)
    for b in bases:
        _, hval = lookup_mro_attr(rt, b, "__init_subclass__")
        for hit in hval.items:
            fn_it = hit[1] if hit[0] in ("classmethod", "staticmethod") else hit
            invoke(site, fn_it, [AVal.exact(("cls", dcid))], cls_kw)  # type: ignore[arg-type]
    return AVal.exact(("cls", dcid))


def eval_type_or_new_class(
    rt: OverlayRuntime, name: str, pos: Sequence[AVal], site: StmtId, invoke: InvokeFn
) -> AVal:
    if name == "builtins.type" and len(pos) == 1:
        out = AVal.bottom()
        for it in pos[0].items:
            for cid in item_classes(rt, it):
                out = out.join(AVal.exact(("stdlib_cls" if isinstance(cid, str) else "cls", cid)))
        return out if out.items else AVal.top()
    if name == "builtins.type" and len(pos) == 3:
        return _synthesize_dyn_class(rt, True, pos, site, invoke)
    if name == "types.new_class" and 2 <= len(pos) <= 4:
        return _synthesize_dyn_class(rt, False, pos, site, invoke)
    return AVal.top()


def _len_single_item(rt: OverlayRuntime, site: StmtId, it: AItem, invoke: InvokeFn) -> AVal:
    ok, cv = unwrap_const(it)
    if ok and isinstance(cv, (str, bytes)):
        return AVal.const(len(cv))
    if it[0] == "seq":
        return AVal.const(len(rt.seq_elems.get(int(it[1]), ())))  # type: ignore[arg-type]
    if it[0] == "dict":
        return AVal.const(len(rt.dict_keys_order.get(int(it[1]), ())))  # type: ignore[arg-type]
    if it[0] != "inst":
        return AVal.bottom()
    out = AVal.bottom()
    for cid in rt.inst_cls.get(int(it[1]), ()):  # type: ignore[arg-type]
        for lit in lookup_mro_attr(rt, cid, "__len__")[1].items:
            out = out.join(invoke(site, lit, [AVal.exact(it)], {}))
    return out


def eval_builtin_len(rt: OverlayRuntime, site: StmtId, pos: Sequence[AVal], invoke: InvokeFn) -> AVal:
    if len(pos) != 1:
        return AVal.top()
    out = AVal.bottom()
    for it in pos[0].items:
        out = out.join(_len_single_item(rt, site, it, invoke))
    return out if out.items else AVal.top()


def eval_zip_or_enum(rt: OverlayRuntime, pos: Sequence[AVal], is_enum: bool) -> AVal:
    s0 = unpack_seq_items(rt, pos[0]) if pos else None
    if s0 is None:
        return AVal.top()
    s1 = [AVal.const(i) for i in range(len(s0))] if is_enum else (unpack_seq_items(rt, pos[1]) if len(pos) == 2 else None)
    if s1 is None:
        return AVal.top()
    lhs_seq, rhs_seq = (s1, s0) if is_enum else (s0, s1)
    pairs: list[AVal] = []
    for a, b in zip(lhs_seq, rhs_seq, strict=False):
        tid = rt.alloc_id(True)
        rt.seq_elems[tid] = [a, b]
        rt.seq_mutable[tid] = False
        pairs.append(AVal.exact(("seq", tid)))
    oid = rt.alloc_id(True)
    rt.seq_elems[oid] = pairs
    rt.seq_mutable[oid] = False
    return AVal.exact(("zip_seq", oid))


def eval_closed_importlib(
    rt: OverlayRuntime, pos: Sequence[AVal], init_mod: Callable[[str], None]
) -> AVal:
    if not (1 <= len(pos) <= 2) or not pos[0].is_closed():
        return AVal.top()
    mname = single_str(pos[0])
    if mname is None:
        return AVal.top()
    if mname.startswith(".") and len(pos) == 2 and (pkg := single_str(pos[1])) is not None:
        mname = pkg + mname
    if mname not in rt.modules_by_qual:
        return AVal.top()
    init_mod(mname)
    return AVal.exact(("mod", mname))
