"""Follow a single-base dynamic class through ordinary factory methods.

Only an unshadowed builtin type construction, a signed returned class or
a statically resolved ordinary property can supply the base. All returned
records are conditional on the class selection and descriptor semantics.
"""

from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.indirection_v31 import backward as b, capture
from pythonstan.tcb_core.gates.indirection_v31.p03_support import _span, terminal, unique
from pythonstan.tcb_core.gates.indirection_v31.subscribers import bare, step


def defining(ss, u, name, before):
    st = unique(ss.written(u, name, before))
    if isinstance(st, ir.IRCopyVar) and name.startswith("$"):
        return unique(ss.written(u, st.source, st.stmt_id)) or st
    return st


def builtin(ss, u, op, name):
    if not terminal(op):
        return False
    node = ss.call(u, op)
    if not node or not isinstance(node.func, ast.Name) or node.func.id != name:
        return False
    if op.func_var != name:
        t = ss.defined(u, op.func_var)
        if not isinstance(t, ir.IRCopyVar) or t.source != name:
            return False
    return bool(bare(ss, u, name))


def creation(ss, u, op):
    if (
        not builtin(ss, u, op, "type")
        or len(op.pos_args) != 3
        or op.kw_args
        or any(b for _, b in op.pos_args)
    ):
        return
    parent = defining(ss, u, op.pos_args[1][0], op.stmt_id)
    if (
        not isinstance(parent, ir.IRAllocObj)
        or parent.alloc_kind != "tuple"
        or len(parent.elem_vars) != 1
        or ss.uses.get((u.scope_id, parent.target)) != [op]
    ):
        return
    body = defining(ss, u, op.pos_args[-1][0], op.stmt_id)
    if body is not None:
        return parent, body


def ast_value(ss, u, st, kind):
    decl = ss.lens.defs.get(u.qualname)
    if not decl:
        return
    return unique([x for x in ast.walk(decl.node) if isinstance(x, kind) and _span(x) == _span(st)])


def none_fallback(ss, u, key, chain, before):
    """Support the common Base = Base or self.default convention."""
    result = unique(ss.written(u, key, before))
    if isinstance(result, ir.IRLoadAttr):
        return result
    if not isinstance(result, ir.IRCopyVar):
        return
    arg = dict(chain.packets[-1].frame.actuals).get(key)
    if arg is None:
        return
    initial = ss.resolve(arg, chain.env[:-1], 10)
    if not initial or any(x.kind != "NoneType" for x in initial):
        return
    astn = ast_value(ss, u, result, ast.BoolOp)
    if not astn or not isinstance(astn.op, ast.Or) or len(astn.values) != 2:
        return
    left, right = astn.values
    if not isinstance(left, ast.Name) or left.id != key or not isinstance(right, ast.Attribute):
        return
    definitions = ss.written(u, result.source, result.stmt_id)
    if (
        len(definitions) != 2
        or not isinstance(definitions[0], ir.IRCopyVar)
        or definitions[0].source != key
    ):
        return
    src = definitions[1]
    if isinstance(src, ir.IRLoadAttr) and _span(right) == _span(src):
        return src


def _property(ss, chain, u, src):
    for recv in ss.read(u, src.base_var, chain.env, src.stmt_id):
        if recv.kind != "object":
            continue
        member = ss.member(recv.name, src.attr_name)
        if not member or member.binding != "property":
            continue
        fn = member.scope
        plan = b._signature(ss, u, src, fn, recv, (), ())
        if not plan:
            continue
        steps = (*recv.path, step("getter", src, fn.qualname))
        packet = b.Bound(*plan, steps, (*recv.gaps, "property-result"))
        yield chain.extend(packet)


def from_return(ss, chain, depth=3):
    if depth <= 0:
        return
    u = ss.w.units[chain.packets[-1].frame.uid]
    for end in ss.returns.get(u.scope_id, ())[:12]:
        stmt = unique(ss.written(u, end.value_var, end.stmt_id))
        trace = chain.append(step("result", end, u.qualname))
        if not terminal(stmt):
            for obj in ss.read(u, end.value_var, chain.env, end.stmt_id):
                if obj.kind == "class":
                    yield trace.append(*obj.path, issues=obj.gaps), obj.name
            continue
        built = creation(ss, u, stmt)
        if built:
            parent, body = built
            if not (
                (isinstance(body, ir.IRAllocObj)
                and body.alloc_kind == "dict")
                or builtin(ss, u, body, "dict")
            ):
                continue
            trace = trace.append(
                step("base", parent, "single"),
                step("namespace", body, "mapping"),
                step("subclass", stmt, u.qualname),
                issues=("intermediate-namespace",),
            )
            for cls in ss.read(u, parent.elem_vars[0], trace.env, parent.stmt_id):
                if cls.kind == "class" and cls.name in ss.class_nodes:
                    yield trace.append(*cls.path, issues=cls.gaps), cls.name
            continue
        for value in ss.read(u, stmt.func_var, chain.env, stmt.stmt_id):
            if value.kind != "fn" or any(
                ss.w.units[x.frame.uid].qualname == value.name for x in chain.packets
            ):
                continue
            packet = capture.call(ss, u, stmt, chain, value)
            if packet:
                yield from from_return(ss, trace.extend(packet), depth - 1)


def base_class(ss, chain, parent):
    u = ss.w.units[chain.packets[-1].frame.uid]
    key = parent.elem_vars[0]
    cls = none_fallback(ss, u, key, chain, parent.stmt_id)
    if cls:
        for continuation in _property(ss, chain, u, cls):
            yield from from_return(ss, continuation)
        return
    for word in ss.read(u, key, chain.env, parent.stmt_id):
        if word.kind == "class" and word.name in ss.class_nodes:
            yield chain.append(*word.path, issues=word.gaps), word.name
