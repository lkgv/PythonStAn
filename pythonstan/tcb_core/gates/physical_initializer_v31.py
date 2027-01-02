"""Connect one native field to a concrete constructor and initializer path.

No new object is created here. Every object originates at a current class call,
every initializer has its own live self value and exact call edge, and a formal
must bind back to the same child at this particular outer constructor.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import callable_use_v31 as cb
from pythonstan.tcb_core.gates import positive_arguments_v31 as actual
from pythonstan.tcb_core.gates import positive_member_v31 as member
from pythonstan.tcb_core.gates import positive_routes_v31 as routes
from pythonstan.tcb_core.gates import positive_transfer_v31 as transfer
from pythonstan.tcb_core.gates import property_argument_v31 as argument
from pythonstan.tcb_core.gates import property_guard_v31 as guard
from pythonstan.tcb_core.gates import property_method_v31 as methods
from pythonstan.tcb_core.gates import property_order_v31 as mro
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.lattice import intern_table as ids


@dataclass(frozen=True, slots=True)
class Step:
    unit: ir.IRScopeUnit
    call: ir.IRCallStmt
    route: tuple | None
    receiver: str


def _pin(ctx, unit, call, parent, implicit, watch):
    uid, site = unit.scope_id, call.stmt_id
    frames = ctx.s._frames
    require(uid not in frames.external and guard.available(ctx, unit))
    require(uid not in ctx.s._suspending and compatible(unit.param_sig, call, implicit))
    require(any(e.provenance == "Exact" and e.callee_qualname == unit.qualname
                for e in ctx.s._calls_by_stmt.get(site, ())))
    fn = ctx.lens.defs[unit.qualname].node
    args = fn.args.posonlyargs + fn.args.args
    require(args and not fn.decorator_list and argument._ordinary(fn))
    key = args[0].arg
    require(cb._self(ctx, unit, key) == unit.qualname.rpartition(".")[0])
    bit = -1
    route = None
    if uid in frames.scopes:
        bit = int(uid in frames.active)
        require((uid, site, bit) in frames.routes)
        route = uid, bit, site, parent
    require(routes.live(ctx, unit, ctx.source(unit, key), route, watch).contains(parent))
    watch.routes.add((uid, bit, site))
    return Step(unit, call, route, key)


def _straight(fn):
    """Avoid skipped, suspended and unreachable initialization statements."""
    for stmt in fn.body:
        if not isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.Expr, ast.Pass)):
            return
        yield stmt


def _delegates(ctx, order, step):
    unit = step.unit
    owner = unit.qualname.rpartition(".")[0]
    fn = ctx.lens.defs[unit.qualname].node
    for stmt in _straight(fn):
        match stmt:
            case ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Name(id=name),
                          attr="__init__"), args=[ast.Name(id=who), *_]) as expr):
                target = ctx.lens.resolve(unit.module_qualname, name, ctx.lens.classes)
                if who != step.receiver or target not in order or order.index(target) <= order.index(owner):
                    continue
                yield target, expr


def _extend(ctx, order, parent, step, target, expr, watch):
    decl = mro.member(ctx, (target,), "__init__", "method")
    require(decl)
    call = transfer._direct(ctx, step.unit, decl.target, expr, target, step.receiver, step.route, watch)
    require(call.stmt_id not in step.unit.compiler_only_dispatch_ids)
    require(call.pos_args[0] == (step.receiver, False))
    return _pin(ctx, decl.target, call, parent, False, watch)


def _path(ctx, parent, order, origin, writer, watch):
    """Try at most twelve explicit delegation sites, three levels deep."""
    methods._unchanged(ctx, order, "__init__", watch)
    first = mro.member(ctx, order, "__init__", "method")
    require(first and writer.qualname.endswith(".__init__"))
    start = _pin(ctx, first.target, origin[1], parent, True, watch)
    # A second explicit traversal to the same constructor could overwrite a
    # previous formal with an unrelated value before the witnessed use.
    targets = set()
    for cls in order:
        fn = ctx.lens.defs.get(cls + ".__init__")
        if not fn:
            continue
        for node in ast.walk(fn.node):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "__init__":
                require(isinstance(node.func.value, ast.Name))
                mod = ctx.signed(cls).module_qualname
                via = ctx.lens.resolve(mod, node.func.value.id, ctx.lens.classes)
                require(via not in targets)
                if via in order:
                    targets.add(via)
    todo = [((start,), watch.copy())]
    attempts = 0
    while todo:
        chain, trail = todo.pop(0)
        if chain[-1].unit is writer:
            watch.update(trail)
            return chain
        if len(chain) >= 4:
            continue
        for target, expr in _delegates(ctx, order, chain[-1]):
            if attempts >= 12:
                break
            attempts += 1
            ctx.count("physical_initializer_attempt")
            branch = trail.copy()
            try:
                step = _extend(ctx, order, parent, chain[-1], target, expr, branch)
            except Refused:
                continue
            todo.append(((*chain, step), branch))
    raise Refused


def _rhs(ctx, writer, store):
    fn = ctx.lens.defs[writer.qualname].node
    for stmt in _straight(fn):
        match stmt:
            case ast.Assign(targets=[ast.Attribute(value=ast.Name(id=obj), attr=key) as node]):
                if (obj, key) == (store.base_var, store.attr_name):
                    require(node.lineno == store.span.start_line)
                    return stmt.value
    raise Refused


def _arg(ctx, chain, origin, key, child, watch):
    """Unwind explicit base binds and then the implicit outer constructor bind."""
    for i in reversed(range(len(chain))):
        step = chain[i]
        require(transfer._formal(ctx, step.unit, key) == step.receiver)
        require(routes.live(ctx, step.unit, ctx.source(step.unit, key), step.route, watch).contains(child))
        source = chain[i - 1].unit if i else origin[0]
        key = argument._binding(ctx, source, step.call, step.unit.param_sig, key, implicit=i == 0)
    host, call, incoming = origin
    via = actual.through(ctx, host, key, call, incoming, watch)
    require(len(via) == 1 and via[0][0] == child)
    ctx.count("physical_parameter_witness")


def _fresh(ctx, step, store, expr, child, watch):
    unit = step.unit
    allocation = ctx.statement(unit, _span(expr), ir.IRCallStmt)
    require(allocation and allocation.stmt_id not in unit.compiler_only_dispatch_ids)
    require(ctx.single(unit, store.value_var, store.stmt_id) is allocation)
    require(allocation.target == store.value_var)
    require(ctx.slots.get_atom(child).alloc_stmt_id == allocation.stmt_id)
    name = member._class(ctx, unit, expr.func, watch)
    require(name == ctx.slots.get_atom(child).class_qualname)
    ctx.count("physical_allocation_witness")


def witness(ctx, parent, order, origin, field, watch):
    store = guard.unique(ctx, field, order, watch)
    writer = ctx.by_stmt[store.stmt_id][0]
    chain = _path(ctx, parent, order, origin, writer, watch)
    step = chain[-1]
    require(step.receiver == store.base_var)
    values = transfer._field(ctx, parent, store, watch)
    require(len(values) == 1)
    child = ids.AtomId(next(iter(values)))
    rhs = routes.live(ctx, writer, ctx.source(writer, store.value_var), step.route, watch)
    require(rhs.contains(child))
    expr = _rhs(ctx, writer, store)
    if isinstance(expr, ast.Call):
        require(len(rhs) == 1)
        _fresh(ctx, step, store, expr, child, watch)
    elif isinstance(expr, ast.Name) and expr.id == store.value_var:
        _arg(ctx, chain, origin, expr.id, child, watch)
    else:
        raise Refused
    _, call, name, _ = routes.origin(ctx, child, watch)
    member._bound_init(ctx, mro.order(ctx, name, watch), call, watch)
    return child, name
