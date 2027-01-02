"""Source-anchored argument and receiver witnesses for open dispatch.

Follow a unique call argument to a direct allocation, or to the independently
verified receiver of the invoking method. Never lift a pooled formal on its own.
"""
from __future__ import annotations

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import callable_use_v31 as cb, property_argument_v31 as argument
from pythonstan.tcb_core.gates import property_guard_v31 as guard, positive_routes_v31 as routes
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.gates.value_origins_v31 import unshared
from pythonstan.tcb_core.lattice import intern_table as ids


def _receiver(ctx, host, key, incoming, watch):
    owner = cb._self(ctx, host, key, watch)
    require(incoming is None or incoming[3] is not None)
    via = guard.receivers(ctx, host, key, watch, incoming)
    require(1 <= len(via) <= 32)
    return [(ids.AtomId(i), owner) for i in sorted(via)
            if ctx.slots.get_atom(i).alloc_stmt_id in ctx.by_stmt]


def _allocation(ctx, host, key, use, incoming, watch):
    require(unshared(ctx, host, key))
    allocation = ctx.single(host, key, use.stmt_id)
    require(isinstance(allocation, ir.IRCallStmt) and allocation.target == key)
    values = routes.live(ctx, host, ctx.source(host, key), incoming, watch)
    require(len(values) == 1)
    atom = ids.AtomId(next(iter(values)))
    value = ctx.slots.get_atom(atom)
    require(value.kind is ids.AtomKind.INSTANCE and value.alloc_stmt_id == allocation.stmt_id)
    u, st, cls, entry = routes.origin(ctx, atom, watch)
    require(u is host and st is allocation and entry == incoming)
    return [(atom, cls)]


def _actual(ctx, host, key, site, incoming, watch):
    if ctx.writers.get((host.scope_id, key)):
        return _allocation(ctx, host, key, site, incoming, watch)
    return _receiver(ctx, host, key, incoming, watch)


def through(ctx, host, key, site, incoming, watch):
    """At most one additional binding. Follow the exact call into this version."""
    branch = watch.copy()
    try:
        candidates = _actual(ctx, host, key, site, incoming, branch)
    except Refused:
        require(not ctx.writers.get((host.scope_id, key)))
        require(key not in host.cell_vars and key not in host.free_vars)
        src, atom = incoming[2:] if incoming else routes.establish(ctx, host, watch)
        caller, call = ctx.by_stmt[src]
        actual = argument._binding(ctx, caller, call, host.param_sig, key, implicit=atom is not None)
        outer = routes.entry(ctx, caller, watch)
        choices = _actual(ctx, caller, actual, call, outer, watch)
        values = routes.live(ctx, host, ctx.source(host, key), incoming, watch)
        return [(i, cls) for i, cls in choices if values.contains(i)]
    watch.update(branch)
    return candidates


def direct(ctx, host, load, incoming, watch):
    """A selected local receiver must have a genuine allocation or formal route."""
    require(not ctx.writers.get((host.scope_id, load.base_var)) or unshared(ctx, host, load.base_var))
    return through(ctx, host, load.base_var, load, incoming, watch)
