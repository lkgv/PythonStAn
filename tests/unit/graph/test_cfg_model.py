"""Exercise immutable control flow, edge channels, and AST source coordinates."""

from __future__ import annotations

import ast
from dataclasses import FrozenInstanceError

import pytest

from pythonstan.graph.cfg_model import (
    ENTRY_BLOCK_ID,
    BasicBlock,
    BlockId,
    CFGEdge,
    ControlFlowGraph,
    EdgeChannel,
    ScopeId,
    SourceSpan,
    StmtId,
    clone_cfg_edge_shallow,
    extract_ast_span,
)
from pythonstan.utils.immutable_map import immutable_map_from_pairs


def test_cfg_distinguishes_channels_and_visits_reachable_blocks_once() -> None:
    entry, left, right, join, normal_exit, exception_exit, suspended, unreachable = (
        BlockId(index) for index in range(8)
    )
    blocks = tuple(
        BasicBlock(block, (StmtId(block),), is_loop_header=block == left)
        for block in (entry, left, right, join, normal_exit, exception_exit, suspended, unreachable)
    )
    normal = CFGEdge(entry, left, EdgeChannel.NORMAL, "is_ready", True)
    alternate = CFGEdge(entry, right, EdgeChannel.NORMAL, "is_ready", False)
    exceptional = CFGEdge(right, exception_exit, EdgeChannel.EXCEPTION)
    loop = CFGEdge(join, left, EdgeChannel.LOOP_BACK)
    suspend = CFGEdge(join, suspended, EdgeChannel.YIELD_SUSPEND)

    edges = (
        alternate,
        normal,
        exceptional,
        CFGEdge(left, join, EdgeChannel.NORMAL),
        CFGEdge(right, join, EdgeChannel.NORMAL),
        CFGEdge(join, normal_exit, EdgeChannel.NORMAL),
        loop,
        suspend,
    )
    cfg = ControlFlowGraph(
        ScopeId(0),
        entry,
        normal_exit,
        exception_exit,
        blocks,
        immutable_map_from_pairs((block.block_id, block) for block in blocks),
        immutable_map_from_pairs(
            (block.block_id, tuple(edge for edge in edges if edge.src == block.block_id))
            for block in blocks
            if block.block_id != unreachable
        ),
        immutable_map_from_pairs(
            (block.block_id, tuple(edge for edge in edges if edge.dst == block.block_id))
            for block in blocks
            if block.block_id != unreachable
        ),
    )
    assert entry == ENTRY_BLOCK_ID
    assert cfg.get_block(left).is_loop_header
    assert cfg.get_block(right).stmts == (StmtId(right),)
    assert cfg.succs(entry) == (alternate, normal)
    assert cfg.succs(entry, EdgeChannel.EXCEPTION) == ()
    assert cfg.succs(right, EdgeChannel.EXCEPTION) == (exceptional,)
    assert cfg.succs(join, EdgeChannel.YIELD_SUSPEND) == (suspend,)
    assert cfg.preds(left) == (normal, loop)
    assert cfg.preds(left, EdgeChannel.LOOP_BACK) == (loop,)
    assert cfg.succs(unreachable) == cfg.preds(unreachable) == ()
    assert cfg.reverse_postorder() == (
        entry,
        right,
        join,
        left,
        normal_exit,
        suspended,
        exception_exit,
    )
    with pytest.raises(KeyError, match="Missing block 200"):
        cfg.get_block(BlockId(200))


def test_shallow_clone_keeps_guard_and_exception_metadata() -> None:
    names = ("TypeError", "ValueError")
    original = CFGEdge(BlockId(1), BlockId(2), EdgeChannel.EXCEPTION, "guard", False, names)
    copied = clone_cfg_edge_shallow(original, BlockId(7), BlockId(8))
    assert copied == CFGEdge(BlockId(7), BlockId(8), EdgeChannel.EXCEPTION, "guard", False, names)
    assert copied.caught_exc_names is original.caught_exc_names
    assert original.src == BlockId(1) and original.dst == BlockId(2)
    with pytest.raises(FrozenInstanceError):
        copied.src = BlockId(10)


def test_extract_ast_span_accepts_missing_or_explicit_none_coordinates() -> None:
    string = ast.parse("x = 'a'").body[0]
    assert extract_ast_span(string, "sample.py") == SourceSpan("sample.py", 1, 0, 1, 7)
    assert extract_ast_span(ast.Module(body=[], type_ignores=[]), "sample.py") == SourceSpan(
        "sample.py", 0, 0
    )

    location_partial = ast.Name(id="x", ctx=ast.Load(), lineno=4, col_offset=3)
    assert extract_ast_span(location_partial, "sample.py") == SourceSpan("sample.py", 4, 3)
    assert SourceSpan("sample.py", 3, 1) < SourceSpan("sample.py", 4, 0)

    with pytest.raises(ValueError, match="nonnegative"):
        SourceSpan("sample.py", -1, 0)
    with pytest.raises(ValueError, match="nonnegative"):
        SourceSpan("sample.py", 0, -1)
