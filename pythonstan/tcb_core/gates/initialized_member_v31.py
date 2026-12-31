"""End-to-end positive support through one directly initialized member or getter."""
from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import callable_use_v31 as cb, property_integrity_v31 as integrity
from pythonstan.tcb_core.gates import property_order_v31 as mro, property_path_v31 as path
from pythonstan.tcb_core.gates import property_setter_v31 as setter
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.lattice import intern_table as ids


def _standard(ctx, cls, name, method):
    """Only the ordinary stdlib cached_property with a direct, unshadowed import."""
    require("functools" not in ctx.module and "cached_property" not in ctx.s._attribute_writes)
    require(name not in ctx.s._attribute_writes and None not in ctx.s._attribute_writes)
    require(method in ctx.lens.classes[cls.qualname].body)
    mod = ctx.module[cls.module_qualname]
    require(ctx.signed(mod.qualname) is mod)
    match method.decorator_list:
        case [ast.Name(id="cached_property")]:
            label, symbol = "cached_property", "cached_property"
        case [ast.Attribute(value=ast.Name(id="functools"), attr="cached_property")]:
            label, symbol = "functools", None
        case _:
            raise Refused
    require(label not in cls.local_vars)
    stmt = ctx.single(mod, label)
    require(isinstance(stmt, ir.IRImportStmt) and stmt.relative_level == 0)
    require(stmt.module_qualname == "functools" and stmt.imported_symbol == symbol)
    values = ctx.writers[cls.scope_id, name]
    require(len(values) == 2)
    first, last = values
    require(isinstance(first, ir.IRFuncDef) and len(first.decorator_vars) == 1)
    require(isinstance(last, ir.IRCallStmt) and last.target == name and not last.kw_args)
    require(last.pos_args == ((name, False),) and last.func_var == first.decorator_vars[0])


def _cached(ctx, seq, prop):
    declaring = next((q for q in seq if prop in ctx.signed(q).local_vars), None)
    require(declaring)
    name = declaring + "." + prop
    unit = ctx.signed(name)
    require(unit and unit.kind is ir.ScopeKind.FUNCTION and name in ctx.lens.defs)
    fn = ctx.lens.defs[name].node
    require(isinstance(fn, ast.FunctionDef))
    _standard(ctx, ctx.signed(declaring), prop, fn)
    match setter.statements(fn):
        case [ast.Return(value=ast.Attribute(value=ast.Name(id=who), attr=field))]:
            require(setter.formals(fn, 1) == (who,) and field != prop)
            require(not field.startswith("__") and all(field not in ctx.signed(q).local_vars for q in seq))
            setter.check(ctx, seq, field)
            return field
    raise Refused


def _chain(ctx, order, prop):
    if all(prop not in ctx.signed(q).local_vars for q in order):
        # A single ordinary store with no descriptor, spelling mutation or aliasing hook.
        setter.check(ctx, order, prop)
        integrity.validate(ctx, order, None)
        return prop, "Field"
    try:
        field = path._getter(ctx, order, prop)
        kind = "Property"
    except Refused:
        field = _cached(ctx, order, prop)
        kind = "Cached"
    integrity.validate(ctx, order, prop)
    return field, kind


def _inside(ctx, owner, order, prop, kind):
    """Structural tier uses a single class for the object, initializer and getter."""
    constructor = mro.member(ctx, order, "__init__", "method")
    if constructor is None or constructor.owner != owner or kind == "Cached":
        return False
    if kind == "Field":
        return True
    return mro.member(ctx, order, prop, "property").owner == owner


def witness(ctx, unit, producer, watch, directed):
    """A class label is never a receiver. Validate both live constructor invocations."""
    owner = cb._self(ctx, unit, producer.base_var, watch)
    order = mro.order(ctx, owner, watch)
    field, kind = _chain(ctx, order, producer.attr_name)
    integrity.unique_store(ctx, field)
    structural = _inside(ctx, owner, order, producer.attr_name, kind)
    require(structural or directed)
    values = cb._live(ctx, ctx.source(unit, producer.base_var), watch)
    for index in sorted(values):
        branch = watch.copy()
        try:
            child, cls = path._object(ctx, order, field, ids.AtomId(index), branch)
        except Refused:
            continue
        # Forwarding constructors may invoke a different base initializer.
        init, _, _ = cb._origin(ctx, child, branch)
        single = structural and init.qualname == owner + ".__init__"
        require(single or directed)
        watch.update(branch)
        return child, cls, kind, single
    raise Refused
