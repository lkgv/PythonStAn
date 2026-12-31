"""Proofs about the final member of a two-load call. No name is itself a witness."""
from __future__ import annotations

import ast
from collections import Counter
from dataclasses import replace

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import property_integrity_v31 as integrity
from pythonstan.tcb_core.gates.recent_object_v31 import require
from pythonstan.tcb_core.global_base.constraints_decorators import _matches_decorator_chain
from pythonstan.tcb_core.global_base.decorator_returns_v31 import _identity
from pythonstan.tcb_core.lattice import intern_table as ids


def _applied(ctx, call, watch):
    atom = ctx.callee(call, watch)
    require(atom and atom.kind is ids.AtomKind.FUNCTION)
    fn = ctx.signed(atom.qualname)
    require(fn and fn.scope_id not in ctx.s._suspending and _identity(ctx.s, fn))
    mod = ctx.module[fn.module_qualname]
    require(fn.parent_scope_id == mod.scope_id)
    binding = ctx.single(mod, fn.qualname.rsplit(".", 1)[-1])
    require(isinstance(binding, ir.IRFuncDef) and binding.child_scope_id == fn.scope_id)
    node = ctx.lens.defs.get(fn.qualname)
    require(node and isinstance(node.node, ast.FunctionDef) and not node.node.decorator_list)
    require(any(e.provenance == "Exact" and e.callee_qualname == fn.qualname
                for e in ctx.s._calls_by_stmt.get(call.stmt_id, ())))


def _method(ctx, unit):
    cls = ctx.s._scopes.get(unit.parent_scope_id)
    require(cls and cls.kind is ir.ScopeKind.CLASS and ctx.signed(cls.qualname) is cls)
    fn = ctx.lens.defs.get(unit.qualname)
    require(fn and fn.node in ctx.lens.classes[cls.qualname].body)
    decls = [(i, st) for i, st in enumerate(cls.stmts)
             if isinstance(st, ir.IRFuncDef) and st.child_scope_id == unit.scope_id]
    require(len(decls) == 1)
    index, decl = decls[0]
    require(not decl.is_generator and not decl.is_async and not decl.is_coroutine)
    require(unit.qualname == cls.qualname + "." + decl.target_var)
    length = len(decl.decorator_vars)
    require(length and length == len(fn.node.decorator_list))
    return cls, index, decl, length


def identity(ctx, unit, watch):
    """Require a unique raw method and an uninterrupted chain of live identity applications."""
    require(ctx.s._options.separate_decorator_returns and watch is not None)
    cls, index, decl, length = _method(ctx, unit)
    counts = Counter(w for s in cls.stmts for w in ir.stmt_write_vars(s))
    require(_matches_decorator_chain(cls.stmts, index, decl, counts))
    for app in cls.stmts[index+1:index+length+1]:
        _applied(ctx, app, watch)
    # The context-insensitive return slot can include other uses of this decorator.
    # Confirm the actual method is present and retain all other alternatives.
    bound = ctx.read(ctx.source(cls, decl.target_var), watch)
    require(not bound.v_heur and not bound.omega_open)
    require(any(ctx.slots.get_atom(i) == ids.AtomDescriptor(ids.AtomKind.FUNCTION, unit.qualname)
                for i in bound.v_exact))


def _outside(ctx, name, order):
    if not name or name not in ctx.lens.classes or ctx.signed(name) is None:
        return False
    return name not in order and not ctx.lens.ancestry(name).intersection(order)


def _own_method(ctx, unit, name):
    if unit.kind is not ir.ScopeKind.FUNCTION or ctx.signed(unit.qualname) is not unit:
        return None
    cls = ctx.s._scopes.get(unit.parent_scope_id)
    if not cls or cls.kind is not ir.ScopeKind.CLASS:
        return None
    fn = ctx.lens.defs.get(unit.qualname)
    if not fn or fn.node.decorator_list or not isinstance(fn.node, ast.FunctionDef):
        return None
    args = fn.node.args.posonlyargs + fn.node.args.args
    if not args or args[0].arg != name or ctx.writers.get((unit.scope_id, name)):
        return None
    if name in (unit.cell_vars | unit.free_vars):
        return None
    return cls.qualname


def _other_writer(ctx, store, order, watch):
    unit, _ = ctx.by_stmt[store.stmt_id]
    require(unit.scope_id not in ctx.s._frames.scopes)
    receiver = store.base_var
    owner = _own_method(ctx, unit, receiver)
    value = ctx.read(ctx.source(unit, receiver), watch)
    require(not value.v_heur)
    if owner:
        require(_outside(ctx, owner, order))
    else:
        require(value.is_closed_exact() and bool(value.v_exact))
    for atom in value.v_exact:
        obj = ctx.slots.get_atom(atom)
        require(obj.kind in (ids.AtomKind.CLASS, ids.AtomKind.INSTANCE))
        cls = obj.qualname if obj.kind is ids.AtomKind.CLASS else obj.class_qualname
        require(_outside(ctx, cls, order))


def _unchanged(ctx, order, label, watch):
    integrity.validate(ctx, order, None)
    writes = ctx.s._attribute_writes
    require(None not in writes and "*" not in writes)
    for name in order:
        tree = ctx.lens.modules[ctx.signed(name).module_qualname]
        require(not any(isinstance(n, ast.Attribute) and n.attr == label and isinstance(n.ctx, ast.Del)
                        for n in ast.walk(tree)))
    if label not in writes:
        return
    # Unknown writes, deletions, aliases into the family, and unaccounted stores fail closed.
    stores = ctx.stores.get(label)
    require(stores)
    for st in stores:
        _other_writer(ctx, st, order, watch)


def resolve(ctx, order, label, watch):
    _unchanged(ctx, order, label, watch)
    for cls in order:
        if label not in ctx.s._descriptors.writes[cls]:
            continue
        item = ctx.s._descriptors.direct(cls, label)
        require(item and item.target.qualname == cls + "." + label)
        require(ctx.signed(item.target.qualname) is item.target)
        node = ctx.lens.defs.get(item.target.qualname)
        require(node and isinstance(node.node, ast.FunctionDef) and node.node in ctx.lens.classes[cls].body)
        if node.node.decorator_list:
            require(item.binding == "unknown")
            identity(ctx, item.target, watch)
            return replace(item, binding="method")
        require(item.binding == "method")
        return item
    return None
