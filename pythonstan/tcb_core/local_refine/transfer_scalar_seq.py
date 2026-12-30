"""Execute local scalar, sequence, and unpacking transfers."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from functools import partial
from typing import (
    TYPE_CHECKING,
    TypeAlias,
)

from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import (
    ir_nodes as ir,
    ir_ops as ops,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.product_lattice import (
    ProductLatticeVal as _Val,
)
from pythonstan.tcb_core.local_refine import (
    local_state as ls,
)
from pythonstan.tcb_core.local_refine.domains import (
    ScalarInstruction,
    scalar_operand,
    transfer_scalar_instruction,
    tuple_seq_domain as sequence,
)
from pythonstan.tcb_core.local_refine.domains.scalar_domains import (
    ScalarFactBundle,
)
from pythonstan.tcb_core.local_refine.transfer_async_gen import _Raised, _Raises
from pythonstan.tcb_core.options import (
    ContainerDomainLevel,
)

if TYPE_CHECKING:
    from pythonstan.tcb_core.local_refine.transfer_engine import (
        _Transfer,
    )


_State: TypeAlias = ls.LocalExecState
_Scope: TypeAlias = ir.IRScopeUnit
_Stmt: TypeAlias = ir.IRStmt


_BOOLEAN_VALUE = _Val(v_exact=bitset_from_ints((ids.TRUE_ATOM_ID, ids.FALSE_ATOM_ID)))


def _has_unpack_support(shape: sequence.TupleDisjVal | None) -> bool:
    if shape is None or (not shape.exact_alts and shape.summary is None):
        return False
    bottom = _Val.bottom()
    if any(bottom in row.elems for row in shape.exact_alts):
        return False
    summary = shape.summary
    return summary is None or (
        bottom not in summary.prefix and (summary.max_tail == 0 or summary.rest != bottom)
    )


def _find_list_alloc_target(scope: _Scope, alloc_sid: cfg.StmtId | None) -> str | None:
    if alloc_sid is None:
        return None
    for s in scope.stmts:
        if s.stmt_id == alloc_sid and isinstance(s, ir.IRAllocObj) and s.alloc_kind == "list":
            return s.target
    return None


def _propagate_copy_aliases(scope: _Scope, root_var: str) -> set[str]:
    aliases = {root_var}
    changed = True
    while changed:
        changed = False
        for s in scope.stmts:
            if isinstance(s, ir.IRCopyVar) and s.source in aliases and s.target not in aliases:
                aliases.add(s.target)
                changed = True
    return aliases


def _list_alias_closure(scope: _Scope, alloc_sid: cfg.StmtId | None) -> set[str] | None:
    target = _find_list_alloc_target(scope, alloc_sid)
    if target is None:
        return None
    aliases = _propagate_copy_aliases(scope, target)
    pure_locals = scope.local_vars - (scope.global_vars | scope.cell_vars | scope.free_vars)
    if not aliases.issubset(pure_locals):
        return None
    for v in aliases:
        if sum(v in ir.stmt_write_vars(s) for s in scope.stmts) != 1:
            return None
    return aliases


def _is_readonly_list_use(stmt: _Stmt, aliases: set[str]) -> bool:
    if isinstance(stmt, ir.IRCopyVar):
        return stmt.source in aliases and stmt.target in aliases
    if isinstance(stmt, ir.IRLoadSubscr):
        return stmt.base_var in aliases and stmt.index_var not in aliases
    if isinstance(stmt, ops.IRUnaryOp):
        return stmt.op is ops.UnaryOpKind.ITER_INIT and not stmt.is_async_iteration and stmt.operand_var in aliases
    return False


def _is_unmutated_scope_list(scope: _Scope, operand_var: str, alloc_sid: cfg.StmtId | None) -> bool:
    aliases = _list_alias_closure(scope, alloc_sid)
    if aliases is None or operand_var not in aliases:
        return False
    return all(
        not (set(ir.stmt_read_vars(s)) & aliases) or _is_readonly_list_use(s, aliases)
        for s in scope.stmts
    )


def _iter_init_unmutated_list(
    machine: _Transfer, state: _State, scope: _Scope, stmt: ops.IRUnaryOp
) -> tuple[_State, _Raises] | None:
    operand = machine.read(state, scope, stmt.operand_var, stmt.stmt_id)
    owner = machine._closed_sequence_owner(operand, "builtins.list")
    shape = machine._list_shape(state, owner) if owner is not None else None
    if owner is None or shape is None:
        return None
    if not _is_unmutated_scope_list(scope, stmt.operand_var, machine.intern.get_atom(owner).alloc_stmt_id):
        return None
    tup_atom = machine._instance_atom("builtins.tuple", stmt.stmt_id)
    snap = ls.record_allocation(replace(state, tuple_map=state.tuple_map.put(tup_atom, shape)), tup_atom)
    tmp = machine.write(snap, scope, stmt.operand_var, _Val.from_exact_atom(tup_atom))
    out, raised = machine._iteration_transfer(tmp, scope, stmt)
    if stmt.target == stmt.operand_var:
        return out, raised
    key = (scope.scope_id, stmt.operand_var)
    orig_val, orig_sc = state.env_map.get(key), state.scalar_map.get(key)
    env = out.env_map.remove(key) if orig_val is None else out.env_map.put(key, orig_val)
    scalars = out.scalar_map.remove(key) if orig_sc is None else out.scalar_map.put(key, orig_sc)
    return replace(out, env_map=env, scalar_map=scalars), raised


def _exec_iteration_op(
    machine: _Transfer, state: _State, scope: _Scope, stmt: ops.IRUnaryOp
) -> tuple[_State, _Raises]:
    if stmt.op is ops.UnaryOpKind.ITER_INIT and not stmt.is_async_iteration:
        if (list_it := _iter_init_unmutated_list(machine, state, scope, stmt)) is not None:
            return list_it
    return machine._iteration_transfer(state, scope, stmt)


def exec_scalar_transfer(
    machine: _Transfer, state: _State, scope: _Scope, stmt: ScalarInstruction
) -> tuple[_State, _Raises]:
    if isinstance(stmt, ops.IRUnaryOp) and stmt.op in (
        ops.UnaryOpKind.ITER_INIT,
        ops.UnaryOpKind.ITER_NEXT,
    ):
        return _exec_iteration_op(machine, state, scope, stmt)
    read = partial(machine.read, state, scope, site=stmt.stmt_id)
    if isinstance(stmt, ops.IRBinOp) and stmt.stmt_id in machine.signed_comparisons:
        pair = (read(stmt.left_var), read(stmt.right_var))
        if all(map(machine._plain_integer, pair)) or all(_plain_string(machine, v) for v in pair):
            return machine.write(state, scope, stmt.target, _BOOLEAN_VALUE), False
        affected = machine._unknown_protocol_effects(state, scope, stmt.stmt_id)
        return machine._open_effect(affected, scope, stmt)
    if (expanded := machine._sequence_arithmetic(state, scope, stmt)) is not None:
        return expanded
    result = transfer_scalar_instruction(stmt, read, machine.intern, machine.norm, machine.options)
    if result is None:
        return machine._open_effect(state, scope, stmt)
    value = None if result.normal == _Val.bottom() else result.normal
    return machine._bind_outcome(state, scope, stmt, value, result.errors)


def _plain_string(machine: _Transfer, value: _Val) -> bool:
    return (
        value.is_closed_exact()
        and bool(value.v_exact)
        and all(
            machine.intern.get_atom(ids.AtomId(a)).kind
            in (ids.AtomKind.CONST_STR, ids.AtomKind.STR_TOP)
            for a in value.v_exact
        )
    )


def exec_plain_integer(machine: _Transfer, value: _Val) -> bool:
    facts = scalar_operand(value, machine.intern, machine.options)
    return (
        facts is not None
        and not facts.int_val.is_bot
        and facts == ScalarFactBundle(int_val=facts.int_val)
    )


def exec_allocate_sequence(
    machine: _Transfer, state: _State, scope: _Scope, stmt: ir.IRAllocObj
) -> tuple[_State, _Raises]:
    read = partial(machine.read, state, scope, site=stmt.stmt_id)
    elems = tuple(map(read, stmt.elem_vars))
    if stmt.alloc_kind == "list" and not all(map(machine._literal_support, elems)):
        return machine._open_effect(state, scope, stmt)
    if stmt.key_vars or any(
        not machine._tuple_input_has_support(scope, name, value)
        for name, value in zip(stmt.elem_vars, elems, strict=True)
    ):
        return machine._open_effect(state, scope, stmt)
    shape = partial(sequence.TupleDisjVal.from_elems, elems, machine.options, machine.norm)
    return machine._bind_sequence(state, scope, stmt, shape, f"builtins.{stmt.alloc_kind}"), False


def exec_tuple_input_has_support(machine: _Transfer, scope: _Scope, name: str, value: _Val) -> bool:
    if value.is_closed_exact():
        return not value.v_exact.is_empty()
    return (
        (scope.scope_id, name) in machine.entry_parameters
        and not value.omega_open.is_empty()
        and all(
            machine.intern.get_port(ids.PortId(port)).kind is not ids.OpenPortKind.UNBOUND_LOCAL
            for port in value.omega_open
        )
    )


def exec_bind_sequence(
    machine: _Transfer,
    state: _State,
    scope: _Scope,
    stmt: ir.IRAllocObj | ops.IRBinOp | ops.IRAugAssign,
    build: Callable[[], sequence.TupleDisjVal],
    kind: str,
) -> _State:
    atom = machine._instance_atom(kind, stmt.stmt_id)
    previous = state.tuple_map.get(atom)
    new = state.alloc_counts.get(atom, ls.AllocCount.ZERO) is ls.AllocCount.ZERO
    if new or previous is not None:
        shape = build()
        if previous is not None:
            shape = previous.join(shape, machine.options, machine.norm)
        state = replace(state, tuple_map=state.tuple_map.put(atom, shape))
    state = ls.record_allocation(state, atom)
    return machine.write(state, scope, stmt.target, _Val.from_exact_atom(atom))


def exec_sequence_arithmetic(
    machine: _Transfer, state: _State, scope: _Scope, stmt: ScalarInstruction
) -> tuple[_State, _Raises] | None:
    if (extended := machine._list_inplace_add(state, scope, stmt)) is not None:
        return extended
    if (
        not state.tuple_map
        or machine.options.container_domain_level is ContainerDomainLevel.HEAP_SLOTS_ONLY
        or isinstance(stmt, ops.IRUnaryOp)
        or stmt.op is not ops.BinOpKind.ADD
    ):
        return None
    names = (
        (stmt.left_var, stmt.right_var)
        if isinstance(stmt, ops.IRBinOp)
        else (stmt.base_var, stmt.rhs_var)
    )
    left, right = (machine._nonempty_tuple_operand(state, scope, name) for name in names)
    if left is None or right is None:
        return None
    shape = partial(sequence.concat_tuples, left, right, machine.options, machine.norm)
    return machine._bind_sequence(state, scope, stmt, shape, "builtins.tuple"), False


def exec_nonempty_tuple_operand(
    machine: _Transfer, state: _State, scope: _Scope, name: str
) -> sequence.TupleDisjVal | None:
    local = state.env_map.get((scope.scope_id, name))
    if local is None or (shape := machine._tuple_shape(state, local)) is None:
        return None
    if any(not alternative.elems for alternative in shape.exact_alts):
        return None
    summary = shape.summary
    if summary is None:
        return shape if shape.exact_alts else None
    return shape if summary.prefix or summary.min_tail else None


def exec_tuple_shape(
    machine: _Transfer, state: _State, receiver: _Val
) -> sequence.TupleDisjVal | None:
    if any(
        machine._native_sequence_atom(ids.AtomId(atom), "builtins.list")
        for atom in receiver.v_exact
    ):
        return None
    return sequence.tracked_tuple_shape(state.tuple_map, receiver, machine.options, machine.norm)


def exec_native_sequence_atom(machine: _Transfer, owner: ids.AtomId, kind: str) -> bool:
    atom = machine.intern.get_atom(owner)
    return (
        atom.kind is ids.AtomKind.INSTANCE
        and atom.qualname == atom.class_qualname == kind
        and atom.alloc_stmt_id is not None
    )


def exec_list_shape(
    machine: _Transfer, state: _State, owner: ids.AtomId
) -> sequence.TupleDisjVal | None:
    zero = machine._literal(0)
    receiver = _Val.from_exact_atom(owner)
    if ls.can_strong_update(state, receiver, None, zero, False, machine.intern) is None:
        return None
    shape = state.tuple_map.get(owner)
    return shape if _has_unpack_support(shape) else None


def exec_closed_sequence_owner(
    machine: _Transfer, value: _Val | None, kind: str
) -> ids.AtomId | None:
    if value is None:
        return None
    owner = ls._unique_exact(value)
    return owner if owner is not None and machine._native_sequence_atom(owner, kind) else None


def exec_list_inplace_add(
    machine: _Transfer, state: _State, scope: _Scope, stmt: ScalarInstruction
) -> tuple[_State, _Raises] | None:
    if not isinstance(stmt, ops.IRAugAssign) or stmt.op is not ops.BinOpKind.ADD:
        return None
    left = state.env_map.get((scope.scope_id, stmt.base_var))
    owner = machine._closed_sequence_owner(left, "builtins.list")
    if left is None or owner is None:
        return None
    if (extended := machine._extend_list(state, scope, stmt, owner)) is not None:
        return machine.write(extended, scope, stmt.target, left), False
    unknown = machine.opened(stmt.stmt_id, ids.OpenPortKind.EXTERNAL_MUT)
    affected, _ = machine.store(state, left, None, None, unknown, stmt.stmt_id)
    return machine._open_effect(affected, scope, stmt)


def exec_extend_list(
    machine: _Transfer, state: _State, scope: _Scope, stmt: ops.IRAugAssign, owner: ids.AtomId
) -> _State | None:
    if machine.options.container_domain_level is ContainerDomainLevel.HEAP_SLOTS_ONLY:
        return None
    right = state.env_map.get((scope.scope_id, stmt.rhs_var))
    operand = machine._closed_sequence_owner(right, "builtins.tuple")
    if operand is None:
        return None
    before, added = machine._list_shape(state, owner), state.tuple_map.get(operand)
    if before is None or not _has_unpack_support(added):
        return None
    assert added is not None
    return machine._extend_list_shape(state, owner, stmt.stmt_id, before, added)


def exec_extend_list_shape(
    machine: _Transfer,
    state: _State,
    owner: ids.AtomId,
    site: cfg.StmtId,
    before: sequence.TupleDisjVal,
    added: sequence.TupleDisjVal,
) -> _State:
    shape = sequence.concat_tuples(before, added, machine.options, machine.norm)
    state = machine._record_list_extension(state, owner, site, before, added)
    return replace(state, tuple_map=state.tuple_map.put(owner, shape))


def exec_unpacked_state(
    machine: _Transfer,
    state: _State,
    scope: _Scope,
    stmt: ops.IRUnpackSeq,
    row: sequence.UnpackedSequence,
) -> _State:
    before = zip(stmt.before_targets, row.before, strict=True)
    after = zip(stmt.after_targets, row.after, strict=True)
    for name, value in before:
        state = machine.write(state, scope, name, value)
    if stmt.star_target is not None:
        kind = "builtins.list"
        label = f"{kind}@unpack:{stmt.stmt_id}"
        atom = machine._instance_atom(kind, stmt.stmt_id, label)
        state = machine.write(
            ls.record_allocation(state, atom),
            scope,
            stmt.star_target,
            _Val.from_exact_atom(atom),
        )
    for name, value in after:
        state = machine.write(state, scope, name, value)
    return state


def exec_unpack(
    machine: _Transfer, state: _State, scope: _Scope, stmt: ops.IRUnpackSeq
) -> tuple[_State, _Raises]:
    receiver = machine.read(state, scope, stmt.source_var, stmt.stmt_id)
    if any(
        not _has_unpack_support(state.tuple_map.get(ids.AtomId(atom))) for atom in receiver.v_exact
    ):
        return machine._open_effect(state, scope, stmt)
    shape = machine._tuple_shape(state, receiver)
    if shape is None:
        return machine._open_effect(state, scope, stmt)
    result = sequence.eval_unpack_sequence(shape, stmt, machine.options, machine.norm)
    normal: _State | None = None
    for row in result.normal:
        updated = machine._unpacked_state(state, scope, stmt, row)
        normal = ls.join_local_states(normal, updated, machine.norm, opts=machine.options)
    errors = frozenset(error.__name__ for error in result.errors)
    effect = _Raised(machine._error_value(errors, stmt.stmt_id), normal is not None)
    return normal or state, effect if errors else False
