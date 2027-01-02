"""Check a scheduled dynamic call using a physical invocation and a literal key.

The request is only a scope, use interval and tentative symbol. Resolve the
key by replaying an actual entry, not by comparing the requested spelling
to every method in the project.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    demand_entry_v31 as entries,
    demand_names_v31 as names,
    demand_sites_v31 as sites,
    demand_super_v31 as dispatch,
    replay_entry_v31 as replay,
)
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_table_v31 import Event
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.options import ContractKind


def _shape(ctx, unit, call):
    fn = sites.function(ctx, unit)
    node = sites.syntax_only(ctx, unit, call)
    lookup = ctx.single(unit, call.func_var)
    require(isinstance(lookup, ir.IRCallStmt) and lookup.func_var == "getattr")
    sites.before(ctx, unit, lookup, call)
    match fn.body:
        case [ast.Return(value=outer)] | [ast.Expr(value=outer)]:
            require(outer is node)
        case _:
            raise Refused
    invocation = sites.syntax_only(ctx, unit, lookup)
    require(node.func is invocation and isinstance(invocation.func, ast.Name))
    require(
        invocation.func.id == "getattr" and not invocation.keywords and len(invocation.args) == 2
    )
    require(not any(star for _, star in lookup.pos_args))
    obj, key = invocation.args
    require(isinstance(obj, ast.Name) and lookup.pos_args[0][0] == obj.id)
    require(isinstance(key, (ast.Constant, ast.Name)))
    require(arguments(call) is not None)
    # An argument expression with side effects could mutate a class or
    # replace a bound method. No such producer is assumed transparent.
    values = (*node.args, *(kw.value for kw in node.keywords))
    require(all(isinstance(n, (ast.Name, ast.Constant)) for n in values))
    module, blocked = names._module(ctx, unit.module_qualname)
    require("builtins" not in ctx.module and "getattr" not in blocked)
    require(
        "getattr" not in module.local_vars and "getattr" not in unit.local_vars | unit.free_vars
    )
    require("getattr" in unit.global_vars and ctx.single(module, "getattr") is None)
    replay.constraint(ctx, unit, call)
    replay.constraint(ctx, unit, lookup)
    return lookup, obj.id, key


def _label(ctx, unit, active, lookup, key, watch):
    raw = lookup.pos_args[1][0]
    if isinstance(key, ast.Constant):
        require(
            type(key.value) is str and key.value.isidentifier() and not key.value.startswith("__")
        )
        place = replay.place(ctx, unit, raw)
        value = ctx.read(place, watch)
        require(not value.v_heur and not value.omega_open and len(value.v_exact) == 1)
        token = ctx.slots.get_atom(next(iter(value.v_exact)))
        require(token.kind is ids.AtomKind.CONST_STR and token.const_val == key.value)
        return key.value
    else:
        require(raw == key.id)
        argument = replay.current(ctx, unit, raw, active, watch)
    require(not argument.value.omega_open and len(argument.value.v_exact) == 1)
    atom = ctx.slots.get_atom(next(iter(argument.value.v_exact)))
    require(atom.kind is ids.AtomKind.CONST_STR and type(atom.const_val) is str)
    require(atom.const_val.isidentifier() and not atom.const_val.startswith("__"))
    return atom.const_val


def routes(ctx, entry):
    """Reconstruct every edge from the grounding module through the final host."""
    result = []
    sites0 = entry.sites
    require(0 < len(sites0) <= 3)
    hosts = [ctx.by_stmt[x][0] for x in sites0]
    require(hosts[0].kind is ir.ScopeKind.MODULE)
    for uid, site in zip((*hosts[1:], entry.activation.target), sites0, strict=True):
        bit = replay.bit(ctx, uid)
        result.append((uid.scope_id, bit, site))
    return tuple(result)


def _verify(gate, unit, call, shape, entry, idx, proposed):
    ctx, watch = gate.ctx, entry.watch.copy()
    active = entry.activation
    lookup, raw, key = shape
    builtin = replay.constraint(ctx, unit, lookup)
    resolved = ctx.read(builtin.src_slot, watch)
    require(not resolved.v_heur and not resolved.omega_open and len(resolved.v_exact) == 1)
    token = ctx.slots.get_atom(next(iter(resolved.v_exact)))
    require(token.kind is ids.AtomKind.BUILTIN_FUNC and token.qualname == "builtins.getattr")
    sites.edge(ctx, unit, lookup, token.qualname)
    arg = replay.current(ctx, unit, raw, active, watch)
    physical = entries.physical(ctx, arg, watch, active)
    cls = physical.order[0]
    label = _label(ctx, unit, active, lookup, key, watch)
    member = dispatch.method(ctx, physical.order, label, watch)
    require(member and member.binding == "method")
    dest = member.scope
    require(dest.qualname.removeprefix("src.") == proposed)
    require(bind(member, call, None, arguments(call)) is not None)
    require(not gate.table.world.member(cls, "__getattribute__"))
    allocation = physical.allocation.stmt_id
    path = (
        Step(allocation, "allocation", cls),
        *(Step(s, "ingress", ctx.by_stmt[s][0].qualname) for s in entry.sites),
        Step(lookup.stmt_id, "literal_lookup", label),
        Step(call.stmt_id, "bound_method", dest.qualname),
    )
    proof = Origin(physical.anchor, allocation, idx, path)
    event = Event(
        call.stmt_id,
        unit.scope_id,
        dest.scope_id,
        "checked_getattr",
        Receiver(cls, physical.instance),
        proof,
    )
    return gate.commit("BoundReflectiveCall", event, watch, routes(ctx, entry))


def release(gate, plan):
    requested = [(i, q) for i, q in enumerate(plan.queries) if q.kind is ContractKind.REFLECT_EVENT]
    if not requested or gate.table.stop:
        return
    ctx = gate.ctx
    count = gate.table.count
    start = process_time_ns()
    locations = defaultdict(list)
    for unit, stmt in ctx.by_stmt.values():
        if unit.kind is ir.ScopeKind.FUNCTION and isinstance(stmt, ir.IRCallStmt):
            locations[unit.qualname.removeprefix("src."), ".".join(map(str, _span(stmt)))].append(
                (unit, stmt)
            )
    inbox = entries.Entries(ctx, count)
    count["reflect_setup_ns"] += process_time_ns() - start
    for idx, q in requested:
        for proposed in q.members:
            count["reflect_attempts"] += 1
            candidates = locations.get((q.scope, q.subject), ())
            if len(candidates) != 1:
                count["reflect_alignment"] += 1
                continue
            unit, call = candidates[0]
            try:
                shape = _shape(ctx, unit, call)
            except Refused:
                count["reflect_shape"] += 1
                continue
            for entry in replay.paths(inbox, unit):
                count["reflect_checks"] += 1
                try:
                    committed = _verify(gate, unit, call, shape, entry, idx, proposed)
                except Refused:
                    count["reflect_rejected_ingress"] += 1
                else:
                    count["reflect_admitted" if committed else "reflect_redundant"] += 1
                    break
            else:
                count["reflect_unproved"] += 1
    count["reflect_cpu_ns"] += process_time_ns() - start
