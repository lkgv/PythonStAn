"""Immutable control-flow blocks and typed edges."""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Final, NewType, TypeAlias, TypeVar

from pythonstan.utils.immutable_map import ImmutableMap, immutable_map_from_pairs

StmtId = NewType("StmtId", int)
ScopeId = NewType("ScopeId", int)
CellId = NewType("CellId", int)
BlockId = NewType("BlockId", int)
ENTRY_BLOCK_ID: Final[BlockId] = BlockId(0)
_PathState = TypeVar("_PathState")


class EdgeChannel(Enum):
    """Control transfer represented by a graph edge."""

    NORMAL = "Norm"
    EXCEPTION = "Exc"
    YIELD_SUSPEND = "Yield"
    LOOP_BACK = "LoopBack"


class GuardPredKind(Enum):
    """Predicate semantics available to branch refinement."""

    TRUTH = "truth"
    IS_NONE = "is_none"
    IS_NOT_NONE = "is_not_none"
    ISINSTANCE = "isinstance"
    ISSUBCLASS = "issubclass"
    TYPE_IS = "type_is"
    CALLABLE = "callable"
    HASATTR = "hasattr"
    IN_CONTAINER = "in_container"
    EQ_CONST = "eq_const"
    CMP_ORDER = "cmp_order"


@dataclass(frozen=True, slots=True)
class EdgeGuardSpec:
    """Predicate operands and the outcome required to take an edge."""

    jump_stmt_id: StmtId
    pred_kind: GuardPredKind
    polarity: bool
    subject_var: str
    rhs_var: str | None = None
    cmp_op: str = ""


_GuardOrderKey: TypeAlias = tuple[()] | tuple[StmtId, str, bool, str, bool, str, str]


def _guard_order_key(guard: EdgeGuardSpec | None) -> _GuardOrderKey:
    if guard is None:
        return ()
    return (
        guard.jump_stmt_id,
        guard.pred_kind.value,
        guard.polarity,
        guard.subject_var,
        guard.rhs_var is not None,
        guard.rhs_var or "",
        guard.cmp_op,
    )


@dataclass(frozen=True, slots=True, order=True)
class SourceSpan:
    """Source coordinates with zero for unknowns and nonnegative starts."""

    file_path: str
    start_line: int
    start_col: int
    end_line: int = 0
    end_col: int = 0

    def __post_init__(self) -> None:
        if self.start_line < 0 or self.start_col < 0:
            raise ValueError("Source start coordinates must be nonnegative")


@dataclass(frozen=True, slots=True, order=True, init=False)
class CFGEdge:
    """An edge with optional branch guard and caught exception information."""

    src: BlockId
    dst: BlockId
    channel: EdgeChannel
    guard_var: str | None = None
    guard_polarity: bool | None = None
    caught_exc_names: tuple[str, ...] = ()
    guard_spec: EdgeGuardSpec | None = field(default=None, compare=False)
    _guard_key: _GuardOrderKey = field(init=False, repr=False)

    def __init__(
        self,
        src: BlockId,
        dst: BlockId,
        channel: EdgeChannel,
        guard_var: str | bool | None = None,
        guard_polarity: bool | None = None,
        caught_exc_names: tuple[str, ...] = (),
        guard_spec: EdgeGuardSpec | None = None,
    ) -> None:
        """Accept either the legacy fourth-position guard variable or a bare polarity."""
        if isinstance(guard_var, bool):
            guard_polarity, guard_var = guard_var, None
        object.__setattr__(self, "src", src)
        object.__setattr__(self, "dst", dst)
        object.__setattr__(self, "channel", channel)
        object.__setattr__(self, "guard_var", guard_var)
        object.__setattr__(self, "guard_polarity", guard_polarity)
        object.__setattr__(self, "caught_exc_names", caught_exc_names)
        object.__setattr__(self, "guard_spec", guard_spec)
        object.__setattr__(self, "_guard_key", _guard_order_key(guard_spec))


@dataclass(frozen=True, slots=True)
class BasicBlock:
    """A sequence of statement identifiers in evaluation order."""

    block_id: BlockId
    stmts: tuple[StmtId, ...]
    is_loop_header: bool = False


