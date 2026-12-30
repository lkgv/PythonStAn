"""Verify bounded backward expansion and whole-method and channel preservation."""

from __future__ import annotations

import pytest
from tests.fixtures.contract_mocks import StubPointsToGraphView, StubSymbolIndexView

from pythonstan.graph.cfg_model import (
    BasicBlock,
    BlockId,
    CFGEdge,
    ControlFlowGraph,
    EdgeChannel,
    ScopeId,
    SourceSpan,
    StmtId,
)
from pythonstan.tcb_core.ir_nodes import (
    IRAssignConst,
    IRCallStmt,
    IRImportStmt,
    IRJumpCond,
    IRLoadAttr,
    IRRaiseStmt,
    IRReturnStmt,
    IRScopeUnit,
    IRStmt,
    IRStoreAttr,
    LiteralKind,
    ScopeKind,
)
from pythonstan.tcb_core.lattice.intern_table import (
    AtomId,
    OpenPortKind,
    PortId,
    SessionInternTable,
    SlotDescriptor,
    SlotKind,
    make_anchor_slot_desc,
    make_var_slot_desc,
)
from pythonstan.tcb_core.local_refine.backward_slicer import (
    ASTDirectGraphView,
    MethodSafeBackwardSlicer,
    extract_intra_method_cone,
)
from pythonstan.utils.immutable_map import ImmutableMap


def _scope(number: int, *stmts: IRStmt, kind: ScopeKind = ScopeKind.FUNCTION) -> IRScopeUnit:
    return IRScopeUnit(
        ScopeId(number),
        None,
        kind,
        f"pkg.module.f{number}",
        "pkg.module",
        "/pkg/module.py",
        None,
        stmts,
        frozenset({"local"}),
        frozenset(),
        (),
        (),
    )


def _cfg(
    scope: ScopeId, blocks: tuple[BasicBlock, ...], edges: tuple[CFGEdge, ...]
) -> ControlFlowGraph:
    index: ImmutableMap[BlockId, BasicBlock] = ImmutableMap.empty()
    incoming: ImmutableMap[BlockId, tuple[CFGEdge, ...]] = ImmutableMap.empty()
    outgoing: ImmutableMap[BlockId, tuple[CFGEdge, ...]] = ImmutableMap.empty()
    for block in blocks:
        index = index.put(block.block_id, block)
        incoming = incoming.put(block.block_id, tuple(e for e in edges if e.dst == block.block_id))
        outgoing = outgoing.put(block.block_id, tuple(e for e in edges if e.src == block.block_id))
    return ControlFlowGraph(
        scope, BlockId(0), BlockId(3), BlockId(4), blocks, index, outgoing, incoming
    )


def test_method_and_cfg_channels_survive_slice_and_cone() -> None:
    """An earlier branch mutation can affect the method's later exceptional exit."""
    span = SourceSpan("module.py", 1, 0)
    statements = (
        IRAssignConst(StmtId(1), span, "setting", LiteralKind.BOOL, True),
        IRStoreAttr(StmtId(2), span, "self", "flag", "setting"),
        IRAssignConst(StmtId(3), span, "unrelated", LiteralKind.INT, 0),
        IRLoadAttr(StmtId(4), span, "test", "self", "flag"),
        IRJumpCond(StmtId(5), span, "test", "truth", (), BlockId(2), BlockId(3)),
        IRRaiseStmt(StmtId(6), span, "error"),
    )
    scope = _scope(0, *statements)
    blocks = tuple(
        BasicBlock(BlockId(i), tuple(StmtId(n) for n in numbers))
        for i, numbers in enumerate(((1, 2, 3), (4, 5), (6,), (), ()))
    )
    graph = _cfg(
        scope.scope_id,
        blocks,
        (
            CFGEdge(BlockId(0), BlockId(1), EdgeChannel.NORMAL),
            CFGEdge(BlockId(1), BlockId(2), EdgeChannel.NORMAL, "test", True),
            CFGEdge(BlockId(1), BlockId(3), EdgeChannel.YIELD_SUSPEND),
            CFGEdge(BlockId(2), BlockId(4), EdgeChannel.EXCEPTION),
            CFGEdge(BlockId(1), BlockId(0), EdgeChannel.LOOP_BACK),
        ),
    )
    symbols = StubSymbolIndexView(scope_units={scope.scope_id: scope}, cfgs={scope.scope_id: graph})
    intern = SessionInternTable()
    slot = intern.intern_slot(make_var_slot_desc(scope.scope_id, "error"))
    part = MethodSafeBackwardSlicer().extract_slice(
        scope.scope_id, StmtId(6), slot, symbols, StubPointsToGraphView(), intern
    )
    assert part.included_scopes == part.entry_scopes == (scope.scope_id,)
    assert part.total_ir_stmts == 6 and not part.is_truncated
    assert symbols.get_scope_unit(scope.scope_id).stmts == statements
    assert symbols.get_cfg(scope.scope_id) is graph
    assert extract_intra_method_cone(graph, scope, StmtId(6)) == {1, 2, 4, 5, 6}
    assert not extract_intra_method_cone(graph, scope, StmtId(77))


