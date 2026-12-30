"""Operator, iterator, context-manager, and exception helpers for closed-entry CFG execution."""

from __future__ import annotations

import operator as py_op
from collections.abc import Callable
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final, TypeAlias

from pythonstan.graph import cfg_model as cfg
from pythonstan.graph.cfg_model import BlockId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.backfill.closed_entry_attr import InvokeItemFn
from pythonstan.tcb_core.backfill.closed_entry_interp import eval_custom_binop
from pythonstan.tcb_core.backfill.closed_entry_state import (
    AItem,
    AVal,
    OverlayRuntime,
    is_subclass_id,
    lookup_mro_attr,
    unwrap_const,
)
from pythonstan.tcb_core.backfill.closed_entry_stdlib import (
    bind_pep570_frame,
    item_classes,
    unpack_seq_items,
)

LoopGateFn: TypeAlias = Callable[[OverlayRuntime, ir.IRScopeUnit, BlockId, dict[str, AVal]], bool]
RunCfgFn: TypeAlias = Callable[..., tuple[AVal, list[AVal], AVal | None]]

_PY_BINOPS: Final = MappingProxyType({
    ops.BinOpKind.ADD: py_op.add,
    ops.BinOpKind.SUB: py_op.sub,
    ops.BinOpKind.MUL: py_op.mul,
    ops.BinOpKind.TRUEDIV: py_op.truediv,
    ops.BinOpKind.FLOORDIV: py_op.floordiv,
    ops.BinOpKind.MOD: py_op.mod,
    ops.BinOpKind.BIT_OR: py_op.or_,
    ops.BinOpKind.BIT_AND: py_op.and_,
    ops.BinOpKind.BIT_XOR: py_op.xor,
    ops.BinOpKind.EQ: py_op.eq,
    ops.BinOpKind.NE: py_op.ne,
    ops.BinOpKind.LT: py_op.lt,
    ops.BinOpKind.LE: py_op.le,
    ops.BinOpKind.GT: py_op.gt,
    ops.BinOpKind.GE: py_op.ge,
})


@dataclass(slots=True)
class ScopeFrame:
    """Mutable local frame during bounded evaluation of one scope invocation."""

    rt: OverlayRuntime
    scope: ir.IRScopeUnit
    locals_map: dict[str, AVal]
    cells: dict[str, int]
    init_mod: Callable[[str], None]
    loop_gate: LoopGateFn
    run_cfg: RunCfgFn
    inv_cb: InvokeItemFn
    yields: list[AVal] = field(default_factory=list)
    active_exc: AVal | None = None
    suppressed_vars: set[str] = field(default_factory=set)
    visit_counts: dict[BlockId, int] = field(default_factory=dict)

def exc_type_val(rt: OverlayRuntime, exc_val: AVal) -> AVal:
    out = AVal.bottom()
    for it in exc_val.items:
        if it[0] in ("cls", "stdlib_cls"):
            out = out.join(AVal.exact(it))
        for cid in item_classes(rt, it):
            out = out.join(AVal.exact(("stdlib_cls" if isinstance(cid, str) else "cls", cid)))
    return out if out.items else AVal.const(None)

def matches_exc_edge(rt: OverlayRuntime, edge: cfg.CFGEdge, exc_val: AVal) -> bool:
    if not edge.caught_exc_names:
        return True
    ecids = [it[1] for it in exc_type_val(rt, exc_val).items if it[0] in ("cls", "stdlib_cls")]
    for ename in edge.caught_exc_names:
        norm_e = ename.replace(":", ".")
        sc = rt.scopes_by_qual.get(norm_e)
        target: object = ename if ename.startswith("builtins.") else (sc.scope_id if sc is not None else ename)
        if any(is_subclass_id(rt, ec, target) for ec in ecids):
            return True
    return False

