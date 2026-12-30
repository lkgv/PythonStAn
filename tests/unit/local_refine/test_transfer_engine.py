"""Exercise local refinement, committed exceptions and generator phase ownership."""

from __future__ import annotations

from dataclasses import dataclass, replace

import pytest

from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import ir_nodes as ir, protocols as contracts
from pythonstan.tcb_core.lattice.adaptive_bitset import AdaptiveBitSet
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenPortKind,
    PortId,
    SessionInternTable,
    SlotDescriptor,
    SlotId,
    SlotKind,
    make_anchor_slot_desc,
    make_var_slot_desc,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine import local_state as ls
from pythonstan.tcb_core.local_refine.backward_slicer import BackwardSlice
from pythonstan.tcb_core.local_refine.transfer_engine import (
    LocalAbstractInterpreter,
    _Flow,
    _Transfer,
    route_exception_to_handlers,
    step_generator_protocol,
)
from pythonstan.utils.immutable_map import ImmutableMap, ImmutableSet, immutable_map_from_pairs

SID = cfg.ScopeId(1)
SPAN = cfg.SourceSpan("fixture.py", 1, 0)


def _scope(*stmts: ir.IRStmt) -> ir.IRScopeUnit:
    return ir.IRScopeUnit(
        SID,
        None,
        ir.ScopeKind.FUNCTION,
        "fixture.f",
        "fixture",
        "fixture.py",
        None,
        stmts,
        frozenset({"input"}),
        frozenset(),
        (),
        (),
    )


def _value(intern: SessionInternTable, name: str) -> ProductLatticeVal:
    desc = AtomDescriptor(AtomKind.CONST_STR, repr(name), const_val=name)
    return ProductLatticeVal.from_exact_atom(intern.intern_atom(desc))


def _empty() -> ls.LocalExecState:
    return ls.LocalExecState(*(ImmutableMap.empty(),) * 6)


def _generator_fixture() -> tuple[
    SessionInternTable, ir.IRScopeUnit, AtomId, ls.FieldSlotKey, ls.LocalExecState
]:
    intern = SessionInternTable()
    owner_id = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "obj", class_qualname="C"))
    cls = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "C"))
    gen = intern.intern_atom(AtomDescriptor(AtomKind.GENERATOR, "fixture.f"))
    owner = ProductLatticeVal.from_exact_atom(owner_id)
    old, new = _value(intern, "original"), _value(intern, "temporary")
    key = ls.FieldSlotKey(owner_id, "attr", "attr")
    bases = ls.FieldSlotKey(cls, "attr", "__bases__")
    state = ls.LocalExecState(
        immutable_map_from_pairs(
            [((SID, "object"), owner), ((SID, "old"), old), ((SID, "new"), new)]
        ),
        immutable_map_from_pairs(
            [
                (key, (old, ImmutableSet.empty())),
                (bases, (ProductLatticeVal.bottom(), ImmutableSet.empty())),
            ]
        ),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        immutable_map_from_pairs([(owner_id, ls.AllocCount.ONE), (gen, ls.AllocCount.ONE)]),
        immutable_map_from_pairs([(owner_id, AdaptiveBitSet.singleton(cls))]),
    )
    scope = _scope(
        ir.IRStoreAttr(cfg.StmtId(1), SPAN, "object", "attr", "new"),
        ir.IRYieldStmt(cfg.StmtId(2), SPAN, None, "new"),
        ir.IRStoreAttr(cfg.StmtId(3), SPAN, "object", "attr", "old"),
        ir.IRReturnStmt(cfg.StmtId(4), SPAN, None),
    )
    return intern, scope, gen, key, state


