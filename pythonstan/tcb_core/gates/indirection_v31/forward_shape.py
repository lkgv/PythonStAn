"""Bounded normal-call witnesses for a variadic relay.

The input pack is created by Python at entry. No dict read from an
external object is silently replaced by an empty one. The verifier
checks a possible entry shape and every key interval induced by local
edits. Only the selected invocation may rely on this witness.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.ordered_property_v31 import precedes
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_binding_v31 import bind
from pythonstan.tcb_core.gates.witness_world_v31 import Member


@dataclass(frozen=True, slots=True)
class Pack:
    extra: int
    lower: tuple
    upper: tuple
    steps: tuple


def _literal_keys(expr):
    require(isinstance(expr, ast.Dict) and len(expr.keys) <= 24, "mapping")
    keys = []
    for k in expr.keys:
        require(
            isinstance(k, ast.Constant) and type(k.value) is str and k.value.isidentifier(), "key"
        )
        keys.append(k.value)
    return frozenset(keys)


def _returns(w, member):
    info = w.lens.defs.get(member.scope.qualname)
    require(
        info and isinstance(info.node, ast.FunctionDef) and not info.node.decorator_list, "provider"
    )
    f = info.node
    values = [x for x in ast.walk(f) if isinstance(x, ast.Return)]
    require(len(values) == 1 and f.body[-1] is values[0], "return")
    keys = _literal_keys(values[0].value)
    u = member.scope
    ret = [s for s in u.stmts if isinstance(s, ir.IRReturnStmt) and _span(s) == _span(values[0])]
    require(len(ret) == 1 and ret[0].value_var, "return-ir")
    seq = w.single(u, ret[0].value_var)
    require(
        isinstance(seq, ir.IRAllocObj)
        and seq.alloc_kind == "dict"
        and _span(seq) == _span(values[0].value)
        and precedes(u, seq, ret[0]),
        "map-ir",
    )
    return keys, ret[0].stmt_id


def _frame(w, u):
    owner = w.units.get(u.parent_scope_id)
    if owner and owner.kind is ir.ScopeKind.CLASS:
        member = w.member(owner.qualname, u.qualname.rsplit(".", 1)[1])
        require(
            member
            and member.scope is u
            and member.binding in ("method", "staticmethod", "classmethod"),
            "host-member",
        )
        return member
    return Member(u, "function", False)


def _incoming(source, extra, keys, meter):
    s = source.scope.param_sig
    bound = source.binding in ("method", "classmethod")
    n = len(s.posonly_params) + len(s.pos_or_kw_params) - bound
    require(n >= 0 and n + extra + len(keys) + len(s.kwonly_params) <= 96, "incoming-limit")
    require(not keys.intersection((*s.pos_or_kw_params, *s.kwonly_params)), "captured-key")
    params = ((None,) * (n + extra), tuple((k, None) for k in (*s.kwonly_params, *sorted(keys))))
    meter["entry_binds"] += 1
    return bind(source, None, None, params, bound=bound) is not None


def _envelope(frame, st, target, shape, lower, upper, meter):
    a, kw = shape
    extra = len(a) - sum(not b for _, b in st.pos_args)
    needed = {k for k, v in kw if v is None}
    require(0 <= extra <= 16 and lower <= upper and len(upper) <= 32, "key-limit")
    require(_incoming(frame, extra, needed - lower, meter), "entry")
    for names in (lower, upper) if lower != upper else (lower,):
        items = (*kw, *((k, None) for k in sorted(names - needed)))
        require(len({k for k, _ in items}) == len(items), "duplicate")
        meter["exit_binds"] += 1
        require(
            bind(target, st, None, (a, items), bound=target.binding != "staticmethod") is not None,
            "exit",
        )
    return extra


def _prefix(fn, expr, parents):
    head = family._top(fn, expr, parents)
    require(head is not None, "control")
    # Include effects from complete loops. Later iterations are not
    # additional paths by which a mutation can become invisible.
    return fn.body[: fn.body.index(head) + 1]


def _is_receiver(node, parent, outer, method):
    return (
        isinstance(parent, ast.Attribute)
        and parent.value is node
        and parent.attr == method
        and isinstance(outer, ast.Call)
        and outer.func is parent
    )


def _update(w, u, frame, node, prior, members, meter):
    require(len(node.args) == 1 and not node.keywords, "update-shape")
    expr = node.args[0]
    if isinstance(expr, ast.Dict):
        return _literal_keys(expr), ()
    require(
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Attribute)
        and isinstance(expr.func.value, ast.Name),
        "update-provider",
    )
    name = expr.func.value.id
    from pythonstan.tcb_core.gates.indirection_v31 import variadic_provider

    owner = variadic_provider.owner_of(w, u, expr, members, meter)
    provider = w.member(owner, expr.func.attr)
    require(provider and provider.binding == "method", "no-provider")
    calls = [s for s in u.stmts if isinstance(s, ir.IRCallStmt) and _span(s) == _span(expr)]
    require(len(calls) == 1, "provider-call")
    call = calls[0]
    load = w.single(u, call.func_var)
    require(
        isinstance(load, ir.IRLoadAttr)
        and _span(load) == _span(expr.func)
        and load.base_var == name
        and load.attr_name == expr.func.attr
        and precedes(u, load, call),
        "provider-load",
    )
    require(
        tuple(z for k, z in call.kw_args if k is None) == (u.param_sig.kwarg_name,)
        and all(not b for _, b in call.pos_args),
        "provider-args",
    )
    # Bind updates on the same minimal empty input packet as the terminal.
    # No required names can be synthesized for this step.
    shape = (
        tuple(x for x, _ in call.pos_args),
        tuple((k, x) for k, x in call.kw_args if k is not None),
    )
    _envelope(frame, call, provider, shape, set(), prior, meter)
    try:
        keys, ret = _returns(w, provider)
        extra = ()
    except Refused:
        require(len(call.kw_args) == 1, "relay-kwargs")
        keys, ret, more = variadic_provider.trail(w, owner, provider, prior, meter)
        extra = (more,)
    return keys, ((call.stmt_id, ret, provider.scope.qualname), *extra)


def _effect(w, u, frame, expr, fn, maps, members, meter):
    parents = {n: p for p in ast.walk(fn) for n in ast.iter_child_nodes(p)}
    upper = set()
    steps = []
    for stmt in _prefix(fn, expr, parents):
        for n in ast.walk(stmt):
            if not isinstance(n, ast.Name) or n.id not in maps:
                continue
            p = parents[n]
            outer = parents.get(p)
            if family._mapping_effect(n, parents, fn) == ("read", None):
                continue
            require(_is_receiver(n, p, outer, "update"), "map-escape")
            if expr in ast.walk(outer):
                # Python evaluates the arguments before mutating the map.
                require(
                    expr in outer.args
                    and not any(isinstance(x, (ast.For, ast.While)) for x in ast.walk(stmt)),
                    "repeat",
                )
                continue
            added, trail = _update(w, u, frame, outer, upper, members, meter)
            upper.update(added)
            steps.extend(trail)
    require(len(steps) <= 4, "depth")
    return (set(), upper), tuple(steps)


def checked(w, site, member, expr, meter):
    u, st = site.host, site.call
    fn = w.lens.defs[u.qualname].node
    frame = _frame(w, u)
    stars = {v for v, b in st.pos_args if b}
    maps = {v for k, v in st.kw_args if k is None}
    require(
        (stars or maps) and not any(w.binding.get((u.scope_id, k)) for k in stars | maps), "rebound"
    )
    interval = family._side_effects(fn, expr, stars, maps)
    steps = ()
    if interval is None:
        require(maps and not stars, "opaque")
        interval, steps = _effect(
            w,
            u,
            frame,
            expr,
            fn,
            maps,
            {site.formal: member.scope.qualname.rpartition(".")[0]},
            meter,
        )
    low, high = interval
    for shape in family._forward(site, member):
        meter["shape_trials"] += 1
        try:
            if steps:
                require(all(v is not None for _, v in shape[1]), "unknown-update-key")
            ex = _envelope(frame, st, member, shape, low, high, meter)
        except Refused as err:
            meter["bad_" + str(err)] += 1
            continue
        return Pack(ex, tuple(sorted(low)), tuple(sorted(high)), steps)
    raise Refused("no-shape")
