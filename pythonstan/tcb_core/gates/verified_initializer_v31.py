"""Prove terminal constructor-hook dispatch using a live class operand.

No instance is fabricated. The receiver of type.__call__ is the class. A
normal allocation by the signed built-in base invokes the first local
initializer. This implication grants neither a return value nor exclusivity.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    demand_names_v31 as names,
    demand_sites_v31 as sites,
    initializer_order_v31 as layout,
    property_families_v31 as families,
    replay_entry_v31 as replay,
    witness_binding_v31 as binding,
)
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_authority_v31 import UseCertificate
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_table_v31 import Event
from pythonstan.tcb_core.gates.witness_world_v31 import Member
from pythonstan.tcb_core.global_base.contract_store import Write
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.options import ContractKind


def _syntax(ctx, host, call, body):
    require(isinstance(call, ir.IRCallStmt) and call.generator_body is None)
    require(
        call.subscript_delete is None and ctx.statement(host, _span(call), ir.IRCallStmt) is call
    )
    matches = [
        n for n in families.owned(body) if isinstance(n, ast.Call) and _span(n) == _span(call)
    ]
    require(len(matches) == 1)
    expr = matches[0]
    require(isinstance(expr.func, ast.Name) and expr.func.id == call.func_var)
    require(expr.func.id not in host.local_vars | host.free_vars | host.cell_vars)
    require(expr.func.id in host.global_vars)
    require(
        len(expr.args) == len(call.pos_args)
        and not any(isinstance(a, ast.Starred) for a in expr.args)
    )
    require(tuple(k.arg for k in expr.keywords) == tuple(n for n, _ in call.kw_args))
    require(binding.arguments(call) is not None)
    return expr.func


def _incoming(ctx, auth, host, site, bit, watch):
    parent, call = ctx.by_stmt[site]
    require(site >= 0 and isinstance(call, ir.IRCallStmt) and auth.live(parent, call))
    route = host.scope_id, bit, site
    require(Write._current(ctx.s, route))
    sites.edge(ctx, parent, call, host.qualname)
    evidence = ctx.s._call_evidence.get((parent.scope_id, site))
    require(evidence and not evidence.binding_errors)
    # Preserve the actual producer. A guessed name or synthetic root cannot
    # supply this premise, even if the class argument is a literal.
    slot = replay.place(ctx, parent, None, ids.make_call_target_slot_desc(site))
    v = ctx.read(slot, watch)
    require(v.v_exact and not v.v_heur)
    for i in v.v_exact:
        target = ctx.slots.get_atom(i)
        if target.qualname != host.qualname or target.kind not in (
            ids.AtomKind.FUNCTION,
            ids.AtomKind.BOUND_METHOD,
        ):
            continue
        method = target.kind is ids.AtomKind.BOUND_METHOD
        if method and target.receiver_atom is None:
            continue
        if (
            binding.bind(
                Member(host, "method" if method else "function", False),
                call,
                None,
                binding.arguments(call),
                bound=method,
            )
            is not None
        ):
            return route
    raise Refused


def _entry(ctx, auth, host, incoming, watch, count, trail=(), fuel=None):
    """Search at most four genuine ingress steps. Never assume a dormant body."""
    if fuel is None:
        fuel = [64]
    if host.kind is ir.ScopeKind.MODULE:
        sites.signed(ctx, host)
        return ()
    require(host.kind is ir.ScopeKind.FUNCTION and host.scope_id not in trail and len(trail) < 4)
    sites.function(ctx, host)
    bit = replay.bit(ctx, host)
    for site in sorted(incoming.get(host.qualname, ()))[:32]:
        require(fuel[0] > 0)
        fuel[0] -= 1
        count["init_application_backsteps"] += 1
        partial = {}
        try:
            route = _incoming(ctx, auth, host, site, bit, partial)
            parent = ctx.by_stmt[site][0]
            earlier = _entry(
                ctx, auth, parent, incoming, partial, count, (*trail, host.scope_id), fuel
            )
        except Refused:
            continue
        watch.update(partial)
        return (*earlier, route)
    raise Refused


def _class(ctx, host, call, name, body, watch):
    key = _syntax(ctx, host, call, body)
    value = names.resolve(ctx, host.module_qualname, key, watch)
    require(value == name)
    item = replay.constraint(ctx, host, call)
    token = ctx.sole(item.src_slot, watch)
    require(
        token is not None
        and ctx.slots.get_atom(token) == ids.AtomDescriptor(ids.AtomKind.CLASS, name)
    )
    sites.edge(ctx, host, call, name)
    evidence = ctx.s._call_evidence.get((host.scope_id, call.stmt_id))
    require(evidence and not evidence.binding_errors and not evidence.callee_closed)
    return item.src_slot, token


def _activation(ctx, auth, host, call, sites_in, watch, count):
    extra = None
    try:
        routes = _entry(ctx, auth, host, sites_in, watch, count)
    except Refused:
        from pythonstan.tcb_core.gates import initializer_driver_v31

        extra = initializer_driver_v31.verify(ctx, auth, host, call, sites_in, watch, count)
        routes = extra.routes
    require(routes)
    return routes, extra


def _layout(gate, name, host, routes, extra, watch):
    ctx = gate.ctx
    s, ev = ctx.s, gate.table.ev
    guards = {}
    target, seq = layout.target(ctx, name, guards)
    require(not any(k in watch and watch[k] != v for k, v in guards.items()))
    watch.update(guards)
    units = {host.scope_id, target.scope_id, *(ctx.by_stmt[r[2]][0].scope_id for r in routes)}
    units.update(ctx.signed(c).scope_id for c in seq if c in ctx.lens.classes)
    if extra:
        units.update(extra.scopes)
    require(not any(s._scopes[i].module_qualname in ev.polluted for i in units))
    return target, seq, units


def _eligible(gate, auth, host, call, name):
    s, ev = gate.ctx.s, gate.table.ev
    site = call.stmt_id
    require(
        auth.live(host, call) and site not in ev.closed and site >= 0 and (site, name) in ev.exact
    )
    require(gate.revision and gate.revision is s.settled_publication())
    require(gate.fingerprint.ast_hashes and not s._budget_exhausted)


def _receipt(gate, auth, host, call, name, sites_in, queries):
    ctx, table = gate.ctx, gate.table
    s, ev = ctx.s, table.ev
    count = table.count
    site = call.stmt_id
    _eligible(gate, auth, host, call, name)
    body = sites.function(ctx, host)
    watch = {}
    count["init_application_operands"] += 1
    anchor, token = _class(ctx, host, call, name, body, watch)
    count["init_application_entries"] += 1
    routes, extra = _activation(ctx, auth, host, call, sites_in, watch, count)
    count["init_application_orders"] += 1
    target, seq, units = _layout(gate, name, host, routes, extra, watch)
    count["init_application_binds"] += 1
    packet = binding.bind(Member(target, "method", False), call, None, binding.arguments(call))
    require(packet is not None and packet[0])
    require(all(not v.v_heur and v == s.get_slot_val(k) for k, v in watch.items()))
    require((site, target.qualname) not in ev.exact)
    req = queries.get(
        (host.qualname.removeprefix("src."), _span(call), target.qualname.removeprefix("src."))
    )
    proof = Origin(
        anchor,
        None,
        req,
        (
            *((extra.first,) if extra else ()),
            *(Step(r[2], "activation", s._scopes[r[0]].qualname) for r in routes),
            Step(site, "class_application", name),
            *(Step(site, "layout", q) for q in seq),
            Step(site, "bind_initializer", target.qualname),
        ),
    )
    event = Event(
        site, host.scope_id, target.scope_id, "verified_init", Receiver(name, token, "class"), proof
    )
    receipt = UseCertificate(
        "class_application",
        event,
        gate.fingerprint,
        gate.revision,
        tuple(sorted(watch.items())),
        routes,
        ((site, name), *(extra.witnesses if extra else ())),
        tuple((i, s._scopes[i]) for i in sorted(units)),
        driver=extra.driver if extra else None,
    )
    from pythonstan.tcb_core.gates import replacement_guard_v31

    labels = {call.func_var, "dict"}
    if extra:
        labels.add(ctx.by_stmt[extra.first.site][1].func_var)
        labels.update(extra.builtins)
    replacement_guard_v31.check_route(ctx, units, labels)
    require(receipt.current(s))
    return receipt


def _class_sites(gate):
    ctx = gate.ctx
    entries = defaultdict(set)
    candidates = []
    for site, rows in ctx.s._calls_by_stmt.items():
        if site < 0 or site not in ctx.by_stmt:
            continue
        host, stmt = ctx.by_stmt[site]
        if not isinstance(stmt, ir.IRCallStmt):
            continue
        for edge in rows:
            if edge.provenance != "Exact":
                continue
            name = edge.callee_qualname
            entries[name].add(site)
            if (
                host.kind is ir.ScopeKind.FUNCTION
                and name in ctx.lens.classes
                and (site, name + ".__init__") not in gate.table.ev.exact
            ):
                candidates.append((site, name))
    return entries, candidates


def _nominations(plan):
    offers = {
        (q.scope, tuple(map(int, q.subject.split("."))), target): i
        for i, q in enumerate(plan.queries)
        if q.kind is ContractKind.METHOD_EVENT
        and len(q.subject.split(".")) == 4
        and all(len(t) <= 9 and t.isascii() and t.isdecimal() for t in q.subject.split("."))
        for target in q.members
    }
    return offers


def release(gate, auth, plan):
    """Check real unresolved class calls. A request can nominate any member."""
    start = process_time_ns()
    ctx = gate.ctx
    count = gate.table.count
    entries, candidates = _class_sites(gate)
    offers = _nominations(plan)
    count["init_application_candidates"] += len(candidates)
    for site, name in sorted(candidates)[:2048]:
        host, call = ctx.by_stmt[site]
        if not entries.get(host.qualname):
            count["init_application_unentered"] += 1
            continue
        count["init_application_attempts"] += 1
        try:
            receipt = _receipt(gate, auth, host, call, name, entries, offers)
            if gate.install(receipt):
                count["init_application_admitted"] += 1
        except Refused:
            count["init_application_refused"] += 1
    count["init_application_deferred"] += max(0, len(candidates) - 2048)
    count["init_application_cpu_ns"] += process_time_ns() - start