def test_caller_chain_truncates_at_function_and_statement_budgets() -> None:
    """Budget checks admit complete functions and preserve a conservative boundary on truncation."""
    span = SourceSpan("module.py", 1, 0)
    scopes = [_scope(i, IRReturnStmt(StmtId(i + 1), span, None)) for i in range(10)]
    symbols = StubSymbolIndexView(scope_units={scope.scope_id: scope for scope in scopes})
    pt = StubPointsToGraphView(
        callers={ScopeId(i): ((ScopeId(i + 1), StmtId(i + 2)),) for i in range(9)},
        closed_scopes={ScopeId(i) for i in range(10)},
    )
    intern = SessionInternTable()
    target = intern.intern_slot(make_var_slot_desc(ScopeId(0), "result"))
    slicer = MethodSafeBackwardSlicer()
    for funcs, stmts in ((3, 4000), (25, 3)):
        result = slicer.extract_slice(
            ScopeId(0), StmtId(1), target, symbols, pt, intern, funcs, stmts
        )
        assert result.included_scopes == (0, 1, 2)
        assert result.entry_scopes == (2,)
        assert result.total_ir_stmts == 3 and result.is_truncated
        assert target in result.truncated_boundary_slots
    empty = slicer.extract_slice(ScopeId(0), StmtId(1), target, symbols, pt, intern, max_stmts=0)
    assert empty.is_truncated and not empty.included_scopes
    with pytest.raises(ValueError, match="budgets"):
        slicer.extract_slice(ScopeId(0), StmtId(1), target, symbols, pt, intern, max_funcs=0)


def test_producer_slots_and_recursive_callers_are_visited_once() -> None:
    """Scoped and anchored producers survive cycles and unknown intermediate slots."""
    span = SourceSpan("module.py", 1, 0)
    scopes = [_scope(i, IRReturnStmt(StmtId(i + 1), span, None)) for i in range(3)]
    symbols = StubSymbolIndexView(scope_units={scope.scope_id: scope for scope in scopes})
    intern = SessionInternTable()
    root = intern.intern_slot(make_var_slot_desc(ScopeId(0), "result"))
    upstream = intern.intern_slot(make_var_slot_desc(ScopeId(1), "value"))
    field = intern.intern_slot(SlotDescriptor(SlotKind.FIELD_ANY, 5, "*"))
    anchor = intern.intern_slot(make_anchor_slot_desc(StmtId(3)))
    pt = StubPointsToGraphView(
        producers={root: (upstream, field), upstream: (root,), field: (anchor,), anchor: (field,)},
        callers={ScopeId(i): ((ScopeId((i + 1) % 3), StmtId((i + 1) % 3 + 1)),) for i in range(3)},
        closed_scopes={ScopeId(i) for i in range(3)},
    )
    result = MethodSafeBackwardSlicer().extract_slice(
        ScopeId(0), StmtId(1), root, symbols, pt, intern
    )
    assert result.included_scopes == (0, 1, 2)
    assert result.total_ir_stmts == 3 and not result.is_truncated
    assert result.entry_scopes == (0,)


def test_ast_view_exposes_open_static_bindings_and_callers() -> None:
    """Target-1A retains direct names while remaining open without global points-to."""
    span = SourceSpan("module.py", 1, 0)
    caller = _scope(
        0,
        IRImportStmt(StmtId(1), span, "alias", "module", "f1", 1),
        IRCallStmt(StmtId(2), span, "result", "alias", (), ()),
        IRCallStmt(StmtId(3), span, None, "unknown", (), ()),
    )
    callee = _scope(1, IRReturnStmt(StmtId(4), span, "local"))
    module = _scope(
        2, IRImportStmt(StmtId(5), span, "pkg2", "pkg2", None, 0), kind=ScopeKind.MODULE
    )
    symbols = StubSymbolIndexView(
        qualnames={"pkg.module:f1": AtomId(0), "pkg.module:f1.local": AtomId(1), "pkg2": AtomId(2)},
        scope_units={unit.scope_id: unit for unit in (caller, callee, module)},
    )
    intern = SessionInternTable()
    view = ASTDirectGraphView(symbols, intern)
    for owner, name, atom in ((0, "alias", 0), (1, "local", 1), (2, "pkg2", 2)):
        val = view.get_slot_val(intern.intern_slot(make_var_slot_desc(ScopeId(owner), name)))
        assert tuple(val.v_exact) == (atom,)
        assert intern.get_port(PortId(next(iter(val.omega_open)))).kind is OpenPortKind.EXT_OPEN_TOP
    missing = intern.intern_slot(make_var_slot_desc(ScopeId(0), "unknown"))
    assert view.get_slot_val(missing).v_exact.is_empty()
    target = intern.intern_slot(SlotDescriptor(SlotKind.RET, int(callee.scope_id), "return"))
    assert not view.get_slot_val(target).omega_open.is_empty()
    anchors = view.incoming_producers(target)
    assert anchors == (intern.intern_slot(make_anchor_slot_desc(StmtId(4))),)
    assert not view.incoming_producers(anchors[0])
    assert not view.get_slot_val(anchors[0]).omega_open.is_empty()
    assert view.callers_of_scope(callee.scope_id) == ((caller.scope_id, StmtId(2)),)
    assert not view.callers_of_scope(caller.scope_id)
    assert not view.is_all_callers_closed(callee.scope_id)