def route_exc_block(rt: OverlayRuntime, cgraph: cfg.ControlFlowGraph, bid: BlockId, exc_val: AVal) -> BlockId | None:
    exc_edges = cgraph.succs(bid, cfg.EdgeChannel.EXCEPTION)
    for e in exc_edges:
        if e.caught_exc_names and matches_exc_edge(rt, e, exc_val):
            return e.dst
    for e in exc_edges:
        if not e.caught_exc_names and e.dst != cgraph.uncaught_exc_exit_block:
            return e.dst
    return None

def _eval_membership(fr: ScopeFrame, site: StmtId, needle: AVal, container: AVal, negate: bool) -> AVal:
    out = AVal.bottom()
    for cit in container.items:
        if cit[0] == "dict" and needle.is_closed():
            keys = fr.rt.dict_keys_order.get(int(cit[1]), ())  # type: ignore[arg-type]
            for nit in needle.items:
                ok, kv = unwrap_const(nit)
                if ok:
                    out = out.join(AVal.const((kv not in keys) if negate else (kv in keys)))
        elif cit[0] == "inst":
            out = out.join(_inst_contains(fr, site, cit, needle, negate))
    return out if out.items else AVal.top()

def _iter_eq_contains(fr: ScopeFrame, site: StmtId, cit: AItem, needle: AVal, negate: bool) -> AVal:
    it_v = init_iterator(fr, site, AVal.exact(cit), False)
    out = AVal.bottom()
    while True:
        st, elem = step_iterator(fr, site, it_v)
        fr.active_exc = None
        if st != "ok":
            break
        eq_v = eval_binop_val(fr, site, ops.BinOpKind.EQ, needle, elem)
        if ("const", True) in eq_v.items:
            return AVal.const(not negate)
    return out.join(AVal.const(negate))

def _inst_contains(fr: ScopeFrame, site: StmtId, cit: AItem, needle: AVal, negate: bool) -> AVal:
    out = AVal.bottom()
    for clsid in tuple(fr.rt.inst_cls.get(int(cit[1]), ())):  # type: ignore[arg-type]
        cm = lookup_mro_attr(fr.rt, clsid, "__contains__")[1].items
        if not cm:
            out = out.join(_iter_eq_contains(fr, site, cit, needle, negate))
        for mit in cm:
            for ri in fr.inv_cb(site, mit, [AVal.exact(cit), needle], {}).items:
                ok, bv = unwrap_const(ri)
                if ok:
                    out = out.join(AVal.const((not bool(bv)) if negate else bool(bv)))
    return out

def _is_singleton_id_item(it: AItem) -> bool:
    return it[0] in ("cls", "stdlib_cls") or (it[0] == "const" and (it[1] is None or isinstance(it[1], bool)))

def _can_eval_identity(lhs: AVal, rhs: AVal) -> bool:
    if not (lhs.is_closed() and rhs.is_closed()):
        return False
    return all(_is_singleton_id_item(y) for y in rhs.items)

def eval_binop_val(fr: ScopeFrame, site: StmtId, op: ops.BinOpKind, lhs: AVal, rhs: AVal) -> AVal:
    custom = eval_custom_binop(fr.rt, site, op.value, lhs, rhs, fr.inv_cb)
    if custom is not None:
        return custom
    if op in (ops.BinOpKind.IS, ops.BinOpKind.IS_NOT) and _can_eval_identity(lhs, rhs):
        pos_is = op is ops.BinOpKind.IS
        return AVal(frozenset(("const", (x == y) == pos_is) for x in lhs.items for y in rhs.items), False)
    if op in (ops.BinOpKind.IN, ops.BinOpKind.NOT_IN):
        return _eval_membership(fr, site, lhs, rhs, op is ops.BinOpKind.NOT_IN)
    fn = _PY_BINOPS.get(op)
    if fn is None or not lhs.is_closed() or not rhs.is_closed():
        return AVal.top()
    return _eval_const_binop(fn, lhs, rhs)

