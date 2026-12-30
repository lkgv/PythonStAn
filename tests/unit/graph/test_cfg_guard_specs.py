"""Exercise the immutable guard contract across all predicate polarities."""

import ast
from collections.abc import Iterable
from dataclasses import FrozenInstanceError, replace

import pytest

from pythonstan.graph.cfg_model import (
    BasicBlock,
    BlockId,
    CFGEdge,
    ControlFlowGraph,
    EdgeChannel,
    EdgeGuardSpec,
    GuardPredKind,
    LoopReplayUnavailable,
    ScopeId,
    SourceSpan,
    StmtId,
    build_statement_cfg,
    clone_cfg_edge_shallow,
    extract_ast_span,
    loop_preheader_chain,
    natural_loop_members,
    replay_lexical_exit_members,
    replay_loop_edge_states,
    replay_loop_paths,
)
from pythonstan.utils.immutable_map import ImmutableMap, immutable_map_from_pairs

_PREDICATE_KINDS = (
    ("TRUTH", "truth"),
    ("IS_NONE", "is_none"),
    ("IS_NOT_NONE", "is_not_none"),
    ("ISINSTANCE", "isinstance"),
    ("ISSUBCLASS", "issubclass"),
    ("TYPE_IS", "type_is"),
    ("CALLABLE", "callable"),
    ("HASATTR", "hasattr"),
    ("IN_CONTAINER", "in_container"),
    ("EQ_CONST", "eq_const"),
    ("CMP_ORDER", "cmp_order"),
)


def test_statement_cfg_retains_block_and_edge_order_with_duplicates() -> None:
    entry, first, second, normal, uncaught = map(BlockId, (0, 9, 4, 20, 21))
    initial = CFGEdge(entry, first, EdgeChannel.NORMAL)
    caught = CFGEdge(first, uncaught, EdgeChannel.EXCEPTION, caught_exc_names=("ValueError",))
    direct = CFGEdge(first, second, EdgeChannel.NORMAL, guard_var="x", guard_polarity=True)
    loop = CFGEdge(second, first, EdgeChannel.LOOP_BACK)
    stop = CFGEdge(second, normal, EdgeChannel.NORMAL)
    edges = (initial, caught, direct, loop, direct, stop)
    graph = build_statement_cfg(ScopeId(9), entry, normal, uncaught, (first, second, first), edges)
    assert tuple(block.block_id for block in graph.blocks) == (
        entry,
        first,
        second,
        first,
        normal,
        uncaught,
    )
    assert graph.get_block(first) == BasicBlock(first, (StmtId(first),), True)
    assert graph.get_block(second) == BasicBlock(second, (StmtId(second),))
    assert graph.succs(first) == (caught, direct, direct)
    assert graph.preds(first) == (initial, loop)
    assert graph.preds(second) == (direct, direct)
    assert graph.succs(uncaught) == () and graph.preds(entry) == ()


@pytest.mark.parametrize("return_channel", tuple(EdgeChannel))
def test_cfg_revisit_checks_every_possible_return_channel(return_channel: EdgeChannel) -> None:
    entry, first, second, normal, uncaught = map(BlockId, range(5))
    edges = (
        CFGEdge(entry, first, EdgeChannel.NORMAL),
        CFGEdge(first, second, EdgeChannel.NORMAL),
        CFGEdge(second, first, return_channel),
        CFGEdge(second, normal, EdgeChannel.NORMAL),
    )
    graph = build_statement_cfg(ScopeId(0), entry, normal, uncaught, (first, second), edges)
    assert graph.can_revisit(first) and graph.can_revisit(second)
    assert not graph.can_revisit(entry) and not graph.can_revisit(normal)


def test_empty_statement_cfg_retains_distinct_exit_blocks() -> None:
    entry, normal, uncaught = map(BlockId, range(3))
    edge = CFGEdge(entry, normal, EdgeChannel.NORMAL)
    graph = build_statement_cfg(ScopeId(0), entry, normal, uncaught, (), (edge,))
    assert graph.blocks == (BasicBlock(entry, ()), BasicBlock(normal, ()), BasicBlock(uncaught, ()))
    assert graph.succs(entry) == (edge,) and graph.preds(normal) == (edge,)
    assert graph.preds(uncaught) == ()


