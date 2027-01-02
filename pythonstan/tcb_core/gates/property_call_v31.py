"""Positive-only method calls through signed, ordinary read-only properties.

Names and positions only route verification. The possible value is reconstructed
from an exact constructor, a live instance field and the getter's expression.
The property frame, including any speculative traffic there, is never read.
"""
from __future__ import annotations

import ast
from time import process_time_ns
from dataclasses import replace

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import property_guard_v31 as guard
from pythonstan.tcb_core.gates import checked_sites_v31 as ck, initialized_member_v31 as initialized
from pythonstan.tcb_core.gates import property_order_v31 as mro, property_path_v31 as path
from pythonstan.tcb_core.gates import property_method_v31 as methods, property_envelope_v31 as envelope
from pythonstan.tcb_core.gates import property_entry_v31, positive_member_v31 as positive
from pythonstan.tcb_core.gates import positive_routes_v31 as routes
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.gates.value_origins_v31 import unshared
from pythonstan.tcb_core.global_base.contract_store import Dispatch
from pythonstan.tcb_core.global_base.solver_descriptors import method
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import ContractKind as Kind


def _load(ctx, u, use, name):
    require(unshared(ctx, u, name) and ctx.uses[u.scope_id, name] == [use])
    st = ctx.single(u, name, use.stmt_id)
    require(isinstance(st, ir.IRLoadAttr) and st.target == name)
    return st


def _spelling(ctx, u, call, st, base):
    require(ctx.statement(u, _span(call), ir.IRCallStmt) is call)
    nodes = [n for n in ast.walk(ck.source(ctx, u)) if isinstance(n, ast.Call)
             and _span(n) == _span(call)]
    require(len(nodes) == 1)
    match nodes[0].func:
        case ast.Attribute(value=ast.Attribute(value=ast.Name(id=name), attr=prop), attr=label):
            require((name, prop, label) == (base.base_var, base.attr_name, st.attr_name))
            require(not any(x.startswith("__") for x in (prop, label)))
            return
    raise Refused


def _receiver(ctx, u, base, watch, matching, incoming):
    plan = ctx.s._plan
    if not plan.independent_stages:
        ident, cls = path.witness(ctx, u, base, watch)
        return ((ident, cls),), "Property", False
    directed = bool(matching or plan.enumerate_property_calls)
    branch = watch.copy()
    try:
        ident, cls, kind, single = initialized.witness(ctx, u, base, branch, directed, incoming)
    except Refused:
        require(directed)
        return envelope.choices(ctx, u, base, watch, incoming)
    watch.update(branch)
    return ((ident, cls),), kind, single


def _links(ctx, u, call, base, label, witnesses, watch, relaxed):
    value, names, links = Value.bottom(), set(), []
    anchor = ctx.slots._slot_map.get(ids.make_call_target_slot_desc(call.stmt_id))
    require(anchor is not None and 1 <= len(witnesses) <= 4)
    for ident, cls in witnesses:
        order = positive.lookup(ctx, cls, label, watch) if relaxed else mro.order(ctx, cls, watch)
        if ctx.s._plan.independent_stages:
            mro.concrete(ctx, order)
        target = methods.resolve(ctx, order, label, watch)
        require(target and compatible(target.target.param_sig, call, True))
        bound = method(ctx.s, target, ident, call.stmt_id)
        require(bound.is_closed_exact() and len(bound.v_exact) == 1)
        atom = ids.AtomId(next(iter(bound.v_exact)))
        links.append(Dispatch(call.stmt_id, anchor, ctx.source(u, base.target), ident, atom, False))
        names.add(target.target.qualname)
        value = value.join(Value.from_exact_atom(ident), ctx.s._norm)
    require(len(value.v_exact) == len(links) and value.is_closed_exact())
    return value, names, tuple(links)


def _shape(ctx, u, call):
    st = _load(ctx, u, call, call.func_var)
    base = _load(ctx, u, st, st.base_var)
    _spelling(ctx, u, call, st, base)
    return st.attr_name, base


def _direct(ctx, u, base, label, watch, matching, incoming):
    branch = watch.copy()
    try:
        group, kind, _ = _receiver(ctx, u, base, branch, matching, incoming)
    except Refused:
        group, kind = positive.witness(ctx, u, base, label, watch, incoming)
        return group, kind
    watch.update(branch)
    return group, kind


