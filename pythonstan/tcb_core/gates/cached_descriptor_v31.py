"""Verify cached-property declaration and decorator provenance.

External library summaries describe only a possible call on a cache miss.
They do not authorize a negative, a strong read or a closed receiver set.
"""
from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import property_families_v31 as families
from pythonstan.tcb_core.gates import property_setter_v31 as setter
from pythonstan.tcb_core.gates.recent_object_v31 import require


def _external(ctx, target):
    # Library contracts are checked separately against the pinned dependency
    # sources. A local module, even if it has the same spelling, takes precedence.
    if target.rpartition(".")[0] in ctx.module:
        target = families.provider(ctx, target)
    require(target in ("functools.cached_property", "werkzeug.utils.cached_property",
                       "kombu.utils.objects.cached_property", "kombu.utils.cached_property"))
    head = target.split(".", 1)[0]
    require(head not in ctx.module and target.rpartition(".")[0] not in ctx.module)
    require("cached_property" not in ctx.s._attribute_writes)


def _function(ctx, q):
    unit = ctx.signed(q)
    require(unit and unit.kind is ir.ScopeKind.FUNCTION)
    obj = ctx.lens.defs.get(q)
    require(obj and isinstance(obj.node, ast.FunctionDef) and not obj.node.decorator_list)
    return obj.node


def _wrapper(ctx, q):
    fn = _function(ctx, q)
    name, = setter.formals(fn, 1)
    mod = ctx.signed(q).module_qualname
    match setter.statements(fn):
        case [ast.Return(value=ast.Call(func=expr, args=[ast.Name(id=source)], keywords=[]))]:
            require(source == name)
            if isinstance(expr, ast.Name) and expr.id == "property":
                require("property" not in ctx.module[mod].local_vars and name != "property")
                return
            require(families.spelling(expr).split(".")[0] != name)
            _external(ctx, families.imported(ctx, mod, expr))
            return
    require(False)


def _stored(ctx, q):
    init = _function(ctx, q + ".__init__")
    instance, arg = setter.formals(init, 2)
    match setter.statements(init):
        case [ast.Assign(targets=[ast.Attribute(value=ast.Name(id=who), attr=field)],
                         value=ast.Name(id=rhs))]:
            require(who == instance and rhs == arg)
            return field
    require(False)


def _invoke(fn, field):
    args = fn.args.posonlyargs + fn.args.args
    require(len(args) in (2, 3) and not fn.args.kwonlyargs)
    first, second = args[0].arg, args[1].arg
    body = setter.statements(fn)
    match body:
        case [ast.If(test=ast.Compare(left=ast.Name(id=o), ops=[ast.Is()],
                                      comparators=[ast.Constant(value=None)]),
                     body=[ast.Return(value=ast.Name(id=me))], orelse=[]), *tail]:
            require((o, me) == (second, first))
            body = tail
    match body:
        case [ast.Return(value=ast.Call(
                func=ast.Attribute(value=ast.Name(id=base), attr=key),
                args=[ast.Name(id=actual)], keywords=[]))]:
            require((base, key, actual) == (first, field, second))
            return
    require(False)


def _descriptor(ctx, q):
    cls = ctx.signed(q)
    node = ctx.lens.classes[q]
    require(not node.keywords and not node.decorator_list and cls)
    if node.bases:
        require(len(node.bases) == 1 and not cls.local_vars.intersection(
            {"__new__", "__init__", "__get__", "__getattribute__", "__set_name__"}))
        _external(ctx, families.imported(ctx, cls.module_qualname, node.bases[0]))
        return
    require(ctx.simple_class(q) is cls)
    field = _stored(ctx, q)
    require(not field.startswith("__") and len(ctx.stores.get(field, ())) == 1)
    _invoke(_function(ctx, q + ".__get__"), field)


def check(ctx, cls, name, method):
    require(method in ctx.lens.classes[cls.qualname].body and len(method.decorator_list) == 1)
    mod = ctx.module[cls.module_qualname]
    require(ctx.signed(mod.qualname) is mod)
    expr = method.decorator_list[0]
    head = families.spelling(expr).split(".")[0]
    require(head not in cls.local_vars and name != head)
    binding = ctx.single(mod, head)
    if isinstance(binding, ir.IRImportStmt):
        target = families.imported(ctx, mod.qualname, expr)
    else:
        require(isinstance(expr, ast.Name) and isinstance(binding, (ir.IRClassDef, ir.IRFuncDef)))
        target = mod.qualname + "." + head
    require(target.rsplit(".", 1)[-1] == "cached_property")
    if target in ctx.lens.classes:
        _descriptor(ctx, target)
    elif target in ctx.lens.defs:
        _wrapper(ctx, target)
    else:
        _external(ctx, target)
    values = ctx.writers[cls.scope_id, name]
    require(len(values) == 2)
    first, last = values
    require(isinstance(first, ir.IRFuncDef) and len(first.decorator_vars) == 1)
    require(isinstance(last, ir.IRCallStmt) and last.target == name and not last.kw_args)
    require(last.pos_args == ((name, False),) and last.func_var == first.decorator_vars[0])
