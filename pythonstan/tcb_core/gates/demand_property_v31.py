"""Revocable dispatch through a freshly initialized, nonescaping receiver.

A single direct super initializer can lack a precise native callee frame.
Compose its signed argument transfer with its only direct field assignment.
Both actual allocations, their callers and the consumer are independently
checked. No heuristic proxy, base initializer frame or heap fact is evidence.
"""

from __future__ import annotations

import ast
from dataclasses import replace

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    checked_sites_v31 as ck,
    demand_entry_v31 as entries,
    demand_packing_v31 as packing,
    demand_sites_v31 as sites,
    demand_super_v31 as dispatch,
    interference_v31 as checks,
    physical_field_v31 as physical,
    positive_routes_v31 as routes,
    property_call_v31 as calls,
    property_guard_v31 as guard,
    property_setter_v31 as setter,
)
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.options import ContractKind as Kind


def _pin(ctx, unit, host, call, watch):
    """Include this particular current invocation even for an unsplit frame."""
    require(host.kind is ir.ScopeKind.MODULE)
    active = entries._entry(ctx, unit, host, call, watch, None)
    bit = 0 if unit.scope_id in ctx.s._frames.scopes else -1
    route = (unit.scope_id, bit, call.stmt_id)
    watch.routes.add(route)
    return active, route


def _consumer(ctx, unit, call, parent, watch):
    # No intervening call or alias can re-run the initializer on this receiver.
    node = sites.syntax(ctx, unit, call)
    first = entries.first(unit)
    require(all("__setattr__" not in ctx.signed(c).local_vars for c in parent.order))
    for stmt in setter.statements(sites.function(ctx, unit)):
        if isinstance(stmt, (ast.Expr, ast.Return, ast.Assign)) and stmt.value is node:
            return
        match stmt:
            case ast.Assign(
                targets=[ast.Attribute(value=ast.Name(id=key), attr=label)],
                value=ast.Constant(),
            ):
                require(key == first and not label.startswith("__"))
                require(guard.literal_default(ctx, parent.order, label, watch))
            case _:
                raise Refused
    raise Refused


def _outer(ctx, unit, host, use, base, watch):
    listener, route = _pin(ctx, unit, host, use, watch)
    require(base.base_var == entries.first(unit))
    receiver = packing.current(ctx, unit, base.base_var, listener, watch)
    parent = entries._physical(ctx, receiver, watch)
    allocation = parent.allocation
    require(ctx.by_stmt[allocation.stmt_id][0] is host)
    load = ctx.single(host, use.func_var)
    require(isinstance(load, ir.IRLoadAttr) and load.base_var == allocation.target)
    require(ctx.uses[host.scope_id, allocation.target] == [load])
    head = sites.syntax(ctx, host, use).func
    require(isinstance(head, ast.Attribute) and head.value is sites.syntax(ctx, host, allocation))
    ctor = dispatch.method(ctx, parent.order, "__init__", watch)
    require(ctor)
    outer, _ = _pin(ctx, ctor.scope, host, allocation, watch)
    require(dict(outer.plan.named)[entries.first(ctor.scope)] == receiver)
    via = None if route[1] == -1 else (*route, parent.instance)
    return listener, parent, outer, via


def _delegate(ctx, parent, outer, writer, watch):
    unit = outer.target
    require(unit is not writer and unit.qualname.endswith(".__init__"))
    match setter.statements(sites.function(ctx, unit)):
        case [
            ast.Expr(
                value=ast.Call(
                    func=ast.Attribute(value=ast.Call() as proxy, attr="__init__")
                ) as expr
            )
        ]:
            pass
        case _:
            raise Refused
    call = ctx.statement(unit, _span(expr), ir.IRCallStmt)
    require(call and sites.syntax(ctx, unit, call) is expr)
    load = ctx.single(unit, call.func_var)
    require(isinstance(load, ir.IRLoadAttr) and ctx.uses[unit.scope_id, call.func_var] == [call])
    first = entries.first(unit)
    receiver = packing.current(ctx, unit, first, outer, watch)
    member = dispatch.delegate(ctx, unit, load, proxy, parent.order, first, watch)
    require(member and member.scope is writer and writer.qualname.endswith(".__init__"))
    return packing.bind(ctx, unit, call, writer, receiver, watch, outer)


