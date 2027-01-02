"""Positive descriptor lookup on an independently checked runtime C3 order."""

from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.gates import demand_names_v31 as names, demand_sites_v31 as sites
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import require
from pythonstan.tcb_core.gates.witness_world_v31 import Member
from pythonstan.tcb_core.lattice import intern_table as ids


def order(ctx, cls, watch):
    """Check both the actual C3 bases and every source-level import binding."""
    from pythonstan.tcb_core.gates import interference_v31 as checks

    seq = checks.order(ctx, cls, watch)
    for i, name in enumerate(seq):
        owner = ctx.signed(name)
        sites.signed(ctx, owner)
        for base in ctx.lens.classes[name].bases:
            if isinstance(base, ast.Name) and base.id == "object":
                continue
            target = names.resolve(ctx, owner.module_qualname, base, watch)
            require(target in seq[i + 1 :])
    return seq


def _alias(ctx, owner, label, target, watch):
    """A plain, earlier method copied once by the same class suite."""
    name = target.qualname.rpartition(".")[2]
    alias = ctx.single(owner, label)
    require(isinstance(alias, ir.IRCopyVar) and alias.source == name and not alias.may_read_unbound)
    definition = ctx.single(owner, name)
    sites.before(ctx, owner, definition, alias)
    nodes = [
        n
        for n in ctx.lens.classes[owner.qualname].body
        if isinstance(n, ast.Assign)
        and len(n.targets) == 1
        and isinstance(n.targets[0], ast.Name)
        and n.targets[0].id == label
    ]
    require(len(nodes) == 1 and isinstance(nodes[0].value, ast.Name))
    require(nodes[0].value.id == name and _span(nodes[0].value) == _span(alias))
    expected = ids.AtomDescriptor(ids.AtomKind.FUNCTION, target.qualname)
    for raw in (name, label):
        ident = sites.atom(ctx, sites.variable(ctx, owner, raw), watch)
        require(ctx.slots.get_atom(ident) == expected)


def method(ctx, order, label, watch, *, after=None):
    """Resolve the first write in the selected suffix. Never skip a non-method."""
    from pythonstan.tcb_core.gates import interference_v31 as checks

    require(order and (after is None or after in order))
    require(label == "__init__" or not label.startswith("__"))
    checks.member(ctx, order, label, watch)
    seq = order if after is None else order[order.index(after) + 1 :]
    index = ctx.s._descriptors
    owner = next((c for c in seq if label in index.writes.get(c, ())), None)
    if owner is None:
        return None
    item = index.direct(owner, label)
    require(item and item.owner == owner and item.binding == "method")
    target = item.target
    node = sites.function(ctx, target)
    cls = ctx.signed(owner)
    require(cls and target.parent_scope_id == cls.scope_id)
    function = sites.atom(ctx, sites.variable(ctx, cls, node.name), watch)
    expected = ids.AtomDescriptor(ids.AtomKind.FUNCTION, target.qualname)
    require(ctx.slots.get_atom(function) == expected)
    if node.name != label:
        checks.member(ctx, order, node.name, watch)
        _alias(ctx, cls, label, target, watch)
    return Member(target, item.binding, False)


def _namespace(ctx, unit):
    mod = unit.module_qualname
    module, blocked = names._module(ctx, mod)
    require("builtins" not in ctx.module and "super" not in blocked)
    require("super" not in unit.local_vars | unit.free_vars | module.local_vars)
    require("super" in unit.global_vars)
    require(ctx.s._builtin_blocks.isdisjoint(((mod, "*"), (mod, "super"), ("*", "super"))))
    require(
        ctx.s._attribute_writes.isdisjoint({"__class__", "__closure__", "cell_contents", "super"})
    )
    require(not ctx.writers.get((unit.scope_id, "__class__")))
    require(not ctx.writers.get((module.scope_id, "super")))