def test_temp_setattr_yield_preserves_and_all_exits_restore_committed_state() -> None:
    """Observe the changed heap on suspension and the original value after cleanup."""
    intern, scope, gen, key, initial = _generator_fixture()
    norm = ConstantQuotientNormalizer(intern)
    value, frame = step_generator_protocol(gen, "enter_or_next", initial, scope, norm)
    suspended = frame.suspended_yield
    assert suspended is not None and frame.exception is None
    field, phases = suspended.heap_ver_map.get(key), suspended.gen_phase_map.get(gen)
    assert field is not None and phases is not None
    assert field[0] == value == _value(intern, "temporary")
    assert field[1].to_tuple() == (ls.WriteEventId(1),)
    assert phases.to_tuple()[0].phase is ls.GenPhaseKind.SUSPENDED
    for action in ("enter_or_next", "close_or_exit", "throw_exc"):
        _, exits = step_generator_protocol(gen, action, suspended, scope, norm)
        final = exits.exception if action == "throw_exc" else exits.normal
        assert final is not None
        field, phases = final.heap_ver_map.get(key), final.gen_phase_map.get(gen)
        assert field is not None and phases is not None
        assert field[0] == _value(intern, "original")
        assert field[1].to_tuple() == (ls.WriteEventId(3),)
        assert phases.to_tuple()[0].phase is ls.GenPhaseKind.EXHAUSTED
        _, stopped = step_generator_protocol(gen, "enter_or_next", final, scope, norm)
        assert stopped.exception is not None
    _, unopened = step_generator_protocol(gen, "close_or_exit", initial, scope, norm)
    assert unopened.normal is not None and unopened.normal.heap_ver_map == initial.heap_ver_map


def test_shared_generator_allocation_preserves_sibling_environments() -> None:
    """Stepping a summary allocation retains each coexisting creation phase."""
    intern, scope, gen, _, start = _generator_fixture()
    site = cfg.StmtId(7)
    yielding = replace(scope, stmts=(ir.IRYieldStmt(site, SPAN, None, "arg"),))
    values = (_value(intern, "A"), _value(intern, "B"))
    phases: ImmutableSet[ls.GenActivationPhase] = ImmutableSet.empty()
    for value in values:
        env = immutable_map_from_pairs([("arg", value)])
        phases = phases.add(ls.GenActivationPhase(ls.GenPhaseKind.CREATED, saved_env=env))
    shared = replace(
        start,
        alloc_counts=start.alloc_counts.put(gen, ls.AllocCount.OMEGA),
        gen_phase_map=start.gen_phase_map.put(gen, phases),
    )
    norm = ConstantQuotientNormalizer(intern)
    result, outcomes = step_generator_protocol(gen, "enter_or_next", shared, yielding, norm)
    assert outcomes.suspended_yield is not None and result == values[0].join(values[1], norm)
    remaining = outcomes.suspended_yield.gen_phase_map.get(gen)
    assert remaining is not None
    assert all(remaining.contains(phase) for phase in phases.to_tuple()) and len(remaining) == 4


def test_uncertain_generator_keeps_current_phase_and_open_evidence() -> None:
    """Unknown transfers and branching cannot exhaust a live exact activation."""
    intern, scope, gen, _, start = _generator_fixture()
    entries = (
        ir.IRCallStmt(cfg.StmtId(8), SPAN, "result", "opaque", (), ()),
        ir.IRGoto(cfg.StmtId(9), SPAN, cfg.BlockId(1)),
    )
    value, result = step_generator_protocol(
        gen,
        "enter_or_next",
        start,
        replace(scope, stmts=entries),
        ConstantQuotientNormalizer(intern),
    )
    assert not value.is_closed_exact() and result.exception is not None
    remaining = result.exception.gen_phase_map.get(gen)
    assert remaining is not None and len(remaining) == 2


def test_exception_routing_keeps_committed_cell_and_heap_versions() -> None:
    """Distribute the throw-site state to handler candidates without reverting writes."""
    intern, _, _, key, start = _generator_fixture()
    raised = _value(intern, "exception")
    field = start.heap_ver_map.get(key)
    assert field is not None
    committed = replace(start, cell_map=start.cell_map.put(cfg.CellId(1), field))
    edges = (
        _edge(1, 2),
        _edge(1, 4, cfg.EdgeChannel.EXCEPTION),
        _edge(1, 6, cfg.EdgeChannel.EXCEPTION),
    )
    targets = route_exception_to_handlers(
        committed, raised, edges, SID, ConstantQuotientNormalizer(intern)
    )
    assert [bid for bid, _ in targets] == [4, 6]
    for _, state in targets:
        assert state.heap_ver_map is committed.heap_ver_map and state.cell_map is committed.cell_map
        assert state.env_map.get((SID, "$exception")) == raised


