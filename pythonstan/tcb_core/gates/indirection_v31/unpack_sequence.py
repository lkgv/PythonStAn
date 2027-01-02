"""Bounded positional argument packs with a physical construction in IR.

The route proves a possible arity just for non-closing dispatch. A set with
nonliteral elements has a cardinality interval. Every size must bind. A
member call must have a signed receiver, compatible call and real tuple
construction before its normal return.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from types import MappingProxyType

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Step
from pythonstan.tcb_core.gates.ordered_property_v31 import precedes
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import require
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_lexical_v31 import _contents


@dataclass(frozen=True, slots=True)
class Packet:
    sizes: tuple[int, ...]
    keys: tuple[str, ...]
    steps: tuple
    mode: str


_KINDS = MappingProxyType({ast.Tuple: "tuple", ast.List: "list", ast.Set: "set"})


def _width(a, x):
    require(
        isinstance(a, ir.IRAllocObj)
        and type(x) in _KINDS
        and a.alloc_kind == _KINDS[type(x)]
        and _span(a) == _span(x)
        and 0 < len(x.elts) == len(a.elem_vars) <= 16
        and not any(isinstance(n, ast.Starred) for n in x.elts),
        "sequence",
    )
    if not isinstance(x, ast.Set):
        return (len(x.elts),)
    # Duplicates collapse. A nonliteral might compare equal to any prior value.
    constants = {
        n.value
        for n in x.elts
        if isinstance(n, ast.Constant)
        and type(n.value) in (str, int, float, bool, bytes, type(None))
    }
    unknown = sum(
        not isinstance(n, ast.Constant)
        or type(n.value) not in (str, int, float, bool, bytes, type(None))
        for n in x.elts
    )
    return tuple(range(max(1, len(constants)), len(constants) + unknown + 1))


def frame(w, u):
    p = w.units.get(u.parent_scope_id)
    if p and p.kind is ir.ScopeKind.CLASS:
        m = w.member(p.qualname, u.qualname.rsplit(".", 1)[-1])
        require(
            m
            and m.scope is u
            and m.binding in ("method", "classmethod", "staticmethod", "property"),
            "frame",
        )
        return m
    from pythonstan.tcb_core.gates.witness_world_v31 import Member

    return Member(u, "function", False)


def provider(roots, u, before, node, source, c, stats):
    w = roots.w
    require(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == family._first(u)
        and isinstance(source, ir.IRCallStmt)
        and _span(source) == _span(node)
        and source.stmt_id not in u.compiler_only_dispatch_ids
        and precedes(u, source, before),
        "helper",
    )
    load = w.single(u, source.func_var)
    require(
        isinstance(load, ir.IRLoadAttr)
        and load.base_var == node.func.value.id
        and load.attr_name == node.func.attr
        and _span(load) == _span(node.func)
        and load.stmt_id not in u.compiler_only_dispatch_ids
        and precedes(u, load, source),
        "helper-load",
    )
    owner = roots.header(u)
    require(owner and owner[0] == load.base_var, "helper-owner")
    cls = c or owner[1]
    require(owner[1] in roots.chain.local_order(cls), "helper-mro")
    m = roots.chain.member(cls, node.func.attr)
    require(m and m.binding == "method" and m.scope is not u and m.scope.param_sig, "helper-member")
    fn = roots.bodies.get(m.scope)
    require(
        isinstance(fn, ast.FunctionDef)
        and not fn.decorator_list
        and not any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in _contents(fn)),
        "helper-body",
    )
    params = arguments(source)
    require(params is not None, "helper-args")
    stats["helper_binds"] += 1
    result = bind(m, source, None, params)
    require(result is not None, "helper-bind")
    returns = [n for n in _contents(fn) if isinstance(n, ast.Return)]
    require(len(returns) == 1 and returns[0] is fn.body[-1], "helper-return")
    last = returns[0]
    seq = [
        s
        for s in m.scope.stmts
        if isinstance(s, ir.IRReturnStmt)
        and _span(s) == _span(last)
        and s.stmt_id not in m.scope.compiler_only_dispatch_ids
    ]
    require(len(seq) == 1 and seq[0].value_var, "return-identity")
    trail = (
        Step("helper-receiver", load.stmt_id, cls),
        Step("helper-bind", source.stmt_id, m.scope.qualname),
        Step("helper-return", seq[0].stmt_id, m.scope.qualname),
    )
    return m, result, seq[0], last.value, trail


def _module(roots, u, raw):
    w = roots.w
    require(raw not in u.local_vars and raw not in u.free_vars, "shadowing")
    mods = w.keys.get(u.module_qualname)
    require(mods and len(mods) == 1 and mods[0].kind is ir.ScopeKind.MODULE, "module")
    mod = mods[0]
    src = w.lens.modules[mod.qualname]
    defs = w.binding.get((mod.scope_id, raw), ())
    require(1 <= len(defs) <= 4, "assignments")
    sizes = set()
    steps = []
    for a in defs:
        require(a.stmt_id not in mod.compiler_only_dispatch_ids, "compiler")
        x = roots.expression(mod, a, tuple(_KINDS))
        possible = _width(a, x)
        sizes.update(possible)
        steps.append(Step("module-sequence", a.stmt_id, raw))
    for n in _contents(src):
        if isinstance(n, ast.Name) and n.id == raw and isinstance(n.ctx, (ast.Del, ast.Load)):
            # Reading an exported mutable container admits interference.
            # Only simple source assignments enter this path.
            require(
                all(a.alloc_kind == "tuple" for a in defs) and isinstance(n.ctx, ast.Load),
                "module-read",
            )
    return Packet(tuple(sorted(sizes)), (), tuple(steps), "global")


def positional(roots, u, st, expr, cls, stats):
    w = roots.w
    stars = [r for r, b in st.pos_args if b]
    nodes = [a.value for a in expr.args if isinstance(a, ast.Starred)]
    require(
        len(stars) == len(nodes) == 1 and all(k is not None for k, _ in st.kw_args), "positional"
    )
    raw = stars[0]
    x = nodes[0]
    if isinstance(x, ast.Name):
        require(raw == x.id, "alias")
        return _module(roots, u, raw)
    source = w.single(u, raw)
    if type(x) in _KINDS:
        sizes = _width(source, x)
        require(
            precedes(u, source, st) and source.stmt_id not in u.compiler_only_dispatch_ids, "order"
        )
        return Packet(
            sizes, (), (Step("direct-sequence", source.stmt_id, source.alloc_kind),), "literal"
        )
    m, _, ret, value, trail = provider(roots, u, st, x, source, cls, stats)
    alloc = w.single(m.scope, ret.value_var)
    sizes = _width(alloc, value)
    require(
        precedes(m.scope, alloc, ret) and alloc.stmt_id not in m.scope.compiler_only_dispatch_ids,
        "return-order",
    )
    return Packet(
        sizes, (), (*trail, Step("returned-sequence", alloc.stmt_id, alloc.alloc_kind)), "returned"
    )
