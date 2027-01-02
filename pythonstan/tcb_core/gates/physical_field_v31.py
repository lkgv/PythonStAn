"""Optional second-pass proof of an actual field-backed dispatch.

Invoke only after an independent-stage property extension refuses. Nominations
choose the site and check the final symbol. They supply no class, activation,
field, receiver or target. A write is revocable and leaves all open ports open.
"""
from __future__ import annotations

import ast
from dataclasses import replace

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import callable_use_v31 as cb
from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates import initialized_member_v31 as initialized
from pythonstan.tcb_core.gates import physical_initializer_v31 as initializer
from pythonstan.tcb_core.gates import physical_carrier_v31 as carriers
from pythonstan.tcb_core.gates import physical_property_v31 as properties
from pythonstan.tcb_core.gates import physical_setter_v31 as setters
from pythonstan.tcb_core.gates import positive_member_v31 as member
from pythonstan.tcb_core.gates import positive_routes_v31 as routes
from pythonstan.tcb_core.gates import property_call_v31 as calls
from pythonstan.tcb_core.gates import property_guard_v31 as guard
from pythonstan.tcb_core.gates import property_integrity_v31 as integrity
from pythonstan.tcb_core.gates import property_method_v31 as methods
from pythonstan.tcb_core.gates import property_order_v31 as mro
from pythonstan.tcb_core.gates import property_setter_v31 as setter
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.options import ContractKind as Kind


_relay = properties.relay


def _read(ctx, order, label, watch):
    if guard.literal_default(ctx, order, label, watch):
        field, kind = label, "Field"
    else:
        cls, fn, unit = initialized._definition(ctx, order, label)
        require(unit.scope_id not in ctx.s._suspending)
        require(len(ctx.writers[cls.scope_id, label]) == 2)
        field = _relay(fn)
        require(field != label and guard.literal_default(ctx, order, field, watch))
        match fn.decorator_list:
            case [ast.Name(id="property")]:
                decl = mro.member(ctx, order, label, "property")
                require(decl and decl.target is unit)
                mod = ctx.module[cls.module_qualname]
                require("property" not in cls.local_vars and "property" not in mod.local_vars)
                kind = "Property"
            case _:
                initialized._standard(ctx, cls, label, fn)
                kind = "Cached"
        if kind == "Property":
            properties.validate(ctx, order, label, watch)
        else:
            integrity.validate(ctx, order, label, watch)
    integrity.validate(ctx, order, field, watch, field=True)
    mode = setters.check(ctx, order, field, watch)
    ctx.count("physical_setter_" + mode)
    return field, kind


_carriers = carriers.carriers


def _instance(ctx, unit, parent, base, watch):
    owner = cb._self(ctx, unit, base.base_var, watch)
    item = ctx.slots.get_atom(parent)
    require(item.kind is ids.AtomKind.INSTANCE and item.alloc_stmt_id in ctx.by_stmt)
    order = mro.order(ctx, item.class_qualname, watch)
    require(owner in order)
    label = unit.qualname.rpartition(".")[2]
    caller = methods.resolve(ctx, order, label, watch)
    require(caller and caller.target is unit)
    origin = member._origin(ctx, parent, order, watch)
    field, kind = _read(ctx, order, base.attr_name, watch)
    return initializer.witness(ctx, parent, order, origin, field, watch), kind


def _publish(ctx, unit, call, matching, label, base, parent, via, watch):
    child, kind = _instance(ctx, unit, parent, base, watch)
    value, names, links = calls._links(ctx, unit, call, base, label, (child,), watch, False)
    require(len(names) == len(links) == 1)
    if matching:
        require(any(len(q.members) == 1 and ck.accepts(q.members, names) for q in matching))
        tier = "Requested"
    else:
        require(ctx.s._plan.enumerate_property_calls)
        tier = "Enumerated"
    require(watch and not any(v.v_heur for v in watch.values()))
    write = ck.positive(ctx, unit, tier + "Physical" + kind + "Invocation", base, value, watch)
    require(write and not write.narrow and not write.use_only)
    guarded = guard.guarded(ctx, unit, write, links, base, via)
    deps = tuple(sorted(watch.routes - {guarded.entry}))
    result = replace(guarded, open_dispatch=True, prerequisites=deps)
    require(result.inputs_current(ctx.s))
    return result


def verify(ctx, unit, call, matching, label, base):
    """Use C's shape check, call binder, open dispatch and lifetime protocol."""
    plan = ctx.s._plan
    require(plan.independent_stages and plan.stage_one and matching is not None)
    require(matching or plan.enumerate_property_calls)
    require(ctx.signed(unit.qualname) is unit and unit.kind is ir.ScopeKind.FUNCTION)
    require(call.stmt_id not in unit.compiler_only_dispatch_ids)
    require(ck.source(ctx, unit) and calls._shape(ctx, unit, call) == (label, base))
    if matching:
        key = ".".join(map(str, _span(call)))
        require(all(q in ctx.requests(unit, Kind.PROPERTY) and q.subject == key for q in matching))
    ctx.count("physical_site_attempt")
    for parent, via, watch in _carriers(ctx, unit, base):
        ctx.count("physical_chain_attempt")
        try:
            result = _publish(ctx, unit, call, matching, label, base, parent, via, watch)
        except Refused:
            ctx.count("physical_chain_refused")
            continue
        ctx.count("physical_chain_checked")
        return result
    raise Refused