def _eval_const_binop(fn: Callable[[object, object], object], lhs: AVal, rhs: AVal) -> AVal:
    out = AVal.bottom()
    for lit in lhs.items:
        for rit in rhs.items:
            ok1, v1 = unwrap_const(lit)
            ok2, v2 = unwrap_const(rit)
            if not (ok1 and ok2):
                return AVal.top()
            try:
                out = out.join(AVal.const(fn(v1, v2)))
            except Exception:
                return AVal.top()
    return out

def _collect_gen_iter(fr: ScopeFrame, site: StmtId, it: AItem, elems: list[AVal]) -> None:
    gsc = fr.rt.scopes_by_id.get(it[1])  # type: ignore[arg-type]
    if gsc is None:
        return
    if it[0] == "lazy_gen_fn":
        elems.extend(fr.run_cfg(fr.rt, gsc, dict(it[2]), fr.init_mod, fr.loop_gate)[1])  # type: ignore[arg-type]
        return
    sub = init_iterator(fr, site, it[2], False)  # type: ignore[arg-type]
    elems.extend(fr.run_cfg(fr.rt, gsc, {".0": sub}, fr.init_mod, fr.loop_gate)[1])

def _collect_dict_keys(rt: OverlayRuntime, did: int, elems: list[AVal]) -> None:
    for k in rt.dict_keys_order.get(did, ()):
        if isinstance(k, (str, int)):
            elems.append(AVal.const(k))

def _collect_iter_item(fr: ScopeFrame, site: StmtId, it: AItem, is_async: bool, elems: list[AVal]) -> AVal | None:
    rt, tag = fr.rt, it[0]
    if tag in ("seq", "zip_seq"):
        elems.extend(rt.seq_elems.get(int(it[1]), ()))  # type: ignore[arg-type]
    elif tag == "gen_items":
        elems.extend(it[1])  # type: ignore[arg-type]
    elif tag == "dict":
        _collect_dict_keys(rt, int(it[1]), elems)  # type: ignore[arg-type]
    elif tag == "dict_items_view":
        _expand_dict_items_view(rt, int(it[1]), elems)  # type: ignore[arg-type]
    elif tag in ("lazy_gen_fn", "lazy_gen_exp"):
        _collect_gen_iter(fr, site, it, elems)
    elif tag == "inst":
        return _iter_inst_hook(fr, site, it, is_async)
    return None

def _iter_inst_hook(fr: ScopeFrame, site: StmtId, it: AItem, is_async: bool) -> AVal | None:
    hook = "__aiter__" if is_async else "__iter__"
    for cid in tuple(fr.rt.inst_cls.get(int(it[1]), ())):  # type: ignore[arg-type]
        for mit in lookup_mro_attr(fr.rt, cid, hook)[1].items:
            return fr.inv_cb(site, mit, [AVal.exact(it)], {})
    return None

def _expand_dict_items_view(rt: OverlayRuntime, did: int, elems: list[AVal]) -> None:
    for nk in rt.dict_keys_order.get(did, ()):
        if isinstance(nk, (str, int)):
            tid = rt.alloc_id(True)
            rt.seq_elems[tid] = [AVal.const(nk), rt.read_slot(did, "dkey", nk)]
            elems.append(AVal.exact(("seq", tid)))

def init_iterator(fr: ScopeFrame, site: StmtId, val: AVal, is_async: bool) -> AVal:
    elems: list[AVal] = []
    for it in val.items:
        custom = _collect_iter_item(fr, site, it, is_async, elems)
        if custom is not None:
            return custom
    iid = fr.rt.alloc_id(True)
    fr.rt.seq_elems[iid] = elems
    return AVal.exact(("iter", iid, is_async))

