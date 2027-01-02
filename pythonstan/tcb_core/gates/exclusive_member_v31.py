"""Closed lookup obligations shared by class envelopes and fresh reads.

A complete, signed MRO is mandatory. This module never uses the positive-only
leaf fallback. Every instance is already present at its native allocation site.
"""
from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import property_integrity_v31 as integrity
from pythonstan.tcb_core.gates import property_method_v31 as methods, property_order_v31 as mro
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.recent_object_v31 import require
from pythonstan.tcb_core.gates.value_origins_v31 import _ordinary_init
from pythonstan.tcb_core.lattice import intern_table as ids


def hierarchy(ctx, name, watch, module=None):
    seq = mro.order(ctx, name, watch)
    require(seq and seq[0] == name)
    for q in seq:
        unit = ctx.signed(q)
        require(unit and unit.scope_id in ctx.class_nodes)
        require(not unit.local_vars.intersection({"__setattr__", "__del__", "__get__", "__set_name__"}))
        require(not ctx.lens.classes[q].decorator_list)
    integrity.validate(ctx, seq, name.rsplit(".", 1)[-1], watch, module=module)
    methods._unchanged(ctx, seq, "__init__", watch)
    return seq


def declaration(ctx, seq, label, watch):
    member = methods.resolve(ctx, seq, label, watch)
    require(member is not None and member.owner in seq)
    cls = ctx.signed(member.owner)
    st = ctx.single(cls, label)
    require(isinstance(st, ir.IRFuncDef) and st.child_scope_id == member.target.scope_id)
    unit = ctx.signed(member.target.qualname)
    require(unit is member.target and unit.scope_id not in ctx.s._suspending)
    node = ctx.lens.defs[unit.qualname].node
    require(isinstance(node, ast.FunctionDef) and not node.decorator_list)
    return unit, node


def allocation(ctx, st, name, watch, *, initialize=False):
    seq = hierarchy(ctx, name, watch, ctx.by_stmt[st.stmt_id][0].module_qualname)
    mro.concrete(ctx, seq)
    if not initialize:
        require(all(_ordinary_init(ctx, ctx.signed(cls)) for cls in seq))
    if any("__init__" in ctx.signed(cls).local_vars for cls in seq):
        unit, _ = declaration(ctx, seq, "__init__", watch)
        require(compatible(unit.param_sig, st, True))
    else:
        require(not st.pos_args and not st.kw_args)
    slot = ctx.anchor(st)
    require(slot is not None)
    facts = ctx.read(slot, watch)
    require(len(facts.v_exact) == 1 and not facts.v_heur)
    atom = ids.AtomId(next(iter(facts.v_exact)))
    desc = ctx.slots.get_atom(atom)
    require(desc.kind is ids.AtomKind.INSTANCE and desc.class_qualname == name)
    require(desc.alloc_stmt_id == st.stmt_id)
    return atom, seq


def constructor(ctx, st, watch, *, initialize=False):
    target = ctx.callee(st, watch)
    require(target and target.kind is ids.AtomKind.CLASS)
    return allocation(ctx, st, target.qualname, watch, initialize=initialize)


def field(ctx, seq, label, watch):
    """An initialized field must not be a descriptor anywhere on the path."""
    require(all(label not in ctx.signed(q).local_vars for q in seq))
    integrity.validate(ctx, seq, label, watch, field=True)
