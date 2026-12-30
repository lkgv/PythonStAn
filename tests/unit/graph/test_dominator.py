"""Verify dominator, postdominator, and must-intervene path semantics."""

from __future__ import annotations

from pythonstan.graph.cfg_model import (
    BasicBlock,
    BlockId,
    CFGEdge,
    ControlFlowGraph,
    EdgeChannel,
    ScopeId,
)
from pythonstan.graph.dominator import (
    DominatorTree,
    compute_must_intervene_blocks,
    strictly_dominates,
)
from pythonstan.utils.immutable_map import immutable_map_from_pairs


def _graph(
    edge_specs: list[tuple[int, int, EdgeChannel]],
    node_count: int,
    normal_exit: int,
    exceptional_exit: int,
) -> ControlFlowGraph:
    blocks = tuple(BasicBlock(BlockId(index), ()) for index in range(node_count))
    outgoing: dict[BlockId, list[CFGEdge]] = {}
    incoming: dict[BlockId, list[CFGEdge]] = {}
    for source, target, channel in edge_specs:
        edge = CFGEdge(BlockId(source), BlockId(target), channel)
        outgoing.setdefault(edge.src, []).append(edge)
        incoming.setdefault(edge.dst, []).append(edge)

    return ControlFlowGraph(
        ScopeId(0),
        BlockId(0),
        BlockId(normal_exit),
        BlockId(exceptional_exit),
        blocks,
        immutable_map_from_pairs((block.block_id, block) for block in blocks),
        immutable_map_from_pairs((block, tuple(edges)) for block, edges in outgoing.items()),
        immutable_map_from_pairs((block, tuple(edges)) for block, edges in incoming.items()),
    )


def _ids(*values: int) -> tuple[BlockId, ...]:
    return tuple(map(BlockId, values))


def test_forward_dominators_and_unavoidable_diamond_join() -> None:
    normal = EdgeChannel.NORMAL
    cfg = _graph(
        [
            (0, 1, normal),
            (0, 2, normal),
            (1, 3, normal),
            (2, 3, normal),
            (3, 4, normal),
            (4, 5, normal),
            (4, 7, EdgeChannel.EXCEPTION),
            (6, 3, normal),
        ],
        8,
        5,
        7,
    )
    entry, left, right, join, mid, leave, disconnected, exc = _ids(0, 1, 2, 3, 4, 5, 6, 7)
    tree = DominatorTree.build(cfg)
    assert tree.idom.get(entry) == entry
    assert tree.idom.get(join) == entry
    assert tree.idom.get(leave) == mid
    assert tree.idom.get(exc) == mid
    assert tree.dom_frontier.get(left) == (join,)
    assert tree.dom_frontier.get(right) == (join,)
    assert tree.dom_frontier.get(join) == ()
    assert tree.dominates(join, join)
    assert tree.dominates(join, leave)
    assert not tree.dominates(left, leave)
    assert not tree.dominates(disconnected, leave)
    assert not tree.dominates(entry, disconnected)
    assert disconnected not in tree.tin
    assert disconnected not in tree.tout
    assert strictly_dominates(tree, join, mid)
    assert not strictly_dominates(tree, mid, mid)

    assert compute_must_intervene_blocks(cfg, entry, leave, _ids(4, 0, 2, 3, 6, 4, 1, 5, 7)) == (
        join,
        mid,
    )
    assert compute_must_intervene_blocks(cfg, entry, disconnected, _ids(1, 2, 3)) == ()
    assert compute_must_intervene_blocks(cfg, entry, BlockId(42), (join,)) == ()
    assert compute_must_intervene_blocks(cfg, BlockId(42), join, (mid,)) == ()
    assert compute_must_intervene_blocks(cfg, join, join, (mid,)) == ()


def test_exceptional_exit_bypasses_normal_path_postdominator() -> None:
    cfg = _graph(
        [
            (0, 1, EdgeChannel.NORMAL),
            (1, 2, EdgeChannel.NORMAL),
            (2, 3, EdgeChannel.NORMAL),
            (1, 4, EdgeChannel.EXCEPTION),
            (1, 5, EdgeChannel.YIELD_SUSPEND),
        ],
        6,
        3,
        4,
    )
    entry, fork, normal_work, normal_exit, exception_exit, suspended = _ids(0, 1, 2, 3, 4, 5)
    postdom = DominatorTree.build(cfg, post_dominator=True)
    assert postdom.root not in cfg.block_index
    assert postdom.idom.get(postdom.root) == postdom.root
    assert postdom.idom.get(normal_exit) == postdom.root
    assert postdom.idom.get(exception_exit) == postdom.root
    assert postdom.idom.get(entry) == fork
    assert postdom.idom.get(fork) == postdom.root
    assert postdom.dominates(normal_exit, normal_work)
    assert not postdom.dominates(normal_work, fork)
    assert not postdom.dominates(exception_exit, fork)
    assert not postdom.dominates(postdom.root, suspended)
    assert compute_must_intervene_blocks(cfg, fork, exception_exit, _ids(2, 3, 5)) == ()
    assert compute_must_intervene_blocks(cfg, fork, suspended, _ids(2, 3, 4)) == ()


def test_loop_transfers_are_execution_paths_and_can_enter_tree_root() -> None:
    cfg = _graph(
        [
            (0, 1, EdgeChannel.NORMAL),
            (1, 0, EdgeChannel.LOOP_BACK),
            (0, 2, EdgeChannel.NORMAL),
            (2, 3, EdgeChannel.NORMAL),
            (1, 3, EdgeChannel.LOOP_BACK),
            (0, 3, EdgeChannel.YIELD_SUSPEND),
            (3, 4, EdgeChannel.NORMAL),
        ],
        6,
        4,
        5,
    )
    entry, loop, work, join, end, exc_exit = _ids(0, 1, 2, 3, 4, 5)
    tree = DominatorTree.build(cfg)
    assert tree.dom_frontier.get(entry) == (entry,)
    assert tree.dom_frontier.get(loop) == (entry, join)
    assert tree.dom_frontier.get(work) == (join,)
    assert tree.idom.get(join) == entry
    assert compute_must_intervene_blocks(cfg, entry, end, (loop, work, join, exc_exit)) == (join,)


def test_deep_chain_uses_iterative_traversal() -> None:
    count = 1300
    cfg = _graph(
        [(i, i + 1, EdgeChannel.NORMAL) for i in range(count - 2)],
        count,
        count - 2,
        count - 1,
    )
    forward = DominatorTree.build(cfg)
    reverse = DominatorTree.build(cfg, post_dominator=True)
    assert len(cfg.reverse_postorder()) == count - 1
    assert forward.idom.get(BlockId(count - 2)) == BlockId(count - 3)
    assert reverse.idom.get(BlockId(5)) == BlockId(6)
    assert reverse.dominates(BlockId(count - 2), BlockId(0))
