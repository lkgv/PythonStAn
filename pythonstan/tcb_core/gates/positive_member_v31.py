"""Bounded source certificates for possible two-hop calls.

Reconstruct an ordinary bound receiver, a specific object-producing instruction
and a compatible declaration. No name from a request supplies a receiver or
class. Partial hierarchies are usable only for direct local members. Consumers
must publish with open_dispatch and must not narrow an existing value.
"""
from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import callable_use_v31 as cb, initialized_member_v31 as init
from pythonstan.tcb_core.gates import property_families_v31 as families, positive_arguments_v31 as actual
from pythonstan.tcb_core.gates import property_argument_v31 as argument, positive_defaults_v31 as defaults
from pythonstan.tcb_core.gates import property_guard_v31 as guard, property_order_v31 as mro
from pythonstan.tcb_core.gates import property_method_v31 as methods, property_path_v31 as path
from pythonstan.tcb_core.gates import property_integrity_v31 as integrity, positive_routes_v31 as routes
from pythonstan.tcb_core.gates import positive_transfer_v31 as transfer
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.lattice import intern_table as ids


def lookup(ctx, name, label, watch):
    try:
        return mro.order(ctx, name, watch)
    except Refused:
        return mro.local(ctx, name, label, watch)


def _class(ctx, unit, func, watch):
    """A module binding and a signed declaration, not a name-based guess."""
    path_name = families.spelling(func)
    head = path_name.split(".")[0]
    require(head not in unit.local_vars and head not in unit.free_vars)
    mod = ctx.module[unit.module_qualname]
    name = ctx.lens.resolve(mod.qualname, path_name, ctx.lens.classes)
    require(name and ctx.signed(name) and ctx.signed(mod.qualname) is mod)
    if name == mod.qualname + "." + head:
        require(isinstance(func, ast.Name))
        mro.bound(ctx, mod, head, name)
    else:
        require(families.imported(ctx, mod.qualname, func) == name)
    cls = ctx.signed(name)
    origin = ctx.module[cls.module_qualname]
    key = name.rsplit(".", 1)[-1]
    val = ctx.read(ctx.source(origin, key), watch)
    require(len(val.v_exact) == 1 and not val.v_heur)
    desc = ctx.slots.get_atom(next(iter(val.v_exact)))
    require(desc == ids.AtomDescriptor(ids.AtomKind.CLASS, name))
    integrity.validate(ctx, (name,), key, watch, module=mod.qualname)
    return name


def _bound_init(ctx, seq, call, watch):
    mro.concrete(ctx, seq)
    methods._unchanged(ctx, seq, "__init__", watch)
    decl = mro.member(ctx, seq, "__init__", "method")
    if not decl:
        require(not call.pos_args and not call.kw_args)
        return
    node = ctx.lens.defs[decl.target.qualname].node
    require(not node.decorator_list and decl.target.scope_id not in ctx.s._suspending)
    require(compatible(decl.target.param_sig, call, True))


def _construct(ctx, host, node, label, watch):
    """Recover a source allocation without reading method return or merged slots."""
    call = ctx.statement(host, _span(node), ir.IRCallStmt)
    require(call and call.stmt_id not in host.compiler_only_dispatch_ids and call.target)
    name = _class(ctx, host, node.func, watch)
    order = lookup(ctx, name, label, watch)
    _bound_init(ctx, order, call, watch)
    if host.scope_id not in ctx.s._frames.scopes:
        targets = cb._target(ctx, call, watch)
        require(len(targets) == 1)
        require(ctx.slots.get_atom(next(iter(targets))) == ids.AtomDescriptor(ids.AtomKind.CLASS, name))
        output = ctx.read(ctx.anchor(call), watch)
        require(not output.v_heur)
        if output.v_exact:
            require(len(output.v_exact) == 1)
            atom = ids.AtomId(next(iter(output.v_exact)))
            value = ctx.slots.get_atom(atom)
            require(value.kind is ids.AtomKind.INSTANCE and value.class_qualname == name)
            require(value.alloc_stmt_id == call.stmt_id)
            return atom, name
    # A direct, signed return can occur on a normal path even when there is
    # no propagated return. Use the actual constructor site in root context.
    atom = ids.AtomDescriptor(ids.AtomKind.INSTANCE, name, call.stmt_id, name)
    return ctx.slots.intern_atom(atom), name


