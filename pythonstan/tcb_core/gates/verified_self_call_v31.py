"""Check the dispatch of an immediate call through a closed receiver formal.

A configured driver with no inputs may contain an ordinary allocation. The
driver supplies no target, argument, or evidence of execution. Every link
uses a real IR statement. This certificate is conditional on the host call
and is never an entry, slot write, return transfer or exclusion witness.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    demand_sites_v31 as sites,
    interference_v31 as integrity,
    property_order_v31 as order,
    replay_entry_v31 as replay,
    witness_binding_v31 as binding,
)
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_authority_v31 import DriverDependency, UseCertificate
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_table_v31 import Event
from pythonstan.tcb_core.gates.witness_world_v31 import Member
from pythonstan.tcb_core.global_base.constraints_entries import _entry_site
from pythonstan.tcb_core.global_base.contract_store import Write
from pythonstan.tcb_core.lattice import intern_table as ids

MAX_ATTEMPTS = 64


def _method(ctx, seq, attr, watch):
    integrity.member(ctx, seq, attr, watch)
    item = order.member(ctx, seq, attr, "method")
    require(item and item.owner == seq[0])
    sites.function(ctx, item.target)
    slot = sites.variable(ctx, ctx.signed(item.owner), attr)
    token = sites.atom(ctx, slot, watch)
    require(
        ctx.slots.get_atom(token) == ids.AtomDescriptor(ids.AtomKind.FUNCTION, item.target.qualname)
    )
    return item.target


def _terminal(ctx, host, op, watch):
    body = sites.function(ctx, host)
    key = op.func_var
    require(not host.cell_vars and not host.free_vars)
    require(len(body.body) == 1 and isinstance(body.body[0], ast.Return))
    call = sites.syntax_only(ctx, host, op)
    require(body.body[0].value is call and isinstance(call.func, ast.Name) and call.func.id == key)
    require(not call.args and not call.keywords and not op.pos_args and not op.kw_args)
    require(not ctx.writers.get((host.scope_id, key)))
    params = (*host.param_sig.posonly_params, *host.param_sig.pos_or_kw_params)
    require(params == (key,) and not host.param_sig.kwonly_params)
    require(not host.param_sig.kwarg_name and not host.param_sig.vararg_name)
    item = replay.constraint(ctx, host, op)
    place = replay.place(ctx, host, key)
    token = ctx.sole(place, watch)
    require(token is not None and ctx.sole(item.src_slot, watch) == token)
    require(ctx.s._native_method_copy_source(item.src_slot) == place)
    evidence = ctx.s._call_evidence.get((host.scope_id, op.stmt_id))
    require(evidence and not evidence.binding_errors and not evidence.callee_closed)
    value = ctx.slots.get_atom(token)
    require(value.kind is ids.AtomKind.INSTANCE and value.class_qualname)
    require(value.alloc_stmt_id is not None and value.alloc_stmt_id >= 0)
    require(not ctx.slots.get_context(value.heap_context_id))
    return token, value, item.src_slot


def _driver(ctx, unit, alloc, watch):
    """Require an independently configured, input-free caller or the module."""
    sites.clean(ctx, unit)
    require(unit.scope_id not in ctx.s._frames.scopes)
    if unit.kind is ir.ScopeKind.MODULE:
        return ctx.lens.modules[unit.module_qualname], None
    body = sites.function(ctx, unit)
    require(ctx.module[unit.module_qualname].scope_id == unit.parent_scope_id)
    require(not ctx.s._parameters(unit.param_sig) and not unit.cell_vars and not unit.free_vars)
    root = _entry_site(unit.scope_id)
    anchors = [
        (index, st)
        for index, st in enumerate(ctx.s._dynamic)
        if st.synthetic_entry and st.stmt_id == root and st.kind is sites.ConstraintKind.CALL
    ]
    require(len(anchors) == 1)
    ordinal, marker = anchors[0]
    require(not marker.pos_arg_slots and not marker.kw_arg_slots)
    slot = sites.slot(ctx, ids.make_call_target_slot_desc(root))
    require(marker.src_slot == slot)
    # An entry has an explicit external caller. Accept only the configured
    # function's own root marker. No parameter, receiver or target flows
    # from that marker into the body use proven here.
    root_token = sites.atom(ctx, slot, watch, closed=False)
    expected = ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, root, root_token)
    require([ctx.slots.get_port(k) for k in watch[slot].omega_open] == [expected])
    require(
        ctx.slots.get_atom(root_token) == ids.AtomDescriptor(ids.AtomKind.FUNCTION, unit.qualname)
    )
    require(not ctx.s._frames.speculative_only(unit.scope_id))
    require(alloc.target in unit.local_vars and alloc.target not in unit.global_vars)
    driver = DriverDependency(unit, ordinal, len(ctx.s._dynamic), marker)
    require(driver.current(ctx.s))
    return body, driver


def _allocation(ctx, unit, body, alloc, token, value, initializer, watch):
    require(alloc.target and ctx.single(unit, alloc.target) is alloc)
    require(alloc.stmt_id not in unit.compiler_only_dispatch_ids)
    ev = ctx.s._call_evidence.get((unit.scope_id, alloc.stmt_id))
    require(ev and not ev.binding_errors)
    require(isinstance(alloc, ir.IRCallStmt) and alloc.generator_body is None)
    require(alloc.func_var in unit.global_vars or unit.kind is ir.ScopeKind.MODULE)
    matches = [
        stmt
        for stmt in body.body
        if isinstance(stmt, ast.Assign)
        and len(stmt.targets) == 1
        and isinstance(stmt.targets[0], ast.Name)
        and stmt.targets[0].id == alloc.target
        and isinstance(stmt.value, ast.Call)
        and _span(stmt.value) == _span(alloc)
    ]
    require(len(matches) == 1)
    node = matches[0].value
    require(isinstance(node.func, ast.Name) and node.func.id == alloc.func_var)
    require(all(isinstance(x, ast.Constant) for x in node.args))
    require(all(x.arg and isinstance(x.value, ast.Constant) for x in node.keywords))
    require(
        len(node.args) == len(alloc.pos_args)
        and tuple(k.arg for k in node.keywords) == tuple(k for k, _ in alloc.kw_args)
    )
    require(ctx.statement(unit, _span(node), ir.IRCallStmt) is alloc)
    cls = value.class_qualname
    sites.edge(ctx, unit, alloc, cls)
    sites.edge(ctx, unit, alloc, initializer.qualname)
    operand = sites.constraint(ctx, unit, alloc)
    class_token = sites.atom(ctx, operand.src_slot, watch)
    require(ctx.slots.get_atom(class_token) == ids.AtomDescriptor(ids.AtomKind.CLASS, cls))
    require(ctx.s._constructed_instances.get(token) == class_token)
    require(operand.dst_slot == ctx.anchor(alloc) and operand.dst_slot is not None)
    place = sites.variable(ctx, unit, alloc.target)
    require(ctx.s._native_method_copy_source(place) == operand.dst_slot)
    for slot in (operand.dst_slot, place):
        require(sites.atom(ctx, slot, watch, closed=False) == token)
        sites.allocation_ports(ctx, watch[slot], alloc.stmt_id)
    plan = binding.bind(Member(initializer, "method", False), alloc, None, binding.arguments(alloc))
    require(plan and plan[0])
    return place


def _lookup(ctx, source, host, ingress, alloc, label, token, slot, watch):
    item = sites.constraint(ctx, source, ingress)
    prim = sites.atom(ctx, item.src_slot, watch, closed=False)
    value = ctx.slots.get_atom(prim)
    if value.kind is ids.AtomKind.BOUND_METHOD:
        require(value.receiver_atom == token and value.qualname == host.qualname)
        require(not ingress.kw_args and not ingress.pos_args)
        load = ctx.single(source, ingress.func_var, ingress.stmt_id)
        require(
            isinstance(load, ir.IRLoadAttr)
            and load.base_var == alloc.target
            and load.attr_name == label
        )
        require(alloc.stmt_id < load.stmt_id)
        sites.allocation_ports(ctx, watch[item.src_slot], alloc.stmt_id)
        require(
            ctx.s._native_method_copy_source(item.src_slot)
            == sites.variable(ctx, source, ingress.func_var)
        )
    else:
        require(label in ("__str__", "__repr__", "__bool__"))
        builtin = "builtins." + label[2:-2]
        require(ingress.func_var == label[2:-2])
        require(value.kind is ids.AtomKind.BUILTIN_FUNC and value.qualname == builtin)
        require(watch[item.src_slot].is_closed_exact())
        sites.edge(ctx, source, ingress, builtin)
        require(not ingress.kw_args and ingress.pos_args == ((alloc.target, False),))
        require(item.pos_arg_slots == ((slot, False),))
    plan = binding.bind(Member(host, "method", False), ingress, None, ((), ()))
    require(plan and plan[0])


def _route(ctx, host, version, source, alloc, token, place, site, watch):
    route = host.scope_id, version, site
    require(site > alloc.stmt_id and Write._current(ctx.s, route))
    require(site in ctx.by_stmt)
    u, op = ctx.by_stmt[site]
    require(
        u is source
        and isinstance(op, ir.IRCallStmt)
        and site not in source.compiler_only_dispatch_ids
    )
    evidence = ctx.s._call_evidence.get((source.scope_id, site))
    require(evidence and not evidence.binding_errors)
    sites.edge(ctx, source, op, host.qualname)
    _lookup(ctx, source, host, op, alloc, host.qualname.rsplit(".", 1)[1], token, place, watch)
    return route


def _certificate(gate, host, op, incoming):
    ctx = gate.ctx
    count = gate.table.count
    ev = gate.table.ev
    watch = {}
    version = replay.bit(ctx, host)
    require(not ctx.s._frames.speculative_only(host.scope_id))
    require(op.stmt_id not in host.compiler_only_dispatch_ids)
    count["self_call_terminal"] += 1
    token, value, anchor = _terminal(ctx, host, op, watch)
    cls = value.class_qualname
    require(value.alloc_stmt_id in ctx.by_stmt)
    source, alloc = ctx.by_stmt[value.alloc_stmt_id]
    require(isinstance(alloc, ir.IRCallStmt) and source is not host)
    count["self_call_method"] += 1
    seq = integrity.order(ctx, cls, watch)
    require(seq == (cls,) and gate.table.world.order(cls) == seq)
    require(ctx.signed(cls).scope_id == host.parent_scope_id)
    require(
        not any(
            gate.table.world.member(cls, n) for n in ("__getattribute__", "__getattr__", "__new__")
        )
    )
    require(_method(ctx, seq, host.qualname.rsplit(".", 1)[1], watch) is host)
    target = _method(ctx, seq, "__call__", watch)
    require(target is not host and (op.stmt_id, target.qualname) not in ev.exact)
    init = _method(ctx, seq, "__init__", watch)
    ids_used = {
        host.scope_id,
        target.scope_id,
        source.scope_id,
        init.scope_id,
        host.parent_scope_id,
    }
    require(not any(ctx.s._scopes[i].module_qualname in ev.polluted for i in ids_used))
    count["self_call_driver"] += 1
    body, driver = _driver(ctx, source, alloc, watch)
    count["self_call_allocation"] += 1
    place = _allocation(ctx, source, body, alloc, token, value, init, watch)
    count["self_call_entry"] += 1
    sites_in = incoming[host.qualname]
    require(0 < len(sites_in) <= 16)
    routes = tuple(
        _route(ctx, host, version, source, alloc, token, place, i, watch) for i in sorted(sites_in)
    )
    frames = ctx.s._frames
    if host.scope_id in frames.scopes:
        require(all((i, b, s) in routes for i, s, b in frames.routes if i == host.scope_id))
    count["self_call_bind"] += 1
    packet = binding.bind(Member(target, "method", False), op, None, binding.arguments(op))
    require(packet and packet[0])
    require(
        gate.revision
        and gate.fingerprint.ast_hashes
        and ctx.s.settled_publication() is gate.revision
    )
    require(all(not v.v_heur and v == ctx.s.get_slot_val(k) for k, v in watch.items()))
    prior = gate.table.events.get((op.stmt_id, target.scope_id))
    request = prior.proof.request if prior else None
    proof = Origin(
        anchor,
        alloc.stmt_id,
        request,
        (
            Step(alloc.stmt_id, "allocation", cls),
            *(Step(r[2], "physical_entry", host.qualname) for r in routes),
            Step(op.stmt_id, "closed_formal", op.func_var),
            Step(op.stmt_id, "implicit_bound_call", target.qualname),
        ),
    )
    event = Event(
        op.stmt_id,
        host.scope_id,
        target.scope_id,
        "verified_self_call",
        Receiver(cls, token),
        proof,
    )
    receipt = UseCertificate(
        "ClosedSelfCall",
        event,
        gate.fingerprint,
        gate.revision,
        tuple(sorted(watch.items())),
        routes,
        ((alloc.stmt_id, cls),),
        tuple((i, ctx.s._scopes[i]) for i in sorted(ids_used)),
        driver=driver,
    )
    require(receipt.current(ctx.s))
    return receipt


def release(gate):
    t = process_time_ns()
    ctx = gate.ctx
    count = gate.table.count
    if gate.table.stop or ctx.s._budget_exhausted:
        return
    incoming = defaultdict(set)
    for sid, rows in ctx.s._calls_by_stmt.items():
        for row in rows:
            if row.provenance == "Exact" and sid >= 0:
                incoming[row.callee_qualname].add(sid)
    trials = 0
    for sid, (unit, op) in ctx.by_stmt.items():
        if not isinstance(op, ir.IRCallStmt) or op.pos_args or op.kw_args or not unit.param_sig:
            continue
        params = (*unit.param_sig.posonly_params, *unit.param_sig.pos_or_kw_params)
        if params != (op.func_var,) or unit.qualname not in incoming or sid in gate.table.ev.closed:
            continue
        if trials >= MAX_ATTEMPTS:
            count["self_call_deferred"] += 1
            continue
        trials += 1
        count["self_call_attempt"] += 1
        try:
            piece = _certificate(gate, unit, op, incoming)
            gate.install(piece)
        except Refused:
            count["self_call_refused"] += 1
    count["self_call_cpu_ns"] += process_time_ns() - t
