"""Dominator trees over control-flow graphs and mandatory path blocks."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from pythonstan.graph.cfg_model import BlockId, ControlFlowGraph, EdgeChannel, _reverse_postorder
from pythonstan.utils.immutable_map import ImmutableMap, immutable_map_from_pairs


@dataclass(frozen=True, slots=True)
class DominatorTree:
    """Immediate dominators, frontiers, and ancestor intervals.

    Invariants:
        The root immediately dominates itself. Intervals only exist for
        nodes reachable from the tree root in the chosen graph direction.
    """

    root: BlockId
    idom: ImmutableMap[BlockId, BlockId]
    dom_frontier: ImmutableMap[BlockId, tuple[BlockId, ...]]
    tin: ImmutableMap[BlockId, int]
    tout: ImmutableMap[BlockId, int]

    @classmethod
    def build(cls, cfg: ControlFlowGraph, post_dominator: bool = False) -> DominatorTree:
        """Compute a forward dominator tree or a combined-exit postdominator tree.

        Invariants:
            The postdominator root is synthetic and connects both kinds of exit.
        """
        root, order, parents = _prepare_traversal(cfg, post_dominator)
        immediate = _immediate_dominators(order, parents)
        frontiers = _dominance_frontiers(order, parents, immediate)
        entry_times, exit_times = _euler_intervals(root, immediate)
        return cls(
            root,
            immutable_map_from_pairs(immediate.items()),
            immutable_map_from_pairs(
                (block, tuple(sorted(frontier))) for block, frontier in frontiers.items()
            ),
            immutable_map_from_pairs(entry_times.items()),
            immutable_map_from_pairs(exit_times.items()),
        )

    def dominates(self, u: BlockId, v: BlockId) -> bool:
        """Return whether u is an ancestor of v in this tree, including itself."""
        u_start, v_start = self.tin.get(u), self.tin.get(v)
        u_end, v_end = self.tout.get(u), self.tout.get(v)
        return (
            u_start is not None
            and v_start is not None
            and u_end is not None
            and v_end is not None
            and u_start <= v_start
            and v_end <= u_end
        )


def _prepare_traversal(
    cfg: ControlFlowGraph, post_dominator: bool
) -> tuple[BlockId, tuple[BlockId, ...], dict[BlockId, tuple[BlockId, ...]]]:
    if not post_dominator:
        order = cfg.reverse_postorder()
        parents = {block: tuple(sorted({edge.src for edge in cfg.preds(block)})) for block in order}
        return cfg.entry_block, order, parents

    lowest_id = min((block.block_id for block in cfg.blocks), default=cfg.entry_block)
    root = BlockId(min(-1, lowest_id - 1))
    exits = tuple(sorted({cfg.normal_exit_block, cfg.uncaught_exc_exit_block}))

    def reverse_successors(block: BlockId) -> tuple[BlockId, ...]:
        if block == root:
            return exits
        return tuple(edge.src for edge in cfg.preds(block))

    order = _reverse_postorder(root, reverse_successors)
    parents = {root: ()}
    for block in order[1:]:
        destinations = {edge.dst for edge in cfg.succs(block)}
        if block in exits:
            destinations.add(root)
        parents[block] = tuple(sorted(destinations))
    return root, order, parents


def _intersect(
    left: BlockId,
    right: BlockId,
    immediate: dict[BlockId, BlockId],
    ranks: dict[BlockId, int],
) -> BlockId:
    while left != right:
        if ranks[left] > ranks[right]:
            left = immediate[left]
        else:
            right = immediate[right]
    return left


def _immediate_dominators(
    order: tuple[BlockId, ...], parents: dict[BlockId, tuple[BlockId, ...]]
) -> dict[BlockId, BlockId]:
    ranks = {block: index for index, block in enumerate(order)}
    immediate = {order[0]: order[0]}
    changed = True
    while changed:
        changed = False
        for block in order[1:]:
            predecessors = (parent for parent in parents[block] if parent in immediate)
            first = next(predecessors)
            for parent in predecessors:
                first = _intersect(first, parent, immediate, ranks)
            if immediate.get(block) != first:
                immediate[block] = first
                changed = True
    return immediate


def _dominance_frontiers(
    order: tuple[BlockId, ...],
    parents: dict[BlockId, tuple[BlockId, ...]],
    immediate: dict[BlockId, BlockId],
) -> dict[BlockId, set[BlockId]]:
    frontiers: dict[BlockId, set[BlockId]] = {block: set() for block in order}
    root = order[0]
    for block in order:
        for parent in parents[block]:
            if parent not in immediate:
                continue
            while parent != immediate[block]:
                frontiers[parent].add(block)
                parent = immediate[parent]
            if block == root:
                frontiers[root].add(block)
    return frontiers


def _euler_intervals(
    root: BlockId, immediate: dict[BlockId, BlockId]
) -> tuple[dict[BlockId, int], dict[BlockId, int]]:
    children: dict[BlockId, list[BlockId]] = {block: [] for block in immediate}
    for block, parent in immediate.items():
        if block != root:
            children[parent].append(block)
    tin: dict[BlockId, int] = {}
    tout: dict[BlockId, int] = {}
    tick = 0
    pending = [(root, False)]
    while pending:
        block, finishing = pending.pop()
        if finishing:
            tout[block] = tick
        else:
            tin[block] = tick
            pending.append((block, True))
            pending.extend((child, False) for child in sorted(children[block], reverse=True))
        tick += 1
    return tin, tout


def strictly_dominates(dom: DominatorTree, u: BlockId, v: BlockId) -> bool:
    """Return whether u dominates v and represents a distinct block."""
    return u != v and dom.dominates(u, v)


def _can_reach(
    cfg: ControlFlowGraph, source: BlockId, target: BlockId, blocked: BlockId | None
) -> bool:
    queue = [source]
    seen = {source}
    cursor = 0
    while cursor < len(queue):
        block = queue[cursor]
        cursor += 1
        if block == target:
            return True
        for edge in cfg.succs(block):
            if edge.channel is EdgeChannel.YIELD_SUSPEND or edge.dst == blocked or edge.dst in seen:
                continue
            seen.add(edge.dst)
            queue.append(edge.dst)
    return False


def compute_must_intervene_blocks(
    cfg: ControlFlowGraph,
    src_blk: BlockId,
    dst_blk: BlockId,
    candidate_blks: Sequence[BlockId],
) -> tuple[BlockId, ...]:
    """Find candidate blocks on every executable path between two blocks.

    Invariants:
        Unreachable endpoints produce no proof. Exception and loop transfers
        are included. Suspension edges are outside the execution graph used here.
    """
    if src_blk not in cfg.block_index or dst_blk not in cfg.block_index:
        return ()
    if not _can_reach(cfg, src_blk, dst_blk, None):
        return ()
    candidates = set(candidate_blks) - {src_blk, dst_blk}
    return tuple(
        block for block in sorted(candidates) if not _can_reach(cfg, src_blk, dst_blk, block)
    )
