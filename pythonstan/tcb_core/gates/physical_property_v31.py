"""Protect read-only data descriptors without rejecting ordinary instance writes.

Only signed @property getters get this rule. Any dotted class replacement,
dynamic alias, unsupported receiver, non-data descriptor, write under an
unknown setter or incomplete constructor proof still fails closed.
"""
from __future__ import annotations
import ast

from pythonstan.tcb_core.gates import physical_origin_v31 as origin
from pythonstan.tcb_core.gates import physical_initializer_v31 as initializer
from pythonstan.tcb_core.gates import physical_setter_v31 as setters
from pythonstan.tcb_core.gates import positive_member_v31 as member
from pythonstan.tcb_core.gates import property_guard_v31 as guard
from pythonstan.tcb_core.gates import property_integrity_v31 as integrity
from pythonstan.tcb_core.gates import property_order_v31 as mro
from pythonstan.tcb_core.gates import property_setter_v31 as setter
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require


def relay(fn):
    receiver, = setter.formals(fn, 1)
    match setter.statements(fn):
        case [ast.Return(value=ast.Attribute(value=ast.Name(id=who), attr=field))]:
            require(who == receiver)
        case [ast.Assign(targets=[ast.Name(id=temp)], value=ast.Attribute(
                value=ast.Name(id=who), attr=field)), ast.Return(value=ast.Name(id=out))]:
            require(temp == out and temp != receiver and who == receiver)
        case _:
            raise Refused
    require(not field.startswith("__"))
    return field


def _nested(ctx, seq, local, label, watch, trail):
    """A single ordinary getter whose backing can only be an instance or absent."""
    decl = mro.member(ctx, seq, label, "property")
    require(decl)
    fn = ctx.lens.defs[decl.target.qualname].node
    require(len(fn.decorator_list) == 1 and isinstance(fn.decorator_list[0], ast.Name)
            and fn.decorator_list[0].id == "property")
    cls = ctx.signed(decl.owner)
    require(cls and "property" not in cls.local_vars and "property" not in ctx.module[cls.module_qualname].local_vars)
    field = relay(fn)
    require(field != label and guard.literal_default(ctx, seq, field, watch))
    validate(ctx, seq, label, watch, trail)
    integrity.validate(ctx, seq, field, watch, field=True)
    store = guard.unique(ctx, field, seq, watch)
    writer = ctx.by_stmt[store.stmt_id][0]
    require(writer.qualname.endswith(".__init__") and writer.qualname.rpartition(".")[0] in seq)
    require(initializer.cb._self(ctx, writer, store.base_var) in seq)
    rhs = initializer._rhs(ctx, writer, store)
    require(isinstance(rhs, ast.Call))
    child = member._class(ctx, writer, rhs.func, watch)
    child_order = mro.order(ctx, child, watch)
    if local:
        # _local validated the wrapper and the ordinary object fallback.
        helper = mro.member(ctx, seq, "__setattr__", "method")
        require(helper)
        _, names, body = setters._signed(ctx, helper)
        setters._literal(body, field, names)
    else:
        setters.check(ctx, seq, field, watch)
    return child_order


def _instance_store(ctx, store, label, watch, trail):
    unit, _ = ctx.by_stmt[store.stmt_id]
    seq, nested, local = origin.receiver(ctx, unit, store, watch)
    if nested:
        require(len(trail) == 1)
        seq = _nested(ctx, seq, local, nested, watch, trail)
    decl = mro.member(ctx, seq, label, "property")
    require(decl)
    # An ordinary write to an instance does not replace a data descriptor.
    # Reflective changes to its class or backing field remain guarded.
    integrity.validate(ctx, seq, label, watch, field=True)
    ctx.count("physical_nonclass_store")


def validate(ctx, seq, label, watch, trail=()):
    """Preserve all ordinary guards except for a signed instance-only store."""
    require(label not in trail and len(trail) < 2)
    integrity.validate(ctx, seq, label, watch, field=True)
    writes = ctx.s._attribute_writes
    require(None not in writes and "*" not in writes)
    if label not in writes:
        return
    stores = guard._stores(ctx, label)
    require(1 <= len(stores) <= 32)
    for store in stores:
        branch = watch.copy()
        try:
            guard._separate(ctx, store, seq, branch)
        except Refused:
            branch = watch.copy()
            _instance_store(ctx, store, label, branch, (*trail, label))
        watch.update(branch)
