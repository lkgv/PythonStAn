"""Positive-only method calls through signed, ordinary read-only properties.

Names and positions only route verification. The possible value is reconstructed
from an exact constructor, a live instance field and the getter's expression.
The property frame, including any speculative traffic there, is never read.
"""
from __future__ import annotations

import ast
from dataclasses import replace

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import checked_sites_v31 as ck, initialized_member_v31 as initialized
from pythonstan.tcb_core.gates import property_order_v31 as mro, property_path_v31 as path
from pythonstan.tcb_core.gates import property_method_v31 as methods, property_envelope_v31 as envelope
from pythonstan.tcb_core.gates import property_entry_v31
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


def _receiver(ctx, u, base, watch, matching):
    plan = ctx.s._plan
    if not plan.independent_stages:
        ident, cls = path.witness(ctx, u, base, watch)
        return ((ident, cls),), "Property", False
    directed = bool(matching or plan.enumerate_property_calls)
    branch = watch.copy()
    try:
        ident, cls, kind, single = initialized.witness(ctx, u, base, branch, directed)
    except Refused:
        require(directed)
        return envelope.choices(ctx, u, base, watch)
    watch.update(branch)
    return ((ident, cls),), kind, single


def _links(ctx, u, call, base, label, witnesses, watch):
    value, names, links = Value.bottom(), set(), []
    anchor = ctx.slots._slot_map.get(ids.make_call_target_slot_desc(call.stmt_id))
    require(anchor is not None and 1 <= len(witnesses) <= 4)
    for ident, cls in witnesses:
        order = mro.order(ctx, cls, watch)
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


def _verify(ctx, u, call, matching, label, base):
    plan = ctx.s._plan
    watch = {}
    witnesses, kind, single = _receiver(ctx, u, base, watch, matching)
    value, names, links = _links(ctx, u, call, base, label, witnesses, watch)
    requested = any(1 <= len(q.members) <= 4 and ck.accepts(q.members, names) for q in matching)
    require(single or requested or plan.enumerate_property_calls)
    tier = "Structural" if single else ("Requested" if requested else "Enumerated")
    family = tier + kind + "Invocation"
    write = ck.positive(ctx, u, family, base, value, watch)
    require(write is not None)
    return replace(write, uses=links)


def writes(ctx):
    enabled = ctx.s._plan.independent_stages or ctx.s._plan.enumerate_property_calls
    if not (enabled or any(k is Kind.PROPERTY for _, k in ctx.queries)):
        return
    yield from property_entry_v31.writes(ctx)
    for u in ctx.s._scopes.values():
        if u.kind is not ir.ScopeKind.FUNCTION or u.scope_id in ctx.s._frames.scopes:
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
        ctx.count("property_candidates_attempted")
        if matching:
            ctx.count("property_directed_attempts")
        try:
            write = _verify(ctx, u, call, matching, label, base)
        except Refused:
            ctx.count("property_candidates_refused")
            continue
        ctx.count("property_candidates_admitted")
        yield write
