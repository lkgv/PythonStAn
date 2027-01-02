"""Recover invocation chains where a subscription feeds a callback parameter.

Follow one physical collection through insertion, iteration and callback
invocation. A separate, bound caller of the dispatcher must supply the
actuals. This establishes a conditional positive path only.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.indirection_v31 import backward as b
from pythonstan.tcb_core.gates.indirection_v31.p03_support import (
    Proposal,
    Step,
    _span,
    qlast,
    terminal,
)
from pythonstan.tcb_core.ir_ops import IRUnaryOp, UnaryOpKind


@dataclass(frozen=True, slots=True)
class Chain:
    packets: tuple = ()
    path: tuple = ()
    issues: frozenset[str] = frozenset({"host-activation"})

    def append(self, *steps, issues=()):
        return Chain(
            self.packets, tuple(dict.fromkeys((*self.path, *steps))), self.issues.union(issues)
        )

    def extend(self, packet):
        return Chain(
            (*self.packets, packet),
            tuple(dict.fromkeys((*self.path, *packet.steps))),
            self.issues.union(packet.gaps),
        )

    def event(self, ss, kind):
        f = self.packets[-1].frame
        u, st = ss.w.layout[f.site]
        target = ss.w.units[f.uid]
        return Proposal(
            u.qualname,
            target.qualname,
            _span(st),
            st.stmt_id,
            kind,
            "conditional",
            self.path,
            tuple(sorted(self.issues)),
        )

    @property
    def env(self):
        return tuple(x.frame for x in self.packets)


def step(key, op, name):
    return Step(key, op.stmt_id, name)


def bare(ss, u, raw):
    scope = ss.scope_for(u, raw)
    return (
        scope
        and scope.kind is ir.ScopeKind.MODULE
        and raw not in scope.local_vars
        and not ss.writes.get((scope.scope_id, raw))
        and scope.qualname not in ss.wild
    )


def source(ss, u, name):
    mod = ss.scope_for(u, name)
    if not mod or mod.kind is not ir.ScopeKind.MODULE or (mod.qualname, name) in ss.unstable:
        return None
    create = ss.defined(mod, name)
    if isinstance(create, ir.IRAllocObj) and create.alloc_kind == "list" and not create.elem_vars:
        return create, "append"
    if (
        not terminal(create)
        or create.func_var not in ("list", "set")
        or not bare(ss, mod, create.func_var)
    ):
        return None
    if create.pos_args or create.kw_args:
        return None
    return create, "add" if create.func_var == "set" else "append"


def unpack(ss, u, op):
    """Read a unique synchronous FOR target and its actual iterator."""
    assignment = ss.defined(u, op.func_var)
    if not isinstance(assignment, ir.IRCopyVar):
        return
    item = ss.defined(u, assignment.source)
    if (
        not isinstance(item, IRUnaryOp)
        or item.op is not UnaryOpKind.ITER_NEXT
        or item.is_async_iteration
    ):
        return
    itr = ss.defined(u, item.operand_var)
    if (
        not isinstance(itr, IRUnaryOp)
        or itr.op is not UnaryOpKind.ITER_INIT
        or itr.is_async_iteration
    ):
        return
    if not (_span(item)[:2] <= _span(op)[:2] and _span(op)[2:] <= _span(item)[2:]):
        return
    if not ss.pos[assignment.stmt_id] < ss.pos[op.stmt_id]:
        return
    return itr, item, assignment


def origin(ss, u, op):
    loop = unpack(ss, u, op)
    if not loop:
        return
    itr, item, assign = loop
    raw = itr.operand_var
    copy = ss.defined(u, raw)
    steps = ()
    if (
        terminal(copy)
        and copy.func_var in {"set", "tuple", "list", "frozenset"}
        and bare(ss, u, copy.func_var)
    ):
        if copy.kw_args or len(copy.pos_args) != 1 or copy.pos_args[0][1]:
            return
        if ss.uses.get((u.scope_id, raw)) != [itr]:
            return
        raw = copy.pos_args[0][0]
        steps = (step("copy-collection", copy, copy.func_var),)
    pair = source(ss, u, raw)
    if not pair:
        return
    root, _verb = pair
    if changed(ss, u, raw, itr):
        return
    return root.stmt_id, (
        *steps,
        step("iterate", itr, raw),
        step("next", item, assign.target),
        step("element", assign, assign.target),
    )


def changed(ss, u, raw, stop, *, after=False):
    for use in ss.uses.get((u.scope_id, raw), ()):
        if (ss.pos[use.stmt_id] > ss.pos[stop.stmt_id]) != after:
            continue
        if isinstance(use, ir.IRLoadAttr) and use.attr_name in (
            "clear",
            "remove",
            "discard",
            "pop",
            "difference_update",
            "intersection_update",
        ):
            return True
    return False


def deposit(ss, u, op):
    if (
        len(op.pos_args) != 1
        or op.kw_args
        or op.pos_args[0][1]
        or u.kind is not ir.ScopeKind.FUNCTION
    ):
        return
    raw = op.pos_args[0][0]
    if raw not in ss._params.get(u.scope_id, ()) or ss.written(u, raw, op.stmt_id):
        return
    load = ss.defined(u, op.func_var)
    if not isinstance(load, ir.IRLoadAttr) or load.attr_name not in {"add", "append"}:
        return
    pair = source(ss, u, load.base_var)
    if not pair or pair[1] != load.attr_name or changed(ss, u, load.base_var, op, after=True):
        return
    root = pair[0]
    return (
        root.stmt_id,
        raw,
        (
            step("collection", root, u.module_qualname + "." + load.base_var),
            step("writer", load, load.attr_name),
            step("subscription", op, raw),
        ),
    )


def identities(ss, u, op, env=(), *, target=None):
    for t in ss.read(u, op.func_var, env, op.stmt_id):
        data = b.endpoint(ss, t)
        if not data or (target is not None and data[0] is not target):
            continue
        fn, receiver, _ = data
        packet = b.apply(ss, u, op, fn, receiver, None, t)
        if packet:
            yield packet


def attachments(ss, u, op, hook, arg, steps):
    for packet in identities(ss, u, op, target=hook):
        val = dict(packet.frame.actuals).get(arg)
        if not val:
            continue
        for cb in ss.resolve(val, (), 12):
            if cb.kind != "fn" or not b.endpoint(ss, cb):
                continue
            proof = Chain().append(
                *cb.path, issues=(*cb.gaps, "subscription-order", "mutable-collection")
            )
            yield cb, proof.extend(packet).append(*steps)


class Subscribers:
    def __init__(self, ss):
        self.ss = ss
        self.stats = ss.stats
        self.nominations = defaultdict(list)
        self.hooks = defaultdict(list)
        self.uses = defaultdict(list)
        for u, op in ss.calls:
            if op.stmt_id in u.compiler_only_dispatch_ids:
                continue
            self.nominations[b._label(ss, u, op)].append((u, op))
            if ss.call(u, op) is None:
                continue
            site = deposit(ss, u, op)
            if site:
                root, arg, steps = site
                self.hooks[root].append((u, arg, steps))
            if loop := origin(ss, u, op):
                self.uses[loop[0]].append((u, op, loop[1]))

    def subscribers(self, root):
        ss = self.ss
        for hook, arg, steps in self.hooks[root][:32]:
            for u, op in self.nominations[qlast(hook.qualname)][:256]:
                if u is hook:
                    continue
                self.stats["subscription_inputs"] += 1
                yield from attachments(ss, u, op, hook, arg, steps)

    def roots(self, unit):
        ss = self.ss
        for u, op in self.nominations[qlast(unit.qualname)][:128]:
            if u is unit or ss.call(u, op) is None:
                continue
            self.stats["dispatch_inputs"] += 1
            yield from identities(ss, u, op, target=unit)

    def activate(self):
        ss = self.ss
        for root in sorted(self.hooks.keys() & self.uses.keys()):
            active = list(self.subscribers(root))
            if not active:
                continue
            self.stats["subscription_roots"] += 1
            for u, op, steps in self.uses[root][:32]:
                for source in self.roots(u):
                    for cb, trace in active[:128]:
                        data = b.endpoint(ss, cb)
                        actual = b.apply(ss, u, op, *data[:2], None, cb)
                        if not actual:
                            continue
                        self.stats["subscription_activation"] += 1
                        yield trace.extend(source).append(*steps).extend(actual)

    def successors(self, chain):
        ss = self.ss
        frame = chain.packets[-1].frame
        u = ss.w.units[frame.uid]
        for op in u.stmts:
            if not terminal(op) or not b._readable(ss, u, op):
                continue
            if not b._depends(ss, u, op.func_var, op.stmt_id):
                continue
            for packet in identities(ss, u, op, chain.env):
                if any(p.operation == "actual" and p.site == frame.site for p in packet.steps):
                    yield chain.extend(packet)
