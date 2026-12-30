"""Exercise operand and binding extraction for all lowered IR statements."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, replace
from typing import cast, get_args

import pytest

from pythonstan.graph.cfg_model import (
    BasicBlock,
    BlockId,
    CFGEdge,
    ControlFlowGraph,
    EdgeChannel,
    LoopReplayUnavailable,
    ScopeId,
    SourceSpan,
    StmtId,
)
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.utils.immutable_map import immutable_map_from_pairs

SPAN = SourceSpan("mod.py", 1, 0, 1, 4)
ID = StmtId(1)
SCOPE = ScopeId(3)
TRUE = BlockId(1)
FALSE = BlockId(2)

Case = tuple[ir.IRStmt, tuple[str, ...], tuple[str, ...]]

LEGACY_CASES: tuple[Case, ...] = (
    (ir.IRAssignConst(ID, SPAN, "answer", ir.LiteralKind.INT, 42), (), ("answer",)),
    (ir.IRCopyVar(ID, SPAN, "target", "source"), ("source",), ("target",)),
    (
        ir.IRAllocObj(ID, SPAN, "mapping", "dict", ("value", "both"), ("key", "both")),
        ("value", "both", "key"),
        ("mapping",),
    ),
    (ir.IRLoadAttr(ID, SPAN, "target", "base", "name"), ("base",), ("target",)),
    (ir.IRStoreAttr(ID, SPAN, "base", "name", "value"), ("base", "value"), ()),
    (ir.IRLoadSubscr(ID, SPAN, "target", "base", "index"), ("base", "index"), ("target",)),
    (ir.IRStoreSubscr(ID, SPAN, "base", "index", "value"), ("base", "index", "value"), ()),
    (
        ir.IRCallStmt(
            ID,
            SPAN,
            "target",
            "callee",
            (("argument", False), ("args", True)),
            (("keyword", "duplicate"), (None, "kwargs")),
        ),
        ("callee", "argument", "args", "duplicate", "kwargs"),
        ("target",),
    ),
    (ir.IRReturnStmt(ID, SPAN, "result"), ("result",), ()),
    (ir.IRYieldStmt(ID, SPAN, "resume", "item"), ("item",), ("resume",)),
    (ir.IRRaiseStmt(ID, SPAN, "error", "cause"), ("error", "cause"), ()),
    (
        ir.IRJumpCond(
            ID, SPAN, "cond", "<", ("operand", "cond"), TRUE, FALSE, "cmp_int", "rhs", "<"
        ),
        ("cond", "operand", "rhs"),
        (),
    ),
    (ir.IRGoto(ID, SPAN, TRUE), (), ()),
    (ir.IRCatchExc(ID, SPAN, "e", ("E1", "E2"), ("E2", "E3")), ("E1", "E2", "E3"), ("e",)),
    (ir.IRImportStmt(ID, SPAN, "alias", "module", "symbol", 1), (), ("alias",)),
    (
        ir.IRFuncDef(ID, SPAN, "fn", SCOPE, True, False, ("decorator", "decorator"), True),
        ("decorator",),
        ("fn",),
    ),
    (
        ir.IRClassDef(
            ID,
            SPAN,
            "cls",
            SCOPE,
            ("base",),
            "meta",
            (("metaclass", "meta"), ("option", "argument")),
            ("decorator",),
            is_dataclass=True,
            is_enum=False,
            slots_names=("slot",),
        ),
        ("base", "meta", "argument", "decorator"),
        ("cls",),
    ),
)

OP_CASES: tuple[tuple[ops.IROpStmt, tuple[str, ...], tuple[str, ...]], ...] = (
    (ops.IRBinOp(ID, SPAN, "target", ops.BinOpKind.ADD, "lhs", "rhs"), ("lhs", "rhs"), ("target",)),
    (
        ops.IRUnaryOp(ID, SPAN, "target", ops.UnaryOpKind.AWAIT, "awaited"),
        ("awaited",),
        ("target",),
    ),
    (ops.IRAugAssign(ID, SPAN, "lhs", ops.BinOpKind.MUL, "lhs", "rhs"), ("lhs", "rhs"), ("lhs",)),
    (
        ops.IRUnpackSeq(ID, SPAN, ("a",), "mid", ("b",), "src"),
        ("src",),
        ("a", "mid", "b"),
    ),
    (ops.IRWithEnter(ID, SPAN, "manager", "resource", True), ("manager",), ("resource",)),
    (ops.IRWithExit(ID, SPAN, "manager", "error", True), ("manager", "error"), ()),
    (ops.IRSuperResolve(ID, SPAN, "proxy", "cls", "receiver"), ("cls", "receiver"), ("proxy",)),
    (ops.IRYieldFromStmt(ID, SPAN, "result", "generator", True), ("generator",), ("result",)),
)


def test_all_statement_variants_are_covered() -> None:
    assert len(get_args(ir.IRStmt)) == len(LEGACY_CASES) + len(OP_CASES) == 25
    assert set(get_args(ir.IRStmt)) == {type(stmt) for stmt, _, _ in (*LEGACY_CASES, *OP_CASES)}
    assert set(get_args(ops.IROpStmt)) == {type(stmt) for stmt, _, _ in OP_CASES}
    assert len(ops.UnaryOpKind) == 8


def test_async_iteration_retains_separate_receiver_awaitable_and_item_slots() -> None:
    initial = ops.IRUnaryOp(ID, SPAN, "cursor", ops.UnaryOpKind.ITER_INIT, "stream")
    step = ops.IRUnaryOp(StmtId(2), SPAN, "pending", ops.UnaryOpKind.ITER_NEXT, "cursor")
    acquire, advance = (replace(stmt, is_async_iteration=True) for stmt in (initial, step))
    await_item = ops.IRYieldFromStmt(StmtId(3), SPAN, "item", advance.target, is_await=True)
    assert not initial.is_async_iteration and not step.is_async_iteration
    assert acquire.is_async_iteration and advance.is_async_iteration
    assert len({initial, acquire, step, advance}) == 4
    assert ops.IRUnaryOp.__match_args__ == ("stmt_id", "span", "target", "op", "operand_var")
    assert [ir.stmt_read_vars(stmt) for stmt in (acquire, advance, await_item)] == [
        ("stream",),
        ("cursor",),
        ("pending",),
    ]
    assert [ir.stmt_write_vars(stmt) for stmt in (acquire, advance, await_item)] == [
        ("cursor",),
        ("pending",),
        ("item",),
    ]
    for field_name in ("target", "is_async_iteration"):
        with pytest.raises(FrozenInstanceError):
            setattr(advance, field_name, False)


@pytest.mark.parametrize(
    "op",
    [
        op
        for op in ops.UnaryOpKind
        if op not in (ops.UnaryOpKind.ITER_INIT, ops.UnaryOpKind.ITER_NEXT)
    ],
)
def test_only_iteration_can_carry_async_iteration_provenance(op: ops.UnaryOpKind) -> None:
    with pytest.raises(ValueError, match="only valid for iterator operations"):
        ops.IRUnaryOp(ID, SPAN, "target", op, "source", is_async_iteration=True)


_LOOP_HEADER, _LOOP_NEXT, _LOOP_BODY, _LOOP_CATCH = map(BlockId, (10, 11, 12, 13))
_LOOP_MEMBERS = frozenset((_LOOP_HEADER, _LOOP_NEXT, _LOOP_BODY))
_LOOP_SPAN = SourceSpan("mod.py", 2, 0, 4, 12)
_STOP_TYPES = ("builtins.StopIteration",)
_NEXT_STEP = ops.IRUnaryOp(
    StmtId(_LOOP_NEXT), _LOOP_SPAN, "item", ops.UnaryOpKind.ITER_NEXT, "iterator"
)
_STOP_CATCH = ir.IRCatchExc(StmtId(_LOOP_CATCH), _LOOP_SPAN, None, _STOP_TYPES)
_STOP_EDGE = CFGEdge(_LOOP_NEXT, _LOOP_CATCH, EdgeChannel.EXCEPTION, caught_exc_names=_STOP_TYPES)


def _iteration_loop(
    handler: ir.IRStmt = _STOP_CATCH,
    *,
    stop_edge: CFGEdge = _STOP_EDGE,
    next_step: ir.IRStmt = _NEXT_STEP,
) -> tuple[ir.IRScopeUnit, ControlFlowGraph]:
    entry, after, error = BlockId(1), BlockId(14), BlockId(15)
    start = ir.IRAssignConst(
        StmtId(_LOOP_HEADER), _LOOP_SPAN, f"$block_{_LOOP_HEADER}", ir.LiteralKind.NONE, None
    )
    back = ir.IRGoto(StmtId(_LOOP_BODY), _LOOP_SPAN, _LOOP_HEADER)
    blocks = (
        BasicBlock(entry, ()),
        BasicBlock(_LOOP_HEADER, (start.stmt_id,), is_loop_header=True),
        BasicBlock(_LOOP_NEXT, (next_step.stmt_id,)),
        BasicBlock(_LOOP_BODY, (back.stmt_id,)),
        BasicBlock(_LOOP_CATCH, (handler.stmt_id,)),
        BasicBlock(after, ()),
        BasicBlock(error, ()),
    )
    scope = ir.IRScopeUnit(
        SCOPE,
        None,
        ir.ScopeKind.MODULE,
        "mod",
        "mod",
        "mod.py",
        None,
        (start, next_step, back, handler),
        frozenset(),
        frozenset(),
        (),
        (),
    )
    edges = (
        CFGEdge(entry, _LOOP_HEADER, EdgeChannel.NORMAL),
        CFGEdge(_LOOP_HEADER, _LOOP_NEXT, EdgeChannel.NORMAL),
        CFGEdge(_LOOP_NEXT, _LOOP_BODY, EdgeChannel.NORMAL),
        CFGEdge(_LOOP_BODY, _LOOP_HEADER, EdgeChannel.LOOP_BACK),
        CFGEdge(_LOOP_CATCH, after, EdgeChannel.NORMAL),
        stop_edge,
    )
    graph = ControlFlowGraph(
        SCOPE,
        entry,
        after,
        error,
        blocks,
        immutable_map_from_pairs((block.block_id, block) for block in blocks),
        immutable_map_from_pairs(
            (block.block_id, tuple(edge for edge in edges if edge.src == block.block_id))
            for block in blocks
        ),
        immutable_map_from_pairs(
            (block.block_id, tuple(edge for edge in edges if edge.dst == block.block_id))
            for block in blocks
        ),
    )
    return scope, graph


def test_loop_replay_accepts_proven_iterator_exhaustion_control() -> None:
    scope, graph = _iteration_loop()
    assert ir.loop_replay_body(scope, graph, _LOOP_HEADER, _LOOP_MEMBERS) == scope.stmts[:-1]


def test_async_advance_cannot_authenticate_a_synchronous_loop_exit() -> None:
    advance = replace(_NEXT_STEP, is_async_iteration=True)
    scope, graph = _iteration_loop(next_step=advance)
    assert not ops.is_iterator_advance(advance, _LOOP_SPAN)
    assert (
        ops.header_iteration_step(
            graph, _LOOP_HEADER, _LOOP_MEMBERS, {advance.stmt_id: advance}, _LOOP_SPAN
        )
        is None
    )
    with pytest.raises(LoopReplayUnavailable, match="unreplayed_loop_exit:13"):
        ir.loop_replay_body(scope, graph, _LOOP_HEADER, _LOOP_MEMBERS)


@pytest.mark.parametrize(
    "handler",
    [
        replace(_STOP_CATCH, target_var="error"),
        replace(_STOP_CATCH, exc_type_vars=("StopIteration",)),
        replace(_STOP_CATCH, exc_type_vars=("builtins.StopIteration", "builtins.ValueError")),
        replace(_STOP_CATCH, caught_type_vars=("user_handler",)),
        replace(_STOP_CATCH, span=replace(_LOOP_SPAN, end_col=11)),
        ir.IRYieldStmt(_STOP_CATCH.stmt_id, _LOOP_SPAN, None, "item"),
        ir.IRRaiseStmt(_STOP_CATCH.stmt_id, _LOOP_SPAN, "error", None),
        ir.IRAssignConst(_STOP_CATCH.stmt_id, _LOOP_SPAN, "payload", ir.LiteralKind.INT, 1),
    ],
)
def test_loop_replay_rejects_other_off_loop_work(handler: ir.IRStmt) -> None:
    scope, graph = _iteration_loop(handler)
    with pytest.raises(LoopReplayUnavailable, match="unreplayed_loop_exit:13"):
        ir.loop_replay_body(scope, graph, _LOOP_HEADER, _LOOP_MEMBERS)


@pytest.mark.parametrize(
    "edge",
    [
        CFGEdge(_LOOP_NEXT, _LOOP_CATCH, EdgeChannel.NORMAL),
        CFGEdge(_LOOP_NEXT, _LOOP_CATCH, EdgeChannel.YIELD_SUSPEND),
        CFGEdge(_LOOP_NEXT, _LOOP_CATCH, EdgeChannel.EXCEPTION),
        CFGEdge(
            _LOOP_NEXT,
            _LOOP_CATCH,
            EdgeChannel.EXCEPTION,
            guard_polarity=True,
            caught_exc_names=_STOP_TYPES,
        ),
        CFGEdge(BlockId(1), _LOOP_CATCH, EdgeChannel.EXCEPTION, caught_exc_names=_STOP_TYPES),
    ],
)
def test_loop_replay_rejects_unproved_exhaustion_edge(edge: CFGEdge) -> None:
    scope, graph = _iteration_loop(stop_edge=edge)
    with pytest.raises(LoopReplayUnavailable, match="unreplayed_loop_exit:13"):
        ir.loop_replay_body(scope, graph, _LOOP_HEADER, _LOOP_MEMBERS)


def test_loop_replay_requires_matching_edges_and_terminal_iterator() -> None:
    scope, graph = _iteration_loop()
    step = graph.get_block(_LOOP_NEXT)
    stop = graph.get_block(_LOOP_CATCH)
    bad_layouts = (
        replace(graph, out_edges=graph.out_edges.remove(_LOOP_NEXT)),
        replace(
            graph,
            out_edges=graph.out_edges.put(
                _LOOP_NEXT,
                (*graph.succs(_LOOP_NEXT), CFGEdge(_LOOP_NEXT, _LOOP_CATCH, EdgeChannel.NORMAL)),
            ),
        ),
        replace(
            graph,
            block_index=graph.block_index.put(
                _LOOP_NEXT, replace(step, stmts=(*step.stmts, StmtId(_LOOP_BODY)))
            ),
        ),
        replace(
            graph,
            block_index=graph.block_index.put(
                _LOOP_CATCH, replace(stop, stmts=(*stop.stmts, StmtId(_LOOP_BODY)))
            ),
        ),
    )
    for broken in bad_layouts:
        with pytest.raises(LoopReplayUnavailable, match="unreplayed_loop_exit:13"):
            ir.loop_replay_body(scope, broken, _LOOP_HEADER, _LOOP_MEMBERS)
    other_op, graph = _iteration_loop(next_step=replace(_NEXT_STEP, op=ops.UnaryOpKind.AWAIT))
    with pytest.raises(LoopReplayUnavailable, match="unreplayed_loop_exit:13"):
        ir.loop_replay_body(other_op, graph, _LOOP_HEADER, _LOOP_MEMBERS)


_OPERAND_SPAN = SourceSpan("mod.py", 2, 9, 2, 17)
_ARGUMENT = ir.IRAssignConst(
    StmtId(3), SourceSpan("mod.py", 2, 15, 2, 16), "$arg", ir.LiteralKind.INT, 3
)
_MAKE_RANGE = ir.IRCallStmt(StmtId(4), _OPERAND_SPAN, "$range", "range", (("$arg", False),), ())
_ITERATOR_INIT = ops.IRUnaryOp(
    StmtId(6), _OPERAND_SPAN, "iterator", ops.UnaryOpKind.ITER_INIT, "$range"
)


def _loop_with_setup(
    *extra: CFGEdge,
    initial: ops.IRUnaryOp = _ITERATOR_INIT,
) -> tuple[ir.IRScopeUnit, ControlFlowGraph]:
    scope, graph = _iteration_loop()
    prefix = (_ARGUMENT, _MAKE_RANGE, initial)
    blocks = (
        *graph.blocks[:1],
        *(BasicBlock(BlockId(stmt.stmt_id), (stmt.stmt_id,)) for stmt in prefix),
        *graph.blocks[1:],
    )
    earlier_edges = (
        CFGEdge(graph.entry_block, BlockId(_ARGUMENT.stmt_id), EdgeChannel.NORMAL),
        CFGEdge(BlockId(_ARGUMENT.stmt_id), BlockId(_MAKE_RANGE.stmt_id), EdgeChannel.NORMAL),
        CFGEdge(BlockId(_MAKE_RANGE.stmt_id), BlockId(initial.stmt_id), EdgeChannel.NORMAL),
        CFGEdge(BlockId(initial.stmt_id), _LOOP_HEADER, EdgeChannel.NORMAL),
        CFGEdge(BlockId(_MAKE_RANGE.stmt_id), graph.uncaught_exc_exit_block, EdgeChannel.EXCEPTION),
        CFGEdge(BlockId(initial.stmt_id), graph.uncaught_exc_exit_block, EdgeChannel.EXCEPTION),
    )
    edges = (
        *earlier_edges,
        *(edge for block in graph.blocks[1:] for edge in graph.succs(block.block_id)),
        *extra,
    )
    return replace(scope, stmts=(*prefix, *scope.stmts)), replace(
        graph,
        blocks=blocks,
        block_index=immutable_map_from_pairs((block.block_id, block) for block in blocks),
        out_edges=immutable_map_from_pairs(
            (block.block_id, tuple(edge for edge in edges if edge.src == block.block_id))
            for block in blocks
        ),
        in_edges=immutable_map_from_pairs(
            (block.block_id, tuple(edge for edge in edges if edge.dst == block.block_id))
            for block in blocks
        ),
    )


def test_loop_replay_accounts_for_the_bound_iterator_operand_before_entry() -> None:
    scope, graph = _loop_with_setup()
    assert ir.loop_replay_body(scope, graph, _LOOP_HEADER, _LOOP_MEMBERS) == scope.stmts[3:-1]


def test_sync_loop_replay_does_not_account_for_async_iterator_acquisition() -> None:
    scope, graph = _loop_with_setup(initial=replace(_ITERATOR_INIT, is_async_iteration=True))
    with pytest.raises(LoopReplayUnavailable, match="unreplayed_loop_exit:3"):
        ir.loop_replay_body(scope, graph, _LOOP_HEADER, _LOOP_MEMBERS)


def test_sync_iterator_setup_does_not_claim_async_operand_producers() -> None:
    scope, graph = _loop_with_setup()
    async_operand = ops.IRUnaryOp(
        _MAKE_RANGE.stmt_id,
        _MAKE_RANGE.span,
        "$range",
        ops.UnaryOpKind.ITER_INIT,
        "$arg",
        is_async_iteration=True,
    )
    candidate = replace(scope, stmts=(scope.stmts[0], async_operand, *scope.stmts[2:]))
    with pytest.raises(LoopReplayUnavailable, match="unreplayed_loop_exit:3"):
        ir.loop_replay_body(candidate, graph, _LOOP_HEADER, _LOOP_MEMBERS)
    prefix = {stmt.stmt_id: stmt for stmt in scope.stmts[:3]}
    assert not ops.iterator_setup_sites(
        graph,
        _LOOP_HEADER,
        _LOOP_MEMBERS,
        replace(_NEXT_STEP, is_async_iteration=True),
        prefix,
        ir.stmt_read_vars,
        ir.stmt_write_vars,
    )


@pytest.mark.parametrize(
    "operand",
    [
        replace(_ARGUMENT, target="unrelated"),
        replace(_ARGUMENT, span=SourceSpan("mod.py", 2, 6, 2, 7)),
        replace(_ARGUMENT, span=replace(_ARGUMENT.span, file_path="other.py")),
        ops.IRUnaryOp(_ARGUMENT.stmt_id, _ARGUMENT.span, "$arg", ops.UnaryOpKind.AWAIT, "stream"),
        ir.IRYieldStmt(_ARGUMENT.stmt_id, _ARGUMENT.span, "$arg", "item"),
        ir.IRRaiseStmt(_ARGUMENT.stmt_id, _ARGUMENT.span, "problem", None),
    ],
)
def test_loop_replay_rejects_unrelated_or_nonordinary_setup(operand: ir.IRStmt) -> None:
    scope, graph = _loop_with_setup()
    candidate = replace(scope, stmts=(operand, *scope.stmts[1:]))
    with pytest.raises(LoopReplayUnavailable, match="unreplayed_loop_exit:3"):
        ir.loop_replay_body(candidate, graph, _LOOP_HEADER, _LOOP_MEMBERS)


def test_loop_replay_requires_the_setup_statement_to_precede_the_header() -> None:
    scope, graph = _loop_with_setup()
    arg, call, initial, header, *rest = scope.stmts
    forged = replace(scope, stmts=(call, initial, header, arg, *rest))
    with pytest.raises(LoopReplayUnavailable, match="unreplayed_loop_exit:3"):
        ir.loop_replay_body(forged, graph, _LOOP_HEADER, _LOOP_MEMBERS)


def test_loop_replay_requires_the_compiler_header_identity_for_setup() -> None:
    scope, graph = _loop_with_setup()
    arg, call, initial, header, *rest = scope.stmts
    assert isinstance(header, ir.IRAssignConst)
    misplaced = replace(header, stmt_id=StmtId(9))
    target = graph.get_block(_LOOP_HEADER)
    fake_header = replace(target, stmts=(misplaced.stmt_id,))
    forged = replace(scope, stmts=(arg, call, initial, misplaced, *rest))
    indexed = replace(graph, block_index=graph.block_index.put(_LOOP_HEADER, fake_header))
    with pytest.raises(LoopReplayUnavailable, match="unreplayed_loop_exit:3"):
        ir.loop_replay_body(forged, indexed, _LOOP_HEADER, _LOOP_MEMBERS)


def test_loop_replay_requires_matching_iterator_binding() -> None:
    scope, graph = _loop_with_setup(initial=replace(_ITERATOR_INIT, target="other"))
    with pytest.raises(LoopReplayUnavailable, match="unreplayed_loop_exit:3"):
        ir.loop_replay_body(scope, graph, _LOOP_HEADER, _LOOP_MEMBERS)


@pytest.mark.parametrize(
    "edge",
    [
        CFGEdge(BlockId(4), BlockId(14), EdgeChannel.NORMAL),
        CFGEdge(BlockId(4), _LOOP_HEADER, EdgeChannel.EXCEPTION),
        CFGEdge(BlockId(1), _LOOP_HEADER, EdgeChannel.NORMAL),
    ],
)
def test_loop_replay_keeps_ambiguous_setup_and_side_entries_outside(edge: CFGEdge) -> None:
    scope, graph = _loop_with_setup(edge)
    with pytest.raises(LoopReplayUnavailable, match="unreplayed_loop_exit:3"):
        ir.loop_replay_body(scope, graph, _LOOP_HEADER, _LOOP_MEMBERS)


@pytest.mark.parametrize(("stmt", "reads", "writes"), (*LEGACY_CASES, *OP_CASES))
def test_statement_variable_access(
    stmt: ir.IRStmt, reads: tuple[str, ...], writes: tuple[str, ...]
) -> None:
    assert ir.stmt_read_vars(stmt) == reads
    assert ir.stmt_write_vars(stmt) == writes


def test_subscript_delete_uses_captured_operands_and_keeps_ordinary_call_shape() -> None:
    arguments = (("base", False), ("key", False))
    legacy = ir.IRCallStmt(ID, SPAN, None, "$opaque_Delete", arguments, ())
    typed = ir.IRCallStmt(
        ID,
        SPAN,
        None,
        "$opaque_Delete",
        arguments,
        (),
        subscript_delete=ir.SubscriptDeleteOperands("captured_base", "key"),
    )
    assert legacy.subscript_delete is None
    assert typed.pos_args == legacy.pos_args
    assert ir.stmt_read_vars(legacy) == ("$opaque_Delete", "base", "key")
    assert ir.stmt_read_vars(typed) == ("$opaque_Delete", "captured_base", "key")
    assert ir.stmt_write_vars(typed) == ()


@pytest.mark.parametrize("callee,index_star", [("delete", False), ("$opaque_Delete", True)])
def test_subscript_delete_evidence_rejects_non_delete_calls(callee: str, index_star: bool) -> None:
    with pytest.raises(ValueError, match="subscript deletion evidence"):
        ir.IRCallStmt(
            ID,
            SPAN,
            None,
            callee,
            (("base", False), ("key", index_star)),
            (),
            subscript_delete=ir.SubscriptDeleteOperands("base", "key"),
        )


def test_deferred_generator_body_keeps_only_the_captured_iterator() -> None:
    allocation = ir.IRCallStmt(
        ID,
        SPAN,
        "stream",
        "$opaque_GeneratorExp",
        (("iterator", False),),
        (),
        generator_body=SCOPE,
    )
    assert allocation.generator_body == SCOPE
    assert ir.stmt_read_vars(allocation) == ("$opaque_GeneratorExp", "iterator")
    assert ir.stmt_write_vars(allocation) == ("stream",)
    for invalid in (("maker", False), ("$opaque_GeneratorExp", True)):
        function, starred = invalid
        with pytest.raises(ValueError, match="generator"):
            ir.IRCallStmt(
                ID, SPAN, "stream", function, (("iterator", starred),), (), generator_body=SCOPE
            )


@pytest.mark.parametrize(("stmt", "reads", "writes"), OP_CASES)
def test_new_operation_is_immutable_and_hashable(
    stmt: ops.IROpStmt, reads: tuple[str, ...], writes: tuple[str, ...]
) -> None:
    assert ops.ops_read_vars(stmt) == reads
    assert ops.ops_write_vars(stmt) == writes
    assert {stmt: "operation"}[stmt] == "operation"
    assert not hasattr(stmt, "__dict__")
    with pytest.raises(FrozenInstanceError):
        stmt.stmt_id = StmtId(5)


@pytest.mark.parametrize(
    ("stmt", "reads", "writes"),
    [
        (ops.IRBinOp(ID, SPAN, "v", ops.BinOpKind.EQ, "input", "input"), ("input",), ("v",)),
        (ops.IRUnpackSeq(ID, SPAN, ("a",), None, ("a",), "src"), ("src",), ("a", "a")),
        (ops.IRWithEnter(ID, SPAN, "manager", None), ("manager",), ()),
        (ops.IRWithExit(ID, SPAN, "manager", None), ("manager",), ()),
        (ops.IRYieldFromStmt(ID, SPAN, None, "generator"), ("generator",), ()),
    ],
)
def test_absent_optional_bindings_and_operand_order(
    stmt: ops.IROpStmt, reads: tuple[str, ...], writes: tuple[str, ...]
) -> None:
    assert ir.stmt_read_vars(stmt) == reads
    assert ir.stmt_write_vars(stmt) == writes


def test_extended_fields_default_for_existing_positional_constructors() -> None:
    jump = ir.IRJumpCond(ID, SPAN, "cond", "truth", (), TRUE, FALSE)
    catch = ir.IRCatchExc(ID, SPAN, None, ())
    copy = ir.IRCopyVar(ID, SPAN, "new", "old")
    func = ir.IRFuncDef(ID, SPAN, "fn", SCOPE, False, True)
    klass = ir.IRClassDef(ID, SPAN, "cls", SCOPE, (), None)
    scope = ir.IRScopeUnit(
        SCOPE,
        None,
        ir.ScopeKind.MODULE,
        "mod",
        "mod",
        "mod.py",
        None,
        (),
        frozenset(),
        frozenset(),
        (),
        (),
    )
    assert (jump.pred_kind_name, jump.rhs_var, jump.cmp_op) == ("truth", None, "")
    assert catch.caught_type_vars == ()
    assert not copy.may_read_unbound
    binding_load = ir.IRCopyVar(ID, SPAN, "new", "old", may_read_unbound=True)
    assert ir.stmt_read_vars(binding_load) == ("old",)
    assert ir.stmt_write_vars(binding_load) == ("new",)
    assert (func.is_generator, func.decorator_vars, func.is_coroutine) == (True, (), False)
    assert (klass.keyword_vars, klass.decorator_vars) == ((), ())
    assert (klass.is_dataclass, klass.is_enum, klass.slots_names) == (False, False, None)
    assert (scope.cell_vars, scope.free_vars) == (frozenset(), frozenset())
    assert (scope.is_comprehension, scope.exported_all) == (False, None)

    assert scope.eager_call_owner is None
    assert scope.compiler_only_dispatch_ids == frozenset()


def test_eager_call_metadata_separates_source_dispatch_from_bookkeeping() -> None:
    host_call = ir.IRCallStmt(StmtId(10), SPAN, "rhs", "eager_body", (("cursor", False),), ())
    source_call = ir.IRCallStmt(StmtId(11), SPAN, None, "append", (("item", False),), ())
    result_append = replace(source_call, stmt_id=StmtId(12))
    result_lookup = ir.IRLoadAttr(StmtId(13), SPAN, "append", "result", "append")
    advance = ops.IRUnaryOp(StmtId(14), SPAN, "item", ops.UnaryOpKind.ITER_NEXT, ".0")
    host = ir.IRScopeUnit(
        ScopeId(0),
        None,
        ir.ScopeKind.FUNCTION,
        "mod.host",
        "mod",
        "mod.py",
        None,
        (host_call,),
        frozenset({"cursor", "rhs"}),
        frozenset(),
        (),
        (),
        frozenset(),
        frozenset(),
        False,
        None,
        compiler_only_dispatch_ids=frozenset({host_call.stmt_id}),
    )
    body_statements = (advance, result_lookup, source_call, result_append)
    child = replace(
        host,
        scope_id=SCOPE,
        parent_scope_id=host.scope_id,
        qualname="mod.host.<locals>.eager_body",
        param_sig=ir.ParamSigSpec((".0",), (), None, (), None, ()),
        stmts=body_statements,
        local_vars=frozenset({".0", "item", "result"}),
        is_comprehension=True,
        eager_call_owner=host.scope_id,
        compiler_only_dispatch_ids=frozenset({result_lookup.stmt_id, result_append.stmt_id}),
    )
    assert host.eager_call_owner is None
    assert host.compiler_only_dispatch_ids == {host_call.stmt_id}
    assert child.eager_call_owner == child.parent_scope_id == ScopeId(0)
    assert child.scope_id == SCOPE and child.qualname == "mod.host.<locals>.eager_body"
    assert child.stmts is body_statements and child.local_vars == {".0", "item", "result"}
    assert source_call == replace(result_append, stmt_id=source_call.stmt_id)
    assert child.compiler_only_dispatch_ids == {result_lookup.stmt_id, result_append.stmt_id}
    assert child.compiler_only_dispatch_ids.isdisjoint({advance.stmt_id, source_call.stmt_id})
    assert ir.stmt_read_vars(advance) == (".0",) and ir.stmt_write_vars(advance) == ("item",)
    assert ir.stmt_read_vars(source_call) == ("append", "item")
    assert {child: "semantic metadata"}[child] == "semantic metadata"
    for field_name in ("eager_call_owner", "compiler_only_dispatch_ids"):
        with pytest.raises(FrozenInstanceError):
            setattr(child, field_name, None)


def test_operator_kinds_match_the_ir_contract() -> None:
    assert [member.value for member in ops.BinOpKind] == [
        "+",
        "-",
        "*",
        "/",
        "//",
        "%",
        "**",
        "<<",
        ">>",
        "|",
        "^",
        "&",
        "@",
        "==",
        "!=",
        "<",
        "<=",
        ">",
        ">=",
        "is",
        "is_not",
        "in",
        "not_in",
    ]
    assert [member.value for member in ops.UnaryOpKind] == [
        "not",
        "+",
        "-",
        "~",
        "truth",
        "iter_init",
        "iter_next",
        "await",
    ]


def test_non_statements_fail_the_exhaustive_dispatch() -> None:
    invalid = cast("ir.IRStmt", object())
    with pytest.raises(AssertionError, match="Expected code to be unreachable"):
        ir.stmt_read_vars(invalid)
    with pytest.raises(AssertionError, match="Expected code to be unreachable"):
        ir.stmt_write_vars(invalid)
