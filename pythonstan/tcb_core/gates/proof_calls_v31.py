"""Actual call-site obligations for certified normal summaries."""
from __future__ import annotations

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.value_origins_v31 import callable_body
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingPlan, BoundArgument, CallArguments, CallBindProcessor, CallBindingError,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value


def _bind(sig, call, implicit):
    if sig is None or any(star for _, star in call.pos_args) or any(k is None for k, _ in call.kw_args):
        return False
    unknown = BoundArgument(Value.bottom())
    args = CallArguments(
        tuple(unknown for _ in call.pos_args), tuple((key, unknown) for key, _ in call.kw_args)
    )
    defaults = {src: unknown for _, src in sig.default_init_vars}
    plan = CallBindProcessor().bind_call_arguments(
        sig, args, defaults, bound_self=unknown if implicit else None,
    )
    return plan


def compatible(sig, call, implicit):
    return isinstance(_bind(sig, call, implicit), BindingPlan)


def needs_receiver(sig, call):
    return compatible(sig, call, True) and isinstance(_bind(sig, call, False), CallBindingError)


def procedure(ctx, st, watch):
    u = callable_body(ctx, st, watch)
    if u is None:
        return None
    atom = ctx.callee(st, watch)
    if atom is None or not compatible(u.param_sig, st, atom.kind is ids.AtomKind.BOUND_METHOD):
        return None
    return u


def sites(ctx, names):
    if not names:
        return
    for u, st in ctx.by_stmt.values():
        if not isinstance(st, ir.IRCallStmt):
            continue
        watch = {}
        atom = ctx.callee(st, watch)
        if atom is None or atom.qualname not in names:
            continue
        if ctx.signed(u.qualname) is not u:
            continue
        target = procedure(ctx, st, watch)
        if target is not None:
            yield u, st, target, watch
