"""Use PythonStAn's native argument binder for explicit and implicit proof steps."""

from __future__ import annotations

from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingPlan,
    BoundArgument,
    CallArguments,
    CallBindProcessor,
)
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value


def arguments(stmt):
    if any(star for _, star in stmt.pos_args) or any(k is None for k, _ in stmt.kw_args):
        return None
    return tuple(v for v, _ in stmt.pos_args), stmt.kw_args


def _source(owners, value):
    # Bottom markers compare equal by value. Only the original marker owns a source.
    for marker, name in owners:
        if marker is value:
            return name
    return None


def bind(member, stmt, destination, params, *, bound=True):
    """Check Python's normal-arity branch. No unknown unpack is a normal call.

    The binder needs only the shape for this decision. Bottom stands for an
    unknown argument value, and is never written back. Parameter-flow edges
    are linked to their actual source by identity, including after reordering.
    """
    signature = member.scope.param_sig
    if signature is None or params is None:
        return None
    args, keys = params
    if len(args) + len(keys) > 96:
        return None
    unknown = Value.bottom()
    owners = []

    def arg(name):
        marker = BoundArgument(unknown)
        if name is not None:
            owners.append((marker, name))
        return marker

    pos = tuple(arg(v) for v in args)
    named = tuple((k, arg(v)) for k, v in keys)
    self_arg = arg(None) if bound else None
    defaults = {v: arg(None) for _, v in signature.default_init_vars}
    plan = CallBindProcessor().bind_call_arguments(
        signature,
        CallArguments(pos, named),
        defaults,
        bound_self=self_arg,
    )
    if not isinstance(plan, BindingPlan):
        return None
    routes = []
    first = None
    for parameter, value in plan.named:
        if value is self_arg:
            first = parameter
        elif (source := _source(owners, value)) is not None:
            routes.append((source, parameter))
    return first, tuple(routes)