def _origin(ctx, parent, order, watch):
    caller, call, owner, incoming = routes.origin(ctx, parent, watch)
    require(owner == order[0])
    _bound_init(ctx, order, call, watch)
    return caller, call, incoming


def _argument(ctx, parent, order, store, watch):
    origin = _origin(ctx, parent, order, watch)
    items = transfer.witness(ctx, order, parent, store, origin, watch)
    for _, _, make, seq in items:
        _bound_init(ctx, seq, make, watch)
    return tuple((atom, name) for atom, name, _, _ in items)


def _assignment(ctx, unit, store):
    fn = ctx.lens.defs[unit.qualname].node
    require(not fn.decorator_list and argument._ordinary(fn))
    for node in fn.body:
        match node:
            case ast.Assign(targets=[ast.Attribute(value=ast.Name(id=base), attr=label)],
                            value=ast.Call() as call):
                if (base, label) == (store.base_var, store.attr_name):
                    st = ctx.statement(unit, _span(call), ir.IRCallStmt)
                    require(st and ctx.single(unit, store.value_var, store.stmt_id) is st)
                    require(st.target == store.value_var)
                    return call
    raise Refused


def _field(ctx, parent, order, field, label, watch):
    store = guard.unique(ctx, field, order, watch)
    methods._unchanged(ctx, order, "__init__", watch)
    ctor = mro.member(ctx, order, "__init__", "method")
    require(ctor)
    if ctor.target is not ctx.by_stmt[store.stmt_id][0]:
        return _argument(ctx, parent, order, store, watch)
    unit = ctor.target
    require(cb._self(ctx, unit, store.base_var) == ctor.owner)
    host, call, _ = _origin(ctx, parent, order, watch)
    if unit.scope_id not in ctx.s._frames.scopes:
        path._participant(ctx, unit, parent, watch)
    try:
        node = _assignment(ctx, unit, store)
    except Refused:
        try:
            node = defaults.assignment(ctx, unit, store, host, call)
        except Refused:
            return _argument(ctx, parent, order, store, watch)
    return (_construct(ctx, unit, node, label, watch),)


def _positive(ctx, parent, unit, load, owner, label, watch):
    obj = ctx.slots.get_atom(parent)
    require(obj.kind is ids.AtomKind.INSTANCE and obj.alloc_stmt_id in ctx.by_stmt)
    name = obj.class_qualname
    route = unit.qualname.rsplit(".", 1)[-1]
    order = lookup(ctx, name, route, watch)
    require(owner in order)
    if unit.qualname == owner + "." + route:
        caller = methods.resolve(ctx, order, route, watch)
        require(caller and caller.target is unit)
    _origin(ctx, parent, order, watch)
    try:
        getter, node, kind = init.factory(ctx, order, load.attr_name, watch)
    except Refused:
        field, kind = init._chain(ctx, order, load.attr_name, watch)
        return _field(ctx, parent, order, field, label, watch), kind
    return (_construct(ctx, getter, node, label, watch),), kind


def witness(ctx, unit, load, label, watch, incoming):
    receivers = actual.direct(ctx, unit, load, incoming, watch)
    require(1 <= len(receivers) <= 32)
    witnesses, kinds, failure = set(), set(), None
    for index, owner in sorted(receivers):
        local = watch.copy()
        try:
            items, kind = _positive(ctx, ids.AtomId(index), unit, load, owner, label, local)
        except Refused as exc:
            failure = exc
            continue
        watch.update(local)
        kinds.add(kind)
        witnesses.update(items)
        require(len(witnesses) <= 4)
    if not witnesses and failure is not None:
        raise failure
    require(witnesses and len(kinds) == 1)
    return tuple(sorted(witnesses)), next(iter(kinds))
