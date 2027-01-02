"""Positive witnesses for conditional construction with an actual None input.

Only a verified explicit None or an omitted literal None default can take
this path. Default objects, indirect aliases and arbitrary conditions cannot.
"""
from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import property_argument_v31 as argument
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require


def _none(ctx, unit, key, host, call):
    require(compatible(unit.param_sig, call, True))
    fn = ctx.lens.defs[unit.qualname].node
    args = fn.args.posonlyargs + fn.args.args
    params = [a.arg for a in args]
    require(key in params[1:] and key not in unit.cell_vars and key not in unit.free_vars)
    i = params.index(key)
    if i > len(call.pos_args) and key not in dict(call.kw_args):
        n = len(params) - i
        require(n <= len(fn.args.defaults))
        default = fn.args.defaults[-n]
        require(isinstance(default, ast.Constant) and default.value is None)
        return
    actual = argument._binding(ctx, host, call, unit.param_sig, key)
    st = ctx.single(host, actual, call.stmt_id)
    require(isinstance(st, ir.IRAssignConst) and st.lit_kind is ir.LiteralKind.NONE)


def _guarded(prev, expr):
    match prev, expr:
        case (ast.If(test=ast.Compare(left=ast.Name(id=key), ops=[ast.Is()],
                    comparators=[ast.Constant(value=None)]), orelse=[],
                    body=[ast.Assign(targets=[ast.Name(id=dest)], value=ast.Call() as invoke)]),
              ast.Name(id=source)):
            require(key == dest == source)
            return key, invoke
    raise Refused


def _lazy(expr):
    match expr:
        case ast.BoolOp(op=ast.Or(), values=[ast.Name(id=key), ast.Call() as invoke]):
            return key, invoke
        case ast.IfExp(test=ast.Compare(left=ast.Name(id=key), ops=[ast.IsNot()],
                      comparators=[ast.Constant(value=None)]), body=ast.Name(id=alias),
                      orelse=ast.Call() as invoke):
            require(key == alias)
            return key, invoke
    raise Refused


def _expression(fn, store):
    for pos, st in enumerate(fn.body):
        match st:
            case ast.Assign(targets=[ast.Attribute(value=ast.Name(id=obj), attr=label) as field]):
                if obj != store.base_var or label != store.attr_name:
                    continue
                require(field.lineno == store.span.start_line)
                if isinstance(st.value, ast.Name):
                    require(pos > 0)
                    return *_guarded(fn.body[pos - 1], st.value), 1
                return *_lazy(st.value), 0
    raise Refused


def assignment(ctx, unit, store, host, call):
    fn = ctx.lens.defs[unit.qualname].node
    require(not fn.decorator_list and argument._ordinary(fn))
    key, invoke, assignments = _expression(fn, store)
    require(len(ctx.writers[unit.scope_id, key]) == assignments)
    require(ctx.statement(unit, _span(invoke), ir.IRCallStmt))
    _none(ctx, unit, key, host, call)
    return invoke
