"""Verify the named bridge against a producing statement and its use.

A verified bridge establishes where a receiver comes from. A formal or an
unconstrained result does not establish its type. Retain that obligation
even if every other link has exact authority.
"""

from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, _span, norm, require
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_search_v31 import first
from pythonstan.tcb_core.gates.witness_world_v31 import Member


def formal(u, raw):
    sig = u.param_sig
    return sig and raw in (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params)


def _source(row, u, s, identity=None):
    require(row.home == norm(u.qualname) and row.origin == _span(s), "upstream")
    require(row.producer == norm(identity or u.qualname), "producer")
    require(s.stmt_id not in u.compiler_only_dispatch_ids, "compiler")
    return s


def _free(p, row, use):
    u, raw = use.unit, use.variable
    parent = p.w.units.get(u.parent_scope_id)
    require(parent and parent.stmts and raw in u.free_vars, "cell")
    require(
        parent.kind is ir.ScopeKind.FUNCTION
        and (formal(parent, raw) or p.w.single(parent, raw) is not None),
        "binding",
    )
    require(p.lookup(row.home) is parent, "parent")
    return _source(row, parent, parent.stmts[0])


def _field(p, q, use, load):
    u, name = use.unit, load.attr_name
    require(load.base_var == first(u) and not p.w.binding.get((u.scope_id, load.base_var)), "self")
    parent = p.w.units.get(u.parent_scope_id)
    require(parent and parent.qualname in p.w.classes, "parent")
    seq = p.w.order(parent.qualname)
    if q.bridge == "field":
        writer = p.lookup(q.home)
        stores = [
            st
            for c in seq
            for fn, st in p.stores.get((c, name), ())
            if fn is writer and _span(st) == q.origin
        ]
        require(len(stores) == 1, "field")
        st = stores[0]
        expr = p.expression(writer, st, ast.Attribute)
        require(
            expr.attr == name
            and isinstance(expr.ctx, ast.Store)
            and isinstance(expr.value, ast.Name)
            and expr.value.id == first(writer),
            "writer",
        )
        require(not p.w.binding.get((writer.scope_id, st.base_var)), "self")
        require(writer is not u or st.stmt_id < load.stmt_id, "order")
        return _source(q, writer, st)
    if q.bridge == "getter":
        prop = p.w.member(parent.qualname, name)
        require(prop and prop.binding == "property", "getter")
        return _source(q, u, load, prop.scope.qualname)
    default = p.lookup(q.producer)
    require(
        default.qualname in seq
        and default.qualname in p.w.classes
        and any(name in p.w.index.writes.get(c, ()) for c in p.w.order(default.qualname)),
        "default",
    )
    return _source(q, u, load, default.qualname)


def _function(p, q, u, call):
    n = p.expression(u, call, ast.Call)
    target = p.w.symbol(u.module_qualname, n.func, p.w.lens.defs)
    require(target and not p.w.lens.defs[target].owner, "helper")
    base = n.func.value if isinstance(n.func, ast.Attribute) else n.func
    require(
        isinstance(base, ast.Name)
        and not formal(u, base.id)
        and base.id not in u.free_vars
        and not p.w.binding.get((u.scope_id, base.id)),
        "shadow",
    )
    fn = p.lookup(q.producer)
    require(fn.qualname == target and fn.kind is ir.ScopeKind.FUNCTION, "function")
    require(
        bind(Member(fn, "function", True), call, None, arguments(call), bound=False) is not None,
        "helper_args",
    )
    return _source(q, u, call, target)


def rebuild(p, q, use):
    u, st, raw = use.unit, use.stmt, use.variable
    sources = p.w.binding.get((u.scope_id, raw), ())
    if not sources:
        if q.bridge == "formal":
            require(formal(u, raw), "formal")
            return _source(q, u, u.stmts[0])
        require(q.bridge == "free", "unbound")
        return _free(p, q, use)
    # No nearest-assignment heuristic. Ambiguous reaching definitions
    # need a separate path proof before contributing even an open route.
    require(len(sources) == 1, "ambiguous_flow")
    s = sources[0]
    require(s.stmt_id < st.stmt_id and s.stmt_id not in u.compiler_only_dispatch_ids, "order")
    if isinstance(s, ir.IRLoadAttr) and q.bridge in ("field", "getter", "default"):
        return _field(p, q, use, s)
    if isinstance(s, ir.IRCallStmt) and q.bridge == "function":
        return _function(p, q, u, s)
    for bridge, shape in (
        ("access", ir.IRLoadAttr),
        ("lookup", ir.IRLoadSubscr),
        ("result", ir.IRCallStmt),
        ("copy", ir.IRCopyVar),
    ):
        if q.bridge == bridge and isinstance(s, shape):
            return _source(q, u, s)
    raise Refused("bridge")
