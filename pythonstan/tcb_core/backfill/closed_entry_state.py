"""Abstract domain, heap store, MRO, and container/string operations for closed-entry overlays."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final, TypeAlias

from pythonstan.graph.cfg_model import BlockId, ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, options, protocols
from pythonstan.tcb_core.global_base.oop_mro_processor import linearize_c3_bases
from pythonstan.tcb_core.lattice import intern_table as ids, product_lattice as lattice
from pythonstan.tcb_core.local_refine.interproc_loop_bridge import LoopVerifier

AItem: TypeAlias = tuple[object, ...]
_MAX_ITEMS: Final = 16

STDLIB_EXPORTS: Final = MappingProxyType({
    "functools": frozenset({"partial", "reduce", "singledispatch", "wraps", "lru_cache"}),
    "operator": frozenset({"methodcaller", "attrgetter", "itemgetter", "or_", "add", "truediv"}),
    "contextlib": frozenset({"contextmanager", "asynccontextmanager", "ExitStack", "AsyncExitStack"}),
    "contextvars": frozenset({"ContextVar", "copy_context"}),
    "asyncio": frozenset({"run", "to_thread", "create_task", "gather", "get_running_loop", "get_event_loop"}),
    "dataclasses": frozenset({"dataclass"}),
    "types": frozenset({"new_class", "SimpleNamespace"}),
    "importlib": frozenset({"import_module"}),
})

BUILTIN_NAMES: Final = frozenset({
    "getattr", "setattr", "hasattr", "isinstance", "issubclass", "callable", "len", "vars",
    "type", "object", "super", "next", "anext", "iter", "aiter", "bool", "int", "str", "float",
    "list", "tuple", "set", "dict", "sum", "enumerate", "zip", "sorted", "min", "max", "range", "slice",
    "Exception", "KeyError", "ValueError", "TypeError", "RuntimeError", "AttributeError",
    "TimeoutError", "StopIteration", "StopAsyncIteration", "NotImplemented",
})

@dataclass(frozen=True, slots=True)
class AVal:
    """Bounded disjunctive abstract value over closed-entry abstract items."""
    items: frozenset[AItem] = frozenset()
    is_open: bool = False

    @staticmethod
    def bottom() -> AVal:
        return AVal()

    @staticmethod
    def top() -> AVal:
        return AVal(frozenset(), True)

    @staticmethod
    def exact(item: AItem) -> AVal:
        return AVal(frozenset((item,)), False)

    @staticmethod
    def const(val: object) -> AVal:
        if isinstance(val, float) and math.isnan(val):
            return AVal.exact(("nan",))
        return AVal.exact(("const", val))

    def is_closed(self) -> bool:
        return False if self.is_open else bool(self.items)

    def join(self, other: AVal) -> AVal:
        merged = self.items | other.items
        if len(merged) > _MAX_ITEMS:
            return AVal(frozenset(), True)
        return AVal(merged, True if self.is_open else other.is_open)

def unwrap_const(item: AItem) -> tuple[bool, object]:
    if item[0] == "nan":
        return True, float("nan")
    return (True, item[1]) if item[0] == "const" else (False, None)

def single_str(val: AVal) -> str | None:
    if len(val.items) != 1 or val.is_open:
        return None
    ok, cv = unwrap_const(next(iter(val.items)))
    return cv if (ok and isinstance(cv, str)) else None

@dataclass(slots=True)
class OverlayRuntime:
    """Mutable session-local state for one bounded closed-entry evaluation pass."""
    symbols: protocols.SymbolIndexView
    view: protocols.PointsToGraphView
    intern: ids.SessionInternTable
    norm: lattice.ConstantQuotientNormalizer
    tamper: protocols.TamperIndexView
    ai_opts: options.AbstractInterpOptions
    loop_summarizer: protocols.GatedLoopSummarizer | None
    verify_loop: LoopVerifier | None
    partition_advisor: protocols.GatedPartitionAdvisor | None
    scopes_by_id: dict[ScopeId, ir.IRScopeUnit] = field(default_factory=dict)
    scopes_by_qual: dict[str, ir.IRScopeUnit] = field(default_factory=dict)
    modules_by_qual: dict[str, ir.IRScopeUnit] = field(default_factory=dict)
    class_defs: dict[object, tuple[ScopeId, ir.IRClassDef]] = field(default_factory=dict)
    func_defs: dict[ScopeId, tuple[ScopeId, ir.IRFuncDef]] = field(default_factory=dict)
    heap: dict[tuple[object, str, object], AVal] = field(default_factory=dict)
    cls_bases: dict[object, tuple[object, ...]] = field(default_factory=dict)
    cls_meta: dict[object, object | None] = field(default_factory=dict)
    cls_qual: dict[object, str] = field(default_factory=dict)
    inst_cls: dict[int, set[object]] = field(default_factory=dict)
    inst_site: dict[int, StmtId] = field(default_factory=dict)
    unique_owners: dict[object, bool] = field(default_factory=dict)
    dict_keys_order: dict[int, list[object]] = field(default_factory=dict)
    seq_elems: dict[int, list[AVal]] = field(default_factory=dict)
    seq_mutable: dict[int, bool] = field(default_factory=dict)
    prop_getters: dict[int, AItem] = field(default_factory=dict)
    prop_setters: dict[int, AItem] = field(default_factory=dict)
    sd_registries: dict[int, dict[object, AItem]] = field(default_factory=dict)
    call_targets: dict[StmtId, set[AItem]] = field(default_factory=dict)
    stmt_vals: dict[StmtId, AVal] = field(default_factory=dict)
    loop_verdicts: dict[tuple[ScopeId, BlockId], bool] = field(default_factory=dict)
    multi_joined_args: dict[ScopeId, tuple[list[AVal], dict[str, AVal]]] = field(default_factory=dict)
    partition_decisions: dict[ScopeId, protocols.PartitionStrategy] = field(default_factory=dict)
    initialized_mods: set[str] = field(default_factory=set)
    static_caller_frames: dict[ScopeId, list[dict[str, AVal]]] = field(default_factory=dict)
    active_meta_target: object | None = None
    pending_exc: AVal | None = None
    verified_loop_count: int = 0
    call_depth: int = 0
    next_id: int = 1_000_000
    steps: int = 0
    max_steps: int = 8000

    def alloc_id(self, unique: bool = True) -> int:
        nid = self.next_id
        self.next_id += 1
        self.unique_owners[nid] = unique if self.ai_opts.enable_strong_updates else False
        return nid

    def record_call(self, site: StmtId, item: AItem) -> None:
        if site >= 0 and item[0] in ("func", "bound"):
            self.call_targets.setdefault(site, set()).add(item)

    def record_val(self, site: StmtId, val: AVal) -> None:
        if site >= 0 and val.items:
            prev = self.stmt_vals.get(site)
            self.stmt_vals[site] = val if prev is None else prev.join(val)

    def can_strong_write(self, owner: object, strong_ok: bool) -> bool:
        if not strong_ok or not self.ai_opts.enable_strong_updates:
            return False
        return self.unique_owners.get(owner, True)

    def write_slot(self, owner: object, kind: str, key: object, val: AVal, *, strong_ok: bool = True) -> None:
        hkey = (owner, kind, key)
        if self.can_strong_write(owner, strong_ok) or hkey not in self.heap:
            self.heap[hkey] = val
        else:
            self.heap[hkey] = self.heap[hkey].join(val)

    def read_slot(self, owner: object, kind: str, key: object) -> AVal:
        return self.heap.get((owner, kind, key), AVal.bottom())

def build_runtime_indices(rt: OverlayRuntime) -> None:
    """Populate scope, module, class, and function definition maps."""
    for sid in rt.symbols.scope_ids_in_project():
        unit = rt.symbols.get_scope_unit(sid)
        rt.scopes_by_id[sid] = unit
        rt.scopes_by_qual[unit.qualname] = unit
        if unit.kind is ir.ScopeKind.MODULE:
            rt.modules_by_qual[unit.qualname] = unit
            rt.unique_owners[sid] = True
        elif unit.kind is ir.ScopeKind.CLASS:
            rt.cls_qual[sid] = unit.qualname
            rt.unique_owners[sid] = True
    _index_child_defs(rt)

def _index_child_defs(rt: OverlayRuntime) -> None:
    for unit in rt.scopes_by_id.values():
        for st in unit.stmts:
            if isinstance(st, ir.IRClassDef) and st.child_scope_id in rt.scopes_by_id:
                rt.class_defs[st.child_scope_id] = (unit.scope_id, st)
            elif isinstance(st, ir.IRFuncDef) and st.child_scope_id in rt.scopes_by_id:
                rt.func_defs[st.child_scope_id] = (unit.scope_id, st)

def compute_mro(rt: OverlayRuntime, cls_id: object) -> tuple[object, ...]:
    """Compute C3 MRO for project or dynamic class identifiers."""
    if isinstance(cls_id, str):
        return (cls_id, "builtins.object") if cls_id != "builtins.object" else (cls_id,)
    order = linearize_c3_bases(cls_id, lambda c: rt.cls_bases.get(c, ()))  # type: ignore[arg-type]
    base_seq = tuple(order) if order is not None else (cls_id,)
    return base_seq if "builtins.object" in base_seq else (*base_seq, "builtins.object")

def is_subclass_id(rt: OverlayRuntime, sub_cls: object, target_cls: object) -> bool:
    return True if sub_cls == target_cls else (target_cls in compute_mro(rt, sub_cls))

def lookup_mro_attr(rt: OverlayRuntime, cls_id: object, attr: str) -> tuple[object | None, AVal]:
    """Find first MRO class holding `attr` in its class namespace."""
    obj_hooks = ("__setattr__", "__getattribute__", "__init__", "__new__")
    for base in compute_mro(rt, cls_id):
        if isinstance(base, str):
            if base == "builtins.object" and attr in obj_hooks:
                return base, AVal.exact(("stdlib", f"builtins.object.{attr}"))
            continue
        val = rt.read_slot(base, "attr", attr)
        if val.items:
            return base, val
    return None, AVal.bottom()

def _inst_desc_kind(rt: OverlayRuntime, iid: int) -> str:
    for cid in rt.inst_cls.get(iid, ()):
        if not lookup_mro_attr(rt, cid, "__get__")[1].items:
            continue
        if lookup_mro_attr(rt, cid, "__set__")[1].items or lookup_mro_attr(rt, cid, "__delete__")[1].items:
            return "data"
        return "nondata"
    return "plain"

def classify_member_desc(rt: OverlayRuntime, item: AItem) -> str:
    """Return 'data', 'nondata', or 'plain' for a class attribute item."""
    tag = item[0]
    if tag == "prop":
        return "data"
    if tag in ("func", "classmethod", "staticmethod"):
        return "nondata"
    return _inst_desc_kind(rt, int(item[1])) if tag == "inst" else "plain"  # type: ignore[arg-type]

def _invoke_inst_get(
    rt: OverlayRuntime, item: AItem, inst_item: AItem | None, cls_id: object,
    site: StmtId, invoke: Callable[[StmtId, AItem, list[AVal], dict[str, AVal]], AVal],
) -> AVal:
    ins_arg = AVal.const(None) if inst_item is None else AVal.exact(inst_item)
    for d_cid in rt.inst_cls.get(int(item[1]), ()):  # type: ignore[arg-type]
        _, gval = lookup_mro_attr(rt, d_cid, "__get__")
        for git in gval.items:
            return invoke(site, git, [AVal.exact(item), ins_arg, AVal.exact(("cls", cls_id))], {})
    return AVal.exact(item)

def bind_descriptor_item(
    rt: OverlayRuntime, item: AItem, inst_item: AItem | None, cls_id: object,
    site: StmtId, invoke: Callable[[StmtId, AItem, list[AVal], dict[str, AVal]], AVal],
) -> AVal:
    """Bind a class member or invoke its descriptor `__get__`."""
    tag = item[0]
    if tag == "func":
        extra = item[2:] if len(item) > 2 else ()
        return AVal.exact(item if inst_item is None else ("bound", item[1], inst_item, *extra))
    if tag == "staticmethod":
        return AVal.exact(item[1])  # type: ignore[arg-type]
    if tag == "classmethod":
        fn_it = item[1]
        is_fn = isinstance(fn_it, tuple) and fn_it[0] == "func"
        return AVal.exact(("bound", fn_it[1], ("cls", cls_id)) if is_fn else fn_it)  # type: ignore[arg-type, index]
    if tag == "prop":
        if inst_item is None:
            return AVal.exact(item)
        getter = rt.prop_getters.get(int(item[1]))  # type: ignore[arg-type]
        return invoke(site, getter, [AVal.exact(inst_item)], {}) if getter is not None else AVal.top()
    return _invoke_inst_get(rt, item, inst_item, cls_id, site, invoke) if tag == "inst" else AVal.exact(item)

def _str_zero_arg(s: str, method: str) -> AVal | None:
    return AVal.const(getattr(s, method)()) if method in ("lower", "upper", "strip", "lstrip", "rstrip") else None

def _str_one_arg(rt: OverlayRuntime, s: str, method: str, arg: AVal) -> AVal | None:
    a0 = single_str(arg)
    if a0 is None:
        return None
    if method in ("removeprefix", "removesuffix", "startswith", "endswith"):
        return AVal.const(getattr(s, method)(a0))
    if method in ("split", "partition"):
        sid = rt.alloc_id(True)
        rt.seq_elems[sid] = [AVal.const(p) for p in getattr(s, method)(a0)]
        rt.seq_mutable[sid] = method == "split"
        return AVal.exact(("seq", sid))
    return None

def _str_two_arg(s: str, method: str, a_val: AVal, b_val: AVal) -> AVal | None:
    a0, b0 = single_str(a_val), single_str(b_val)
    return AVal.const(s.replace(a0, b0)) if (method == "replace" and a0 is not None and b0 is not None) else None

def _eval_str_join(rt: OverlayRuntime, sep: str, iterable: AVal) -> AVal | None:
    if len(iterable.items) != 1:
        return None
    it = next(iter(iterable.items))
    if it[0] != "seq":
        return None
    parts: list[str] = []
    for ev in rt.seq_elems.get(int(it[1]), ()):  # type: ignore[arg-type]
        sv = single_str(ev)
        if sv is None:
            return None
        parts.append(sv)
    return AVal.const(sep.join(parts))

def _dispatch_str_method(rt: OverlayRuntime, s: str, method: str, pos: Sequence[AVal]) -> AVal | None:
    if not pos:
        return _str_zero_arg(s, method)
    if len(pos) == 1:
        return _eval_str_join(rt, s, pos[0]) if method == "join" else _str_one_arg(rt, s, method, pos[0])
    return _str_two_arg(s, method, pos[0], pos[1]) if len(pos) == 2 else None

def eval_bound_primitive_method(
    rt: OverlayRuntime, recv: AItem, method: str, pos: Sequence[AVal], site: StmtId
) -> AVal | None:
    """Evaluate string, dict, list, and tuple methods on closed items."""
    del site
    ok, cval = unwrap_const(recv)
    if ok and isinstance(cval, str):
        return _dispatch_str_method(rt, cval, method, pos)
    if recv[0] == "dict":
        return _dispatch_dict_method(rt, int(recv[1]), method, pos)  # type: ignore[arg-type]
    return _dispatch_seq_method(rt, int(recv[1]), method, pos) if recv[0] == "seq" else None  # type: ignore[arg-type]

def normalize_dict_key(rt: OverlayRuntime, item: AItem) -> object | None:
    ok, cv = unwrap_const(item)
    if ok:
        return cv
    if item[0] in ("cls", "func"):
        return item
    if item[0] != "seq":
        return None
    tup: list[object] = []
    for ev in rt.seq_elems.get(int(item[1]), ()):  # type: ignore[arg-type]
        if len(ev.items) != 1:
            return None
        sub = normalize_dict_key(rt, next(iter(ev.items)))
        if sub is None:
            return None
        tup.append(sub)
    return ("tuple_key", tuple(tup))

def _dict_pop(rt: OverlayRuntime, did: int, pos: Sequence[AVal]) -> AVal | None:
    if not (1 <= len(pos) <= 2):
        return None
    cur = read_dict_subscr(rt, did, pos[0], pos[1] if len(pos) == 2 else AVal.bottom())
    nk = normalize_dict_key(rt, next(iter(pos[0].items))) if len(pos[0].items) == 1 else None
    if nk is not None and rt.can_strong_write(did, True):
        rt.heap.pop((did, "dkey", nk), None)
        if nk in (order := rt.dict_keys_order.get(did, [])):
            order.remove(nk)
    elif nk is not None:
        rt.write_slot(did, "dkey_abs", nk, AVal.const(True), strong_ok=False)
    return cur

def _dict_setdefault(rt: OverlayRuntime, did: int, pos: Sequence[AVal]) -> AVal | None:
    if not (1 <= len(pos) <= 2) or len(pos[0].items) != 1:
        return None
    nk = normalize_dict_key(rt, next(iter(pos[0].items)))
    if nk is None:
        return None
    existing = rt.read_slot(did, "dkey", nk)
    if existing.items:
        return existing
    def_v = pos[1] if len(pos) == 2 else AVal.const(None)
    write_dict_subscr(rt, did, pos[0], def_v)
    return def_v

def _dict_update(rt: OverlayRuntime, did: int, pos: Sequence[AVal]) -> AVal | None:
    if len(pos) != 1:
        return None
    for oit in pos[0].items:
        if oit[0] == "dict":
            odid = int(oit[1])  # type: ignore[arg-type]
            for nk in list(rt.dict_keys_order.get(odid, ())):
                if nk not in rt.dict_keys_order.setdefault(did, []):
                    rt.dict_keys_order[did].append(nk)
                rt.write_slot(did, "dkey", nk, rt.read_slot(odid, "dkey", nk))
    return AVal.const(None)

def _dict_seq_view(rt: OverlayRuntime, did: int, vals_only: bool) -> AVal:
    sid = rt.alloc_id(True)
    order = rt.dict_keys_order.get(did, ())
    rt.seq_elems[sid] = [rt.read_slot(did, "dkey", k) if vals_only else AVal.const(k) for k in order]
    rt.seq_mutable[sid] = False
    return AVal.exact(("seq", sid))

def _dispatch_dict_method(rt: OverlayRuntime, did: int, method: str, pos: Sequence[AVal]) -> AVal | None:
    if method == "items" and not pos:
        return AVal.exact(("dict_items_view", did))
    if method in ("values", "keys") and not pos:
        return _dict_seq_view(rt, did, method == "values")
    if method == "get" and 1 <= len(pos) <= 2:
        return read_dict_subscr(rt, did, pos[0], pos[1] if len(pos) == 2 else AVal.const(None))
    fn = {"pop": _dict_pop, "setdefault": _dict_setdefault, "update": _dict_update}.get(method)
    return fn(rt, did, pos) if fn is not None else None

def _seq_pop(rt: OverlayRuntime, sid: int, pos: Sequence[AVal]) -> AVal | None:
    elems = rt.seq_elems.get(sid, [])
    if len(pos) > 1 or not rt.seq_mutable.get(sid, False) or not elems:
        return None
    is_zero = len(pos) == 1 and any(unwrap_const(x) == (True, 0) for x in pos[0].items)
    idx = 0 if is_zero else -1
    return elems.pop(idx) if rt.ai_opts.enable_strong_updates else elems[idx]

def _dispatch_seq_method(rt: OverlayRuntime, sid: int, method: str, pos: Sequence[AVal]) -> AVal | None:
    elems = rt.seq_elems.setdefault(sid, [])
    if method == "append" and len(pos) == 1 and rt.seq_mutable.get(sid, False):
        elems.append(pos[0])
        return AVal.const(None)
    if method == "pop":
        return _seq_pop(rt, sid, pos)
    if method == "index" and len(pos) == 1:
        out = AVal.bottom()
        for i, ev in enumerate(elems):
            if ev.items & pos[0].items:
                out = out.join(AVal.const(i))
        return out if out.items else None
    return None

def write_dict_subscr(rt: OverlayRuntime, did: int, key_val: AVal, val: AVal) -> None:
    if not key_val.is_closed():
        rt.write_slot(did, "dkey_any", "*", val, strong_ok=False)
        return
    strong = len(key_val.items) == 1
    for kit in key_val.items:
        nk = normalize_dict_key(rt, kit)
        if nk is None:
            rt.write_slot(did, "dkey_any", "*", val, strong_ok=False)
        else:
            if nk not in rt.dict_keys_order.setdefault(did, []):
                rt.dict_keys_order[did].append(nk)
            rt.write_slot(did, "dkey", nk, val, strong_ok=strong)

def read_dict_subscr(rt: OverlayRuntime, did: int, key_val: AVal, fallback: AVal | None = None) -> AVal:
    acc = rt.read_slot(did, "dkey_any", "*")
    if not key_val.is_closed():
        for nk in rt.dict_keys_order.get(did, ()):
            acc = acc.join(rt.read_slot(did, "dkey", nk))
        return acc if acc.items else AVal.top()
    for kit in key_val.items:
        nk = normalize_dict_key(rt, kit)
        if nk is None:
            return AVal.top()
        found = rt.read_slot(did, "dkey", nk)
        if found.items:
            acc = acc.join(found)
        if fallback is not None and (not found.items or rt.read_slot(did, "dkey_abs", nk).items):
            acc = acc.join(fallback)
    return acc

def extract_module_dunder_all(mod: ir.IRScopeUnit | None) -> tuple[str, ...]:
    """Extract explicit `__all__ = [...]` string exports from a module IR unit."""
    if mod is None:
        return ()
    if mod.exported_all:
        return mod.exported_all
    consts = {s.target: s.lit_val for s in mod.stmts if isinstance(s, ir.IRAssignConst) and isinstance(s.lit_val, str)}
    for st in mod.stmts:
        if isinstance(st, ir.IRAllocObj) and st.target == "__all__":
            return tuple(consts[v] for v in st.elem_vars if v in consts)
    return ()
