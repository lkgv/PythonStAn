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
    if plan.independent_stages:
        directed = bool(matching or plan.enumerate_property_calls)
        return initialized.witness(ctx, u, base, watch, directed)
    ident, cls = path.witness(ctx, u, base, watch)
    return ident, cls, "Property", False


def _verify(ctx, u, call, requests):
    key = ".".join(map(str, _span(call)))
    matching = [q for q in requests if q.subject == key]
    plan = ctx.s._plan
    require(plan.independent_stages or matching or plan.enumerate_property_calls)
    st = _load(ctx, u, call, call.func_var)
    base = _load(ctx, u, st, st.base_var)
    require(st.attr_name not in ctx.s._attribute_writes)
    _spelling(ctx, u, call, st, base)
    watch = {}
    ident, cls, kind, single = _receiver(ctx, u, base, watch, matching)
    order = mro.order(ctx, cls, watch)
    path.integrity.validate(ctx, order, st.attr_name)
    target = mro.member(ctx, order, st.attr_name, "method")
    require(target and compatible(target.target.param_sig, call, True))
    require(not ctx.lens.defs[target.target.qualname].node.decorator_list)
    requested = any(ck.accepts(q.members, {target.target.qualname}) for q in matching)
    require(single or requested or plan.enumerate_property_calls)
    tier = "Structural" if single else ("Requested" if requested else "Enumerated")
    family = tier + kind + "Invocation"
    write = ck.positive(ctx, u, family, base, Value.from_exact_atom(ident), watch)
    require(write is not None)
    anchor = ctx.slots._slot_map.get(ids.make_call_target_slot_desc(call.stmt_id))
    require(anchor is not None)
    bound = method(ctx.s, target, ident, call.stmt_id)
    require(bound.is_closed_exact() and len(bound.v_exact) == 1)
    atom = ids.AtomId(next(iter(bound.v_exact)))
    link = Dispatch(call.stmt_id, anchor, ctx.source(u, base.target), ident, atom, False)
    return replace(write, uses=(link,))


def writes(ctx):
    enabled = ctx.s._plan.independent_stages or ctx.s._plan.enumerate_property_calls
    if not (enabled or any(k is Kind.PROPERTY for _, k in ctx.queries)):
        return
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
        try:
            yield _verify(ctx, u, call, requests)
        except Refused:
            continue