def _edge(
    a: int, b: int, channel: cfg.EdgeChannel = cfg.EdgeChannel.NORMAL, polarity: bool | None = None
) -> cfg.CFGEdge:
    return cfg.CFGEdge(cfg.BlockId(a), cfg.BlockId(b), channel, "cond", polarity)


@dataclass
class _View:
    scope: ir.IRScopeUnit
    cfg: cfg.ControlFlowGraph
    values: dict[SlotId, ProductLatticeVal]

    def resolve_qualname(self, qual_spec: str) -> AtomId | None:
        return None

    def get_scope_unit(self, scope_id: cfg.ScopeId) -> ir.IRScopeUnit:
        return self.scope

    def get_cfg(self, scope_id: cfg.ScopeId) -> cfg.ControlFlowGraph:
        return self.cfg

    def all_module_qualnames(self) -> tuple[str, ...]:
        return (self.scope.module_qualname,)

    def scope_ids_in_project(self) -> tuple[cfg.ScopeId, ...]:
        return (self.scope.scope_id,)

    def get_slot_val(self, slot: SlotId) -> ProductLatticeVal:
        return self.values.get(slot, ProductLatticeVal.bottom())

    def incoming_producers(self, slot: SlotId) -> tuple[SlotId, ...]:
        return ()

    def callers_of_scope(self, scope_id: cfg.ScopeId) -> tuple[tuple[cfg.ScopeId, cfg.StmtId], ...]:
        return ()

    def is_all_callers_closed(self, scope_id: cfg.ScopeId) -> bool:
        return True


def _view(
    scope: ir.IRScopeUnit, edges: tuple[cfg.CFGEdge, ...], heads: tuple[int, ...] = ()
) -> _View:
    entry, normal, exc = map(cfg.BlockId, (0, 99, 100))
    blocks = tuple(
        cfg.BasicBlock(cfg.BlockId(s.stmt_id), (s.stmt_id,), s.stmt_id in heads)
        for s in scope.stmts
    )
    blocks += tuple(cfg.BasicBlock(bid, ()) for bid in (entry, normal, exc))
    out = {b.block_id: tuple(e for e in edges if e.src == b.block_id) for b in blocks}
    inc = {b.block_id: tuple(e for e in edges if e.dst == b.block_id) for b in blocks}
    fields = immutable_map_from_pairs(out.items()), immutable_map_from_pairs(inc.items())
    graph = cfg.ControlFlowGraph(
        SID,
        entry,
        normal,
        exc,
        blocks,
        immutable_map_from_pairs((b.block_id, b) for b in blocks),
        *fields,
    )
    return _View(scope, graph, {})


def _query(stmt: int, count: int, truncated: bool = False) -> BackwardSlice:
    return BackwardSlice(cfg.StmtId(stmt), SID, (SID,), (SID,), truncated, (), count)