def _verify_original(ctx, u, call, matching, label, base):
    plan = ctx.s._plan
    extra = matching is not None and plan.independent_stages
    watch = routes.Evidence() if extra else {}
    incoming = routes.entry(ctx, u, watch) if extra else guard.entry(ctx, u, watch)
    # None is exactly one normal, bounded deterministic attempt. An empty
    # tuple requests the same second pass as a direction, by enumeration.
    structural = matching is None
    if structural:
        ident, cls, kind, single = initialized.witness(ctx, u, base, watch, False, incoming)
        require(single)
        witnesses = ((ident, cls),)
    elif plan.independent_stages:
        witnesses, kind = _direct(ctx, u, base, label, watch, matching, incoming)
    else:
        witnesses, kind, _ = _receiver(ctx, u, base, watch, matching, incoming)
    relaxed = not structural and plan.independent_stages
    value, names, links = _links(ctx, u, call, base, label, witnesses, watch, relaxed)
    if structural:
        tier = "Structural"
    elif matching:
        require(any(1 <= len(q.members) <= 4 and ck.accepts(q.members, names) for q in matching))
        tier = "Requested"
    else:
        require(plan.enumerate_property_calls)
        tier = "Enumerated"
    write = ck.positive(ctx, u, tier + kind + "Invocation", base, value, watch)
    require(write is not None and not write.narrow)
    result = guard.guarded(ctx, u, write, links, base, incoming)
    parents = getattr(watch, "routes", set()) - {result.entry}
    return replace(result, open_dispatch=relaxed, prerequisites=tuple(sorted(parents)))


def _verify(ctx, u, call, matching, label, base):
    try:
        return _verify_original(ctx, u, call, matching, label, base)
    except Refused:
        if matching is None or not ctx.s._plan.independent_stages:
            raise
        if not matching and not ctx.s._plan.enumerate_property_calls:
            raise
    from pythonstan.tcb_core.gates import physical_field_v31
    try:
        return physical_field_v31.verify(ctx, u, call, matching, label, base)
    except Refused:
        if not ctx.s._plan.demand_property_calls:
            raise
    from pythonstan.tcb_core.gates import demand_property_v31
    return demand_property_v31.verify(ctx, u, call, matching, label, base)


def _attempt(ctx, u, call, matching, label, base):
    ctx.count("property_candidates_attempted")
    if matching:
        ctx.count("property_directed_attempts")
    tier = "property_primary_" if matching is None else "property_extension_"
    ctx.count(tier + "attempts")
    source = "primary" if matching is None else "directed" if matching else "enumerated"
    visits = ctx.s.contracts.property_visits
    start = process_time_ns()
    try:
        write = _verify(ctx, u, call, matching, label, base)
    except Refused:
        ctx.count("property_candidates_refused")
        ctx.count(tier + "refused")
        key = call.stmt_id, source, "refused"
        visits[key] = visits.get(key, 0) + 1
        return None
    finally:
        ctx.s.contracts.count("property_" + source + "_check_ns", process_time_ns() - start)
    key = call.stmt_id, source, write.family
    visits[key] = visits.get(key, 0) + 1
    ctx.count("property_candidates_admitted")
    ctx.count(tier + "admitted")
    return write


def writes(ctx):
    enabled = ctx.s._plan.independent_stages or ctx.s._plan.enumerate_property_calls
    if not (enabled or any(k is Kind.PROPERTY for _, k in ctx.queries)):
        return
    with guard.sweep(ctx):
        yield from _writes(ctx, enabled)
    if ctx.s._plan.independent_stages:
        from pythonstan.tcb_core.gates import registry_contract_v31
        yield from registry_contract_v31.writes(ctx)
        from pythonstan.tcb_core.gates import direct_factory_v31
        yield from direct_factory_v31.writes(ctx)


def _writes(ctx, enabled):
    yield from property_entry_v31.writes(ctx)
    for u in ctx.s._scopes.values():
        if u.kind is not ir.ScopeKind.FUNCTION or not guard.available(ctx, u):
            continue
        requests = ctx.requests(u, Kind.PROPERTY)
        if not requests and not enabled:
            continue
        if ctx.signed(u.qualname) is not u or not isinstance(ck.source(ctx, u), ast.FunctionDef):
            continue
        yield from _sites(ctx, u, requests)


def _sites(ctx, u, requests):
    for call in u.stmts:
        if not isinstance(call, ir.IRCallStmt) or call.stmt_id in u.compiler_only_dispatch_ids:
            continue
        ctx.count("property_sites_examined")
        key = ".".join(map(str, _span(call)))
        matching = tuple(q for q in requests if q.subject == key)
        if not (matching or ctx.s._plan.independent_stages or ctx.s._plan.enumerate_property_calls):
            continue
        try:
            label, base = _shape(ctx, u, call)
        except Refused:
            ctx.count("property_shape_refused")
            continue
        yield from _tiers(ctx, u, call, matching, label, base)


def _tiers(ctx, u, call, matching, label, base):
    plan = ctx.s._plan
    if plan.independent_stages:
        first = _attempt(ctx, u, call, None, label, base)
        if first is not None:
            if matching:
                ctx.count("property_nominated_structural")
            yield first
            return
    if matching or plan.enumerate_property_calls:
        extra = _attempt(ctx, u, call, matching, label, base)
        if extra is not None:
            yield extra