def _assignment(ctx, delegated, store):
    """Read the signed source transfer only. The base formal may be heuristic."""
    writer = delegated.target
    first = entries.first(writer)
    match setter.statements(sites.function(ctx, writer)):
        case [
            ast.Assign(
                targets=[ast.Attribute(value=ast.Name(id=who), attr=label) as left],
                value=ast.Name(id=name),
            )
        ]:
            require(first == who == store.base_var)
            require((label, name) == (store.attr_name, store.value_var))
            require(ctx.statement(writer, _span(left), ir.IRStoreAttr) is store)
            sites.position(ctx, writer, store)
            require(name != first and not ctx.writers.get((writer.scope_id, name)))
            arg = dict(delegated.plan.named).get(name)
            require(arg)
            return arg
    raise Refused


def _arguments(plan):
    yield from (arg for _, arg in plan.named)
    if plan.varargs:
        yield from plan.varargs[1]
    if plan.kwargs:
        yield from (arg for _, arg in plan.kwargs[1])


def _child(ctx, host, parent, outer, base, watch):
    field, kind = physical._read(ctx, parent.order, base.attr_name, watch)
    if field != base.attr_name:
        checks.member(ctx, parent.order, base.attr_name, watch)
    store = checks.field(ctx, parent.order, field, watch)
    writer = ctx.by_stmt[store.stmt_id][0]
    delegated = _delegate(ctx, parent, outer, writer, watch)
    arg = _assignment(ctx, delegated, store)
    require(any(arg is actual for actual in _arguments(outer.plan)))
    child = entries._physical(ctx, arg, watch)
    allocation = child.allocation
    require(ctx.by_stmt[allocation.stmt_id][0] is host and child.instance != parent.instance)
    require(ctx.uses[host.scope_id, allocation.target] == [parent.allocation])
    sites.before(ctx, host, allocation, parent.allocation)
    init = dispatch.method(ctx, child.order, "__init__", watch)
    if init is None:
        require(not allocation.pos_args and not allocation.kw_args)
    else:
        actual, _ = _pin(ctx, init.scope, host, allocation, watch)
        require(dict(actual.plan.named)[entries.first(init.scope)] == arg)
    return arg, child, kind


def _publish(ctx, unit, call, matching, label, base, host, use):
    watch = routes.Evidence()
    listener, parent, outer, via = _outer(ctx, unit, host, use, base, watch)
    _consumer(ctx, unit, call, parent, watch)
    arg, child, kind = _child(ctx, host, parent, outer, base, watch)
    member = dispatch.method(ctx, child.order, label, watch)
    require(member)
    packing.bind(ctx, unit, call, member.scope, arg, watch, listener)
    expected = {member.scope.qualname}
    if matching:
        require(any(len(q.members) == 1 and ck.accepts(q.members, expected) for q in matching))
        tier = "Requested"
    else:
        require(ctx.s._plan.enumerate_property_calls)
        tier = "Enumerated"
    witnesses = ((child.instance, child.order[0]),)
    value, names, links = calls._links(ctx, unit, call, base, label, witnesses, watch, False)
    require(names == expected and len(links) == 1)
    write = ck.positive(ctx, unit, tier + "Super" + kind + "Invocation", base, value, watch)
    require(write and not write.narrow and not write.use_only)
    guarded = guard.guarded(ctx, unit, write, links, base, via)
    deps = tuple(sorted(watch.routes - {guarded.entry}))
    result = replace(guarded, open_dispatch=True, prerequisites=deps)
    require(result.inputs_current(ctx.s))
    return result


def verify(ctx, unit, call, matching, label, base):
    plan = ctx.s._plan
    require(plan.demand_property_calls and plan.independent_stages and plan.stage_one)
    require(matching is not None and (matching or plan.enumerate_property_calls))
    require(calls._shape(ctx, unit, call) == (label, base))
    if matching:
        key = ".".join(map(str, _span(call)))
        require(all(q in ctx.requests(unit, Kind.PROPERTY) and q.subject == key for q in matching))
    for site in sorted(routes._index(ctx).get(unit.qualname, ()))[:16]:
        host, use = ctx.by_stmt[site]
        if host.kind is not ir.ScopeKind.MODULE or not isinstance(use, ir.IRCallStmt):
            continue
        ctx.count("demand_property_attempt")
        try:
            result = _publish(ctx, unit, call, matching, label, base, host, use)
        except Refused:
            ctx.count("demand_property_refused")
            continue
        ctx.count("demand_property_checked")
        return result
    raise Refused
