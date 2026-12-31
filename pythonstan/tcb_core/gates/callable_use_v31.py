"""Invoke ordinary project instances along an already supported, unshared call operand.

These certificates own no type or heap fact. They add one possible target to a
native transfer while preserving every alternative, including unresolved calls.
"""
from __future__ import annotations

import ast
from dataclasses import replace

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import checked_sites_v31 as ck, dispatch_use_v31 as use, property_method_v31
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.gates.value_origins_v31 import unshared
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import ContractKind as Kind


def _live(ctx, slot, watch):
    require(slot is not None)
    frames = ctx.s._frames
    require(frames.public_peer(slot) is None and slot not in frames.mapping)
    value = ctx.read(slot, watch)
    require(not value.v_heur and bool(value.v_exact))
    return value.v_exact


def _target(ctx, call, watch):
    desc = ids.make_call_target_slot_desc(call.stmt_id)
    return _live(ctx, ctx.slots._slot_map.get(desc), watch)


def _origin(ctx, ident, watch):
    """Require an exact class invocation at the allocation site, even for open imports."""
    obj = ctx.slots.get_atom(ident)
    require(obj.kind is ids.AtomKind.INSTANCE and obj.alloc_stmt_id in ctx.by_stmt)
    u, constructor = ctx.by_stmt[obj.alloc_stmt_id]
    require(isinstance(constructor, ir.IRCallStmt) and ctx.signed(u.qualname) is u)
    require(u.scope_id not in ctx.s._frames.scopes)
    invoked = _target(ctx, constructor, watch)
    require(len(invoked) == 1)
    cls = ctx.slots.get_atom(ids.AtomId(next(iter(invoked))))
    require(cls.kind is ids.AtomKind.CLASS and cls.qualname == obj.class_qualname)
    require(_live(ctx, ctx.anchor(constructor), watch).contains(ident))
    edges = ctx.s._calls_by_stmt.get(obj.alloc_stmt_id, ())
    require(any(e.provenance == "Exact" and e.callee_qualname == cls.qualname for e in edges))
    return u, constructor, cls.qualname


def _self(ctx, u, name, watch=None):
    node = ck.source(ctx, u)
    require(isinstance(node, ast.FunctionDef))
    if node.decorator_list:
        require(watch is not None)
        property_method_v31.identity(ctx, u, watch)
    args = (*node.args.posonlyargs, *node.args.args)
    require(args and name == args[0].arg and not ctx.writers.get((u.scope_id, name)))
    require(name not in u.cell_vars and name not in u.free_vars)
    cls = ctx.s._scopes.get(u.parent_scope_id)
    require(cls is not None and cls.kind is ir.ScopeKind.CLASS)
    return cls.qualname


def _writer(ctx, unit, allocation, field, owner):
    require(unit.qualname == owner + ".__init__")
    writes = [s for s in unit.stmts if isinstance(s, ir.IRStoreAttr) and s.attr_name == field]
    require(len(writes) == 1)
    store = writes[0]
    require(_self(ctx, unit, store.base_var) == owner)
    require(ctx.single(unit, store.value_var, store.stmt_id) is allocation)
    require(store.value_var == allocation.target)


def _slots(ctx, unit, producer, candidates, watch):
    """Match actual receiver cells. A request or a declaration cannot supply evidence."""
    owner = _self(ctx, unit, producer.base_var)
    order = ck.linear_ancestry(ctx, owner)
    require(order and all(producer.attr_name not in ctx.signed(q).local_vars for q in order))
    instances = _live(ctx, ctx.source(unit, producer.base_var), watch)
    for atom in instances:
        ident = ids.AtomId(atom)
        _, _, origin = _origin(ctx, ident, watch)
        require(origin == owner)
        desc = ids.SlotDescriptor(ids.SlotKind.FIELD_CONST, ident, producer.attr_name)
        require(_live(ctx, ctx.slots._slot_map.get(desc), watch) == candidates)
    for atom in candidates:
        init, allocation, _ = _origin(ctx, ids.AtomId(atom), watch)
        _writer(ctx, init, allocation, producer.attr_name, owner)


def _source_family(ctx, u, producer, values, watch, requests):
    if isinstance(producer, ir.IRCallStmt):
        for atom in values:
            src, call, _ = _origin(ctx, ids.AtomId(atom), watch)
            require(src is u and call is producer)
        return "InstanceInvocation"
    require(isinstance(producer, ir.IRLoadAttr))
    names = {ctx.slots.get_atom(ids.AtomId(a)).class_qualname for a in values}
    require(len(names) == 1 and all(names))
    checked = any(q.subject == producer.attr_name and ck.accepts(q.members, names) for q in requests)
    require(checked or ctx.s._plan.enumerate_callable_fields)
    _slots(ctx, u, producer, values, watch)
    return "RequestedFieldInvocation" if checked else "EnumeratedFieldInvocation"


def _verify(ctx, u, call, requests):
    require(unshared(ctx, u, call.func_var))
    st = ctx.single(u, call.func_var, call.stmt_id)
    require(isinstance(st, (ir.IRCallStmt, ir.IRLoadAttr)) and st.target == call.func_var)
    require(ctx.uses[u.scope_id, st.target] == [call])
    watch = {}
    values = _target(ctx, call, watch)
    require(all(ctx.slots.get_atom(ids.AtomId(i)).kind is ids.AtomKind.INSTANCE for i in values))
    require(_live(ctx, ctx.anchor(st), watch) == values)
    require(_live(ctx, ctx.source(u, st.target), watch) == values)
    family = _source_family(ctx, u, st, values, watch, requests)
    write = ck.positive(ctx, u, family, st, Value(v_exact=values), watch)
    require(write is not None)
    # The operand is already evaluated. Other argument computations need not be pure.
    # No negative or strong update follows from the binding.
    links = use._links(ctx, write, (u, st, call, "", ()))
    require(bool(links) and all(link.implicit for link in links))
    return replace(write, uses=links, use_only=True)


def writes(ctx):
    for u in ctx.s._scopes.values():
        if u.kind is not ir.ScopeKind.FUNCTION or u.scope_id in ctx.s._frames.scopes:
            continue
        if ctx.signed(u.qualname) is not u:
            continue
        requests = ctx.requests(u, Kind.FIELD)
        for call in u.stmts:
            if not isinstance(call, ir.IRCallStmt) or call.stmt_id in u.compiler_only_dispatch_ids:
                continue
            try:
                yield _verify(ctx, u, call, requests)
            except Refused:
                continue
