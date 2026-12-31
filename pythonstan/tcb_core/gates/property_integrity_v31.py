"""Reject interfering source writes on a positive property-dispatch path.

These guards concern ordinary project definitions. They do not assert absence of
external reflection or justify removing any alternative from a receiver slot.
"""
from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require


def _loop(decorator, kwargs):
    """A function-attribute decorator assigning only its keyword arguments."""
    match decorator.body:
        case [ast.For(target=ast.Tuple(elts=[ast.Name(id=key), ast.Name(id=value)]),
                      iter=ast.Call(func=ast.Attribute(value=ast.Name(id="six"), attr="iteritems"),
                                    args=[ast.Name(id=source)], keywords=[]),
                      body=[ast.Expr(value=ast.Call(func=ast.Name(id="setattr") as fun,
                           args=[ast.Name(id=target), ast.Name(id=k), ast.Name(id=v)],
                           keywords=[]))], orelse=[]), ast.Return(value=ast.Name(id=result))]:
            require(source == kwargs and len(decorator.args.args) == 1)
            require(target == result == decorator.args.args[0].arg and (key, value) == (k, v))
            require(len({key, value, target, source}) == 4)
            return fun
    return None


def _decorator(tree, factory):
    """No escaping reference or application to a class within this source."""
    match factory.body:
        case [ast.FunctionDef() as inner, ast.Return(value=ast.Name(id=output))]:
            if output != inner.name or not factory.args.kwarg:
                return None
            fun = _loop(inner, factory.args.kwarg.arg)
            if not fun:
                return None
            require(not inner.decorator_list and not factory.decorator_list)
            return fun if _isolated(tree, factory) else None
    return None


def _isolated(tree, factory):
    allowed = set()
    for n in tree.body:
        if isinstance(n, ast.FunctionDef) and len(n.decorator_list) == 1:
            use = n.decorator_list[0]
            if isinstance(use, ast.Call) and not use.args:
                if all(k.arg and not k.arg.startswith("__") for k in use.keywords):
                    allowed.add(use.func)
    return all(n in allowed for n in ast.walk(tree)
               if isinstance(n, ast.Name) and n.id == factory.name)


def _local_dictionary(method):
    """A setter may implement one literal name by writing to its own dictionary."""
    args = method.args.args
    if method.name != "__setattr__" or len(args) != 3:
        return None
    who, key, value = (e.arg for e in args)
    for node in method.body:
        match node:
            case ast.If(test=ast.Compare(left=ast.Name(id=a), ops=[ast.Eq()],
                                         comparators=[ast.Constant(value=label)]),
                        body=[ast.Assign(targets=[ast.Subscript(
                            value=ast.Attribute(value=ast.Name(id=b), attr="__dict__") as d,
                            slice=ast.Name(id=k))], value=ast.Name(id=v)), *_]):
                if type(label) is str and (b, a, k, v) == (who, key, key, value):
                    return d
    return None


def _names(actual, args):
    return len(actual) == 3 and all(isinstance(t, ast.Name) and t.id == f.arg
                                    for t, f in zip(actual, args, strict=True))


def _forwarded(fn):
    args = fn.args.args
    if fn.name != "__setattr__" or len(args) != 3:
        return
    for n in ast.walk(fn):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and not n.keywords:
            if _names(n.args, args):
                yield n.func


def _ordinary(node, allowed):
    if isinstance(node, ast.Global):
        return False
    if isinstance(node, ast.Name):
        denied = {"setattr", "delattr", "globals", "vars", "locals", "exec", "eval", "__builtins__"}
        return node.id not in denied or node in allowed
    if isinstance(node, ast.Attribute):
        denied = {"__dict__", "__setattr__", "__delattr__", "setattr", "delattr", "__builtins__"}
        return node.attr not in denied or node in allowed
    return True


def _inspect(tree):
    allowed = {_decorator(tree, n) for n in tree.body if isinstance(n, ast.FunctionDef)}
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef):
            continue
        for fn in cls.body:
            if isinstance(fn, ast.FunctionDef):
                allowed.add(_local_dictionary(fn))
                allowed.update(_forwarded(fn))
    require(all(_ordinary(n, allowed) for n in ast.walk(tree)))


def validate(ctx, seq, label):
    for name in seq:
        unit = ctx.signed(name)
        require(unit is not None)
        mod = unit.module_qualname
        if mod not in ctx.property_writes:
            tree = ctx.lens.modules.get(mod)
            require(tree is not None)
            ctx.property_writes[mod] = _attributes(tree)
        written = ctx.property_writes[mod]
        require(written is not None and (label is None or label not in written))


def _attributes(tree):
    try:
        _inspect(tree)
    except Refused:
        return None
    return frozenset(n.attr for n in ast.walk(tree)
                     if isinstance(n, ast.Attribute) and not isinstance(n.ctx, ast.Load))


def unique_store(ctx, field):
    require(len(ctx.stores.get(field, ())) == 1)