@pytest.mark.parametrize("invalid_source", (True, False))
def test_statement_cfg_rejects_edges_referencing_absent_blocks(invalid_source: bool) -> None:
    entry, normal, uncaught, absent = map(BlockId, range(4))
    src, dst = (absent, normal) if invalid_source else (entry, absent)
    with pytest.raises(KeyError, match=str(absent)):
        build_statement_cfg(
            ScopeId(0), entry, normal, uncaught, (), (CFGEdge(src, dst, EdgeChannel.NORMAL),)
        )


@pytest.mark.parametrize(
    ("variant", "length"),
    (
        ("linear", 3),
        ("extra_entry", 0),
        ("branch", 1),
        ("caught_inside", 1),
        ("guarded", 0),
        ("cloned_edge", 0),
    ),
)
def test_loop_preheader_chain_follows_only_the_real_unbranched_entry(
    variant: str, length: int
) -> None:
    entry, argument, initial, header, latch, done, raised, alternate = map(BlockId, range(8))
    order = (entry, argument, initial, header, latch, done, raised, alternate)
    blocks = tuple(BasicBlock(block, (), block == header) for block in order)
    enter = CFGEdge(initial, header, EdgeChannel.NORMAL)
    if variant == "guarded":
        enter = replace(enter, guard_var="predicate", guard_polarity=True)
    edges = [
        CFGEdge(entry, argument, EdgeChannel.NORMAL),
        CFGEdge(argument, initial, EdgeChannel.NORMAL),
        enter,
        CFGEdge(header, latch, EdgeChannel.NORMAL),
        CFGEdge(header, done, EdgeChannel.NORMAL),
        CFGEdge(latch, header, EdgeChannel.LOOP_BACK),
        CFGEdge(initial, raised, EdgeChannel.EXCEPTION),
    ]
    if variant == "extra_entry":
        edges.append(CFGEdge(alternate, header, EdgeChannel.NORMAL))
    if variant == "branch":
        edges.append(CFGEdge(argument, alternate, EdgeChannel.NORMAL))
    if variant == "caught_inside":
        edges.append(CFGEdge(argument, latch, EdgeChannel.EXCEPTION))
    outgoing = [
        replace(edge) if variant == "cloned_edge" and edge is enter else edge for edge in edges
    ]
    graph = ControlFlowGraph(
        ScopeId(1),
        entry,
        done,
        raised,
        blocks,
        immutable_map_from_pairs((block.block_id, block) for block in blocks),
        immutable_map_from_pairs(
            (bid, tuple(e for e in outgoing if e.src == bid)) for bid in order
        ),
        immutable_map_from_pairs((bid, tuple(e for e in edges if e.dst == bid)) for bid in order),
    )
    chain = loop_preheader_chain(graph, header, frozenset({header, latch}))
    assert tuple(block.block_id for block in chain) == (initial, argument, entry)[:length]


def test_predicate_enum_is_complete() -> None:
    assert tuple((kind.name, kind.value) for kind in GuardPredKind) == _PREDICATE_KINDS


@pytest.mark.parametrize("kind", tuple(GuardPredKind))
@pytest.mark.parametrize("polarity", (True, False))
def test_guard_round_trips_through_shallow_clone(kind: GuardPredKind, polarity: bool) -> None:
    jump = StmtId(5)
    spec = EdgeGuardSpec(jump, kind, polarity, "subject", "operand", "<=")
    same = EdgeGuardSpec(jump, kind, polarity, "subject", "operand", "<=")
    other = replace(spec, polarity=not polarity)
    edge = CFGEdge(BlockId(1), BlockId(2), EdgeChannel.NORMAL, "subject", polarity, (), spec)
    clone = clone_cfg_edge_shallow(edge, BlockId(3), BlockId(4))

    assert spec == same
    assert hash(spec) == hash(same)
    assert {spec, same, other} == {spec, other}
    assert spec != other
    assert clone == CFGEdge(
        BlockId(3), BlockId(4), EdgeChannel.NORMAL, "subject", polarity, (), same
    )
    assert clone.guard_spec is spec
    assert hash(clone) == hash(replace(clone, guard_spec=same))
    assert clone != replace(clone, guard_spec=other)


