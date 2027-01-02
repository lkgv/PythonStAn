"""Add positive-only dispatches established on the current physical revision.

Verification starts at a real, non-synthetic ingress. It never consumes a
witness-table hypothesis, creates a new point-to fact or settles a callee.
Refusals are local to that activation, including ordinary arity failures.
"""

from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.gates import (
    demand_conditional_v31 as conditional,
    demand_entry_v31 as entries,
    demand_names_v31 as names,
    demand_packing_v31 as packing,
    demand_sites_v31 as sites,
    demand_super_v31 as dispatch,
    property_families_v31 as families,
)
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.lattice import intern_table as ids


def _candidate(ctx, unit, call):
    if not isinstance(call, ir.IRCallStmt) or unit.kind is not ir.ScopeKind.FUNCTION:
        return False
    load = ctx.single(unit, call.func_var)
    if not isinstance(load, ir.IRLoadAttr):
        return False
    if any(star for _, star in call.pos_args) or any(k is None for k, _ in call.kw_args):
        return True
    op = ctx.single(unit, load.base_var)
    if isinstance(op, ops.IRSuperResolve) or (
        isinstance(op, ir.IRCallStmt) and op.func_var == "super"
    ):
        return True
    if unit.param_sig and call.pos_args:
        sig = unit.param_sig
        args = (*sig.posonly_params, *sig.pos_or_kw_params)
        return bool(
            args
            and call.pos_args[0] == (args[0], False)
            and (load.base_var in unit.global_vars or isinstance(op, ir.IRLoadAttr))
        )
    return False


def _body(ctx, unit, call):
    fn = sites.function(ctx, unit)
    node = sites.syntax(ctx, unit, call)
    require(isinstance(node.func, ast.Attribute))
    for stmt in fn.body:
        if isinstance(stmt, (ast.Return, ast.Expr, ast.Assign)) and stmt.value is node:
            break
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
            continue
        require(isinstance(stmt, ast.Assign) and len(stmt.targets) == 1)
        require(isinstance(stmt.targets[0], ast.Name))
        require(isinstance(stmt.value, (ast.Constant, ast.Tuple, ast.Dict)))
        require(
            all(
                isinstance(n, (ast.Name, ast.Load, ast.Constant, ast.Tuple, ast.Dict))
                for n in ast.walk(stmt.value)
            )
        )
    else:
        raise Refused
    load = ctx.single(unit, call.func_var)
    require(isinstance(load, ir.IRLoadAttr) and load.attr_name == node.func.attr)
    require(ctx.uses[unit.scope_id, call.func_var] == [call])
    return node, load


def _qualified(ctx, unit, node, load, first, order, watch):
    require(node.args and isinstance(node.args[0], ast.Name) and node.args[0].id == first)
    base = node.func.value
    key = families.spelling(base).partition(".")[0]
    require(key in unit.global_vars and key not in unit.local_vars | unit.free_vars)
    cls = names.resolve(ctx, unit.module_qualname, base, watch)
    require(cls in order)
    ident = sites.atom(ctx, sites.variable(ctx, unit, load.base_var), watch)
    require(ctx.slots.get_atom(ident) == ids.AtomDescriptor(ids.AtomKind.CLASS, cls))
    seq = dispatch.order(ctx, cls, watch)
    return dispatch.method(ctx, seq, load.attr_name, watch)


def _target(ctx, unit, node, load, entry):
    watch, activation = entry.watch, entry.activation
    base = node.func.value
    if isinstance(base, ast.Name) and base.id in dict(activation.plan.named):
        arg = packing.current(ctx, unit, base.id, activation, watch)
        proof = entries.physical(ctx, arg, watch, activation)
        member = dispatch.method(ctx, proof.order, load.attr_name, watch)
        return proof, member, arg, "packed"
    first = entries.first(unit)
    arg = packing.current(ctx, unit, first, activation, watch)
    proof = entries.physical(ctx, arg, watch, activation)
    parent = ctx.s._scopes[unit.parent_scope_id]
    require(parent.kind is ir.ScopeKind.CLASS and parent.qualname in proof.order)
    if isinstance(base, ast.Call):
        member = dispatch.delegate(ctx, unit, load, base, proof.order, first, watch)
        return proof, member, arg, "super"
    member = _qualified(ctx, unit, node, load, first, proof.order, watch)
    return proof, member, None, "qualified"


def _verify(ctx, engine, unit, call, shape, entry):
    node, load = shape
    proof, member, receiver, kind = _target(ctx, unit, node, load, entry)
    require(member)
    target = member.scope
    table = engine.table
    site = call.stmt_id
    require(site not in engine.ev.closed or (site, target.qualname) in engine.ev.exact)
    require(
        unit.scope_id not in engine.ev.visited and unit.module_qualname not in engine.ev.polluted
    )
    require(target.module_qualname not in engine.ev.polluted)
    table.count["demand_argument_checks"] += 1
    packing.bind(ctx, unit, call, target, receiver, entry.watch, entry.activation)
    require(
        entry.watch
        and all(not v.v_heur and ctx.s.get_slot_val(k) == v for k, v in entry.watch.items())
    )
    steps = [Step(proof.allocation.stmt_id, "allocation", proof.order[0])]
    steps.extend(Step(i, "activation", ctx.by_stmt[i][0].qualname) for i in entry.sites)
    steps.append(Step(site, kind, target.qualname))
    origin = Origin(proof.anchor, proof.allocation.stmt_id, None, tuple(steps))
    value = Receiver(proof.order[0], proof.instance)
    key = site, target.scope_id
    if key not in table.events or not table.events[key].exact:
        engine.transfers.record(unit, call, member, value, origin, "demand_" + kind)
        table.count["demand_recorded"] += 1
        if (site, target.qualname) in engine.ev.exact:
            table.count["demand_already_exact"] += 1
    table.count["demand_verified_" + kind] += 1


def supplement(ctx, engine):
    """Verify before client publication. No proof survives a revision change."""
    plan = ctx.s._plan
    if (
        not plan
        or not plan.demand_property_calls
        or not plan.positive_events
        or not plan.stage_one
        or not plan.independent_stages
        or ctx.s._budget_exhausted
    ):
        return
    if ctx.s.settled_publication() is None or engine.world.ctx is not ctx:
        return
    table = engine.table
    if table.stop:
        return
    paths = entries.Entries(ctx, table.count)
    for unit, call in ctx.by_stmt.values():
        if not _candidate(ctx, unit, call) or unit.qualname not in paths.incoming:
            continue
        table.count["demand_sites"] += 1
        try:
            shape = _body(ctx, unit, call)
        except Refused:
            table.count["demand_shape_refused"] += 1
            continue
        for entry in paths.paths(unit):
            table.count["demand_attempts"] += 1
            try:
                _verify(ctx, engine, unit, call, shape, entry)
            except Refused:
                table.count["demand_refused"] += 1
        if plan.conditional_events:
            conditional.supplement(ctx, engine, unit, call, shape, paths.incoming[unit.qualname])
