"""Small write-set interpreter for a single fresh and unaliased ordinary allocation.

Object identity comes from an actual constructor call. No store is removed from
the shared heap. Only a normal read reached by a straight-line prefix may replace
its own coarse producer. Every other path keeps the original may treatment.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates.proof_index_v31 import ProofIndex, Unit, Watch, _span
from pythonstan.tcb_core.gates.value_origins_v31 import expression, unshared
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value


class Refused(Exception):
    """No authority to use this read as a complete summary."""


def require(condition):
    if not condition:
        raise Refused()


def value_of(ctx, u, expr, args, watch):
    if isinstance(expr, ast.Name) and expr.id in args:
        return args[expr.id]
    if isinstance(expr, ast.Call):
        from pythonstan.tcb_core.gates import exclusive_member_v31 as exclusive
        call = ctx.statement(u, _span(expr), ir.IRCallStmt)
        require(call)
        atom, _ = exclusive.constructor(ctx, call, watch)
        return Value.from_exact_atom(atom)
    value = expression(ctx, u, expr, watch)
    require(value is not None and value.is_closed_exact() and len(value.v_exact) == 1)
    return value


def arguments(ctx, u, call, env, watch):
    require(not call.keywords and len(call.args) <= 16)
    return tuple(value_of(ctx, u, arg, env, watch) for arg in call.args)


def header(fresh, label):
    from pythonstan.tcb_core.gates import exclusive_member_v31 as exclusive
    return exclusive.declaration(fresh.ctx, fresh.order, label, fresh.watch)


def bind(method, operands):
    sig = method.args
    require(not (sig.vararg or sig.kwarg or sig.kwonlyargs))
    names = [p.arg for p in sig.posonlyargs + sig.args]
    require(len(names) == len(operands) + 1)
    return names[0], dict(zip(names[1:], operands, strict=True))


def statements(node):
    body = node.body
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        body = body[1:]
    require(len(body) <= 64)
    return body


def _var(node, name):
    return isinstance(node, ast.Name) and node.id == name


def attribute(target, name):
    require(isinstance(target, ast.Attribute) and _var(target.value, name))
    require(not target.attr.startswith("__"))
    return target.attr


def _key(ctx, u, node, env, watch):
    if isinstance(node, ast.Constant):
        key = node.value
    else:
        value = value_of(ctx, u, node, env, watch)
        key = ctx.slots.get_atom(ids.AtomId(next(iter(value.v_exact)))).const_val
    require(type(key) in (int, str))
    return key


def _mapping(ctx, u, node, env, watch):
    require(len(node.keys) <= 256)
    keys = {}
    for k, v in zip(node.keys, node.values, strict=True):
        require(isinstance(k, ast.Constant))
        key = _key(ctx, u, k, env, watch)
        keys[key] = value_of(ctx, u, v, env, watch)
    return keys


@dataclass
class Recent:
    ctx: ProofIndex
    cls: Unit
    owner: ids.AtomId
    watch: Watch
    order: tuple[str, ...]
    fields: dict = field(default_factory=dict)
    initializers: set = field(default_factory=set)
    steps: int = 0

    def write(self, u, name, env, stmt):
        require(isinstance(stmt, ast.Assign) and len(stmt.targets) == 1)
        target, expr = stmt.targets[0], stmt.value
        if isinstance(target, ast.Subscript):
            table = self.fields.get(attribute(target.value, name))
            require(isinstance(table, dict))
            key = _key(self.ctx, u, target.slice, env, self.watch)
            table[key] = value_of(self.ctx, u, expr, env, self.watch)
            return
        label = attribute(target, name)
        from pythonstan.tcb_core.gates import exclusive_member_v31 as exclusive
        exclusive.field(self.ctx, self.order, label, self.watch)
        if isinstance(expr, ast.Dict):
            self.fields[label] = _mapping(self.ctx, u, expr, env, self.watch)
        else:
            self.fields[label] = value_of(self.ctx, u, expr, env, self.watch)

    def initialize(self, label, operands, depth=0):
        require(depth < 5)
        unit, method = header(self, label)
        self.initializers.add(unit.qualname)
        name, env = bind(method, operands)
        for stmt in statements(method):
            self.steps += 1
            require(self.steps <= 96)
            if isinstance(stmt, ast.Pass):
                continue
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
                call = stmt.value
                label = attribute(call.func, name)
                require(label not in self.fields)
                args = arguments(self.ctx, unit, call, env, self.watch)
                self.initialize(label, args, depth + 1)
            else:
                self.write(unit, name, env, stmt)

    def read(self, u, name, env, expr):
        node = expr.value if isinstance(expr, ast.Subscript) else expr
        return self.lookup(u, attribute(node, name), env, expr)

    def lookup(self, u, label, env, expr):
        if isinstance(expr, ast.Subscript):
            table = self.fields.get(label)
            require(isinstance(table, dict))
            key = _key(self.ctx, u, expr.slice, env, self.watch)
            require(key in table)
            return label, table[key], table
        result = self.fields.get(label)
        require(isinstance(result, Value))
        return label, result, None


def _on_spine(stmt, expr):
    if not isinstance(stmt, (ast.Return, ast.Assign, ast.Expr)):
        return False
    obj = stmt.value
    while isinstance(obj, (ast.Call, ast.Attribute, ast.Subscript)):
        if obj is expr:
            return True
        obj = obj.func if isinstance(obj, ast.Call) else obj.value
    return False


def _path(ctx, u, expr, receiver):
    if isinstance(receiver, ast.Call):
        return receiver, []
    require(isinstance(receiver, ast.Name) and unshared(ctx, u, receiver.id))
    start = None
    body = ck.source(ctx, u).body
    for i, st in enumerate(body):
        if isinstance(st, ast.Assign) and len(st.targets) == 1 and _var(st.targets[0], receiver.id):
            require(start is None and isinstance(st.value, ast.Call))
            start = i
        if _on_spine(st, expr):
            require(start is not None and start < i)
            return body[start].value, body[start+1:i]
    raise Refused()


def binding(fresh, u, expr, getter):
    ctx = fresh.ctx
    call = ctx.statement(u, _span(expr), ir.IRCallStmt)
    require(call is not None)
    slot = ctx.slots._slot_map.get(ids.make_call_target_slot_desc(call.stmt_id))
    require(slot is not None)
    target = ctx.read(slot, fresh.watch)
    require(len(target.v_exact) == 1 and not target.v_heur)
    desc = ctx.slots.get_atom(ids.AtomId(next(iter(target.v_exact))))
    require(desc.kind is ids.AtomKind.BOUND_METHOD and desc.receiver_atom == fresh.owner)
    require(desc.qualname == getter.qualname)
    return call


def _continue(fresh, u, name, stmt):
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
        call = stmt.value
        label = attribute(call.func, name)
        require(label not in fresh.fields)
        unit, _ = header(fresh, label)
        binding(fresh, u, call, unit)
        args = arguments(fresh.ctx, u, call, {}, fresh.watch)
        fresh.initialize(label, args)
    else:
        fresh.write(u, name, {}, stmt)


def build(ctx, u, expr, receiver):
    """A read is covered only by an allocation followed by checked receiver stores."""
    node, stores = _path(ctx, u, expr, receiver)
    ctor = ctx.statement(u, _span(node), ir.IRCallStmt)
    require(ctor is not None and len(stores) <= 48)
    watch = {}
    from pythonstan.tcb_core.gates import exclusive_member_v31 as exclusive
    owner, order = exclusive.constructor(ctx, ctor, watch, initialize=True)
    cls = ctx.signed(order[0])
    fresh = Recent(ctx, cls, owner, watch, order)
    args = arguments(ctx, u, node, {}, watch)
    if any("__init__" in ctx.signed(q).local_vars for q in order):
        fresh.initialize("__init__", args)
    else:
        require(not args)
    for store in stores:
        _continue(fresh, u, receiver.id, store)
    return fresh
