"""Consume source-backed generator expressions in positional argument expansion.

This independent demand occurs while building the argument list. It conveys
neither knowledge of the called function nor knowledge of the result of
applying that function. Leave the iterator and packed result open.
"""
from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.global_base.solver_heap_containers import _single_closed_atom
from pythonstan.tcb_core.lattice.intern_table import AtomId, SlotKind

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.constraint_builder import InclusionConstraint
    from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver


def _advance(body):
    match body.stmts:
        case [_, ops.IRUnaryOp(op=ops.UnaryOpKind.ITER_NEXT, operand_var=".0",
                               is_async_iteration=False) as advance, *_]:
            if not any(isinstance(stmt, ir.IRJumpCond) for stmt in body.stmts):
                return advance
    return None


def _frozen_layout(s, scope, owner, layout):
    """Do not read a variable's future assignments as earlier tuple members."""
    site = s._intern.get_atom(owner).alloc_stmt_id
    st = next((t for t in scope.stmts if t.stmt_id == site), None)
    if not isinstance(st, ir.IRAllocObj) or st.alloc_kind != "tuple":
        return False
    if tuple(s._variable(scope, name) for name in st.elem_vars) != layout:
        return False
    labels = set(st.elem_vars) | {st.target}
    counts = Counter(v for x in scope.stmts for v in ir.stmt_write_vars(x))
    return all(counts[v] == 1 and _local(s, scope, v) for v in labels)


def _local(s, scope, label):
    desc = s._intern.get_slot(s._variable(scope, label))
    return desc.kind is SlotKind.VAR and desc.owner_id == scope.scope_id


def _tuple_elements(s, item, atom):
    birth = s._intern.get_atom(atom).alloc_stmt_id
    origin = s._generator_empty_sources.get(birth)
    if origin is None or origin[0] != item.scope_id:
        return None
    scope = s._scopes[origin[0]]
    iterable = s._variable(scope, origin[1])
    owner = _single_closed_atom(s._slot(iterable))
    layout = s._tuple_layouts.get(owner) if owner is not None else None
    if layout is None or len(layout) > s._options.max_tuple_exact_slots:
        return None
    return (iterable, layout) if _frozen_layout(s, scope, owner, layout) else None


def _resume(s, item, source, atom):
    iterator = s._generator_expression_inputs.get(atom)
    if iterator is None:
        return
    body = s._scopes[s._generator_bodies[atom]]
    if body.scope_id in s._frames.scopes or body.parent_scope_id != item.scope_id:
        return
    advance, inputs = _advance(body), _tuple_elements(s, item, atom)
    if advance is None or inputs is None:
        return
    s._resume_generator_expression(item, source, atom, iterator)
    iterable, layout = inputs
    if not layout or body.scope_id not in s._resumed_generator_expressions:
        return
    # Keep the native iterator fallback, including Omega. Typed elements are
    # additional may-values, with the exact/heuristic split preserved.
    target = s._variable(body, advance.target)
    parameter = s._variable(body, ".0")
    for slot in layout:
        s._derive(target, s._slot(slot), source, iterator, parameter, iterable, slot)


def expand(s: IncrementalPointsToSolver, item: InclusionConstraint) -> None:
    if item.synthetic_entry or item.provenance_bit or item.scope_id in s._frames.scopes:
        return
    if (item.scope_id, item.stmt_id) not in s._explicit_calls:
        return
    for source, starred in item.pos_arg_slots:
        if starred:
            for a in s._slot(source).v_exact:
                _resume(s, item, source, AtomId(a))
