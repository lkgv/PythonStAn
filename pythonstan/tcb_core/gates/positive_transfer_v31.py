"""A short, positive-only constructor-to-field proof.

Bind a concrete class invocation independently. A parameter can flow to one
direct store, or through one explicit and verified base initializer. A default
expression behind a lazy test is never taken when proving the actual branch.
All inferences remain conditional on normal execution of the signed path.
"""
from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import callable_use_v31 as cb, positive_arguments_v31 as actual
from pythonstan.tcb_core.gates import positive_routes_v31 as routes, property_argument_v31 as argument
from pythonstan.tcb_core.gates import property_method_v31 as methods, property_order_v31 as mro
from pythonstan.tcb_core.gates import property_path_v31 as path
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.lattice import intern_table as ids


def _selected(expr):
    match expr:
        case ast.Name(id=source):
            return source, False
        case ast.IfExp(test=ast.Compare(left=ast.Name(id=key), ops=[ast.IsNot()],
                         comparators=[ast.Constant(value=None)]), body=ast.Name(id=source)):
            require(key == source)
            return source, False
        case ast.IfExp(test=ast.Compare(left=ast.Name(id=key), ops=[ast.Is()],
                         comparators=[ast.Constant(value=None)]), orelse=ast.Name(id=source)):
            require(key == source)
            return source, False
        case ast.BoolOp(op=ast.Or(), values=[ast.Name(id=source), _]):
            return source, True
    raise Refused


def _argument(ctx, unit, store):
    fn = ctx.lens.defs[unit.qualname].node
    for st in fn.body:
        match st:
            case ast.Assign(targets=[ast.Attribute(value=ast.Name(id=who), attr=field)], value=expr):
                if (who, field) != (store.base_var, store.attr_name):
                    continue
                require(store.span.start_line == st.lineno == expr.lineno)
                return _selected(expr)
    raise Refused


def _formal(ctx, unit, name):
    node = ctx.lens.defs[unit.qualname].node
    require(not node.decorator_list and argument._ordinary(node))
    args = node.args.posonlyargs + node.args.args
    require(args and name in {a.arg for a in args[1:] + node.args.kwonlyargs})
    require(not ctx.writers[unit.scope_id, name] and name not in unit.cell_vars | unit.free_vars)
    return args[0].arg


def _direct(ctx, start, init, call, owner, self_name, route, watch):
    match call.func:
        case ast.Attribute(value=ast.Name(id=base), attr="__init__"):
            target = ctx.lens.resolve(start.module_qualname, base, ctx.lens.classes)
            require(target == owner and base not in start.local_vars and base not in start.free_vars)
            mro.bound(ctx, ctx.module[start.module_qualname], base, owner)
        case _:
            raise Refused
    st = ctx.statement(start, _span(call), ir.IRCallStmt)
    require(st and st.pos_args and st.pos_args[0] == (self_name, False))
    key = ids.make_call_target_slot_desc(st.stmt_id)
    slot = ctx.slots._slot_map.get(key)
    targets = routes.live(ctx, start, slot, route, watch)
    require(len(targets) == 1)
    atom = ctx.slots.get_atom(next(iter(targets)))
    require(atom.kind is ids.AtomKind.FUNCTION and atom.qualname == init.qualname)
    require(any(e.provenance == "Exact" and e.callee_qualname == init.qualname
                for e in ctx.s._calls_by_stmt.get(st.stmt_id, ())))
    return st


def _forward(ctx, parent, start, init, name, route, watch):
    """Forward only a direct, unmodified named parameter to the exact ancestor."""
    if init is start:
        return name
    owner = init.qualname.rsplit(".", 1)[0]
    if route is None:
        path._participant(ctx, start, parent, watch)
    fn = ctx.lens.defs[start.qualname].node
    args = fn.args.posonlyargs + fn.args.args
    require(args and not ctx.writers.get((start.scope_id, args[0].arg)))
    calls = [st.value for st in fn.body if isinstance(st, ast.Expr)
             and isinstance(st.value, ast.Call) and isinstance(st.value.func, ast.Attribute)
             and st.value.func.attr == "__init__"]
    require(len(calls) == 1)
    call = _direct(ctx, start, init, calls[0], owner, args[0].arg, route, watch)
    key = argument._binding(ctx, start, call, init.param_sig, name, implicit=False)
    require(_formal(ctx, start, key) == call.pos_args[0][0])
    return key


def _procedures(ctx, order, parent, store, watch):
    owner = ctx.by_stmt[store.stmt_id][0]
    cls = cb._self(ctx, owner, store.base_var)
    require(cls in order)
    declared = mro.member(ctx, (cls,), "__init__", "method")
    current = mro.member(ctx, order, "__init__", "method")
    require(declared and current and declared.target is owner)
    if current.target is not owner or owner.scope_id not in ctx.s._frames.scopes:
        path._participant(ctx, owner, parent, watch)
    return current.target, owner


def _truthy(ctx, seq, watch):
    # A truth test may call either method even on an ordinary non-None object.
    for label in ("__bool__", "__len__"):
        methods._unchanged(ctx, seq, label, watch)
        require(all(label not in ctx.signed(q).local_vars for q in seq))


def _field(ctx, parent, store, watch):
    slot = ids.SlotDescriptor(ids.SlotKind.FIELD_CONST, parent, store.attr_name)
    slot = ctx.slots._slot_map.get(slot)
    if slot is None:
        return ()
    value = ctx.read(slot, watch)
    require(not value.v_heur)
    return value.v_exact


def witness(ctx, order, parent, store, origin, watch):
    host, call, incoming = origin
    first, init = _procedures(ctx, order, parent, store, watch)
    formal, truthy = _argument(ctx, init, store)
    require(_formal(ctx, init, formal) == store.base_var)
    route = routes.initializer(ctx, first, call, parent, watch)
    name = _forward(ctx, parent, first, init, formal, route, watch)
    arg = argument._binding(ctx, host, call, first.param_sig, name)
    via = actual.through(ctx, host, arg, call, incoming, watch)
    values = routes.live(ctx, init, ctx.source(init, formal), route if first is init else None, watch)
    children = _field(ctx, parent, store, watch)
    items = []
    for atom, source in via:
        if not values.contains(atom) or (children and not children.contains(atom)):
            continue
        _, make, cls, _ = routes.origin(ctx, atom, watch)
        seq = mro.order(ctx, cls, watch)
        require(source in seq)
        if truthy:
            _truthy(ctx, seq, watch)
        items.append((atom, cls, make, seq))
    require(1 <= len(items) <= 4)
    return items
