"""Check one concrete attribute key through a signed setter chain.

A helper may either decline without side effects or store this exact value in
the receiver's ordinary dictionary and report success. The proof never executes
a helper, inspects a pooled setter frame or assumes an unknown predicate.
"""
from __future__ import annotations

import ast

from pythonstan.tcb_core.gates import property_method_v31 as methods
from pythonstan.tcb_core.gates import property_order_v31 as mro
from pythonstan.tcb_core.gates import property_setter_v31 as setter
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require


def _signed(ctx, decl):
    unit = decl.target
    fn = ctx.lens.defs[unit.qualname].node
    require(not fn.decorator_list and unit.scope_id not in ctx.s._suspending)
    names = setter.formals(fn, 3)
    require(not set(names).intersection(unit.cell_vars | unit.free_vars))
    require(all(not ctx.writers[unit.scope_id, name] for name in names))
    return unit, names, setter.statements(fn)


def _dictionary(statement, names):
    """Only this receiver's dictionary at this exact formal key."""
    match statement:
        case ast.Assign(targets=[ast.Subscript(value=ast.Attribute(
                value=ast.Name(id=who), attr="__dict__"), slice=ast.Name(id=key))],
                value=ast.Name(id=value)):
            return (who, key, value) == names
    return False


def _literal(body, field, names):
    """Evaluate only comparisons of the actual literal key to a string literal."""
    for _ in range(12):
        match body:
            case [ast.If(test=expr, body=yes, orelse=no), *tail]:
                body = (yes if setter._matches(expr, names[1], field) else no) + tail
            case [ast.Return(value=ast.Constant(value=False)), *_]:
                return False
            case [write, ast.Return(value=ast.Constant(value=True)), *_]:
                require(_dictionary(write, names))
                return True
            case _:
                raise Refused
    raise Refused


def _delegate(ctx, seq, unit, names, expr, field):
    match expr:
        case ast.UnaryOp(op=ast.Not(), operand=ast.Call(
                func=ast.Attribute(value=ast.Name(id=base), attr="__setattr__"),
                args=args, keywords=[])):
            require(setter._args(args, names))
        case _:
            raise Refused
    require(base not in unit.local_vars | unit.cell_vars | unit.free_vars)
    mod = ctx.module[unit.module_qualname]
    cls = ctx.lens.resolve(mod.qualname, base, ctx.lens.classes)
    owner = unit.qualname.rsplit(".", 1)[0]
    require(cls in seq and seq.index(cls) > seq.index(owner))
    mro.bound(ctx, mod, base, cls)
    helper = mro.member(ctx, (cls,), "__setattr__", "method")
    require(helper)
    _, formals, body = _signed(ctx, helper)
    return _literal(body, field, formals)


def _fallback(ctx, unit, names, write):
    require("object" not in unit.local_vars | unit.cell_vars | unit.free_vars)
    mod = ctx.module[unit.module_qualname]
    require("object" not in mod.local_vars and not ctx.writers[mod.scope_id, "object"])
    require(setter._directly_writes(write, names))


def check(ctx, seq, field, watch):
    """Return a positive transfer kind, never a proof of field exhaustiveness."""
    methods._unchanged(ctx, seq, "__setattr__", watch)
    decl = mro.member(ctx, seq, "__setattr__", "method")
    if decl is None:
        return "Plain"
    require(all("__dict__" not in ctx.signed(q).local_vars for q in seq))
    unit, names, body = _signed(ctx, decl)
    if len(body) == 1 and setter._directly_writes(body[0], names):
        _fallback(ctx, unit, names, body[0])
        return "Object"
    match body:
        case [ast.If(test=test, body=[write], orelse=[])] if setter._directly_writes(write, names):
            _fallback(ctx, unit, names, write)
            terms = test.values if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And) else [test]
            require(1 <= len(terms) <= 8)
            for term in terms:
                if _delegate(ctx, seq, unit, names, term, field):
                    return "Dictionary"
            return "Object"
    require(_literal(body, field, names))
    return "Dictionary"