@pytest.mark.parametrize(
    "budget, prune, truncated",
    [(20, False, False), (1, False, False), (20, True, False), (20, True, True)],
)
def test_join_and_pruning_expose_closed_or_conservative_query_values(
    budget: int,
    prune: bool,
    truncated: bool,
) -> None:
    """Join predecessor assignments and keep the baseline on truncation or budget overflow."""
    scope = _scope(
        ir.IRJumpCond(
            cfg.StmtId(1), SPAN, "cond", "truth", ("cond",), cfg.BlockId(2), cfg.BlockId(3)
        ),
        ir.IRAssignConst(cfg.StmtId(2), SPAN, "x", ir.LiteralKind.STR, "positive"),
        ir.IRAssignConst(cfg.StmtId(3), SPAN, "x", ir.LiteralKind.STR, "negative"),
        ir.IRReturnStmt(cfg.StmtId(4), SPAN, "x"),
    )
    view = _view(
        scope,
        (
            _edge(0, 1),
            _edge(1, 2, polarity=True),
            _edge(1, 3, polarity=False),
            _edge(2, 4),
            _edge(3, 4),
            _edge(4, 99),
        ),
    )
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    anchor = intern.intern_slot(make_anchor_slot_desc(cfg.StmtId(4)))
    view.values[anchor] = _value(intern, "coarse")
    summary = LocalAbstractInterpreter().interpret_slice(
        _query(4, 4, truncated),
        anchor,
        view,
        view,
        intern,
        norm,
        branch_pruner=(lambda stmt, polarity, state: not polarity) if prune else None,
        max_states=budget,
    )
    expected = {"positive"} if prune else {"positive", "negative"}
    if truncated or budget == 1:
        expected.add("coarse")
        assert any(
            intern.get_port(PortId(p)).kind is OpenPortKind.TRUNCATED_SLICE
            for p in summary.target_slot_val.omega_open
        )
    assert {
        intern.get_atom(AtomId(a)).const_val for a in summary.target_slot_val.v_exact
    } == expected
    assert summary.hit_state_watchdog == (budget == 1)
    assert summary.used_heuristic_or_open == (truncated or budget == 1)


def test_call_without_summary_keeps_coarse_target_and_exception_exit() -> None:
    """Keep an opaque dependency open instead of returning a closed local answer."""
    scope = _scope(
        ir.IRCallStmt(cfg.StmtId(1), SPAN, "x", "opaque", (), ()),
        ir.IRCatchExc(cfg.StmtId(2), SPAN, "exc", ()),
        ir.IRRaiseStmt(cfg.StmtId(3), SPAN, "exc"),
    )
    view = _view(
        scope,
        (
            _edge(0, 1),
            _edge(1, 99),
            _edge(1, 2, cfg.EdgeChannel.EXCEPTION),
            _edge(2, 3),
            _edge(3, 100, cfg.EdgeChannel.EXCEPTION),
        ),
    )
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    anchor = intern.intern_slot(make_var_slot_desc(SID, "x"))
    view.values[anchor] = _value(intern, "coarse")
    result = LocalAbstractInterpreter().interpret_slice(
        _query(1, 3), anchor, view, view, intern, norm
    )
    assert result.used_heuristic_or_open
    assert result.target_slot_val.v_exact == view.values[anchor].v_exact
    assert {branch.exit_channel for branch in result.branch_summaries} == {"Norm", "Exc"}


def test_unverified_loop_proposal_cannot_replace_the_widened_state() -> None:
    """Require the callback to accept the same proposal and return a checked state."""
    intern = SessionInternTable()
    machine = _Transfer(intern, ConstantQuotientNormalizer(intern))
    scope = _scope()
    view = _view(scope, (_edge(0, 99),))
    flow = _Flow(
        machine, scope, view.cfg, _query(0, 0), SlotDescriptor(SlotKind.VAR, 1, "x"), None, 20
    )
    init = _empty()
    changed = machine.write(init, scope, "x", _value(intern, "checked"))
    proposal = contracts.RelInvProposal("header", "post")

    class _Summarizer:
        def synthesize_verified_loop(self, scope, header_block, loop_source_snippet, check_fn):
            check_fn(proposal)
            return proposal

    flow.proof = _Summarizer(), lambda *params: (True, changed, (), "accepted")
    assert flow.certify(cfg.BlockId(0), init, init) == changed
    flow.proof = _Summarizer(), lambda *params: (False, None, (), "rejected")
    assert flow.certify(cfg.BlockId(0), init, init) == init


