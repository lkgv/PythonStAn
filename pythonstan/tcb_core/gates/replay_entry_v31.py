"""Replay one physical ingress without joining synthetic or speculative arguments.

This only attests a possible use. It never reactivates a clean frame, writes
to an argument or return slot, changes the provenance bit or closes a port.
"""

from __future__ import annotations

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    demand_entry_v31 as entries,
    demand_packing_v31 as packing,
    demand_sites_v31 as sites,
)
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.global_base.constraint_builder import ConstraintKind
from pythonstan.tcb_core.global_base.contract_store import Write
from pythonstan.tcb_core.lattice import intern_table as ids


def bit(ctx, unit):
    f, uid = ctx.s._frames, unit.scope_id
    sites.signed(ctx, unit)
    require(uid not in f.external)
    if uid not in f.scopes:
        return -1
    require((uid in f.active) != (uid in f.clean))
    if uid in f.active:
        require(uid in f.supported)
        return 1
    return 0


def _physical(ctx, unit, u, call, version, watch):
    """Recover an actual module call, independently of the public parameter join."""
    require(u.kind is ir.ScopeKind.MODULE and call.stmt_id >= 0)
    require(Write._current(ctx.s, (unit.scope_id, version, call.stmt_id)))
    sites.function(ctx, unit)
    sites.edge(ctx, u, call, unit.qualname)
    expr = sites.syntax(ctx, u, call)
    item = sites.constraint(ctx, u, call)
    token = sites.atom(ctx, item.src_slot, watch, closed=False)
    target = ctx.slots.get_atom(token)
    require(target.qualname == unit.qualname)
    if target.kind is ids.AtomKind.BOUND_METHOD:
        active, _, _ = entries._bound(ctx, unit, u, call, item, token, expr, watch, None)
        return active
    require(target.kind is ids.AtomKind.FUNCTION and not watch[item.src_slot].omega_open)
    require(unit.parent_scope_id == u.scope_id)
    require(unit.qualname == u.qualname + "." + call.func_var)
    decl = ctx.single(u, call.func_var)
    require(isinstance(decl, ir.IRFuncDef) and decl.child_scope_id == unit.scope_id)
    sites.before(ctx, u, decl, call)
    return packing.bind(ctx, u, call, unit, None, watch)


def paths(inbox, unit):
    ctx = inbox.ctx
    try:
        version = bit(ctx, unit)
    except Refused:
        return
    # In an ordinary or exclusive-clean context the longer, checked
    # composition through another caller is also available.
    if version != 1:
        yield from inbox.paths(unit)
        return
    for site in sorted(inbox.incoming.get(unit.qualname, ()))[:32]:
        owner, call = ctx.by_stmt[site]
        if owner.kind is not ir.ScopeKind.MODULE or not isinstance(call, ir.IRCallStmt):
            continue
        watch = {}
        inbox.count["physical_entries"] += 1
        try:
            active = _physical(ctx, unit, owner, call, version, watch)
        except Refused:
            inbox.count["physical_entry_refused"] += 1
        else:
            yield entries.Entry(active, (site,), watch)


def place(ctx, unit, key, desc=None):
    """Resolve the actual version. Never read a public join in a split frame."""
    version = bit(ctx, unit)
    if desc is None:
        require(key not in unit.free_vars | unit.cell_vars)
        if unit.param_sig and key in ctx.s._parameters(unit.param_sig):
            desc = ids.SlotDescriptor(ids.SlotKind.PARAM, unit.scope_id, key)
        else:
            require(key in unit.local_vars)
            desc = ids.SlotDescriptor(ids.SlotKind.VAR, unit.scope_id, key)
    slot = ctx.slots._slot_map.get(desc)
    require(slot is not None and slot not in ctx.s._suspended_coarse_edges)
    if version == 1:
        f = ctx.s._frames
        require(f.owner.get(slot) == unit.scope_id and slot in f.mapping)
        slot = f.version(slot, 1)
        require(slot not in ctx.s._suspended_coarse_edges)
    require(ctx.s._frames.public_peer(slot) is None)
    return slot


def current(ctx, unit, key, active, watch):
    active.current(ctx, unit)
    require(not ctx.writers.get((unit.scope_id, key)))
    argument = dict(active.plan.named).get(key)
    require(argument and argument.producers and not argument.value.v_heur)
    require(len(argument.value.v_exact) == 1)
    require(all(slot in watch for slot in argument.producers))
    location = place(ctx, unit, key)
    value = ctx.read(location, watch)
    require(not value.v_heur and argument.value.v_exact.issubset(value.v_exact))
    return argument


def constraint(ctx, unit, st):
    version = bit(ctx, unit)
    if version != 1:
        return sites.constraint(ctx, unit, st)
    require(st.stmt_id not in ctx.s._operator_sites)
    f = ctx.s._frames
    matches = [
        item
        for item in ctx.s._dynamic
        if item.kind is ConstraintKind.CALL
        and item.scope_id == unit.scope_id
        and item.stmt_id == st.stmt_id
        and item.provenance_bit == 1
        and not item.synthetic_entry
        and f.live(item)
        and not f.conditional(item)
    ]
    require(len(matches) == 1)
    item = matches[0]
    slot = place(ctx, unit, None, ids.make_call_target_slot_desc(st.stmt_id))
    require(item.src_slot == slot and item.generator_body is None)
    require(item.pos_arg_slots == tuple((place(ctx, unit, n), star) for n, star in st.pos_args))
    require(item.kw_arg_slots == tuple((k, place(ctx, unit, n)) for k, n in st.kw_args))
    return item
