"""Check a requested cross-method map, field, or one-object recency obligation."""
from __future__ import annotations

import ast

from pythonstan.frontend.semantic_index_v31 import members
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import exclusive_member_v31 as exclusive
from pythonstan.tcb_core.gates import checked_sites_v31 as ck, recent_object_v31 as rec
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.options import ContractKind as Kind, SemanticRole as Role


def _classes(ctx, values, watch):
    types = set()
    for value in values:
        for ident in value.v_exact:
            desc = ctx.slots.get_atom(ids.AtomId(ident))
            rec.require(desc.kind is ids.AtomKind.INSTANCE and desc.class_qualname)
            exclusive.hierarchy(ctx, desc.class_qualname, watch)
            types.add(desc.class_qualname)
    return types


def _accepts(fresh, q, value, table):
    if table is not None and set(q.members) == set(table) and q.members:
        return True
    values = [value] if table is None else table.values()
    return ck.accepts(q.members, _classes(fresh.ctx, values, fresh.watch))


def _family(fresh, target, field, value, table):
    kind = Kind.MAP if table is not None else Kind.FIELD
    ctx = fresh.ctx
    hosts = [fresh.cls, *(ctx.signed(k) for k in sorted(fresh.initializers)), target]
    for host in hosts:
        if host is None:
            continue
        for q in ctx.requests(host, kind):
            if q.subject == field and _accepts(fresh, q, value, table):
                return kind.value
        if not ctx.s._plan.independent_stages and table is None and ctx.s._context_selector.role(host) is Role.BUILDER:
            return "BuilderRecency"
    raise rec.Refused()


def _direct(ctx, u, expr):
    node = expr.value if isinstance(expr, ast.Subscript) else expr
    rec.require(isinstance(node, ast.Attribute))
    fresh = rec.build(ctx, u, expr, node.value)
    label, result, table = fresh.lookup(u, node.attr, {}, expr)
    family = _family(fresh, None, label, result, table)
    st = ctx.statement(u, _span(expr), ir.IRLoadSubscr if table is not None else ir.IRLoadAttr)
    rec.require(st is not None)
    return ck.positive(ctx, u, family, st, result, fresh.watch, narrow=True)


def _selection(method):
    body = rec.statements(method)
    rec.require(len(body) == 1 and isinstance(body[0], ast.Return))
    expr = body[0].value
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute):
        return expr.func.value, False
    return expr, True


def _method(ctx, u, expr):
    name = expr.func.attr
    fresh = rec.build(ctx, u, expr, expr.func.value)
    getter, method = rec.header(fresh, name)
    call = rec.binding(fresh, u, expr, getter)
    self_name, env = rec.bind(method, rec.arguments(ctx, u, expr, {}, fresh.watch))
    read, direct = _selection(method)
    label, value, table = fresh.read(getter, self_name, env, read)
    family = _family(fresh, getter, label, value, table)
    if direct:
        return ck.positive(ctx, u, family, call, value, fresh.watch, narrow=True)
    actual = ctx.read(ctx.source(getter, self_name), fresh.watch)
    rec.require(actual.v_exact.contains(fresh.owner) and not actual.v_heur)
    st = ctx.statement(getter, _span(read), ir.IRLoadSubscr if table is not None else ir.IRLoadAttr)
    rec.require(st is not None)
    return ck.positive(ctx, getter, family, st, value, fresh.watch)


def _candidate(ctx, u, expr):
    try:
        if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute):
            return _method(ctx, u, expr)
        if isinstance(expr, (ast.Attribute, ast.Subscript)) and isinstance(expr.ctx, ast.Load):
            return _direct(ctx, u, expr)
    except rec.Refused:
        return None
    return None


def _active(plan):
    return any(q.kind in {Kind.FIELD, Kind.MAP} for q in plan.queries) or (
        not plan.independent_stages and any(role is Role.BUILDER for _, role in plan.roles)
    )


def writes(ctx):
    if not _active(ctx.s._plan):
        return
    for u in ctx.s._scopes.values():
        body = ck.source(ctx, u)
        if body is None or ctx.signed(u.qualname) is not u:
            continue
        for expr in members(body):
            if write := _candidate(ctx, u, expr):
                yield write