@dataclass(frozen=True, slots=True)
class ControlFlowGraph:
    """One scope's transfers and distinct normal and uncaught-exception exits."""

    scope_id: ScopeId
    entry_block: BlockId
    normal_exit_block: BlockId
    uncaught_exc_exit_block: BlockId
    blocks: tuple[BasicBlock, ...]
    block_index: ImmutableMap[BlockId, BasicBlock]
    out_edges: ImmutableMap[BlockId, tuple[CFGEdge, ...]]
    in_edges: ImmutableMap[BlockId, tuple[CFGEdge, ...]]

    def get_block(self, block_id: BlockId) -> BasicBlock:
        """Return an indexed block, raising KeyError if it is absent."""
        block = self.block_index.get(block_id)
        if block is None:
            raise KeyError(f"Missing block {block_id}")
        return block

    def succs(self, block_id: BlockId, channel: EdgeChannel | None = None) -> tuple[CFGEdge, ...]:
        """Return outgoing edges, optionally restricted to one channel."""
        return _filter_edges(self.out_edges.get(block_id) or (), channel)

    def preds(self, block_id: BlockId, channel: EdgeChannel | None = None) -> tuple[CFGEdge, ...]:
        """Return incoming edges, optionally restricted to one channel."""
        return _filter_edges(self.in_edges.get(block_id) or (), channel)

    def can_revisit(self, block: BlockId) -> bool:
        """Return whether a nonempty path leads from the block to itself."""
        pending = [edge.dst for edge in self.succs(block)]
        seen: set[BlockId] = set()
        while pending:
            current = pending.pop()
            if current == block:
                return True
            if current not in seen:
                seen.add(current)
                pending.extend(edge.dst for edge in self.succs(current))
        return False

    def reverse_postorder(self) -> tuple[BlockId, ...]:
        """Traverse reachable blocks in DFS reverse postorder."""
        return _reverse_postorder(
            self.entry_block, lambda block: (edge.dst for edge in self.succs(block))
        )


def build_statement_cfg(
    scope_id: ScopeId,
    entry: BlockId,
    normal: BlockId,
    uncaught: BlockId,
    statement_blocks: Sequence[BlockId],
    edges: Sequence[CFGEdge],
) -> ControlFlowGraph:
    """Index ordered one-statement blocks and edges without deduplicating either."""
    heads = {edge.dst for edge in edges if edge.channel is EdgeChannel.LOOP_BACK}
    blocks = [BasicBlock(entry, ())]
    blocks.extend(BasicBlock(bid, (StmtId(bid),), bid in heads) for bid in statement_blocks)
    blocks.extend((BasicBlock(normal, ()), BasicBlock(uncaught, ())))
    out: dict[BlockId, list[CFGEdge]] = {block.block_id: [] for block in blocks}
    inc: dict[BlockId, list[CFGEdge]] = {block.block_id: [] for block in blocks}
    for edge in edges:
        out[edge.src].append(edge)
        inc[edge.dst].append(edge)
    out_index = immutable_map_from_pairs((bid, tuple(es)) for bid, es in out.items())
    in_index = immutable_map_from_pairs((bid, tuple(es)) for bid, es in inc.items())
    block_index = immutable_map_from_pairs((block.block_id, block) for block in blocks)
    fields = scope_id, entry, normal, uncaught, tuple(blocks)
    return ControlFlowGraph(*fields, block_index, out_index, in_index)


class LoopReplayUnavailable(Exception):
    """A loop lacks an admissible trusted replay region or transition."""


def _validate_loop_member_edges(
    graph: ControlFlowGraph, members: set[BlockId], exception_blocks: frozenset[BlockId]
) -> None:
    for block in members:
        allow_exc = block in exception_blocks
        for edge in graph.succs(block):
            if edge.channel in (EdgeChannel.NORMAL, EdgeChannel.LOOP_BACK):
                continue
            if edge.channel is EdgeChannel.EXCEPTION and (allow_exc or edge.dst not in members):
                continue
            raise LoopReplayUnavailable("nonordinary_loop_edge")


