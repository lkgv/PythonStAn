"""Emit fixed and deferred inclusion constraints from actual IR operations."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from typing import TYPE_CHECKING, TypedDict, Unpack, assert_never

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.constraint_builder import _ScopeConstraints


class ConstraintKind(Enum):
    """Kinds of static inclusion and dynamically instantiated transfers."""

    BASE_FACT = "base_fact"
    COPY = "copy"
    LOAD_ATTR = "load_attr"
    STORE_ATTR = "store_attr"
    LOAD_SUBSCR = "load_subscr"
    STORE_SUBSCR = "store_subscr"
    CALL = "call"


@dataclass(frozen=True, slots=True)
class DictionaryLiteralLayout:
    """Ordered entries and key reads of a private read-only dictionary."""

    entries: tuple[tuple[ids.SlotId, ids.SlotId], ...]
    read_keys: tuple[ids.SlotId, ...]
    defer_initial_fields: bool = False


@dataclass(frozen=True, slots=True)
class InclusionConstraint:
    """A typed inclusion transfer from a source statement or external entry."""

    kind: ConstraintKind
    stmt_id: StmtId
    scope_id: ScopeId
    src_slot: ids.SlotId | None
    dst_slot: ids.SlotId | None
    base_val: ProductLatticeVal | None = None
    member_name: str | None = None
    anchor_slot: ids.SlotId | None = None
    pos_arg_slots: tuple[tuple[ids.SlotId, bool], ...] = ()
    kw_arg_slots: tuple[tuple[str | None, ids.SlotId], ...] = ()
    synthetic_entry: bool = False
    index_slot: ids.SlotId | None = None
    tuple_elements: tuple[ids.SlotId, ...] | None = None
    dictionary_layout: DictionaryLiteralLayout | None = None
    native_key_identity: bool = False
    deferred_dictionary_initializer: bool = False
    literal_typeerror_initializer: bool = False
    iterator_declarations_inert: bool = False
    source_passive_class_namespace: bool | None = None
    source_class_calls: tuple[StmtId, ...] | None = None
    generator_body: ScopeId | None = None
    provenance_bit: int = 0


_FlowStmt = (
    ir.IRReturnStmt | ir.IRYieldStmt | ir.IRCatchExc | ir.IRGoto | ir.IRRaiseStmt | ir.IRJumpCond
)


def _literal_key(stmt: ir.IRAssignConst) -> str:
    value = stmt.lit_val
    if isinstance(value, bool) or (isinstance(value, float) and value.is_integer()):
        return str(int(value))
    return repr(value)


def _constant_keys(scope: ir.IRScopeUnit) -> dict[str, str]:
    keys: dict[str, str] = {}
    written: set[str] = set()
    for stmt in scope.stmts:
        for name in ir.stmt_write_vars(stmt):
            if name not in written and isinstance(stmt, ir.IRAssignConst):
                keys[name] = _literal_key(stmt)
            else:
                keys.pop(name, None)
            written.add(name)
    return keys


def _scope_name(scope: ir.IRScopeUnit) -> str:
    if scope.kind is ir.ScopeKind.MODULE:
        return scope.module_qualname
    if scope.qualname.startswith(f"{scope.module_qualname}."):
        return scope.qualname
    return f"{scope.module_qualname}.{scope.qualname}"


class _ConstraintOptions(TypedDict, total=False):
    base_val: ProductLatticeVal
    member_name: str
    anchor_slot: ids.SlotId | None
    pos_arg_slots: tuple[tuple[ids.SlotId, bool], ...]
    kw_arg_slots: tuple[tuple[str | None, ids.SlotId], ...]
    index_slot: ids.SlotId | None
    native_key_identity: bool
    deferred_dictionary_initializer: bool
    literal_typeerror_initializer: bool
    iterator_declarations_inert: bool
    source_passive_class_namespace: bool | None
    source_class_calls: tuple[StmtId, ...] | None
    generator_body: ScopeId | None


def _emit(
    self: _ScopeConstraints, stmt_id: StmtId, kind: ConstraintKind,
    src: ids.SlotId | None, dst: ids.SlotId | None, **options: Unpack[_ConstraintOptions],
) -> None:
    self.constraints.append(InclusionConstraint(kind, stmt_id, self.scope.scope_id, src, dst, **options))


def _fact(self: _ScopeConstraints, stmt_id: StmtId, dst: ids.SlotId, value: ProductLatticeVal) -> None:
    _emit(self, stmt_id, ConstraintKind.BASE_FACT, None, dst, base_val=value)


def _atom(self: _ScopeConstraints, stmt_id: StmtId, dst: ids.SlotId, desc: ids.AtomDescriptor) -> None:
    _fact(self, stmt_id, dst, ProductLatticeVal.from_exact_atom(self.intern.intern_atom(desc)))


def _open(self: _ScopeConstraints, stmt_id: StmtId, dst: ids.SlotId) -> None:
    port = self.intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, stmt_id))
    _fact(self, stmt_id, dst, ProductLatticeVal.from_open_port(port))


def _field(self: _ScopeConstraints, atom: ids.AtomId, kind: ids.SlotKind, label: str) -> ids.SlotId:
    return self.intern.intern_slot(ids.SlotDescriptor(kind, atom, label))


def _store_field(
    self: _ScopeConstraints, site: StmtId, atom: ids.AtomId, value: ids.SlotId, key: str, *, defer: bool = False
) -> None:
    wildcard = _field(self, atom, ids.SlotKind.FIELD_ANY, "*")
    _emit(self, site, ConstraintKind.COPY, value, wildcard, deferred_dictionary_initializer=defer)
    if key != "*":
        field = _field(self, atom, ids.SlotKind.FIELD_CONST, key)
        _emit(self, site, ConstraintKind.COPY, value, field, deferred_dictionary_initializer=defer)


def _allocation_atom(self: _ScopeConstraints, stmt: ir.IRAllocObj) -> ids.AtomId:
    label = f"{_scope_name(self.scope)}:{stmt.stmt_id}"
    cls = f"builtins.{stmt.alloc_kind}"
    return self.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, label, stmt.stmt_id, cls))


def _allocate(self: _ScopeConstraints, stmt: ir.IRAllocObj) -> None:
    atom = _allocation_atom(self, stmt)
    allocation_index = len(self.constraints)
    _fact(self, stmt.stmt_id, self._var(stmt.target), ProductLatticeVal.from_exact_atom(atom))
    if stmt.alloc_kind == "tuple":
        elements = self._tuple_elements(stmt, atom)
        self.constraints[allocation_index] = replace(self.constraints[allocation_index], tuple_elements=elements)
        return
    read_keys = _private_dictionary_reads(self, stmt) if stmt.alloc_kind == "dict" else None
    defer_fields = read_keys is not None and bool(self.evidence.native_keys)
    entries = []
    for position, element in enumerate(stmt.elem_vars):
        value = self._read(stmt.stmt_id, element)
        _store_field(self, stmt.stmt_id, atom, value, _initial_key(self, stmt, position), defer=defer_fields)
        if read_keys is not None:
            entries.append((self._read(stmt.stmt_id, stmt.key_vars[position]), value))
    if read_keys is not None:
        layout = DictionaryLiteralLayout(tuple(entries), read_keys, defer_fields)
        self.constraints[allocation_index] = replace(self.constraints[allocation_index], dictionary_layout=layout)


def _private_dictionary_reads(self: _ScopeConstraints, allocation: ir.IRAllocObj) -> tuple[ids.SlotId, ...] | None:
    if (
        self.scope.kind is not ir.ScopeKind.FUNCTION
        or not self.evidence.builtin_object
        or len(allocation.key_vars) != len(allocation.elem_vars)
    ):
        return None
    passive = ir.IRAssignConst | ir.IRCopyVar | ir.IRLoadSubscr | ir.IRReturnStmt
    if any(stmt is not allocation and not isinstance(stmt, passive) for stmt in self.scope.stmts):
        return None
    aliases = _private_dictionary_aliases(self, allocation)
    return None if aliases is None else _dictionary_read_keys(self, aliases)


def _dictionary_read_keys(self: _ScopeConstraints, aliases: set[str]) -> tuple[ids.SlotId, ...] | None:
    reads = []
    for stmt in self.scope.stmts:
        if isinstance(stmt, ir.IRLoadSubscr):
            if stmt.base_var not in aliases or stmt.index_var in aliases:
                return None
            reads.append(stmt)
        elif isinstance(stmt, ir.IRReturnStmt) and stmt.value_var in aliases:
            return None
    return tuple(self._var(stmt.index_var) for stmt in reads) if reads else None


def _private_dictionary_aliases(self: _ScopeConstraints, allocation: ir.IRAllocObj) -> set[str] | None:
    aliases = {allocation.target}
    for stmt in self.scope.stmts:
        if isinstance(stmt, ir.IRCopyVar) and stmt.source in aliases:
            if stmt.may_read_unbound:
                return None
            aliases.add(stmt.target)
    exposed = (
        *self.params, *self.cells, *self.scope.global_vars,
        *self.scope.cell_vars, *self.scope.free_vars, *allocation.key_vars, *allocation.elem_vars,
    )
    if not aliases.isdisjoint(exposed):
        return None
    writes = (name for stmt in self.scope.stmts for name in ir.stmt_write_vars(stmt))
    return aliases if sum(name in aliases for name in writes) == len(aliases) else None


def _initial_key(self: _ScopeConstraints, stmt: ir.IRAllocObj, index: int) -> str:
    if stmt.alloc_kind == "list":
        return str(index)
    if stmt.alloc_kind == "dict" and index < len(stmt.key_vars):
        return self.keys.get(stmt.key_vars[index], "*")
    return "*"


def _anchor(self: _ScopeConstraints, stmt_id: StmtId, target: str) -> ids.SlotId:
    anchor = self.intern.intern_slot(ids.make_anchor_slot_desc(stmt_id))
    _emit(self, stmt_id, ConstraintKind.COPY, anchor, self._var(target))
    return anchor


def _emit_wraps_call(self: _ScopeConstraints, stmt: ir.IRCallStmt) -> bool:
    plan = self.dec_plan
    if stmt.stmt_id in plan.wraps_factory_sites:
        callee = self._read(stmt.stmt_id, stmt.func_var)
        _emit(self, stmt.stmt_id, ConstraintKind.COPY, callee, self.intern.intern_slot(ids.make_call_target_slot_desc(stmt.stmt_id)))
        for name, _ in stmt.pos_args:
            self._read(stmt.stmt_id, name)
        for _, name in stmt.kw_args:
            self._read(stmt.stmt_id, name)
        if stmt.target is not None:
            anchor = _anchor(self, stmt.stmt_id, stmt.target)
            _atom(self, stmt.stmt_id, anchor, ids.AtomDescriptor(ids.AtomKind.BUILTIN_FUNC, "functools.wraps"))
        return True
    w_arg = plan.wraps_apply_sites.get(stmt.stmt_id)
    if w_arg is None:
        return False
    callee = self._read(stmt.stmt_id, stmt.func_var)
    _emit(self, stmt.stmt_id, ConstraintKind.COPY, callee, self.intern.intern_slot(ids.make_call_target_slot_desc(stmt.stmt_id)))
    chain_rw = plan.dec_call_slots.get(stmt.stmt_id)
    src = self._var(chain_rw[0]) if chain_rw is not None else self._read(stmt.stmt_id, w_arg)
    dst_name = (chain_rw[1] or stmt.target) if chain_rw is not None else stmt.target
    if dst_name is not None:
        anchor = _anchor(self, stmt.stmt_id, dst_name)
        _emit(self, stmt.stmt_id, ConstraintKind.COPY, src, anchor)
    return True


def _call(self: _ScopeConstraints, stmt: ir.IRCallStmt) -> None:
    if _emit_wraps_call(self, stmt):
        return
    callee = self._read(stmt.stmt_id, stmt.func_var)
    literal_typeerror = stmt.stmt_id in self.evidence.literal_typeerrors
    if literal_typeerror:
        _atom(self, stmt.stmt_id, callee, ids.AtomDescriptor(ids.AtomKind.CLASS, "builtins.TypeError"))
    target_anchor = self.intern.intern_slot(ids.make_call_target_slot_desc(stmt.stmt_id))
    _emit(self, stmt.stmt_id, ConstraintKind.COPY, callee, target_anchor)
    chain_rw = self.dec_plan.dec_call_slots.get(stmt.stmt_id)
    dst_var = (chain_rw[1] or stmt.target) if chain_rw is not None else stmt.target
    anchor = _anchor(self, stmt.stmt_id, dst_var) if dst_var is not None else None
    pos = (
        ((self._var(chain_rw[0]), False),)
        if chain_rw is not None
        else tuple((self._read(stmt.stmt_id, name), star) for name, star in stmt.pos_args)
    )
    kw = tuple((label, self._read(stmt.stmt_id, name)) for label, name in stmt.kw_args)
    _emit(
        self, stmt.stmt_id, ConstraintKind.CALL, callee, anchor, anchor_slot=anchor,
        pos_arg_slots=pos, kw_arg_slots=kw, literal_typeerror_initializer=literal_typeerror,
        iterator_declarations_inert=self.evidence.inert_iterators, generator_body=stmt.generator_body,
    )


def _result_slot(self: _ScopeConstraints, channel: str) -> ids.SlotId:
    return self.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.RET, self.scope.scope_id, channel))


def _operation(self: _ScopeConstraints, stmt: ops.IROpStmt) -> None:
    match stmt:
        case ops.IRWithEnter() | ops.IRWithExit():
            return _context_call(self, stmt)
        case ops.IRUnaryOp(op=ops.UnaryOpKind.ITER_INIT | ops.UnaryOpKind.ITER_NEXT):
            return _iteration_call(self, stmt)
        case ops.IRBinOp(op=ops.BinOpKind.IS | ops.BinOpKind.IS_NOT):
            return _boolean_result(self, stmt.stmt_id, stmt.target)
        case ops.IRBinOp(op=ops.BinOpKind.IN | ops.BinOpKind.NOT_IN):
            _boolean_result(self, stmt.stmt_id, stmt.target)
            callee = _protocol_target(self, stmt.stmt_id, stmt.right_var, "__contains__")
            args = ((self._read(stmt.stmt_id, stmt.left_var), False),)
            _emit(self, stmt.stmt_id, ConstraintKind.CALL, callee, None,
                  member_name="__contains__", pos_arg_slots=args)
            return
        case ops.IRUnaryOp(op=ops.UnaryOpKind.NOT | ops.UnaryOpKind.TRUTH):
            _boolean_result(self, stmt.stmt_id, stmt.target)
            return _implicit_effect(self, stmt)
        case (
            ops.IRBinOp() | ops.IRUnaryOp() | ops.IRAugAssign()
            | ops.IRUnpackSeq() | ops.IRSuperResolve() | ops.IRYieldFromStmt()
        ):
            for name in ir.stmt_write_vars(stmt):
                _open(self, stmt.stmt_id, self._var(name))
            if isinstance(stmt, ops.IRYieldFromStmt) and not stmt.is_await:
                _open(self, stmt.stmt_id, _result_slot(self, "yield"))
            return _implicit_effect(self, stmt)
    assert_never(stmt)


def _protocol_target(self: _ScopeConstraints, site: StmtId, receiver: str, hook: str) -> ids.SlotId:
    source = self._read(site, receiver)
    callee = self.intern.intern_slot(ids.make_call_target_slot_desc(site))
    _emit(self, site, ConstraintKind.LOAD_ATTR, source, callee, member_name=hook)
    _open(self, site, callee)
    return callee


def _iteration_call(self: _ScopeConstraints, stmt: ops.IRUnaryOp) -> None:
    site = stmt.stmt_id
    phase = "iter" if stmt.op is ops.UnaryOpKind.ITER_INIT else "next"
    prefix = "a" if stmt.is_async_iteration else ""
    hook = f"__{prefix}{phase}__"
    callee = _protocol_target(self, site, stmt.operand_var, hook)
    _open(self, site, self._var(stmt.target))
    target = _anchor(self, site, stmt.target)
    _emit(self, site, ConstraintKind.CALL, callee, target, anchor_slot=target, member_name=hook)


def _context_call(self: _ScopeConstraints, stmt: ops.IRWithEnter | ops.IRWithExit) -> None:
    site = stmt.stmt_id
    entering = isinstance(stmt, ops.IRWithEnter)
    prefix, phase = ("a" if stmt.is_async else ""), ("enter" if entering else "exit")
    hook = f"__{prefix}{phase}__"
    callee = _protocol_target(self, site, stmt.ctx_var, hook)
    anchor = None
    if isinstance(stmt, ops.IRWithEnter) and stmt.as_target is not None:
        _open(self, site, self._var(stmt.as_target))
        if not stmt.is_async:
            anchor = _anchor(self, site, stmt.as_target)
        else:
            _emit(
                self, site, ConstraintKind.LOAD_ATTR,
                self._read(site, stmt.ctx_var), self._var(stmt.as_target), member_name="$acm_yield",
            )
    args = _context_exit_args(self, stmt) if isinstance(stmt, ops.IRWithExit) else ()
    _emit(self, site, ConstraintKind.CALL, callee, anchor, anchor_slot=anchor, member_name=hook, pos_arg_slots=args)


def _context_exit_args(self: _ScopeConstraints, stmt: ops.IRWithExit) -> tuple[tuple[ids.SlotId, bool], ...]:
    site = stmt.stmt_id
    metadata = self._var(f"@with:{site}:metadata")
    if stmt.exc_var is None:
        _fact(self, site, metadata, ProductLatticeVal.from_exact_atom(ids.NONE_ATOM_ID))
        return ((metadata, False),) * 3
    _open(self, site, metadata)
    return (metadata, False), (self._read(site, stmt.exc_var), False), (metadata, False)


def _boolean_result(self: _ScopeConstraints, site: StmtId, target: str) -> None:
    for value in (False, True):
        _atom(self, site, self._var(target), ids.AtomDescriptor(ids.AtomKind.CONST_BOOL, repr(value), const_val=value))


def _implicit_effect(self: _ScopeConstraints, stmt: ops.IROpStmt) -> None:
    callee = self.intern.intern_slot(ids.make_call_target_slot_desc(stmt.stmt_id))
    _open(self, stmt.stmt_id, callee)
    args = tuple((self._read(stmt.stmt_id, name), False) for name in ops.ops_read_vars(stmt))
    _emit(self, stmt.stmt_id, ConstraintKind.CALL, callee, None, pos_arg_slots=args)
