"""Discharge guarded-return hypotheses with native dispatch and a stable local identity."""
from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates import proof_calls_v31 as calls
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require, statements
from pythonstan.tcb_core.gates.tuple_results_v31 import formals
from pythonstan.tcb_core.gates.value_origins_v31 import constructor
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import ContractKind


def _named(x, name):
    return isinstance(x, ast.Name) and x.id == name


def _stable(fn, name):
    # A fixed local parameter need not be a unique object. Its identity at the
    # call and at the comparison must agree for each concrete invocation.
    require(name in formals(fn) and not fn.decorator_list)
    for node in ast.walk(fn):
        require(not isinstance(node, (ast.Yield, ast.YieldFrom, ast.NamedExpr, ast.Nonlocal)))
        if _named(node, name):
            require(isinstance(node.ctx, ast.Load))


def _field(expr, index, width):
    if index == -1:
        return expr
    require(isinstance(expr, ast.Tuple) and len(expr.elts) == width)
    require(all(isinstance(x, (ast.Name, ast.Constant)) for x in expr.elts))
    return expr.elts[index]


def _origin(ctx, row, width, index, watch):
    # Verify all exits afresh against the original parser nodes. The source
    # search's unparsed spans and omitted-default assumptions cannot authorize a write.
    server = ck.source(ctx, row.service)
    formal = row.query.subject
    _stable(server, formal)
    body = statements(server)
    require(len(body) == 3)
    choice, store, tail = body
    require(isinstance(choice, ast.If) and not choice.orelse and len(choice.body) == 1)
    require(isinstance(choice.test, ast.Name) and choice.test.id in formals(server))
    escape = choice.body[0]
    require(isinstance(escape, ast.Return) and _named(escape.value, formal))
    require(isinstance(store, ast.Assign) and len(store.targets) == 1)
    require(isinstance(store.targets[0], ast.Name) and isinstance(store.value, ast.Call))
    require(not store.value.args and not store.value.keywords and isinstance(store.value.func, ast.Name))
    require(isinstance(tail, ast.Return))
    result = _field(tail.value, index, width)
    require(_named(result, store.targets[0].id))
    call = ctx.statement(row.service, _span(store.value), ir.IRCallStmt)
    require(call is not None)
    atom = constructor(ctx, call, watch)
    require(atom is not None)
    return Value.from_exact_atom(atom)


def _derive(ctx, row, watch):
    wrapper, call = row.wrapper, row.node
    client = ck.source(ctx, wrapper)
    _, position, sentinel = row.query.members
    _stable(client, sentinel)
    require(not row.omitted and isinstance(call.func, ast.Name) and not call.args)
    require(all(isinstance(k.value, (ast.Name, ast.Constant)) for k in call.keywords))
    require(sentinel not in wrapper.cell_vars and sentinel not in wrapper.free_vars)
    require(not ck.dynamic_writes(ctx, {wrapper.module_qualname, row.service.module_qualname}))
    st = ctx.statement(wrapper, _span(call), ir.IRCallStmt)
    require(st is not None and calls.procedure(ctx, st, watch) is row.service)
    block, index = statements(client), int(position)
    width = 0
    if index >= 0:
        left = block[1].targets[0]
        width = len(left.elts)
        require(all(isinstance(n, ast.Name) for n in left.elts))
        require(_named(_field(block[0].value, index, width), sentinel))
        require(len({n.id for n in left.elts}) == width)
    return _origin(ctx, row, width, index, watch)


def writes(ctx, rows):
    names = {r.wrapper.qualname for r in rows}
    for u, st, target, inputs in calls.sites(ctx, names):
        for row in rows:
            if row.wrapper is not target:
                continue
            watch = dict(inputs)
            try:
                value = _derive(ctx, row, watch)
            except (Refused, RecursionError):
                continue
            family = ContractKind.SENTINEL.value
            if write := ck.positive(ctx, u, family, st, value, watch, narrow=True):
                yield write