def natural_loop_members(
    graph: ControlFlowGraph,
    header: BlockId,
    exception_blocks: frozenset[BlockId] = frozenset(),
) -> frozenset[BlockId]:
    """Find loop predecessors and check their admissible edge channels."""
    pending = [edge.src for edge in graph.preds(header, EdgeChannel.LOOP_BACK)]
    if not pending:
        raise LoopReplayUnavailable("missing_loop_backedge")
    members = {header}
    while pending:
        block = pending.pop()
        if block not in members:
            members.add(block)
            pending.extend(edge.src for edge in graph.preds(block))
    if graph.entry_block in members:
        raise LoopReplayUnavailable("loop_has_side_entry")
    _validate_loop_member_edges(graph, members, exception_blocks)
    return frozenset(members)


def _within_source_extent(extent: SourceSpan, span: SourceSpan) -> bool:
    start = extent.start_line, extent.start_col
    end = extent.end_line, extent.end_col
    return span.file_path == extent.file_path and start <= (span.start_line, span.start_col) < end


def _authenticated_exit_edge(
    edge: CFGEdge, header: BlockId, lexical: frozenset[BlockId], checked: frozenset[BlockId]
) -> None:
    if edge.channel is EdgeChannel.EXCEPTION:
        if edge.src not in checked or edge.dst in lexical:
            raise LoopReplayUnavailable("unproved_exception_in_lexical_exit")
    elif edge.channel is not EdgeChannel.NORMAL and (
        edge.channel is not EdgeChannel.LOOP_BACK or edge.dst != header
    ):
        raise LoopReplayUnavailable("nonordinary_lexical_exit")


def _lexical_blocks(
    graph: ControlFlowGraph, header: BlockId, source_spans: Mapping[StmtId, SourceSpan]
) -> frozenset[BlockId]:
    marker = StmtId(header)
    extent = source_spans.get(marker)
    if extent is None or graph.get_block(header).stmts != (marker,):
        raise LoopReplayUnavailable("unproved_lexical_replay_extent")
    sites = {site for site, span in source_spans.items() if _within_source_extent(extent, span)}
    covered = (b.block_id for b in graph.blocks if b.stmts and sites.issuperset(b.stmts))
    return frozenset(covered)


def replay_lexical_exit_members(
    graph: ControlFlowGraph,
    header: BlockId,
    natural: frozenset[BlockId],
    checked: frozenset[BlockId],
    source_spans: Mapping[StmtId, SourceSpan],
) -> frozenset[BlockId]:
    """Include compiler-owned exit effects after caller authentication of the header span."""
    lexical = _lexical_blocks(graph, header, source_spans)
    if graph.entry_block in lexical or not natural <= lexical:
        raise LoopReplayUnavailable("unproved_lexical_replay_extent")
    members = set(natural)
    pending = list(natural)
    while pending:
        for edge in graph.succs(pending.pop()):
            _authenticated_exit_edge(edge, header, lexical, checked)
            dst = edge.dst
            if edge.channel is EdgeChannel.NORMAL and dst in lexical and dst not in members:
                members.add(dst)
                pending.append(dst)
    for edge in (edge for block in members - natural for edge in graph.preds(block)):
        if edge.src not in members:
            raise LoopReplayUnavailable("side_entry_in_lexical_exit")
        _require_replay_edge(edge, edge.src, graph.succs(edge.src))
    return frozenset(members)


def _preheader_source(
    graph: ControlFlowGraph, incoming: tuple[CFGEdge, ...], members: frozenset[BlockId]
) -> BasicBlock | None:
    if len(incoming) != 1:
        return None
    (edge,) = incoming
    guards = edge.guard_var, edge.guard_polarity, edge.guard_spec
    if edge.channel is not EdgeChannel.NORMAL or guards != (None, None, None):
        return None
    exits = graph.succs(edge.src)
    normal = tuple(e for e in exits if e.channel is not EdgeChannel.EXCEPTION)
    if len(normal) != 1 or normal[0] is not edge:
        return None
    if any(e.channel is EdgeChannel.EXCEPTION and e.dst in members for e in exits):
        return None
    return graph.get_block(edge.src)


def loop_preheader_chain(
    graph: ControlFlowGraph, header: BlockId, members: frozenset[BlockId]
) -> tuple[BasicBlock, ...]:
    """Identify the unique ordinary path leading into a loop, closest block first."""
    incoming = tuple(edge for edge in graph.preds(header) if edge.src not in members)
    chain = []
    seen = set(members)
    while (block := _preheader_source(graph, incoming, members)) is not None:
        if block.block_id in seen:
            break
        chain.append(block)
        seen.add(block.block_id)
        incoming = graph.preds(block.block_id)
    return tuple(chain)


