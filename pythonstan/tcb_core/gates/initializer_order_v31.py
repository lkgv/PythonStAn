"""Nominal constructor layout for ordinary built-in exception ancestry.

Only the CPython normal-call implication is used. With the standard metaclass,
a fresh result of BaseException.__new__ has the actual subclass as its type.
The built-in ancestry is signed by unshadowed syntax rather than allocating
a heap or base atom. Never install these virtual parents in the solver.
"""

from __future__ import annotations

import ast
from types import MappingProxyType

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    demand_names_v31 as names,
    demand_sites_v31 as sites,
    property_families_v31 as families,
    property_integrity_v31 as integrity,
    property_order_v31 as mro,
    property_setter_v31 as setter,
)
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import require
from pythonstan.tcb_core.global_base.oop_mro_processor import compute_c3_mro
from pythonstan.tcb_core.lattice import intern_table as ids

# Single inheritance only. Exclude OSError, container mixins and any native
# allocator that may return a different identity or inspect argument values.
PARENTS = MappingProxyType(
    {
        "BaseException": "object",
        "Exception": "BaseException",
        "ValueError": "Exception",
        "TypeError": "Exception",
        "AssertionError": "Exception",
        "LookupError": "Exception",
        "KeyError": "LookupError",
        "IndexError": "LookupError",
        "RuntimeError": "Exception",
        "NotImplementedError": "RuntimeError",
    }
)
_LAYOUT_HOOKS = frozenset(
    {
        "__new__",
        "__getattribute__",
        "__getattr__",
        "__setattr__",
        "__init_subclass__",
        "__class_getitem__",
        "__mro_entries__",
        "__set_name__",
        "__classcell__",
        "__del__",
    }
)


def _builtin(ctx, mod, cls, expr, var, declaration, watch):
    label = expr.id
    require(label in PARENTS and "builtins" not in ctx.module)
    _, blocked = names._module(ctx, mod.qualname)
    require(label not in blocked and label not in mod.local_vars)
    require(not ctx.writers.get((mod.scope_id, label)))
    require(label not in ctx.s._attribute_writes and "__builtins__" not in ctx.s._attribute_writes)
    step = ctx.single(mod, var)
    require(isinstance(step, ir.IRCopyVar) and step.source == label and not step.may_read_unbound)
    require(_span(expr) == _span(step) and step.stmt_id < declaration.stmt_id)
    require(ctx.statement(mod, _span(expr), ir.IRCopyVar) is step)
    for raw in (label, var):
        slot = families.existing_slot(ctx, mod, raw)
        v = ctx.read(slot, watch)
        require(v.is_closed_exact() and not v.v_exact)
    require(mro._slot(ctx, cls, 0, watch, signed=True) is None)
    require(all(v.is_closed_exact() for v in watch.values()))


def layout(ctx, name, watch):
    """Verify the complete linear chain including unmaterialized standard parents."""
    chain = []
    pos = {}
    graph = {}
    current = name
    while True:
        require(len(chain) < 32 and current not in pos and current in ctx.lens.classes)
        uid = mro._class(ctx, current)
        mod, node = mro._binding(ctx, uid, watch)
        owner = ctx.signed(current)
        sites.signed(ctx, owner)
        sites.signed(ctx, mod)
        require(len(node.bases) == 1 and not node.decorator_list and not node.keywords)
        require(not (_LAYOUT_HOOKS & owner.local_vars))
        _, op = ctx.class_nodes[owner.scope_id]
        require(len(op.base_vars) == 1 and not op.is_dataclass and not op.is_enum)
        expr = node.bases[0]
        require(isinstance(expr, (ast.Name, ast.Attribute)))
        pos[current] = uid
        chain.append(current)
        if isinstance(expr, ast.Name) and expr.id in PARENTS:
            _builtin(ctx, mod, uid, expr, op.base_vars[0], op, watch)
            leaf = expr.id
            break
        parent = names.resolve(ctx, mod.qualname, expr, watch)
        ident = mro._class(ctx, parent)
        require(mro._slot(ctx, uid, 0, watch, signed=True) == ident)
        graph[uid] = (ident,)
        current = parent
    # Local negative indices are proof nodes only. They never enter a slot.
    graph[uid] = (-1,)
    suffix = []
    while leaf != "object":
        suffix.append("builtins." + leaf)
        graph[-len(suffix)] = (-len(suffix) - 1,)
        leaf = PARENTS[leaf]
    graph[-len(suffix) - 1] = ()
    result, opened = compute_c3_mro(pos[name], graph)
    require(not opened and tuple(result) == (*pos.values(), *range(-1, -len(suffix) - 2, -1)))
    order = tuple(chain)
    mro._finish(ctx, order, watch, strict=True)
    setter.check(ctx, order, "__init__")
    integrity.validate(ctx, order, "__init__", watch, strict=True)
    return order, (*suffix, "builtins.object")


def target(ctx, name, watch):
    order, external = layout(ctx, name, watch)
    owner = next((c for c in order if "__init__" in ctx.signed(c).local_vars), None)
    require(owner)
    cls = ctx.signed(owner)
    member = ctx.s._descriptors.direct(owner, "__init__")
    require(member and member.binding == "method" and member.owner == owner)
    unit = member.target
    fn = sites.function(ctx, unit)
    require(fn.name == "__init__" and unit.parent_scope_id == cls.scope_id)
    token = sites.atom(ctx, sites.variable(ctx, cls, "__init__"), watch)
    require(ctx.slots.get_atom(token) == ids.AtomDescriptor(ids.AtomKind.FUNCTION, unit.qualname))
    return unit, (*order, *external)
