"""Immutable three-address statements consumed by the trusted analysis core."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from itertools import takewhile
from typing import Literal, TypeAlias, assert_never

from pythonstan.graph.cfg_model import (
    BlockId,
    CellId,
    ControlFlowGraph,
    LoopReplayUnavailable,
    ScopeId,
    SourceSpan as SourceSpan,
    StmtId,
)
from pythonstan.tcb_core import ir_ops as ops
from pythonstan.tcb_core.ir_ops import IROpStmt, ops_read_vars, ops_write_vars, variable_names


class ScopeKind(Enum):
    """Kind of lexical scope represented by an IR unit."""

    MODULE = "module"
    CLASS = "class"
    FUNCTION = "function"


class LiteralKind(Enum):
    """Primitive literal types supported by the core IR."""

    INT = "int"
    FLOAT = "float"
    STR = "str"
    BOOL = "bool"
    NONE = "NoneType"
    BYTES = "bytes"


@dataclass(frozen=True, slots=True)
class ParamSigSpec:
    """Signature shape with temporaries for definition-time default values."""

    posonly_params: tuple[str, ...]
    pos_or_kw_params: tuple[str, ...]
    vararg_name: str | None
    kwonly_params: tuple[str, ...]
    kwarg_name: str | None
    default_init_vars: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class _IRLocation:
    stmt_id: StmtId
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class IRAssignConst(_IRLocation):
    target: str
    lit_kind: LiteralKind
    lit_val: int | float | str | bool | bytes | None


@dataclass(frozen=True, slots=True)
class IRCopyVar(_IRLocation):
    target: str
    source: str
    may_read_unbound: bool = False


@dataclass(frozen=True, slots=True)
class IRAllocObj(_IRLocation):
    target: str
    alloc_kind: Literal["list", "dict", "set", "tuple", "slice"]
    elem_vars: tuple[str, ...] = ()
    key_vars: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class IRLoadAttr(_IRLocation):
    target: str
    base_var: str
    attr_name: str


@dataclass(frozen=True, slots=True)
class IRStoreAttr(_IRLocation):
    base_var: str
    attr_name: str
    value_var: str


@dataclass(frozen=True, slots=True)
class IRLoadSubscr(_IRLocation):
    target: str
    base_var: str
    index_var: str


@dataclass(frozen=True, slots=True)
class IRStoreSubscr(_IRLocation):
    base_var: str
    index_var: str
    value_var: str


@dataclass(frozen=True, slots=True)
class SubscriptDeleteOperands:
    """The evaluated receiver and index of a source subscript deletion."""

    receiver_var: str
    index_var: str


@dataclass(frozen=True, slots=True)
class IRCallStmt(_IRLocation):
    """Call with ordinary or unpacked arguments and optional lowering provenance.

    A true positional flag marks *args and a None keyword name marks **kwargs.
    Evidence can retain deletion operands separately or identify a deferred generator scope.
    """

    target: str | None
    func_var: str
    pos_args: tuple[tuple[str, bool], ...]
    kw_args: tuple[tuple[str | None, str], ...]
    subscript_delete: SubscriptDeleteOperands | None = field(default=None, kw_only=True)
    generator_body: ScopeId | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        if self.generator_body is not None:
            self._check_generator_creation()
        evidence = self.subscript_delete
        if evidence is None:
            return
        if self.func_var != "$opaque_Delete" or self.target is not None or self.kw_args:
            raise ValueError("subscript deletion evidence requires an opaque deletion")
        match self.pos_args:
            case [(_, False), (index, False)] if index == evidence.index_var:
                return
        raise ValueError("subscript deletion evidence requires two ordinary operands")

    def _check_generator_creation(self) -> None:
        if self.func_var != "$opaque_GeneratorExp" or self.target is None or self.kw_args:
            raise ValueError("a generator body requires a generator allocation")
        match self.pos_args:
            case [(_, False)]:
                return
        raise ValueError("a generator allocation requires one captured iterator")


@dataclass(frozen=True, slots=True)
class IRReturnStmt(_IRLocation):
    value_var: str | None


@dataclass(frozen=True, slots=True)
class IRYieldStmt(_IRLocation):
    target: str | None
    yielded_var: str
    is_yield_from: bool = False


@dataclass(frozen=True, slots=True)
class IRRaiseStmt(_IRLocation):
    exc_var: str | None
    cause_var: str | None = None


@dataclass(frozen=True, slots=True)
class IRJumpCond(_IRLocation):
    cond_var: str
    raw_pred_kind: str
    pred_operands: tuple[str, ...]
    true_target: BlockId
    false_target: BlockId
    pred_kind_name: str = "truth"
    rhs_var: str | None = None
    cmp_op: str = ""


@dataclass(frozen=True, slots=True)
class IRGoto(_IRLocation):
    target_block: BlockId


@dataclass(frozen=True, slots=True)
class IRCatchExc(_IRLocation):
    target_var: str | None
    exc_type_vars: tuple[str, ...]
    caught_type_vars: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class IRImportStmt(_IRLocation):
    target_var: str
    module_qualname: str
    imported_symbol: str | None
    relative_level: int


@dataclass(frozen=True, slots=True)
class IRFuncDef(_IRLocation):
    target_var: str
    child_scope_id: ScopeId
    is_async: bool
    is_generator: bool = False
    decorator_vars: tuple[str, ...] = ()
    is_coroutine: bool = False


@dataclass(frozen=True, slots=True)
class IRClassDef(_IRLocation):
    target_var: str
    child_scope_id: ScopeId
    base_vars: tuple[str, ...]
    metaclass_var: str | None
    keyword_vars: tuple[tuple[str, str], ...] = ()
    decorator_vars: tuple[str, ...] = ()
    is_dataclass: bool = False
    is_enum: bool = False
    slots_names: tuple[str, ...] | None = None


_IRFlowStmt: TypeAlias = IRReturnStmt | IRYieldStmt | IRRaiseStmt | IRJumpCond | IRGoto | IRCatchExc
_IRBindingStmt: TypeAlias = IRCallStmt | IRFuncDef | IRClassDef
IRStmt: TypeAlias = (
    IRAssignConst
    | IRCopyVar
    | IRAllocObj
    | IRLoadAttr
    | IRStoreAttr
    | IRLoadSubscr
    | IRStoreSubscr
    | _IRFlowStmt
    | _IRBindingStmt
    | IRImportStmt
    | IROpStmt
)


@dataclass(frozen=True, slots=True)
class IRScopeUnit:
    """Lowered statements and lexical bindings belonging to one scope."""

    scope_id: ScopeId
    parent_scope_id: ScopeId | None
    kind: ScopeKind
    qualname: str
    module_qualname: str
    file_path: str
    param_sig: ParamSigSpec | None
    stmts: tuple[IRStmt, ...]
    local_vars: frozenset[str]
    global_vars: frozenset[str]
    cell_bindings: tuple[tuple[str, CellId], ...]
    free_bindings: tuple[tuple[str, CellId], ...]
    cell_vars: frozenset[str] = frozenset()
    free_vars: frozenset[str] = frozenset()
    is_comprehension: bool = False
    exported_all: tuple[str, ...] | None = None
    # An eager child exports its source dispatches under this host, with lexical identity intact.
    eager_call_owner: ScopeId | None = field(default=None, kw_only=True)
    # Local bookkeeping statements remain in the IR and are omitted only from call export.
    compiler_only_dispatch_ids: frozenset[StmtId] = field(default=frozenset(), kw_only=True)


def _flow_read_vars(stmt: _IRFlowStmt) -> tuple[str, ...]:
    match stmt:
        case IRReturnStmt(value_var=name) | IRYieldStmt(yielded_var=name):
            return variable_names(name)
        case IRRaiseStmt(exc_var=exception, cause_var=cause):
            return variable_names(exception, cause)
        case IRJumpCond(cond_var=condition, pred_operands=operands, rhs_var=rhs):
            return variable_names(condition, *operands, rhs)
        case IRCatchExc(exc_type_vars=legacy_types, caught_type_vars=types):
            return variable_names(*legacy_types, *types)
        case IRGoto():
            return ()
    assert_never(stmt)


def _binding_read_vars(stmt: _IRBindingStmt) -> tuple[str, ...]:
    match stmt:
        case IRCallStmt(subscript_delete=SubscriptDeleteOperands() as evidence):
            return variable_names(stmt.func_var, evidence.receiver_var, evidence.index_var)
        case IRCallStmt():
            positionals = (name for name, _ in stmt.pos_args)
            keywords = (name for _, name in stmt.kw_args)
            return variable_names(stmt.func_var, *positionals, *keywords)
        case IRFuncDef(decorator_vars=decorators):
            return variable_names(*decorators)
        case IRClassDef():
            keywords = (value for _, value in stmt.keyword_vars)
            return variable_names(
                *stmt.base_vars, stmt.metaclass_var, *keywords, *stmt.decorator_vars
            )
    assert_never(stmt)


def stmt_read_vars(stmt: IRStmt) -> tuple[str, ...]:
    """Return distinct reads in first-occurrence order, excluding static names."""
    if isinstance(stmt, _IRFlowStmt):
        return _flow_read_vars(stmt)
    if isinstance(stmt, _IRBindingStmt):
        return _binding_read_vars(stmt)
    match stmt:
        case IRAssignConst() | IRImportStmt():
            return ()
        case IRCopyVar(source=name) | IRLoadAttr(base_var=name):
            return (name,)
        case (
            IRLoadSubscr(base_var=base, index_var=item) | IRStoreAttr(base_var=base, value_var=item)
        ):
            return variable_names(base, item)
        case IRStoreSubscr(base_var=base, index_var=index, value_var=value):
            return variable_names(base, index, value)
        case IRAllocObj(elem_vars=elements, key_vars=keys):
            return variable_names(*elements, *keys)
    return ops_read_vars(stmt)


def stmt_write_vars(stmt: IRStmt) -> tuple[str, ...]:
    """Return variable bindings written, excluding mutations of heap objects."""
    match stmt:
        case (
            IRAssignConst(target=name)
            | IRCopyVar(target=name)
            | IRAllocObj(target=name)
            | IRLoadAttr(target=name)
            | IRLoadSubscr(target=name)
            | IRCallStmt(target=name)
            | IRYieldStmt(target=name)
            | IRCatchExc(target_var=name)
            | IRImportStmt(target_var=name)
            | IRFuncDef(target_var=name)
            | IRClassDef(target_var=name)
        ):
            return variable_names(name)
    if isinstance(
        stmt, IRStoreAttr | IRStoreSubscr | IRReturnStmt | IRRaiseStmt | IRJumpCond | IRGoto
    ):
        return ()
    return ops_write_vars(stmt)


def _loop_extent(graph: ControlFlowGraph, header: BlockId, body: tuple[IRStmt, ...]) -> SourceSpan:
    header_sites = graph.get_block(header).stmts
    marker = next((stmt for stmt in body if stmt.stmt_id in header_sites), None)
    if not isinstance(marker, IRAssignConst) or marker.target != f"$block_{header}":
        raise LoopReplayUnavailable("unproved_loop_extent")
    span = marker.span
    first, last = (span.start_line, span.start_col), (span.end_line, span.end_col)
    if not span.start_line or first >= last:
        raise LoopReplayUnavailable("unproved_loop_extent")
    return span


def _preheader_expression(stmt: IRStmt) -> bool:
    if isinstance(stmt, ops.IRUnaryOp):
        return stmt.op not in (ops.UnaryOpKind.AWAIT, ops.UnaryOpKind.ITER_NEXT)
    return isinstance(
        stmt, IRAssignConst | IRCopyVar | IRCallStmt | IRLoadAttr | IRLoadSubscr | ops.IRBinOp
    )


def _iterator_setup_sites(
    scope: IRScopeUnit,
    graph: ControlFlowGraph,
    header: BlockId,
    members: frozenset[BlockId],
    body: tuple[IRStmt, ...],
    extent: SourceSpan,
) -> frozenset[StmtId]:
    advance = ops.header_iteration_step(
        graph, header, members, {s.stmt_id: s for s in body}, extent
    )
    if advance is None:
        return frozenset()
    earlier = takewhile(lambda stmt: stmt.stmt_id != StmtId(header), scope.stmts)
    prefix = {stmt.stmt_id: stmt for stmt in earlier if _preheader_expression(stmt)}
    return ops.iterator_setup_sites(
        graph, header, members, advance, prefix, stmt_read_vars, stmt_write_vars
    )


def loop_replay_body(
    scope: IRScopeUnit,
    graph: ControlFlowGraph,
    header: BlockId,
    members: frozenset[BlockId],
) -> tuple[IRStmt, ...]:
    """Identify a loop body without silently skipping statements inside its source extent."""
    sites = {site for block in members for site in graph.get_block(block).stmts}
    body = tuple(stmt for stmt in scope.stmts if stmt.stmt_id in sites)
    extent = _loop_extent(graph, header, body)
    accounted = sites | _iterator_setup_sites(scope, graph, header, members, body, extent)
    first, last = (extent.start_line, extent.start_col), (extent.end_line, extent.end_col)
    for stmt in scope.stmts:
        loc = stmt.span.start_line, stmt.span.start_col
        if (
            stmt.stmt_id not in accounted
            and first <= loc < last
            and not _is_exit_control(stmt, graph, members, body, extent)
        ):
            raise LoopReplayUnavailable(f"unreplayed_loop_exit:{stmt.stmt_id}")
    return body


def _is_exit_control(
    stmt: IRStmt,
    graph: ControlFlowGraph,
    members: frozenset[BlockId],
    body: tuple[IRStmt, ...],
    extent: SourceSpan,
) -> bool:
    # These carry control only. A return's expression is evaluated by other IR.
    return (
        isinstance(stmt, IRGoto | IRReturnStmt)
        or (
            isinstance(stmt, IRAssignConst)
            and stmt.target == f"$block_{stmt.stmt_id}"
            and stmt.lit_kind is LiteralKind.NONE
        )
        or _is_iteration_exhaustion(stmt, graph, members, body, extent)
    )


def _is_iteration_exhaustion(
    stmt: IRStmt,
    graph: ControlFlowGraph,
    members: frozenset[BlockId],
    body: tuple[IRStmt, ...],
    extent: SourceSpan,
) -> bool:
    if stmt.span != extent:
        return False
    match stmt:
        case IRCatchExc(
            target_var=None, exc_type_vars=("builtins.StopIteration",), caught_type_vars=()
        ):
            origin = ops.iteration_exit_origin(graph, BlockId(stmt.stmt_id), members)
            if origin is None or not origin.stmts:
                return False
            terminal = next((item for item in body if item.stmt_id == origin.stmts[-1]), None)
            return ops.is_iterator_advance(terminal, extent)
    return False
