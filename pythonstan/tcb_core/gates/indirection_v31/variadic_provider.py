"""Conditional producers for incoming argument dictionaries.

Rebuild a concrete call and literal dictionary return at each update.
An optional second hop must be a direct tail invocation on the same
receiver, forwarding the provider's own unmodified keyword pack.
"""

from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.ordered_property_v31 import precedes
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import require
from pythonstan.tcb_core.gates.witness_binding_v31 import bind


def owner_of(w, u, expr, members, meter):
    name = expr.func.value.id
    require(not w.binding.get((u.scope_id, name)), "provider-rebind")
    if name in members:
        return members[name]
    # Resolve a sibling parameter from a unique declaration in this
    # lexical module. Its identity is still an open receiver premise.
    s = u.param_sig
    require(name in (*s.posonly_params, *s.pos_or_kw_params, *s.kwonly_params), "unrelated")
    if w.units.get(u.parent_scope_id) and w.units[u.parent_scope_id].kind is ir.ScopeKind.CLASS:
        require(name != family._first(u), "self-provider")
    memo = set()
    for cls, v in w.classes.items():
        if v.module_qualname != u.module_qualname:
            continue
        meter["provider_entries"] += 1
        target = w.member(cls, expr.func.attr)
        if target and target.scope.parent_scope_id == v.scope_id:
            memo.add(cls)
    require(len(memo) == 1, "unknown-provider")
    members[name] = next(iter(memo))
    return members[name]


def _result(w, provider):
    u = provider.scope
    info = w.lens.defs.get(u.qualname)
    require(
        info
        and isinstance(info.node, ast.FunctionDef)
        and not info.node.decorator_list
        and u.qualname not in w.lens.ambiguous,
        "provider",
    )
    active = [n for n in ast.walk(info.node) if isinstance(n, ast.Return)]
    require(len(active) == 1 and info.node.body[-1] is active[0], "forwarder")
    for stmt in info.node.body[:-1]:
        for item in ast.walk(stmt):
            require(
                not isinstance(
                    item,
                    (
                        ast.Yield,
                        ast.YieldFrom,
                        ast.Raise,
                        ast.Try,
                        ast.With,
                        ast.For,
                        ast.While,
                        ast.ClassDef,
                        ast.FunctionDef,
                        ast.AsyncFunctionDef,
                    ),
                ),
                "prefix",
            )
            require(
                not isinstance(item, ast.Name)
                or item.id not in (family._first(u), u.param_sig.kwarg_name),
                "prefix-use",
            )
    expr = active[0].value
    require(
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Attribute)
        and isinstance(expr.func.value, ast.Name)
        and family._first(u) == expr.func.value.id,
        "relay",
    )
    rows = [z for z in u.stmts if isinstance(z, ir.IRReturnStmt) and _span(z) == _span(active[0])]
    require(len(rows) == 1 and rows[0].value_var, "relay-return")
    ret = rows[0]
    call = w.single(u, ret.value_var)
    require(
        isinstance(call, ir.IRCallStmt)
        and _span(call) == _span(expr)
        and precedes(u, call, ret)
        and call.stmt_id not in u.compiler_only_dispatch_ids,
        "relay-call",
    )
    return u, expr, ret, call


def trail(w, owner, provider, prior, meter):
    from pythonstan.tcb_core.gates.indirection_v31.forward_shape import _returns

    u, expr, ret, call = _result(w, provider)
    load = w.single(u, call.func_var)
    require(
        isinstance(load, ir.IRLoadAttr)
        and load.attr_name == expr.func.attr
        and load.base_var == family._first(u)
        and _span(load) == _span(expr.func)
        and precedes(u, load, call),
        "relay-base",
    )
    leaf = w.member(owner, load.attr_name)
    require(leaf and leaf.binding == "method" and leaf.scope is not u, "relay-method")
    name = u.param_sig.kwarg_name
    require(
        name and call.kw_args == ((None, name),) and not any(x for _, x in call.pos_args),
        "relay-pack",
    )
    require(
        not w.binding.get((u.scope_id, name))
        and not w.binding.get((u.scope_id, load.base_var))
        and family._side_effects(w.lens.defs[u.qualname].node, expr, set(), {name})
        == (set(), set()),
        "relay-effects",
    )
    argv = tuple(x for x, _ in call.pos_args)
    for added in (set(), prior) if prior else (set(),):
        meter["exit_binds"] += 1
        shape = argv, tuple((k, None) for k in sorted(added))
        require(bind(leaf, call, None, shape) is not None, "relay-signature")
    keys, back = _returns(w, leaf)
    return keys, ret.stmt_id, (call.stmt_id, back, leaf.scope.qualname)