def step_iterator(fr: ScopeFrame, site: StmtId, it_val: AVal) -> tuple[str, AVal]:
    for it in it_val.items:
        if it[0] == "iter":
            buf = fr.rt.seq_elems.get(int(it[1]), [])  # type: ignore[arg-type]
            if buf:
                return "ok", buf.pop(0)
            stop = "builtins.StopAsyncIteration" if it[2] else "builtins.StopIteration"
            ev = AVal.exact(("stdlib_cls", stop))
            fr.active_exc = ev
            return "raise", ev
        if it[0] == "inst":
            for cid in tuple(fr.rt.inst_cls.get(int(it[1]), ())):  # type: ignore[arg-type]
                for mit in lookup_mro_attr(fr.rt, cid, "__next__")[1].items:
                    return "ok", fr.inv_cb(site, mit, [AVal.exact(it)], {})
    ev = AVal.exact(("stdlib_cls", "builtins.StopIteration"))
    fr.active_exc = ev
    return "raise", ev

def _inst_truth(fr: ScopeFrame, site: StmtId, it: AItem) -> set[bool]:
    out: set[bool] = set()
    for cid in tuple(fr.rt.inst_cls.get(int(it[1]), ())):  # type: ignore[arg-type]
        _, bm = lookup_mro_attr(fr.rt, cid, "__bool__")
        if bm.items:
            for bit in bm.items:
                for ri in fr.inv_cb(site, bit, [AVal.exact(it)], {}).items:
                    ok, bv = unwrap_const(ri)
                    out.add(bool(bv) if ok else True)
            continue
        _, lm = lookup_mro_attr(fr.rt, cid, "__len__")
        if lm.items:
            for lit in lm.items:
                for ri in fr.inv_cb(site, lit, [AVal.exact(it)], {}).items:
                    ok, lv = unwrap_const(ri)
                    out.add((lv != 0) if (ok and isinstance(lv, int)) else True)
            continue
        out.add(True)
    return out

def eval_truthiness(fr: ScopeFrame, site: StmtId, val: AVal) -> set[bool]:
    if not val.items or val.is_open:
        return {True, False}
    res: set[bool] = set()
    for it in val.items:
        ok, cv = unwrap_const(it)
        if ok:
            res.add(bool(cv))
        elif it[0] == "seq":
            res.add(bool(fr.rt.seq_elems.get(int(it[1]), ())))  # type: ignore[arg-type]
        elif it[0] == "dict":
            res.add(bool(fr.rt.dict_keys_order.get(int(it[1]), ())))  # type: ignore[arg-type]
        elif it[0] == "inst":
            res.update(_inst_truth(fr, site, it))
        else:
            res.add(True)
    return res or {True, False}

def _enter_gen_cm_item(fr: ScopeFrame, it: AItem, state_key: str | None) -> AVal:
    gen_sc = fr.rt.scopes_by_id.get(it[1])  # type: ignore[arg-type]
    if gen_sc is None:
        return AVal.top()
    bound = bind_pep570_frame(fr.rt, gen_sc, list(it[2]), dict(it[3]), {})  # type: ignore[arg-type]
    if bound is None:
        return AVal.top()
    _, yields, _ = fr.run_cfg(fr.rt, gen_sc, dict(bound), fr.init_mod, fr.loop_gate, stop_at_first_yield=True)
    if state_key is not None:
        fr.locals_map[state_key] = AVal.exact(("cm_gen_active", gen_sc.scope_id, tuple(sorted(bound.items()))))
    return yields[0] if yields else AVal.const(None)

def enter_cm_value(fr: ScopeFrame, site: StmtId, cm_val: AVal, is_async: bool, state_key: str | None) -> AVal:
    out = AVal.bottom()
    hook = "__aenter__" if is_async else "__enter__"
    for it in cm_val.items:
        if it[0] == "cm_inst":
            out = out.join(_enter_gen_cm_item(fr, it, state_key))
        elif it[0] == "exit_stack":
            out = out.join(AVal.exact(it))
        elif it[0] == "inst":
            out = out.join(_enter_inst_cm(fr, site, it, hook))
    return out

