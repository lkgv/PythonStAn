"""One conditional super call for a source-checked but unmaterialized pack.

This is a terminal consumer of a local binding. Neither the receiver identity
nor the candidate binding enters a frame, a slot, an exact event or a search
queue. Only the source of the conditional hypothesis survives publication.
"""

from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    demand_entry_v31 as entries,
    demand_packing_v31 as packing,
    demand_sites_v31 as sites,
    demand_super_v31 as dispatch,
)
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingPlan,
    CallArguments,
    KeywordExpansion,
    StarredArgument,
)
from pythonstan.tcb_core.lattice import intern_table as ids


def _missing(ctx, unit, raw, active, watch):
    """Require the actual caller's unexpanded-star marker on every used formal."""
    active.current(ctx, unit)
    require(not ctx.writers.get((unit.scope_id, raw)))
    value = sites.read(ctx, sites.variable(ctx, unit, raw), watch)
    sites.parameter_ports(ctx, value)
    marker = ids.OpenBoundaryPort(ids.OpenPortKind.OPEN_STAR_KWARG, active.ingress.stmt_id)
    require(not value.v_exact and any(ctx.slots.get_port(v) == marker for v in value.omega_open))


def _forward(ctx, unit, terminal, active, watch):
    """Pass a full residual as one piece, including an established empty residual."""
    plan = active.plan
    require(
        plan.shape_producers
        and all(i in watch and watch[i].is_closed_exact() for i in plan.shape_producers)
    )
    args = keywords = ()
    if terminal.pos_args:
        require(plan.varargs)
        raw, values = plan.varargs
        require(terminal.pos_args == ((raw, True),) and all(not v.is_open for v in values))
        packing._sole_use(ctx, unit, raw, terminal)
        _missing(ctx, unit, raw, active, watch)
        args = (StarredArgument(values),)
    if terminal.kw_args:
        require(plan.kwargs)
        raw, values = plan.kwargs
        require(terminal.kw_args == ((None, raw),) and all(not v.is_open for _, v in values))
        packing._sole_use(ctx, unit, raw, terminal)
        _missing(ctx, unit, raw, active, watch)
        keywords = (KeywordExpansion(values),)
    require(args or keywords)
    return CallArguments(args, keywords, plan.shape_producers)


def _verify(ctx, engine, unit, call, shape, host, incoming):
    watch = {}
    node, item, ident = entries._incoming(ctx, unit, host, incoming, watch)
    target = ctx.slots.get_atom(ident)
    require(target.kind is ids.AtomKind.BOUND_METHOD and target.qualname == unit.qualname)
    active, receiver, proof = entries._bound(
        ctx, unit, host, incoming, item, ident, node, watch, None
    )
    first = entries.first(unit)
    _missing(ctx, unit, first, active, watch)
    expr, load = shape
    member = dispatch.delegate(ctx, unit, load, expr.func.value, proof.order, first, watch)
    require(member and member.scope.module_qualname not in engine.ev.polluted)
    sites.constraint(ctx, unit, call)
    args = _forward(ctx, unit, call, active, watch)
    defaults = packing._defaults(ctx, member.scope, watch)
    result = ctx.s._binder.bind_call_arguments(
        member.scope.param_sig, args, defaults, bound_self=receiver
    )
    require(isinstance(result, BindingPlan))
    require(all(not v.v_heur and ctx.s.get_slot_val(k) == v for k, v in watch.items()))
    if (call.stmt_id, member.scope.scope_id) in engine.table.events:
        return
    if (call.stmt_id, member.scope.qualname) in engine.ev.exact:
        return
    path = (
        Step(incoming.stmt_id, "open_pack", unit.qualname),
        Step(call.stmt_id, "super", member.scope.qualname),
    )
    engine.transfers.record(
        unit,
        call,
        member,
        Receiver(proof.order[0], None),
        Origin(None, None, None, path),
        "demand_conditional_super",
    )
    engine.table.count["demand_conditional_added"] += 1


def supplement(ctx, engine, unit, call, shape, candidates):
    plan = ctx.s._plan
    if not plan or not plan.demand_property_calls or not plan.conditional_events:
        return
    if engine.world.ctx is not ctx or engine.table.stop or ctx.s._budget_exhausted:
        return
    if call.stmt_id in engine.ev.closed:
        return
    if unit.scope_id in engine.ev.visited or unit.module_qualname in engine.ev.polluted:
        return
    if not isinstance(shape[0].func.value, ast.Call):
        return
    for site in sorted(candidates)[:32]:
        host, incoming = ctx.by_stmt[site]
        if host.kind is not ir.ScopeKind.MODULE or not isinstance(incoming, ir.IRCallStmt):
            continue
        if not (
            any(star for _, star in incoming.pos_args)
            or any(k is None for k, _ in incoming.kw_args)
        ):
            continue
        engine.table.count["demand_conditional_attempts"] += 1
        try:
            _verify(ctx, engine, unit, call, shape, host, incoming)
        except Refused:
            engine.table.count["demand_conditional_refused"] += 1
