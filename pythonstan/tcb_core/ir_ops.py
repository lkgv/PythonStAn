"""Immutable IR for evaluated operators and Python protocols."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol, TypeAlias, TypeGuard, TypeVar, assert_never

from pythonstan.graph.cfg_model import (
    BasicBlock,
    BlockId,
    CFGEdge,
    ControlFlowGraph,
    EdgeChannel,
    SourceSpan,
    StmtId,
    loop_preheader_chain,
)


class BinOpKind(Enum):
    ADD = "+"
    SUB = "-"
    MUL = "*"
    TRUEDIV = "/"
    FLOORDIV = "//"
    MOD = "%"
    POW = "**"
    LSHIFT = "<<"
    RSHIFT = ">>"
    BIT_OR = "|"
    BIT_XOR = "^"
    BIT_AND = "&"
    MATMUL = "@"
    EQ = "=="
    NE = "!="
    LT = "<"
    LE = "<="
    GT = ">"
    GE = ">="
    IS = "is"
    IS_NOT = "is_not"
    IN = "in"
    NOT_IN = "not_in"


class UnaryOpKind(Enum):
    NOT = "not"
    UADD = "+"
    USUB = "-"
    INVERT = "~"
    TRUTH = "truth"
    ITER_INIT = "iter_init"
    ITER_NEXT = "iter_next"
    AWAIT = "await"


@dataclass(frozen=True, slots=True)
class IRBinOp:
    stmt_id: StmtId
    span: SourceSpan
    target: str
    op: BinOpKind
    left_var: str
    right_var: str


@dataclass(frozen=True, slots=True)
class IRUnaryOp:
    stmt_id: StmtId
    span: SourceSpan
    target: str
    op: UnaryOpKind
    operand_var: str
    # An asynchronous advance stores the awaitable for a separate await.
    is_async_iteration: bool = field(default=False, kw_only=True)

    def __post_init__(self) -> None:
        if self.is_async_iteration and self.op not in (
            UnaryOpKind.ITER_INIT,
            UnaryOpKind.ITER_NEXT,
        ):
            raise ValueError("Async iteration is only valid for iterator operations")


@dataclass(frozen=True, slots=True)
class IRAugAssign:
    stmt_id: StmtId
    span: SourceSpan
    target: str
    op: BinOpKind
    base_var: str
    rhs_var: str


@dataclass(frozen=True, slots=True)
class IRUnpackSeq:
    stmt_id: StmtId
    span: SourceSpan
    before_targets: tuple[str, ...]
    star_target: str | None
    after_targets: tuple[str, ...]
    source_var: str


@dataclass(frozen=True, slots=True)
class IRWithEnter:
    stmt_id: StmtId
    span: SourceSpan
    ctx_var: str
    as_target: str | None
    is_async: bool = False


@dataclass(frozen=True, slots=True)
class IRWithExit:
    stmt_id: StmtId
    span: SourceSpan
    ctx_var: str
    exc_var: str | None
    is_async: bool = False


@dataclass(frozen=True, slots=True)
class IRSuperResolve:
    stmt_id: StmtId
    span: SourceSpan
    target: str
    current_cls_var: str
    self_or_cls_var: str


@dataclass(frozen=True, slots=True)
class IRYieldFromStmt:
    stmt_id: StmtId
    span: SourceSpan
    target: str | None
    subiter_var: str
    is_await: bool = False


IROpStmt: TypeAlias = (
    IRBinOp
    | IRUnaryOp
    | IRAugAssign
    | IRUnpackSeq
    | IRWithEnter
    | IRWithExit
    | IRSuperResolve
    | IRYieldFromStmt
)


def variable_names(*names: str | None) -> tuple[str, ...]:
    """Keep present variable names in first-occurrence order."""
    return tuple(dict.fromkeys(name for name in names if name is not None))


def ops_read_vars(stmt: IROpStmt) -> tuple[str, ...]:
    """Return evaluated operands in order without duplicate bindings."""
    match stmt:
        case IRBinOp(left_var=left, right_var=right) | IRAugAssign(base_var=left, rhs_var=right):
            return variable_names(left, right)
        case IRUnaryOp(operand_var=name) | IRUnpackSeq(source_var=name) | IRWithEnter(ctx_var=name):
            return (name,)
        case IRWithExit(ctx_var=context, exc_var=exception):
            return variable_names(context, exception)
        case IRSuperResolve(current_cls_var=current_class, self_or_cls_var=receiver):
            return variable_names(current_class, receiver)
        case IRYieldFromStmt(subiter_var=name):
            return (name,)
    assert_never(stmt)


def ops_write_vars(stmt: IROpStmt) -> tuple[str, ...]:
    """Return ordered variable targets, including unpacking assignments."""
    match stmt:
        case (
            IRBinOp(target=target)
            | IRUnaryOp(target=target)
            | IRAugAssign(target=target)
            | IRSuperResolve(target=target)
            | IRYieldFromStmt(target=target)
            | IRWithEnter(as_target=target)
        ):
            return variable_names(target)
        case IRUnpackSeq(before_targets=before, star_target=star, after_targets=after):
            return (*before, *variable_names(star), *after)
        case IRWithExit():
            return ()
    assert_never(stmt)


def iteration_exit_origin(
    graph: ControlFlowGraph, target: BlockId, members: frozenset[BlockId]
) -> BasicBlock | None:
    """Find the sole exact iteration-exhaustion predecessor of a catch-only block."""
    catch = graph.block_index.get(target)
    if catch is None or catch.stmts != (StmtId(target),):
        return None
    incoming = graph.preds(target)
    if len(incoming) != 1:
        return None
    source = incoming[0].src
    edge = CFGEdge(
        source, target, EdgeChannel.EXCEPTION, caught_exc_names=("builtins.StopIteration",)
    )
    outgoing = tuple(candidate for candidate in graph.succs(source) if candidate.dst == target)
    if source not in members or incoming != (edge,) or outgoing != incoming:
        return None
    return graph.block_index.get(source)


def is_iterator_advance(stmt: object, extent: SourceSpan) -> TypeGuard[IRUnaryOp]:
    """Identify a synchronous iterator advance at the exact loop extent."""
    if not isinstance(stmt, IRUnaryOp) or stmt.is_async_iteration:
        return False
    return stmt.op is UnaryOpKind.ITER_NEXT and stmt.span == extent


def header_iteration_step(
    graph: ControlFlowGraph,
    header: BlockId,
    members: frozenset[BlockId],
    body: Mapping[StmtId, object],
    extent: SourceSpan,
) -> IRUnaryOp | None:
    """Find a terminal iterator advance directly and ordinarily reached from the header."""
    if graph.get_block(header).stmts != (StmtId(header),):
        return None
    outgoing = graph.succs(header)
    if len(outgoing) != 1:
        return None
    target = outgoing[0].dst
    if target not in members or outgoing != (CFGEdge(header, target, EdgeChannel.NORMAL),):
        return None
    block = graph.block_index.get(target)
    if block is None or not block.stmts:
        return None
    terminal = body.get(block.stmts[-1])
    if is_iterator_advance(terminal, extent):
        return terminal
    return None


class _OperandStatement(Protocol):
    @property
    def span(self) -> SourceSpan: ...


_Operand = TypeVar("_Operand", bound=_OperandStatement)


def _contains_source_span(outer: SourceSpan, inner: SourceSpan) -> bool:
    return outer.file_path == inner.file_path and (outer.start_line, outer.start_col) <= (
        inner.start_line,
        inner.start_col,
    ) < (inner.end_line, inner.end_col) <= (outer.end_line, outer.end_col)


def _setup_dependencies(
    chain: tuple[BasicBlock, ...],
    prefix: Mapping[StmtId, _Operand],
    initial: IRUnaryOp,
    reads: Callable[[_Operand], tuple[str, ...]],
    writes: Callable[[_Operand], tuple[str, ...]],
) -> frozenset[StmtId]:
    needed = {initial.operand_var}
    sites = {initial.stmt_id}
    for block in chain:
        for site in reversed(block.stmts):
            stmt = prefix.get(site)
            if stmt is None or not _contains_source_span(initial.span, stmt.span):
                continue
            if isinstance(stmt, IRUnaryOp) and stmt.is_async_iteration:
                return frozenset()
            targets = writes(stmt)
            if len(targets) == 1 and targets[0] in needed:
                needed.remove(targets[0])
                needed.update(reads(stmt))
                sites.add(site)
    return frozenset(sites)


def iterator_setup_sites(
    graph: ControlFlowGraph,
    header: BlockId,
    members: frozenset[BlockId],
    advance: IRUnaryOp,
    prefix: Mapping[StmtId, _Operand],
    reads: Callable[[_Operand], tuple[str, ...]],
    writes: Callable[[_Operand], tuple[str, ...]],
) -> frozenset[StmtId]:
    """Recognize only the already evaluated operand of a matching iterator advance."""
    if advance.is_async_iteration:
        return frozenset()
    chain = loop_preheader_chain(graph, header, members)
    if not chain or not chain[0].stmts:
        return frozenset()
    match prefix.get(chain[0].stmts[-1]):
        case IRUnaryOp(op=UnaryOpKind.ITER_INIT, is_async_iteration=False) as init:
            if (
                init.target == advance.operand_var
                and _contains_source_span(advance.span, init.span)
                and (init.span.start_line, init.span.start_col)
                > (advance.span.start_line, advance.span.start_col)
            ):
                return _setup_dependencies(chain, prefix, init, reads, writes)
    return frozenset()
