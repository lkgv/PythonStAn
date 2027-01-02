"""Resolve a simple property through supported parent and child allocations."""
from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import callable_use_v31 as cb, property_integrity_v31 as integrity
from pythonstan.tcb_core.gates import property_order_v31 as mro, property_setter_v31 as setter
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.lattice import intern_table as ids


def _getter(ctx, seq, prop):
    decl = mro.member(ctx, seq, prop, "property")
    require(decl is not None)
    owner = ctx.signed(decl.owner)
    module = ctx.module[owner.module_qualname]
    require("property" not in owner.local_vars and "property" not in module.local_vars)
    getter = ctx.lens.defs[decl.target.qualname].node
    match getter.decorator_list, setter.statements(getter):
        case [ast.Name(id="property")], [ast.Return(value=ast.Attribute(
                value=ast.Name(id=who), attr=field))]:
            require(setter.formals(getter, 1) == (who,))
            require(not field.startswith("__") and field != prop)
            require(all(field not in ctx.signed(q).local_vars for q in seq))
            setter.check(ctx, seq, field)
            return field
    raise Refused


def _forward(ctx, start, init, parent, watch):
    """A base initializer must have been invoked on this very self parameter."""
    if start is init:
        return
    fn = ctx.lens.defs[start.qualname].node
    require(start.scope_id not in ctx.s._frames.scopes and not fn.decorator_list)
    for stmt in setter.statements(fn):
        match stmt:
            case ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Name(id=name),
                                         attr="__init__"), args=[ast.Name(id=who), *_]) as node):
                target = ctx.lens.resolve(start.module_qualname, name, ctx.lens.classes)
                if target != parent:
                    continue
                require(name not in start.local_vars and name not in start.free_vars)
                mro.bound(ctx, ctx.module[start.module_qualname], name, parent)
                cb._self(ctx, start, who)
                call = ctx.statement(start, _span(node), ir.IRCallStmt)
                require(call and compatible(init.param_sig, call, False))
                values = cb._target(ctx, call, watch)
                require(len(values) == 1)
                atom = ctx.slots.get_atom(ids.AtomId(next(iter(values))))
                require(atom.kind is ids.AtomKind.FUNCTION and atom.qualname == init.qualname)
                require(any(e.provenance == "Exact" and e.callee_qualname == init.qualname
                            for e in ctx.s._calls_by_stmt.get(call.stmt_id, ())))
                return
    raise Refused


def _write(ctx, seq, field, init, allocation, watch):
    owner = init.qualname.rsplit(".", 1)[0]
    require(owner in seq)
    cb._writer(ctx, init, allocation, field, owner)
    fn = ctx.lens.defs[init.qualname].node
    require(any(isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                and isinstance(stmt.value, ast.Call) and _span(stmt.value) == _span(allocation)
                for stmt in fn.body))
    parent = mro.member(ctx, (owner,), "__init__", "method")
    current = mro.member(ctx, seq, "__init__", "method")
    require(parent and current and parent.target is init)
    _forward(ctx, current.target, init, owner, watch)
    return current.target


def _participant(ctx, unit, instance, watch):
    fn = ctx.lens.defs[unit.qualname].node
    args = (*fn.args.posonlyargs, *fn.args.args)
    require(args)
    cb._self(ctx, unit, args[0].arg)
    slot = ctx.source(unit, args[0].arg)
    require(cb._live(ctx, slot, watch).contains(instance))


def _object(ctx, seq, field, instance, watch):
    _, constructor, cls = cb._origin(ctx, instance, watch)
    require(cls == seq[0])
    desc = ids.SlotDescriptor(ids.SlotKind.FIELD_CONST, instance, field)
    children = cb._live(ctx, ctx.slots._slot_map.get(desc), watch)
    require(len(children) == 1)
    child = ids.AtomId(next(iter(children)))
    init, allocation, name = cb._origin(ctx, child, watch)
    start = _write(ctx, seq, field, init, allocation, watch)
    require(compatible(start.param_sig, constructor, True))
    _participant(ctx, start, instance, watch)
    _participant(ctx, init, instance, watch)
    return child, name


def witness(ctx, u, producer, watch):
    owner = cb._self(ctx, u, producer.base_var)
    seq = mro.order(ctx, owner, watch)
    field = _getter(ctx, seq, producer.attr_name)
    integrity.validate(ctx, seq, producer.attr_name, watch)
    integrity.validate(ctx, seq, field, watch, field=True)
    integrity.unique_store(ctx, field)
    values = cb._live(ctx, ctx.source(u, producer.base_var), watch)
    for index in sorted(values):
        branch = watch.copy()
        try:
            result = _object(ctx, seq, field, ids.AtomId(index), branch)
        except Refused:
            continue
        watch.update(branch)
        return result
    raise Refused