def test_compatibility_and_frozen_guards() -> None:
    src, dst = BlockId(1), BlockId(2)
    legacy = CFGEdge(src, dst, EdgeChannel.EXCEPTION, "old_var", False, ("ValueError",))
    bare = CFGEdge(src, dst, EdgeChannel.NORMAL, False)
    spec = EdgeGuardSpec(StmtId(1), GuardPredKind.TRUTH, True, "flag")

    assert (legacy.guard_var, legacy.guard_polarity, legacy.caught_exc_names) == (
        "old_var",
        False,
        ("ValueError",),
    )
    assert bare == CFGEdge(src, dst, EdgeChannel.NORMAL, guard_polarity=False)
    assert bare.guard_var is None
    assert not hasattr(spec, "__dict__") and not hasattr(legacy, "__dict__")
    assert spec.rhs_var is None and spec.cmp_op == ""
    with pytest.raises(FrozenInstanceError):
        spec.__setattr__("polarity", False)
    with pytest.raises(FrozenInstanceError):
        legacy.__setattr__("src", dst)


def test_sorting_guards_when_legacy_fields_tie() -> None:
    bare = CFGEdge(BlockId(1), BlockId(2), EdgeChannel.NORMAL)
    truth = EdgeGuardSpec(StmtId(5), GuardPredKind.TRUTH, False, "value")
    absent_rhs = replace(bare, guard_spec=truth)
    empty_rhs = replace(bare, guard_spec=replace(truth, rhs_var=""))
    positive = replace(bare, guard_spec=replace(truth, polarity=True))
    comparison = replace(bare, guard_spec=replace(truth, pred_kind=GuardPredKind.CMP_ORDER))

    assert sorted((positive, empty_rhs, absent_rhs, bare, comparison)) == [
        bare,
        comparison,
        absent_rhs,
        empty_rhs,
        positive,
    ]
    assert len({bare, comparison, absent_rhs, empty_rhs, positive}) == 5
    assert hash(absent_rhs) == hash(replace(bare, guard_spec=replace(truth)))
    assert clone_cfg_edge_shallow(absent_rhs, bare.src, bare.dst).guard_spec is truth


def test_guarded_graph_traversal_and_channel_queries() -> None:
    entry, yes, no, end, uncaught = [BlockId(index) for index in range(5)]
    spec = EdgeGuardSpec(StmtId(5), GuardPredKind.TRUTH, True, "flag")
    then = CFGEdge(entry, yes, EdgeChannel.NORMAL, guard_spec=spec)
    otherwise = CFGEdge(entry, no, EdgeChannel.NORMAL, guard_spec=replace(spec, polarity=False))
    loop = CFGEdge(end, no, EdgeChannel.LOOP_BACK)
    raised = CFGEdge(no, uncaught, EdgeChannel.EXCEPTION, caught_exc_names=("ValueError",))
    edges = (
        then,
        otherwise,
        CFGEdge(yes, end, EdgeChannel.NORMAL),
        CFGEdge(no, end, EdgeChannel.NORMAL),
        loop,
        raised,
    )
    blocks = (
        BasicBlock(entry, (spec.jump_stmt_id,)),
        BasicBlock(yes, (StmtId(6),)),
        BasicBlock(no, (StmtId(7),), is_loop_header=True),
        BasicBlock(end, ()),
        BasicBlock(uncaught, ()),
    )
    block_index = ImmutableMap[BlockId, BasicBlock].empty()
    outgoing = ImmutableMap[BlockId, tuple[CFGEdge, ...]].empty()
    incoming = ImmutableMap[BlockId, tuple[CFGEdge, ...]].empty()
    for block in blocks:
        block_index = block_index.put(block.block_id, block)
        outgoing = outgoing.put(block.block_id, tuple(e for e in edges if e.src == block.block_id))
        incoming = incoming.put(block.block_id, tuple(e for e in edges if e.dst == block.block_id))
    graph = ControlFlowGraph(
        ScopeId(0), entry, end, uncaught, blocks, block_index, outgoing, incoming
    )

    assert graph.get_block(entry).stmts == (StmtId(5),)
    assert graph.get_block(no).is_loop_header
    assert graph.succs(entry) == (then, otherwise)
    assert graph.succs(no, EdgeChannel.EXCEPTION) == (raised,)
    assert graph.preds(no, EdgeChannel.LOOP_BACK) == (loop,)
    assert graph.preds(uncaught) == (raised,)
    assert graph.succs(uncaught) == graph.preds(entry) == ()
    assert graph.reverse_postorder() == (entry, yes, no, end, uncaught)
    with pytest.raises(KeyError, match="Missing block 99"):
        graph.get_block(BlockId(99))


