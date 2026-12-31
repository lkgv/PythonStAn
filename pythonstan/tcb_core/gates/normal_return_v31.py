"""True-branch and failure-exit contracts for project validators on normal completion."""
from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates import proof_calls_v31 as calls
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require, statements
from pythonstan.tcb_core.gates.value_origins_v31 import constructor, unshared
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import ContractKind as Kind


def _named(expr, key):
    return isinstance(expr, ast.Name) and expr.id == key


def _params(node):
    sig = node.args
    require(not (sig.kwarg or sig.vararg or sig.kwonlyargs))
    return [p.arg for p in sig.posonlyargs + sig.args]


def _guard(node, subject):
    block = statements(node)
    require(len(block) == 2 and isinstance(block[0], ast.If))
    guard, tail = block
    require(len(guard.body) == 1 and not guard.orelse)
    head = guard.body[0]
    if isinstance(head, ast.Raise):
        require(isinstance(tail, ast.Return) and _named(tail.value, subject))
        return guard.test, False
    require(isinstance(head, ast.Return) and _named(head.value, subject))
    require(isinstance(tail, ast.Raise))
    return guard.test, True


def _type(ctx, u, expr, subject, watch):
    call = ck.canonical(ctx, u, expr, "isinstance", watch)
    require(call is not None and len(expr.args) == 2 and _named(expr.args[0], subject))
    cls = expr.args[1]
    require(isinstance(cls, ast.Name))
    ident = ctx.sole(ctx.source(u, cls.id), watch)
    require(ident is not None)
    atom = ctx.slots.get_atom(ident)
    require(atom.kind is ids.AtomKind.CLASS and ck.linear_ancestry(ctx, atom.qualname))
    return atom.qualname


def _predicate(ctx, u, expr, subject, watch):
    if _named(expr.func, "isinstance"):
        return _type(ctx, u, expr, subject, watch)
    require(len(expr.args) == 1 and _named(expr.args[0], subject) and not expr.keywords)
    call = ctx.statement(u, _span(expr), ir.IRCallStmt)
    require(call is not None)
    helper = calls.procedure(ctx, call, watch)
    require(helper is not None and not ck.dynamic_writes(ctx, {helper.module_qualname}))
    node = ck.source(ctx, helper)
    args = _params(node)
    body = statements(node)
    require(len(args) == 1 and len(body) == 1 and isinstance(body[0], ast.Return))
    require(isinstance(body[0].value, ast.Call))
    return _type(ctx, helper, body[0].value, args[0], watch)


def _actual(ctx, u, name, st, watch):
    require(unshared(ctx, u, name) and ctx.single(u, name, st.stmt_id) is not None)
    val = ctx.read(ctx.source(u, name), watch)
    if val.is_closed_exact() and val.v_exact:
        return val
    producer = ctx.single(u, name)
    require(isinstance(producer, ir.IRCallStmt))
    owner = constructor(ctx, producer, watch)
    require(owner is not None)
    return Value.from_exact_atom(owner)


def _filter(ctx, value, cls):
    selected = Value.bottom()
    for atom in value.v_exact:
        desc = ctx.slots.get_atom(ids.AtomId(atom))
        require(desc.kind is ids.AtomKind.INSTANCE and desc.alloc_stmt_id in ctx.by_stmt)
        mro = ck.linear_ancestry(ctx, desc.class_qualname)
        require(mro)
        if cls in mro:
            selected = selected.join(Value.from_exact_atom(ids.AtomId(atom)), ctx.s._norm)
    return selected


def _sentinel(ctx, u, test, query, positive, values, value, st, watch):
    require(len(test.ops) == 1 and _named(test.left, query.subject))
    require(isinstance(test.ops[0], ast.IsNot if positive else ast.Is))
    other = test.comparators[0]
    if isinstance(other, ast.Constant) and other.value is None:
        require(query.members == ("None",))
        sentinel = ids.NONE_ATOM_ID
    else:
        require(isinstance(other, ast.Name) and other.id in values and other.id != query.subject)
        require(query.members == (other.id,))
        data = _actual(ctx, u, values[other.id], st, watch)
        require(len(data.v_exact) == 1)
        sentinel = next(iter(data.v_exact))
        require(sentinel in {ids.NONE_ATOM_ID, ids.TRUE_ATOM_ID, ids.FALSE_ATOM_ID})
    selected = Value.bottom()
    for atom in value.v_exact:
        if atom != sentinel:
            selected = selected.join(Value.from_exact_atom(ids.AtomId(atom)), ctx.s._norm)
    return selected


def _derive(ctx, u, st, target, q, watch):
    node = ck.source(ctx, target)
    params = _params(node)
    require(q.subject in params and not st.kw_args and len(params) == len(st.pos_args))
    require(not ck.dynamic_writes(ctx, {target.module_qualname, u.module_qualname}))
    values = dict(zip(params, (name for name, _ in st.pos_args), strict=True))
    test, positive = _guard(node, q.subject)
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        test, positive = test.operand, not positive
    value = _actual(ctx, u, values[q.subject], st, watch)
    if isinstance(test, ast.Compare):
        return _sentinel(ctx, u, test, q, positive, values, value, st, watch)
    require(positive and isinstance(test, ast.Call))
    cls = _predicate(ctx, target, test, q.subject, watch)
    require(ck.accepts(q.members, {cls}))
    return _filter(ctx, value, cls)


def writes(ctx):
    queries = {u.qualname for u, _ in ck.requested(ctx, Kind.NORMAL)}
    for u, st, target, inputs in calls.sites(ctx, queries):
        for q in ctx.requests(target, Kind.NORMAL):
            watch = dict(inputs)
            try:
                result = _derive(ctx, u, st, target, q, watch)
            except (Refused, RecursionError):
                continue
            if write := ck.positive(ctx, u, Kind.NORMAL.value, st, result, watch, narrow=True):
                yield write
