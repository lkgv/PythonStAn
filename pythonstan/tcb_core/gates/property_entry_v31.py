"""Validate an ordinary invocation of an identity-decorated two-hop caller."""
from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import callable_use_v31 as cb, checked_sites_v31 as ck
from pythonstan.tcb_core.gates import property_method_v31 as methods, property_order_v31 as mro
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.global_base.solver_descriptors import method
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.options import ContractKind as Kind


def _motivation(ctx, fn):
    if not isinstance(fn.node, ast.FunctionDef) or not fn.owner or not fn.node.decorator_list:
        return False
    unit = ctx.signed(fn.name)
    if not unit or unit.scope_id in ctx.s._frames.scopes:
        return False
    query = {q.subject for q in ctx.requests(unit, Kind.PROPERTY)}
    for node in ast.walk(fn.node):
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Attribute(value=ast.Name()))):
                if ctx.s._plan.enumerate_property_calls or ".".join(map(str, _span(node))) in query:
                    return True
    return False


def _invoke(ctx, unit, st, candidates):
    require(ctx.signed(unit.qualname) is unit and unit.scope_id not in ctx.s._frames.scopes)
    reads = ctx.uses[unit.scope_id, st.target]
    require(len(reads) == 1 and isinstance(reads[0], ir.IRCallStmt))
    call = reads[0]
    require(call.func_var == st.target and call.stmt_id not in unit.compiler_only_dispatch_ids)
    require(ctx.single(unit, st.target, call.stmt_id) is st)
    require(ctx.statement(unit, _span(call), ir.IRCallStmt) is call)
    watch = {}
    values = cb._live(ctx, ctx.source(unit, st.base_var), watch)
    require(len(values) == 1)
    receiver = ids.AtomId(next(iter(values)))
    where, create, name = cb._origin(ctx, receiver, watch)
    require(where is unit and ctx.single(unit, st.base_var, st.stmt_id) is create)
    order = mro.order(ctx, name, watch)
    target = methods.resolve(ctx, order, st.attr_name, watch)
    require(target and target.target.qualname in candidates and compatible(target.target.param_sig, call, True))
    value = method(ctx.s, target, receiver, call.stmt_id)
    require(value.is_closed_exact() and len(value.v_exact) == 1)
    require(ctx.slots.get_atom(ids.AtomId(next(iter(value.v_exact)))).receiver_atom == receiver)
    return ck.positive(ctx, unit, "IdentityMethodEntry", st, value, watch)


def writes(ctx):
    plan = ctx.s._plan
    if not (ctx.s._options.separate_decorator_returns and plan.independent_stages and plan.stage_one):
        return
    if not plan.enumerate_property_calls and not any(k is Kind.PROPERTY for _, k in ctx.queries):
        return
    hosts = {fn.name for fn in ctx.lens.defs.values() if _motivation(ctx, fn)}
    if hosts:
        yield from _sites(ctx, hosts)


def _sites(ctx, hosts):
    names = {q.rsplit(".", 1)[-1] for q in hosts}
    for unit, st in ctx.by_stmt.values():
        if not isinstance(st, ir.IRLoadAttr) or st.attr_name not in names:
            continue
        ctx.count("decorated_entries_checked")
        try:
            write = _invoke(ctx, unit, st, hosts)
        except Refused:
            continue
        if write is not None:
            yield write