def test_source_span_coordinates_and_invalid_starts() -> None:
    assert extract_ast_span(ast.parse("ready").body[0], "x.py") == SourceSpan("x.py", 1, 0, 1, 5)
    assert extract_ast_span(ast.Pass(), "x.py") == SourceSpan("x.py", 0, 0)
    for line, column in ((-1, 0), (0, -1)):
        with pytest.raises(ValueError, match="nonnegative"):
            SourceSpan("x.py", line, column)


@pytest.mark.parametrize(
    "variant",
    ("ordinary", "unordered", "no_backedge", "no_exit", "unchecked_exception", "side_entry"),
)
def test_ordered_loop_path_replay(variant: str) -> None:
    entry, header, left, right, merge, end, uncaught = map(BlockId, range(7))
    order = (entry, header, left, right, merge, end, uncaught)
    if variant == "unordered":
        order = (entry, header, merge, left, right, end, uncaught)
    blocks = tuple(BasicBlock(bid, (), bid == header) for bid in order)
    edges = [
        CFGEdge(entry, header, EdgeChannel.NORMAL),
        CFGEdge(header, left, EdgeChannel.NORMAL),
        CFGEdge(header, right, EdgeChannel.NORMAL),
        CFGEdge(left, merge, EdgeChannel.NORMAL),
        CFGEdge(right, merge, EdgeChannel.NORMAL),
        CFGEdge(left, uncaught, EdgeChannel.EXCEPTION),
    ]
    if variant != "no_backedge":
        edges.append(CFGEdge(merge, header, EdgeChannel.LOOP_BACK))
    if variant != "no_exit":
        edges.append(CFGEdge(header, end, EdgeChannel.NORMAL))
    if variant == "side_entry":
        edges.append(CFGEdge(entry, left, EdgeChannel.NORMAL))
    blocks_by_id = {block.block_id: block for block in blocks}
    graph = ControlFlowGraph(
        ScopeId(0),
        entry,
        end,
        uncaught,
        blocks,
        immutable_map_from_pairs(blocks_by_id.items()),
        immutable_map_from_pairs((bid, tuple(e for e in edges if e.src == bid)) for bid in order),
        immutable_map_from_pairs((bid, tuple(e for e in edges if e.dst == bid)) for bid in order),
    )
    structural_failure = {
        "no_backedge": "missing_loop_backedge",
        "side_entry": "loop_has_side_entry",
    }.get(variant)
    exception_blocks = frozenset() if variant == "unchecked_exception" else frozenset({left})
    if structural_failure is not None:
        with pytest.raises(LoopReplayUnavailable, match=structural_failure):
            natural_loop_members(graph, header, exception_blocks)
        return
    members = natural_loop_members(graph, header, exception_blocks)
    assert members == frozenset({header, left, right, merge})
    replayed: list[BlockId] = []

    def transfer(bid: BlockId, state: frozenset[BlockId]) -> frozenset[BlockId]:
        replayed.append(bid)
        return state | {bid}

    def join(first: frozenset[BlockId] | None, second: frozenset[BlockId]) -> frozenset[BlockId]:
        return second if first is None else first | second

    entry_state: frozenset[BlockId] = frozenset()
    if variant in ("ordinary", "unchecked_exception"):
        back, exit_state = replay_loop_paths(graph, header, members, entry_state, transfer, join)
        assert back == members
        assert exit_state == frozenset({header})
        assert replayed == [header, left, right, merge]
    else:
        transition_failure = {
            "unordered": "nested_or_unordered_loop",
            "no_exit": "missing_backedge_or_exit_state",
        }[variant]
        with pytest.raises(LoopReplayUnavailable, match=transition_failure):
            replay_loop_paths(graph, header, members, entry_state, transfer, join)


