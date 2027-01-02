"""End-to-end positive support through one directly initialized member or getter."""
from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import cached_descriptor_v31
from pythonstan.tcb_core.gates import property_guard_v31 as guard, property_argument_v31 as argument
from pythonstan.tcb_core.gates import callable_use_v31 as cb, property_integrity_v31 as integrity
from pythonstan.tcb_core.gates import property_order_v31 as mro, property_path_v31 as path
from pythonstan.tcb_core.gates import property_setter_v31 as setter
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.lattice import intern_table as ids


def _standard(ctx, cls, name, method):
    cached_descriptor_v31.check(ctx, cls, name, method)


def _definition(ctx, seq, prop):
    declaring = next((q for q in seq if prop in ctx.signed(q).local_vars), None)
    require(declaring)
    name = declaring + "." + prop
    unit = ctx.signed(name)
    require(unit and unit.kind is ir.ScopeKind.FUNCTION and name in ctx.lens.defs)
    fn = ctx.lens.defs[name].node
    require(isinstance(fn, ast.FunctionDef) and fn in ctx.lens.classes[declaring].body)
    return ctx.signed(declaring), fn, unit


def _cached(ctx, seq, prop):
    cls, fn, _ = _definition(ctx, seq, prop)
    _standard(ctx, cls, prop, fn)
    match setter.statements(fn):
        case [ast.Return(value=ast.Attribute(value=ast.Name(id=who), attr=field))]:
            require(setter.formals(fn, 1) == (who,) and field != prop)
            require(not field.startswith("__") and all(field not in ctx.signed(q).local_vars for q in seq))
            setter.check(ctx, seq, field)
            return field
    raise Refused


def factory(ctx, seq, prop, watch):
    """A single direct constructor return, with no read of a pooled getter frame."""
    cls, fn, unit = _definition(ctx, seq, prop)
    setter.formals(fn, 1)
    require(unit.scope_id not in ctx.s._suspending)
    match fn.decorator_list:
        case [ast.Name(id="property")]:
            decl = mro.member(ctx, seq, prop, "property")
            require(decl and decl.target is unit)
            require("property" not in cls.local_vars and "property" not in ctx.module[cls.module_qualname].local_vars)
            kind = "Property"
        case _:
            _standard(ctx, cls, prop, fn)
            kind = "Cached"
    integrity.validate(ctx, seq, prop, watch)
    match setter.statements(fn):
        case [ast.Return(value=ast.Call() as call)]:
            return unit, call, kind
    raise Refused


def _chain(ctx, order, prop, watch):
    if guard.literal_default(ctx, order, prop, watch):
        # A single ordinary store with no descriptor, spelling mutation or aliasing hook.
        setter.check(ctx, order, prop)
        integrity.validate(ctx, order, prop, watch, field=True)
        return prop, "Field"
    try:
        field = path._getter(ctx, order, prop)
        kind = "Property"
    except Refused:
        field = _cached(ctx, order, prop)
        kind = "Cached"
    integrity.validate(ctx, order, prop, watch)
    integrity.validate(ctx, order, field, watch, field=True)
    return field, kind


def _inside(ctx, owner, order, prop, kind):
    """Structural tier uses a single class for the object, initializer and getter."""
    constructor = mro.member(ctx, order, "__init__", "method")
    if constructor is None or constructor.owner != owner or kind == "Cached":
        return False
    if kind == "Field":
        return True
    return mro.member(ctx, order, prop, "property").owner == owner


def witness(ctx, unit, producer, watch, directed, incoming):
    """A class label is never a receiver. Validate both live constructor invocations."""
    owner = cb._self(ctx, unit, producer.base_var, watch)
    order = mro.order(ctx, owner, watch)
    field, kind = _chain(ctx, order, producer.attr_name, watch)
    store = guard.unique(ctx, field, order, watch)
    structural = _inside(ctx, owner, order, producer.attr_name, kind)
    require(structural or directed)
    values = guard.receivers(ctx, unit, producer.base_var, watch, incoming)
    for index in sorted(values):
        branch = watch.copy()
        try:
            child, cls = path._object(ctx, order, field, ids.AtomId(index), branch)
        except Refused:
            if not directed:
                continue
            branch = watch.copy()
            try:
                child, cls = argument.witness(ctx, order, store, ids.AtomId(index), branch)
            except Refused:
                continue
            watch.update(branch)
            return child, cls, kind, False
        # Forwarding constructors may invoke a different base initializer.
        init, _, _ = cb._origin(ctx, child, branch)
        single = structural and init.qualname == owner + ".__init__"
        require(single or directed)
        watch.update(branch)
        return child, cls, kind, single
    raise Refused