def _replayed_edge(edge: CFGEdge) -> bool:
    return edge.channel is not EdgeChannel.EXCEPTION


def _require_replay_edge(edge: CFGEdge, origin: BlockId, outgoing: tuple[CFGEdge, ...]) -> None:
    if edge.src != origin or not any(candidate is edge for candidate in outgoing):
        raise LoopReplayUnavailable("foreign_replay_edge")


def replay_loop_paths(
    graph: ControlFlowGraph,
    header: BlockId,
    members: frozenset[BlockId],
    entry: _PathState,
    transfer_block: Callable[[BlockId, _PathState], _PathState],
    join: Callable[[_PathState | None, _PathState], _PathState | None],
) -> tuple[_PathState, _PathState]:
    """Join one ordered pass of loop paths at the backedge and the exits."""

    def transfer_edges(bid: BlockId, state: _PathState) -> Iterable[tuple[CFGEdge, _PathState]]:
        after = transfer_block(bid, state)
        return ((edge, after) for edge in filter(_replayed_edge, graph.succs(bid)))

    return replay_loop_edge_states(graph, header, members, entry, transfer_edges, join)


def replay_loop_edge_states(
    graph: ControlFlowGraph,
    header: BlockId,
    members: frozenset[BlockId],
    entry: _PathState,
    transfer_block: Callable[[BlockId, _PathState], Iterable[tuple[CFGEdge, _PathState]]],
    join: Callable[[_PathState | None, _PathState], _PathState | None],
) -> tuple[_PathState, _PathState]:
    """Join one ordered pass with distinct states on each feasible outgoing edge."""
    pending = {header: entry}
    visited: set[BlockId] = set()
    backedge: _PathState | None = None
    exit_state: _PathState | None = None
    for block in graph.blocks:
        bid = block.block_id
        state = pending.pop(bid, None)
        visited.add(bid)
        if state is None:
            continue
        outgoing = graph.succs(bid)
        for edge, after in transfer_block(bid, state):
            _require_replay_edge(edge, bid, outgoing)
            if edge.dst == header and edge.channel is EdgeChannel.LOOP_BACK:
                backedge = join(backedge, after)
            elif edge.dst not in members:
                exit_state = join(exit_state, after)
            elif edge.dst in visited:
                raise LoopReplayUnavailable("nested_or_unordered_loop")
            else:
                combined = join(pending.get(edge.dst), after)
                assert combined is not None
                pending[edge.dst] = combined
    if pending or backedge is None or exit_state is None:
        raise LoopReplayUnavailable("missing_backedge_or_exit_state")
    return backedge, exit_state


def _filter_edges(edges: tuple[CFGEdge, ...], channel: EdgeChannel | None) -> tuple[CFGEdge, ...]:
    if channel is None:
        return edges
    return tuple(edge for edge in edges if edge.channel is channel)


def _reverse_postorder(
    root: BlockId, successors: Callable[[BlockId], Iterable[BlockId]]
) -> tuple[BlockId, ...]:
    visited: set[BlockId] = set()
    postorder: list[BlockId] = []
    pending = [(root, False)]
    while pending:
        block, finishing = pending.pop()
        if finishing:
            postorder.append(block)
        elif block not in visited:
            visited.add(block)
            pending.append((block, True))
            pending.extend((child, False) for child in sorted(successors(block)))
    return tuple(reversed(postorder))


def clone_cfg_edge_shallow(edge: CFGEdge, new_src: BlockId, new_dst: BlockId) -> CFGEdge:
    """Return an edge with replaced endpoints and the same immutable metadata."""
    return replace(edge, src=new_src, dst=new_dst)


def _coordinate(node: ast.AST, name: str) -> int:
    value = getattr(node, name, None)
    return value if isinstance(value, int) else 0


def extract_ast_span(node: ast.AST, file_path: str) -> SourceSpan:
    """Extract source coordinates, using zero for absent or None attributes."""
    return SourceSpan(
        file_path,
        _coordinate(node, "lineno"),
        _coordinate(node, "col_offset"),
        _coordinate(node, "end_lineno"),
        _coordinate(node, "end_col_offset"),
    )
