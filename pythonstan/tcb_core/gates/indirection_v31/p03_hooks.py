"""Narrow subclass registration with literal keys and explicit store sites.

The class declaration is a source trigger. Calling the implicit hook, reaching
the store and retaining its contents remain unverified runtime obligations.
"""

from __future__ import annotations

from pythonstan.tcb_core.gates.indirection_v31.p03_support import (
    MAX_KEYS,
    Frame,
    Token,
    _span,
    first,
    ir,
    qlast,
    unique,
)
from pythonstan.tcb_core.ir_ops import IRUnaryOp, UnaryOpKind


def iterations(s, fn, store, frame):
    """Replay only direct for-name in cls.literal_list or cls.literal_tuple."""
    loops = []
    for op in fn.stmts:
        if (
            not isinstance(op, IRUnaryOp)
            or op.op is not UnaryOpKind.ITER_NEXT
            or op.is_async_iteration
        ):
            continue
        start, stop = _span(op)[:2], _span(op)[2:]
        if start <= _span(store)[:2] and _span(store)[2:] <= stop:
            loops.append(op)
    if not loops:
        yield frame
        return
    nxt = unique(loops)
    if not nxt:
        return
    it = s.defined(fn, nxt.operand_var)
    if not isinstance(it, IRUnaryOp) or it.op is not UnaryOpKind.ITER_INIT or it.is_async_iteration:
        return
    load = s.defined(fn, it.operand_var)
    if not isinstance(load, ir.IRLoadAttr) or load.base_var != first(fn):
        return
    copy = unique(s.uses.get((fn.scope_id, nxt.target), ()))
    if (
        not isinstance(copy, ir.IRCopyVar)
        or copy.source != nxt.target
        or s.defined(fn, copy.target) is not copy
    ):
        return
    if not (
        s.pos[load.stmt_id]
        < s.pos[it.stmt_id]
        < s.pos[nxt.stmt_id]
        < s.pos[copy.stmt_id]
        < s.pos[store.stmt_id]
    ):
        return
    seq = unique(s.read(fn, load.target, (frame,), it.stmt_id, 10))
    if not seq or seq.kind != "sequence":
        return
    refs, env = seq.data
    if len(refs) > 16:
        return
    for ref in refs:
        value = unique(s.resolve(ref, env, 6))
        if not value or value.kind != "str":
            continue
        proof = value.via(seq).hop("iter-init", it.stmt_id, load.attr_name)
        proof = proof.hop("iter-next", nxt.stmt_id, copy.target, "iteration-order")
        yield frame._replace(iteration=(copy.stmt_id, proof))


def setup_hooks(s):
    """Use only an unambiguous single, source-declared base and bound class."""
    if not any(qlast(s.w.units[uid].qualname) == "__init_subclass__" for uid in s.registrar):
        return
    counts = {}
    for cls in sorted(s.class_nodes):
        unit = s.known[cls]
        host = s.owner(unit)
        decl = s.defs.get(unit.scope_id)
        if (
            not host
            or host.kind is not ir.ScopeKind.MODULE
            or not isinstance(decl, ir.IRClassDef)
            or len(decl.base_vars) != 1
            or decl.metaclass_var
            or decl.keyword_vars
            or decl.decorator_vars
            or s.defined(host, decl.target_var) is not decl
            or not s.w.lineage_ok(cls)
        ):
            continue
        order = s.order(cls)
        if len(order) < 2:
            continue
        base = order[1]
        handler = s.member(base, "__init_subclass__")
        if not handler or handler.binding not in ("method", "classmethod") or handler.guarded:
            continue
        fn = handler.scope
        if (
            fn.scope_id not in s.registrar
            or not first(fn)
            or s.writes.get((fn.scope_id, first(fn)))
        ):
            continue
        truebase = unique(s.read(host, decl.base_vars[0], (), decl.stmt_id, 12))
        if not truebase or truebase.kind != "class" or truebase.name != base:
            continue
        if counts.get(fn.scope_id, 0) >= MAX_KEYS:
            s.stats["hook_limit"] += 1
            continue
        counts[fn.scope_id] = counts.get(fn.scope_id, 0) + 1
        child = Token("class", cls).hop("class", decl.stmt_id, cls)
        frame = s.bind(host, decl, fn, child, supplied=())
        if not isinstance(frame, Frame):
            continue
        receipt = child.via(truebase).hop("subclass-hook", s.defs[fn.scope_id].stmt_id, fn.qualname)
        receipt = receipt.hop("subclass-registration", decl.stmt_id, cls, "implicit-hook")
        for store, mode in s.registrar[fn.scope_id]:
            if mode != "store":
                continue
            for current in iterations(s, fn, store, frame):
                env = (current,)
                val = unique(s.read(fn, store.value_var, env, store.stmt_id, 10))
                if not val or val.kind != "class" or val.name != cls:
                    continue
                key, source = s._key(fn, store.index_var, env, store.stmt_id, 18)
                if key is None or key[0] != "str" or not source:
                    continue
                s._register(fn, store, mode, env, receipt, hook=True)
