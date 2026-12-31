"""Recognize ordinary object writes and bounded name-forwarding setter chains."""
from __future__ import annotations

import ast

from pythonstan.tcb_core.gates.property_order_v31 import bound, member
from pythonstan.tcb_core.gates.recent_object_v31 import require


def statements(fn):
    first, *rest = fn.body
    if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
        require(type(first.value.value) is str)
        return rest
    return fn.body


def formals(fn, count):
    args = fn.args
    require(not args.vararg and not args.kwarg and not args.kwonlyargs and not args.defaults)
    names = tuple(item.arg for item in (*args.posonlyargs, *args.args))
    require(len(names) == count and len(set(names)) == count)
    return names


def _matches(node, arg, field):
    match node:
        case ast.BoolOp(op=ast.Or(), values=terms):
            return any(_matches(term, arg, field) for term in terms)
        case ast.Compare(left=ast.Name(id=name), ops=[ast.Eq()],
                         comparators=[ast.Constant(value=label)]):
            require(name == arg and type(label) is str)
            return field == label
    require(False)


def _declines(block, key, field):
    match block:
        case [ast.Return(value=ast.Constant(value=False))]:
            return True
        case [ast.If(test=expr, orelse=other), *tail]:
            if _matches(expr, key, field):
                return False
            return _declines(other + tail, key, field)
    return False


def _args(xs, names):
    return len(xs) == len(names) and all(
        isinstance(v, ast.Name) and v.id == arg for v, arg in zip(xs, names, strict=True)
    )


def _directly_writes(node, names):
    match node:
        case ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Name(id="object"),
                                                       attr="__setattr__"),
                                     args=values, keywords=[])):
            return _args(values, names)
    return False


def _branch(ctx, owner, node, seq, field, names):
    match node:
        case ast.UnaryOp(op=ast.Not(), operand=ast.Call(
            func=ast.Attribute(value=ast.Name(id=cls), attr="__setattr__"),
            args=actuals, keywords=[],
        )):
            require(_args(actuals, names) and cls not in names)
            parent = ctx.lens.resolve(owner.module_qualname, cls, ctx.lens.classes)
            require(parent and parent in seq and parent != owner.qualname)
            bound(ctx, ctx.module[owner.module_qualname], cls, parent)
            helper = member(ctx, (parent,), "__setattr__", "method")
            require(helper is not None)
            fn = ctx.lens.defs[helper.target.qualname].node
            _, key, _ = formals(fn, 3)
            require(not fn.decorator_list and _declines(statements(fn), key, field))
            return
    require(False)


def check(ctx, seq, field):
    """Return only if the recognized setter reaches a plain write of this name."""
    setter = member(ctx, seq, "__setattr__", "method")
    if setter is None:
        return
    owner = ctx.signed(setter.owner)
    fn = ctx.lens.defs[setter.target.qualname].node
    names = formals(fn, 3)
    require(not fn.decorator_list and "object" not in names)
    require(not ctx.writers[ctx.module[owner.module_qualname].scope_id, "object"])
    match statements(fn):
        case [stmt] if _directly_writes(stmt, names):
            return
        case [ast.If(test=expr, body=[write], orelse=[]) as st]:
            require(_directly_writes(write, names))
            checks = expr.values if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And) else [st.test]
            for branch in checks:
                _branch(ctx, owner, branch, seq, field, names)
            return
    require(False)
