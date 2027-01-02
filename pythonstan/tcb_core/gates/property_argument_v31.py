"""Trace one constructor parameter to its actual, signed allocation.

This is a positive witness for a single object, never a closure of a public
parameter. Synthetic callers, inferred annotations and default arguments cannot
supply it. All runtime evidence is part of the checked write's dependency set.
"""
from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import callable_use_v31 as cb, property_order_v31 as mro
from pythonstan.tcb_core.gates import property_path_v31 as path, property_method_v31 as methods
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import require
from pythonstan.tcb_core.gates.value_origins_v31 import unshared
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingPlan, BoundArgument, CallArguments, CallBindProcessor,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value


def _binding(ctx, host, call, sig, formal, *, implicit=True):
    """Use the native binder to distinguish named, positional and omitted inputs."""
    require(compatible(sig, call, implicit))
    empty = BoundArgument(Value.bottom())
    actuals = {}

    def operand(key):
        slot = ctx.source(host, key)
        actuals[slot] = key
        return BoundArgument(Value.bottom(), (slot,))

    args = CallArguments(tuple(operand(key) for key, _ in call.pos_args),
                         tuple((k, operand(key)) for k, key in call.kw_args))
    defaults = {src: empty for _, src in sig.default_init_vars}
    plan = CallBindProcessor().bind_call_arguments(sig, args, defaults, bound_self=empty if implicit else None)
    require(isinstance(plan, BindingPlan))
    item = dict(plan.named).get(formal)
    require(item and len(item.producers) == 1)
    return actuals[item.producers[0]]


def _assignment(stmt, store):
    match stmt:
        case ast.Assign(targets=[ast.Attribute(value=ast.Name(id=who), attr=key)],
                        value=ast.Name(id=name)):
            return (who, key, name) == (store.base_var, store.attr_name, store.value_var)
    return False


def _ordinary(fn):
    # A potentially skipped transfer does not certify the owner. Keep
    # constructor bodies with arbitrary control flow outside this proof.
    for node in ast.walk(fn):
        if isinstance(node, (ast.Yield, ast.YieldFrom, ast.Return, ast.Await, ast.AsyncFunctionDef)):
            return False
    return True


def _constructor(ctx, seq, store, watch):
    methods._unchanged(ctx, seq, "__init__", watch)
    method = mro.member(ctx, seq, "__init__", "method")
    require(method and method.owner in seq)
    unit = method.target
    fn = ctx.lens.defs[unit.qualname].node
    require(ctx.by_stmt[store.stmt_id][0] is unit and not fn.decorator_list and _ordinary(fn))
    require(cb._self(ctx, unit, store.base_var) == method.owner)
    formal = store.value_var
    require(formal != store.base_var and not ctx.writers.get((unit.scope_id, formal)))
    require(formal not in unit.cell_vars and formal not in unit.free_vars)
    require(any(_assignment(stmt, store) for stmt in fn.body))
    return unit


def _actual(ctx, host, call, arg, child, watch):
    """No reconstruction from a pooled formal or another invocation's live field."""
    require(unshared(ctx, host, arg))
    origin, make, cls = cb._origin(ctx, child, watch)
    require(origin is host and ctx.single(host, arg, call.stmt_id) is make)
    require(make.target == arg and ctx.statement(host, _span(make), ir.IRCallStmt) is make)
    values = cb._live(ctx, ctx.source(host, arg), watch)
    require(len(values) == 1 and values.contains(child))
    seq = mro.order(ctx, cls, watch)
    methods._unchanged(ctx, seq, "__init__", watch)
    init = mro.member(ctx, seq, "__init__", "method")
    if init:
        require(not ctx.lens.defs[init.target.qualname].node.decorator_list)
        require(compatible(init.target.param_sig, make, True))
    else:
        require(not make.pos_args and not make.kw_args)
    return cls


def witness(ctx, seq, store, instance, watch):
    unit = _constructor(ctx, seq, store, watch)
    host, call, owner = cb._origin(ctx, instance, watch)
    require(owner == seq[0])
    path._participant(ctx, unit, instance, watch)
    formal = store.value_var
    arg = _binding(ctx, host, call, unit.param_sig, formal)
    desc = ids.SlotDescriptor(ids.SlotKind.FIELD_CONST, instance, store.attr_name)
    children = cb._live(ctx, ctx.slots._slot_map.get(desc), watch)
    require(len(children) == 1)
    child = ids.AtomId(next(iter(children)))
    require(cb._live(ctx, ctx.source(unit, formal), watch).contains(child))
    cls = _actual(ctx, host, call, arg, child, watch)
    return child, cls