def _builtin(ctx, unit, proxy, expr, watch):
    require(isinstance(expr.func, ast.Name) and expr.func.id == "super" and not expr.keywords)
    _namespace(ctx, unit)
    if isinstance(proxy, ops.IRSuperResolve):
        require(ctx.statement(unit, _span(expr), ops.IRSuperResolve) is proxy)
        return
    require(isinstance(proxy, ir.IRCallStmt) and proxy.func_var == "super")
    require(sites.syntax(ctx, unit, proxy) is expr)
    item = sites.constraint(ctx, unit, proxy)
    # Authenticate the constructor, never the (often heuristic) proxy value.
    ident = sites.atom(ctx, item.src_slot, watch)
    require(
        ctx.slots.get_atom(ident) == ids.AtomDescriptor(ids.AtomKind.BUILTIN_FUNC, "builtins.super")
    )
    require(sites.atom(ctx, sites.variable(ctx, unit, "super"), watch) == ident)
    sites.edge(ctx, unit, proxy, "builtins.super")


def _cell(ctx, unit, parent, proxy, first, watch):
    owner = dict(parent.cell_bindings).get("__class__")
    require(owner is not None and dict(unit.free_bindings).get("__class__") == owner)
    require("__class__" in parent.cell_vars and "__class__" in unit.free_vars)
    require(not ctx.writers.get((parent.scope_id, "__class__")))
    if isinstance(proxy, ops.IRSuperResolve):
        require(proxy.current_cls_var == "__class__" and proxy.self_or_cls_var == first)
    cell = ids.SlotDescriptor(ids.SlotKind.CELL, owner, "")
    if cell in ctx.slots._slot_map:
        value = sites.read(ctx, sites.slot(ctx, cell), watch)
        if value.v_exact or value.omega_open:
            require(len(value.v_exact) == 1 and not value.omega_open)
            require(
                ctx.slots.get_atom(next(iter(value.v_exact)))
                == ids.AtomDescriptor(ids.AtomKind.CLASS, parent.qualname)
            )
    return parent.qualname


def _explicit(ctx, unit, proxy, first, expr, watch):
    require(len(expr.args) == 2)
    source, receiver = expr.args
    require(isinstance(receiver, ast.Name) and receiver.id == first)
    require(isinstance(source, (ast.Name, ast.Attribute)))
    head = source
    while isinstance(head, ast.Attribute):
        head = head.value
    require(isinstance(head, ast.Name) and head.id in unit.global_vars)
    require(head.id not in unit.local_vars | unit.free_vars)
    if isinstance(proxy, ops.IRSuperResolve):
        require(proxy.self_or_cls_var == first)
        raw = proxy.current_cls_var
        sites.expression(ctx, unit, source, raw, proxy)
    else:
        require(proxy.pos_args[1] == (first, False) and not proxy.pos_args[0][1])
        raw = proxy.pos_args[0][0]
    start = names.resolve(ctx, unit.module_qualname, source, watch)
    cls = sites.atom(ctx, sites.variable(ctx, unit, raw), watch)
    require(ctx.slots.get_atom(cls) == ids.AtomDescriptor(ids.AtomKind.CLASS, start))
    return start


def delegate(ctx, unit, load, expr, order, first, watch):
    """Check a builtin super invocation on the very same bound receiver."""
    owner = ctx.s._scopes.get(unit.parent_scope_id)
    sites.signed(ctx, owner)
    require(owner.kind is ir.ScopeKind.CLASS and owner.qualname in order)
    proxy = ctx.single(unit, load.base_var)
    sites.before(ctx, unit, proxy, load)
    require(
        isinstance(proxy, (ir.IRCallStmt, ops.IRSuperResolve)) and proxy.target == load.base_var
    )
    require(ctx.uses[unit.scope_id, load.base_var] == [load])
    _builtin(ctx, unit, proxy, expr, watch)
    if expr.args:
        start = _explicit(ctx, unit, proxy, first, expr, watch)
    else:
        start = _cell(ctx, unit, owner, proxy, first, watch)
    return method(ctx, order, load.attr_name, watch, after=start)