def _enter_inst_cm(fr: ScopeFrame, site: StmtId, it: AItem, hook: str) -> AVal:
    out = AVal.bottom()
    for cid in tuple(fr.rt.inst_cls.get(int(it[1]), ())):  # type: ignore[arg-type]
        for eit in lookup_mro_attr(fr.rt, cid, hook)[1].items:
            out = out.join(fr.inv_cb(site, eit, [AVal.exact(it)], {}))
    return out

def exit_cm_value(fr: ScopeFrame, site: StmtId, cm_val: AVal, exc_val: AVal | None, is_async: bool, state_key: str | None) -> bool:
    suppressed = _resume_gen_cm_exit(fr, exc_val, state_key)
    hook = "__aexit__" if is_async else "__exit__"
    for it in cm_val.items:
        if it[0] == "exit_stack":
            for sub in reversed(fr.rt.seq_elems.get(int(it[1]), [])):  # type: ignore[arg-type]
                if exit_cm_value(fr, site, sub, exc_val, bool(it[2]), None):
                    suppressed = True
        elif it[0] == "inst":
            if _invoke_inst_cm_exit(fr, site, it, hook, exc_val):
                suppressed = True
    return suppressed

def _resume_gen_cm_exit(fr: ScopeFrame, exc_val: AVal | None, state_key: str | None) -> bool:
    saved = fr.locals_map.get(state_key) if state_key is not None else None
    if saved is None:
        return False
    suppressed = False
    for sit in saved.items:
        if sit[0] == "cm_gen_active":
            gen_sc = fr.rt.scopes_by_id[sit[1]]  # type: ignore[index]
            _, _, uncaught = fr.run_cfg(fr.rt, gen_sc, dict(sit[2]), fr.init_mod, fr.loop_gate, resume_after_yield_exc=exc_val)  # type: ignore[arg-type]
            if exc_val is not None and uncaught is None:
                suppressed = True
    return suppressed

def _invoke_inst_cm_exit(fr: ScopeFrame, site: StmtId, it: AItem, hook: str, exc_val: AVal | None) -> bool:
    e_arg = exc_val if exc_val is not None else AVal.const(None)
    t_arg = exc_type_val(fr.rt, exc_val) if exc_val is not None else AVal.const(None)
    suppressed = False
    for cid in tuple(fr.rt.inst_cls.get(int(it[1]), ())):  # type: ignore[arg-type]
        for xit in lookup_mro_attr(fr.rt, cid, hook)[1].items:
            r = fr.inv_cb(site, xit, [AVal.exact(it), t_arg, e_arg, AVal.const(None)], {})
            if exc_val is not None and any(unwrap_const(ri) == (True, True) for ri in r.items):
                suppressed = True
    return suppressed


ReadVarFn: TypeAlias = Callable[[ScopeFrame, str], AVal]
WriteVarFn: TypeAlias = Callable[[ScopeFrame, str, AVal], None]

def exec_op_stmt(fr: ScopeFrame, stmt: ops.IROpStmt, rvar: ReadVarFn, wvar: WriteVarFn) -> tuple[str, AVal | None]:
    """Evaluate one IROpStmt node inside `fr`."""
    if isinstance(stmt, ops.IRUnaryOp):
        return _exec_unary_op(fr, stmt, rvar, wvar)
    if isinstance(stmt, (ops.IRBinOp, ops.IRAugAssign)):
        lv = stmt.left_var if isinstance(stmt, ops.IRBinOp) else stmt.base_var
        rv = stmt.right_var if isinstance(stmt, ops.IRBinOp) else stmt.rhs_var
        wvar(fr, stmt.target, eval_binop_val(fr, stmt.stmt_id, stmt.op, rvar(fr, lv), rvar(fr, rv)))
        return "ok", None
    _exec_aux_op_stmt(fr, stmt, rvar, wvar)
    return "ok", None