def test_local_operations_keep_open_reads_and_weak_heap_effects() -> None:
    intern, scope, _, field, state = _generator_fixture()
    site = cfg.StmtId(15)
    view = _view(scope, ())
    machine = _Transfer(intern, ConstantQuotientNormalizer(intern), view, view)
    slot = intern.intern_slot(make_var_slot_desc(SID, "dynamic"))
    view.values[slot] = _value(intern, "fallback")
    assert machine.read(state, scope, "dynamic", site) == view.values[slot]
    missing = machine.read(state, scope, "missing", site)
    assert missing.omega_open and not missing.is_closed_exact()
    load = ir.IRLoadAttr(site, SPAN, "read", "object", "attr")
    state, _ = machine.transfer(state, scope, load)
    state, may_throw = machine.transfer(state, scope, replace(load, attr_name="absent"))
    assert may_throw
    counts = state.alloc_counts.put(field.owner_atom, ls.AllocCount.OMEGA)
    state = replace(state, alloc_counts=counts)
    store = ir.IRStoreAttr(site, SPAN, "object", "attr", "new")
    weak, throws = machine.transfer(state, scope, store)
    key = ls.FieldSlotKey(field.owner_atom, "any_key", "*")
    entry = weak.heap_ver_map.get(key)
    assert throws and entry is not None and not entry[0].is_closed_exact()
    for stmt in (ir.IRCatchExc(site, SPAN, None, ()), ir.IRGoto(site, SPAN, cfg.BlockId(42))):
        assert machine.transfer(weak, scope, stmt) == (weak, False)
    for literal, kind in ((None, ir.LiteralKind.NONE), (1.5, ir.LiteralKind.FLOAT)):
        const = ir.IRAssignConst(site, SPAN, "lit", kind, literal)
        result, _ = machine.transfer(weak, scope, const)
        value = result.env_map.get((SID, "lit"))
        assert value is not None and value.is_closed_exact()
        (atom,) = value.v_exact
        descriptor = intern.get_atom(AtomId(atom))
        assert (descriptor.kind, descriptor.qualname) == (
            (AtomKind.CONST_NONE, "None") if literal is None else (AtomKind.FLOAT_TOP, "builtins.float")
        )
        assert result.heap_ver_map.get(key) == entry
    alloc = ir.IRAllocObj(site, SPAN, "new_object", "dict")
    result, _ = machine.transfer(weak, scope, alloc)
    result, _ = machine.transfer(result, scope, alloc)
    value = result.env_map.get((SID, "new_object"))
    assert value is not None
    aid = AtomId(next(iter(value.v_exact)))
    assert result.alloc_counts.get(aid) is ls.AllocCount.OMEGA


def test_generator_exit_summary_and_budget_seed_extensions() -> None:
    """Keep suspended results, entry atoms and advisor invocation observable."""
    site = cfg.StmtId(1)
    scope = _scope(ir.IRYieldStmt(site, SPAN, None, "input"))
    view = _view(scope, (_edge(0, 1), _edge(1, 99, cfg.EdgeChannel.YIELD_SUSPEND)))
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    input_slot = intern.intern_slot(make_var_slot_desc(SID, "input"))
    view.values[input_slot] = _value(intern, "argument")
    field_slot = intern.intern_slot(SlotDescriptor(SlotKind.FIELD_CONST, 1, "x"))

    class _Advisor:
        def select_strategy(
            self, telemetry: contracts.SliceTelemetryDTO
        ) -> contracts.PartitionStrategy:
            assert telemetry.hotspot_qualname == scope.qualname
            return contracts.PartitionStrategy.ZERO_INSENSITIVE

    outcome = LocalAbstractInterpreter().interpret_slice(
        _query(1, 1),
        field_slot,
        view,
        view,
        intern,
        norm,
        partition_advisor=_Advisor(),
    )
    assert outcome.used_heuristic_or_open
    assert any(
        summary.exit_channel == "Yield" and summary.return_val == view.values[input_slot]
        for summary in outcome.branch_summaries
    )
    gen = intern.intern_atom(AtomDescriptor(AtomKind.GENERATOR, "empty"))
    _, stopped = step_generator_protocol(gen, "enter_or_next", _empty(), _scope(), norm)
    assert stopped.normal is not None