@pytest.mark.parametrize("variant", ("typed", "missing_exit", "lookalike", "wrong_origin"))
def test_ordered_edge_state_replay_preserves_typed_exhaustion_and_neighbor_routes(
    variant: str,
) -> None:
    entry, header, choose, left, right, latch, end, uncaught = map(BlockId, range(8))
    order = (entry, header, choose, left, right, latch, end, uncaught)
    blocks = tuple(BasicBlock(bid, (), bid == header) for bid in order)
    advance = CFGEdge(header, choose, EdgeChannel.NORMAL)
    exhaustion = CFGEdge(header, end, EdgeChannel.EXCEPTION, caught_exc_names=("StopIteration",))
    then = CFGEdge(choose, left, EdgeChannel.NORMAL, guard_polarity=True)
    otherwise = CFGEdge(choose, right, EdgeChannel.NORMAL, guard_polarity=False)
    next_round = CFGEdge(latch, header, EdgeChannel.LOOP_BACK)
    edges = (
        CFGEdge(entry, header, EdgeChannel.NORMAL),
        advance,
        exhaustion,
        then,
        otherwise,
        CFGEdge(left, latch, EdgeChannel.NORMAL),
        CFGEdge(right, latch, EdgeChannel.NORMAL),
        next_round,
    )
    graph = ControlFlowGraph(
        ScopeId(1),
        entry,
        end,
        uncaught,
        blocks,
        immutable_map_from_pairs((block.block_id, block) for block in blocks),
        immutable_map_from_pairs((bid, tuple(e for e in edges if e.src == bid)) for bid in order),
        immutable_map_from_pairs((bid, tuple(e for e in edges if e.dst == bid)) for bid in order),
    )
    members = natural_loop_members(graph, header, frozenset({header}))
    assert members == frozenset({header, choose, left, right, latch})
    seen: dict[BlockId, frozenset[str]] = {}

    def transfer(bid: BlockId, state: frozenset[str]) -> Iterable[tuple[CFGEdge, frozenset[str]]]:
        seen[bid] = state
        if bid == header:
            yield advance, state | {"yielded"}
            if variant == "lookalike":
                yield replace(exhaustion), state | {"exhausted"}
            elif variant == "wrong_origin":
                yield then, state | {"exhausted"}
            elif variant != "missing_exit":
                yield exhaustion, state | set(exhaustion.caught_exc_names)
        elif bid == choose:
            yield then, state | {"left"}
            yield otherwise, state | {"right"}
        else:
            yield graph.succs(bid)[0], state

    def join(first: frozenset[str] | None, second: frozenset[str]) -> frozenset[str]:
        return second if first is None else first | second

    if variant != "typed":
        reason = (
            "missing_backedge_or_exit_state" if variant == "missing_exit" else "foreign_replay_edge"
        )
        with pytest.raises(LoopReplayUnavailable, match=reason):
            replay_loop_edge_states(graph, header, members, frozenset({"entry"}), transfer, join)
        return
    back, exit_state = replay_loop_edge_states(
        graph, header, members, frozenset({"entry"}), transfer, join
    )
    assert back == frozenset({"entry", "yielded", "left", "right"})
    assert exit_state == frozenset({"entry", "StopIteration"})
    assert tuple(seen) == (header, choose, left, right, latch)
    assert seen[left] == frozenset({"entry", "yielded", "left"})
    assert seen[right] == frozenset({"entry", "yielded", "right"})
    with pytest.raises(LoopReplayUnavailable, match="missing_backedge_or_exit_state"):
        replay_loop_paths(
            graph, header, members, frozenset({"entry"}), lambda _, state: state, join
        )