def _exec_unpack_or_super(fr: ScopeFrame, stmt: ops.IRUnpackSeq | ops.IRSuperResolve, rvar: ReadVarFn, wvar: WriteVarFn) -> None:
    if isinstance(stmt, ops.IRUnpackSeq):
        seq = unpack_seq_items(fr.rt, rvar(fr, stmt.source_var)) or []
        for idx, t in enumerate(stmt.before_targets):
            wvar(fr, t, seq[idx] if idx < len(seq) else AVal.top())
        return
    cval, rval = rvar(fr, stmt.current_cls_var), rvar(fr, stmt.self_or_cls_var)
    sup = AVal(frozenset(("super", c[1], r) for c in cval.items if c[0] == "cls" for r in rval.items), False)
    wvar(fr, stmt.target, sup)

def _exec_aux_op_stmt(fr: ScopeFrame, stmt: ops.IROpStmt, rvar: ReadVarFn, wvar: WriteVarFn) -> None:
    if isinstance(stmt, (ops.IRUnpackSeq, ops.IRSuperResolve)):
        _exec_unpack_or_super(fr, stmt, rvar, wvar)
    elif isinstance(stmt, ops.IRWithEnter):
        yval = enter_cm_value(fr, stmt.stmt_id, rvar(fr, stmt.ctx_var), stmt.is_async, f"$cm_{stmt.ctx_var}")
        if stmt.as_target is not None:
            wvar(fr, stmt.as_target, yval)
    elif isinstance(stmt, ops.IRWithExit):
        _exec_with_exit(fr, stmt, rvar)
    elif isinstance(stmt, ops.IRYieldFromStmt):
        _exec_await_stmt(fr, stmt, rvar, wvar)

def _exec_with_exit(fr: ScopeFrame, stmt: ops.IRWithExit, rvar: ReadVarFn) -> None:
    ev = rvar(fr, stmt.exc_var) if stmt.exc_var is not None else None
    if exit_cm_value(fr, stmt.stmt_id, rvar(fr, stmt.ctx_var), ev, stmt.is_async, f"$cm_{stmt.ctx_var}"):
        if stmt.exc_var is not None:
            fr.suppressed_vars.add(stmt.exc_var)
        fr.active_exc = None

def _exec_await_stmt(fr: ScopeFrame, stmt: ops.IRYieldFromStmt, rvar: ReadVarFn, wvar: WriteVarFn) -> None:
    if stmt.target is None:
        return
    sub = rvar(fr, stmt.subiter_var)
    unw = AVal.bottom()
    for it in sub.items:
        unw = unw.join(fr.rt.read_slot(int(it[1]), "task", "result") if it[0] == "task" else AVal.exact(it))  # type: ignore[arg-type]
    wvar(fr, stmt.target, unw if sub.items else sub)

def _exec_unary_op(fr: ScopeFrame, stmt: ops.IRUnaryOp, rvar: ReadVarFn, wvar: WriteVarFn) -> tuple[str, AVal | None]:
    opd = rvar(fr, stmt.operand_var)
    if stmt.op is ops.UnaryOpKind.ITER_INIT:
        wvar(fr, stmt.target, init_iterator(fr, stmt.stmt_id, opd, stmt.is_async_iteration))
        return "ok", None
    if stmt.op is ops.UnaryOpKind.ITER_NEXT:
        status, nxt = step_iterator(fr, stmt.stmt_id, opd)
        if status == "raise":
            return "raise", nxt
        wvar(fr, stmt.target, nxt)
        return "ok", None
    if stmt.op in (ops.UnaryOpKind.TRUTH, ops.UnaryOpKind.NOT):
        vals = {(not b) if stmt.op is ops.UnaryOpKind.NOT else b for b in eval_truthiness(fr, stmt.stmt_id, opd)}
        wvar(fr, stmt.target, AVal(frozenset(("const", b) for b in vals), False))
    elif stmt.op is ops.UnaryOpKind.USUB:
        wvar(fr, stmt.target, eval_binop_val(fr, stmt.stmt_id, ops.BinOpKind.SUB, AVal.const(0), opd))
    else:
        wvar(fr, stmt.target, opd)
    return "ok", None
