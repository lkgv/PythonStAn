"""Demand-driven proof of callback, class and loader paths through caller packets.

Each input is an indirect call. Ask for a producing caller only for parameters on
the callee-expression slice. Each invocation owns its successful binder plan.
The concrete expansion shapes are never pooled across callers. The result is
a conditional path only. A reaching activation would require a separate check.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.indirection_v31.operand_links import OperandLinks
from pythonstan.tcb_core.gates.indirection_v31.p03_dynamic import marked
from pythonstan.tcb_core.gates.indirection_v31.p03_support import (
    Frame,
    Proposal,
    Ref,
    Step,
    Token,
    _span,
    qlast,
)
from pythonstan.tcb_core.gates.indirection_v31.registry_table import Scanner
from pythonstan.tcb_core.gates.witness_search_v31 import first
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingPlan,
    CallArguments,
)


@dataclass(frozen=True, slots=True)
class Bound:
    frame: Frame
    args: tuple
    keys: tuple
    steps: tuple
    gaps: tuple


def _readable(ss, u, st):
    return st.stmt_id not in u.compiler_only_dispatch_ids and ss.call(u, st) is not None


def _label(ss, u, call):
    st = ss.defined(u, call.func_var)
    if isinstance(st, ir.IRLoadAttr):
        return st.attr_name
    imp = ss.lens.imports.get(u.module_qualname, {}).get(call.func_var)
    return qlast(imp) if imp else call.func_var


def _named(ss, t, label):
    m = ss.member(t.name, label)
    if not m or m.binding not in ("method", "classmethod", "staticmethod"):
        return None
    return m


def endpoint(ss, token):
    if token.kind == "fn":
        fn = ss.known.get(token.name)
        if fn and fn.kind is ir.ScopeKind.FUNCTION:
            return fn, token.data[0], "function"
    if token.kind == "class":
        m = _named(ss, token, "__init__")
        if m and m.binding == "method":
            return m.scope, Token("object", token.name), "initializer"
    if token.kind == "object":
        m = _named(ss, token, "__call__")
        if m and m.binding == "method":
            return m.scope, token, "callable"
    return None


def _signature(ss, u, op, fn, receiver, args, kw):
    """Apply the native binder with one identity per physical operand."""
    sig = fn.param_sig
    if not sig or len(args) + len(kw) > 96:
        return None
    refs = OperandLinks()
    mark = refs.mark

    actual = CallArguments(tuple(mark(x) for x in args), tuple((k, mark(x)) for k, x in kw))
    defaults = {raw: mark(Ref(fn.parent_scope_id, raw, None)) for _, raw in sig.default_init_vars}
    ss.stats["native_binds"] += 1
    plan = ss.binder.bind_call_arguments(
        sig, actual, defaults, bound_self=mark(receiver) if receiver is not None else None
    )
    if not isinstance(plan, BindingPlan):
        ss.stats["rejected_arity"] += 1
        return None
    frame = Frame(fn.scope_id, op.stmt_id, refs.named(plan.named))
    varargs = refs.positional(plan.varargs[1]) if plan.varargs else ()
    kwargs = refs.named(plan.kwargs[1]) if plan.kwargs else ()
    return frame, varargs, kwargs


def _carried(ss, u, op, packet, name, kind):
    if packet and packet.frame.uid == u.scope_id:
        prior = u.param_sig
        expected = prior.vararg_name if kind == "tuple" else prior.kwarg_name
        if (
            name == expected
            and not ss.writes.get((u.scope_id, name))
            and (kind == "tuple" or ss.uses.get((u.scope_id, name)) == [op])
        ):
            return packet.args if kind == "tuple" else packet.keys
    return ss._pack(u, op, name, kind)


def apply(ss, u, op, fn, receiver, packet, token):
    steps = []
    args = []
    kw = []
    for v, star in op.pos_args:
        if not star:
            args.append(Ref(u.scope_id, v, op.stmt_id))
            continue
        more = _carried(ss, u, op, packet, v, "tuple")
        if more is None:
            ss.stats["open_positional"] += 1
            return None
        args.extend(more)
        steps.append(Step("pass-args", op.stmt_id, str(len(more))))
    for label, v in op.kw_args:
        if label is not None:
            kw.append((label, Ref(u.scope_id, v, op.stmt_id)))
            continue
        extra = _carried(ss, u, op, packet, v, "dict")
        if extra is None:
            ss.stats["open_keywords"] += 1
            return None
        kw.extend(extra)
        steps.append(Step("pass-keys", op.stmt_id, str(len(extra))))
    if len({k for k, _ in kw}) != len(kw) or any(type(k) is not str for k, v in kw):
        ss.stats["duplicate_keywords"] += 1
        return None
    result = _signature(ss, u, op, fn, receiver, args, kw)
    if not result:
        return None
    trace = tuple(dict.fromkeys((*token.path, *steps, Step("bind", op.stmt_id, fn.qualname))))
    return Bound(*result, trace, token.gaps)


def _depends(ss, u, raw, before, depth=6):
    """A dependency slice, never an authority to assert that two names alias."""
    if not raw or depth < 0:
        return set()
    if raw in ss._params.get(u.scope_id, ()) and not ss.written(u, raw, before):
        return {raw}
    rows = ss.written(u, raw, before)
    found = set()
    for st in rows[-4:]:
        if isinstance(st, (ir.IRLoadAttr, ir.IRCopyVar, ir.IRLoadSubscr, ir.IRCallStmt)):
            for name in sorted(ir.stmt_read_vars(st))[:12]:
                found.update(_depends(ss, u, name, st.stmt_id, depth - 1))
    return found


def _eligible(ss, u, op):
    if u.kind is not ir.ScopeKind.FUNCTION or not _readable(ss, u, op):
        return False
    if not u.param_sig:
        return False
    needs = _depends(ss, u, op.func_var, op.stmt_id)
    if not needs:
        return False
    # Avoid exploring a bare call on the first method formal. A chain via a
    # factory, field, pack or second formal has a separate proof obligation.
    owner = ss.owner(u)
    if owner and owner.kind is ir.ScopeKind.CLASS and needs == {first(u)}:
        receiver = ss.defined(u, op.func_var)
        if isinstance(receiver, ir.IRLoadAttr) and receiver.base_var == first(u):
            return False
    return True


class Search:
    def __init__(self, w, *, depth=3, width=24, limit=2048):
        self.ss = Scanner(w)
        self.stats = self.ss.stats
        self.depth = depth
        self.width = width
        self.limit = limit
        self.by = defaultdict(list)
        self.memo = {}
        self.frontier = {}
        for u, op in self.ss.calls:
            if _readable(self.ss, u, op):
                self.by[_label(self.ss, u, op)].append((u, op))
        self.stats["roots"] = sum(map(len, self.by.values()))

    def incoming(self, unit):
        if unit.scope_id in self.frontier:
            return self.frontier[unit.scope_id]
        ss = self.ss
        key = qlast(unit.qualname)
        if key == "__init__" and ss.owner(unit):
            key = qlast(ss.owner(unit).qualname)
        answer = []
        for u, op in self.by.get(key, ())[:128]:
            if u is unit:
                continue
            self.stats["caller_candidates"] += 1
            items = ss.read(u, op.func_var, (), op.stmt_id, 10)
            if any(data and data[0] is unit for data in (endpoint(ss, v) for v in items)):
                answer.append((u, op))
        if len(answer) > self.width:
            self.stats["width_limit"] += 1
        self.frontier[unit.scope_id] = answer[: self.width]
        return self.frontier[unit.scope_id]

    def context(self, unit, prior, depth):
        if depth < 1 or unit.scope_id in prior or unit.kind is not ir.ScopeKind.FUNCTION:
            return
        key = unit.scope_id, prior, depth
        if key in self.memo:
            yield from self.memo[key]
            return
        ss = self.ss
        out = []
        for u, op in self.incoming(unit):
            needs = any(star for _, star in op.pos_args) or any(k is None for k, _ in op.kw_args)
            if depth > 1 and u.kind is ir.ScopeKind.FUNCTION:
                needs = needs or any(
                    _depends(ss, u, v, op.stmt_id, 3)
                    for v in ir.stmt_read_vars(op)
                    if v != op.func_var
                )
            choices = [()]
            if needs and depth > 1:
                choices.extend(self.context(u, (*prior, unit.scope_id), depth - 1))
            for path in choices:
                env = tuple(p.frame for p in path)
                for t in ss.read(u, op.func_var, env, op.stmt_id, 12):
                    data = endpoint(ss, t)
                    if not data or data[0] is not unit:
                        continue
                    binding = apply(ss, u, op, unit, data[1], path[-1] if path else None, t)
                    if binding:
                        self.stats["caller_bindings"] += 1
                        out.append((*path, binding))
                if len(out) >= self.width:
                    break
            if len(out) >= self.width:
                break
        self.memo[key] = tuple(out[: self.width])
        yield from self.memo[key]

    def solve(self, u, call, trail):
        ss = self.ss
        env = tuple(p.frame for p in trail)
        active = env[-1].site
        self.stats["explored"] += 1
        for v in ss.read(u, call.func_var, env, call.stmt_id, 22):
            # The result must actually use an input from this signed invocation.
            if not any(x.site == active and x.operation == "actual" for x in v.path):
                continue
            data = endpoint(ss, v)
            if not data:
                continue
            fn, receiver, kind = data
            plan = apply(ss, u, call, fn, receiver, trail[-1], v)
            if not plan:
                continue
            path = tuple(dict.fromkeys(x for context in (*trail, plan) for x in context.steps))
            if len(path) > 64:
                self.stats["path_limit"] += 1
                continue
            gaps = tuple(
                sorted({"caller-reachability", *(g for b in (*trail, plan) for g in b.gaps)})
            )
            family = "resolved" if marked(v) else kind
            if any(x.operation in {"pass-args", "pass-keys"} for x in plan.steps):
                family = "packed-" + family
            self.stats["depth_" + str(len(trail))] += 1
            yield Proposal(
                u.qualname,
                fn.qualname,
                _span(call),
                call.stmt_id,
                "demand." + family,
                "conditional",
                path,
                gaps,
            )

    def scan(self, focus=None):
        out = {}
        for u, call in self.ss.calls:
            if focus is not None and call.stmt_id not in focus:
                continue
            if not _eligible(self.ss, u, call):
                continue
            self.stats["searched"] += 1
            for trail in self.context(u, (), self.depth):
                for item in self.solve(u, call, trail):
                    addr = item.statement, item.target
                    rank = (len(item.gaps), len(item.path), item.path)
                    if addr not in out or rank < out[addr][0]:
                        out[addr] = rank, item
            if len(out) >= self.limit:
                self.stats["result_limit"] += 1
                break
        self.stats["rows"] = len(out)
        return tuple(out[k][1] for k in sorted(out))