@pytest.mark.parametrize(
    ("case", "failure"),
    (
        ("normal", None),
        ("checked_external_exception", None),
        ("unproved_exception", "unproved_exception_in_lexical_exit"),
        ("lexical_handler", "unproved_exception_in_lexical_exit"),
        ("side_entry", "side_entry_in_lexical_exit"),
        ("foreign_predecessor", "foreign_replay_edge"),
    ),
)
def test_replay_exit_region_keeps_typed_guards_and_source_boundaries(
    case: str, failure: str | None
) -> None:
    entry, header, latch, effect, after, handler, end, uncaught = map(BlockId, range(8))
    guard = EdgeGuardSpec(StmtId(header), GuardPredKind.TRUTH, True, "stop")
    branch = CFGEdge(header, effect, EdgeChannel.NORMAL, "stop", True, guard_spec=guard)
    edges = [
        CFGEdge(entry, header, EdgeChannel.NORMAL),
        CFGEdge(header, latch, EdgeChannel.NORMAL, "stop", False),
        CFGEdge(latch, header, EdgeChannel.LOOP_BACK),
        branch,
        CFGEdge(effect, after, EdgeChannel.NORMAL),
        CFGEdge(after, end, EdgeChannel.NORMAL),
        CFGEdge(handler, end, EdgeChannel.NORMAL),
    ]
    if case == "side_entry":
        edges.append(CFGEdge(entry, effect, EdgeChannel.NORMAL))
    if case in {"checked_external_exception", "unproved_exception", "lexical_handler"}:
        edges.append(
            CFGEdge(effect, handler, EdgeChannel.EXCEPTION, caught_exc_names=("ValueError",))
        )
    graph = build_statement_cfg(
        ScopeId(0), entry, end, uncaught, (header, latch, effect, after, handler), edges
    )
    if case == "foreign_predecessor":
        lookalike = replace(branch)
        in_edges = immutable_map_from_pairs(
            (block, (lookalike,) if block == effect else incoming)
            for block, incoming in graph.in_edges.items()
        )
        graph = replace(graph, in_edges=in_edges)
    spans = {
        StmtId(header): SourceSpan("authored.py", 3, 0, 8, 12),
        StmtId(latch): SourceSpan("authored.py", 7, 4),
        StmtId(effect): SourceSpan("authored.py", 5, 8),
        StmtId(after): SourceSpan("authored.py", 9, 0),
        StmtId(handler): SourceSpan("authored.py", 6 if case == "lexical_handler" else 11, 0),
    }
    checked = frozenset() if case == "unproved_exception" else frozenset({effect})
    natural = natural_loop_members(graph, header, checked)
    assert natural == frozenset({header, latch})
    if failure is not None:
        with pytest.raises(LoopReplayUnavailable, match=failure):
            replay_lexical_exit_members(graph, header, natural, checked, spans)
    else:
        region = replay_lexical_exit_members(graph, header, natural, checked, spans)
        assert region == natural | {effect}
        assert graph.preds(effect) == (branch,) and graph.preds(effect)[0] is branch
        assert graph.preds(effect)[0].guard_spec is guard
        if case == "checked_external_exception":
            (exception,) = graph.succs(effect, EdgeChannel.EXCEPTION)
            assert exception.dst == handler and exception.caught_exc_names == ("ValueError",)
