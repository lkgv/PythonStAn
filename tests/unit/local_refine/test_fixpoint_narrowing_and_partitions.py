"""Exercise real joins, bounded partitions, and checked narrowing on explicit CFGs."""

from __future__ import annotations

import resource
from collections.abc import Iterable
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pythonstan.graph.cfg_model import (
    BasicBlock,
    BlockId,
    CFGEdge,
    ControlFlowGraph,
    EdgeChannel,
    ScopeId,
    SourceSpan,
    StmtId,
    build_statement_cfg,
)
from pythonstan.tcb_core import ir_nodes as ir, telemetry as tm
from pythonstan.tcb_core.gates.sound_abstraction_gate import SoundAbstractionGate
from pythonstan.tcb_core.ir_nodes import IRScopeUnit, ParamSigSpec, ScopeKind
from pythonstan.tcb_core.lattice.adaptive_bitset import AdaptiveBitSet
from pythonstan.tcb_core.lattice.intern_table import (
    FALSE_ATOM_ID,
    INT_TOP_ID,
    TRUE_ATOM_ID,
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine import interproc_slice_runner as runner
from pythonstan.tcb_core.local_refine.backward_slicer import BackwardSlice
from pythonstan.tcb_core.local_refine.fixpoint_narrowing import (
    FixpointResult,
    PartitionedCFGWorklist,
    PartitionInputs,
    compute_partition_tag,
    run_two_phase_fixpoint,
    split_guided_entry_states,
)
from pythonstan.tcb_core.local_refine.local_state import (
    AllocCount,
    FieldSlotKey,
    LocalExecState,
    WriteEventId,
    join_local_states,
)
from pythonstan.tcb_core.local_refine.partition_strategy_driver import (
    build_live_slice_telemetry,
    coerce_on_watchdog,
)
from pythonstan.tcb_core.options import (
    AbstractInterpOptions,
    InterprocSliceMode,
    TracePartitionMode,
)
from pythonstan.tcb_core.protocols import PartitionStrategy, SliceTelemetryDTO
from pythonstan.untrusted_llm.budget_and_cache import (
    LLMRequest,
    LLMResponse,
    PriorityTokenBudgetLedger,
    SQLiteResponseCache,
)
from pythonstan.untrusted_llm.galois_strat import GaloisStratAgent
from pythonstan.utils.immutable_map import ImmutableMap, ImmutableSet, immutable_map_from_pairs

SID = ScopeId(0)
ENTRY, LEFT, RIGHT, JOIN, EXIT, EXC = tuple(BlockId(i) for i in range(6))
SCOPE = IRScopeUnit(
    SID,
    None,
    ScopeKind.FUNCTION,
    "probe.wrap",
    "probe",
    "probe.py",
    ParamSigSpec((), ("flag",), None, ("origin",), None, ()),
    (),
    frozenset({"flag", "receiver", "y", "key"}),
    frozenset(),
    (),
    (),
)


def _graph(*, header: BlockId | None = None) -> ControlFlowGraph:
    blocks = tuple(
        BasicBlock(bid, (), bid == header) for bid in (ENTRY, LEFT, RIGHT, JOIN, EXIT, EXC)
    )
    links = (
        (ENTRY, LEFT),
        (ENTRY, RIGHT),
        (ENTRY, JOIN),
        (LEFT, JOIN),
        (RIGHT, JOIN),
        (JOIN, JOIN),
        (JOIN, EXIT),
        (ENTRY, EXC),
        (JOIN, EXC),
    )
    edges = tuple(
        CFGEdge(src, dst, EdgeChannel.EXCEPTION if dst == EXC else EdgeChannel.NORMAL)
        for src, dst in links
    )
    return ControlFlowGraph(
        SID,
        ENTRY,
        EXIT,
        EXC,
        blocks,
        immutable_map_from_pairs((b.block_id, b) for b in blocks),
        immutable_map_from_pairs(
            (b.block_id, tuple(e for e in edges if e.src == b.block_id)) for b in blocks
        ),
        immutable_map_from_pairs(
            (b.block_id, tuple(e for e in edges if e.dst == b.block_id)) for b in blocks
        ),
    )


def _state() -> LocalExecState:
    return LocalExecState(
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
    )


def _write(state: LocalExecState, name: str, value: AtomId) -> LocalExecState:
    return replace(
        state, env_map=state.env_map.put((SID, name), ProductLatticeVal.from_exact_atom(value))
    )


def _atoms(state: LocalExecState, name: str) -> tuple[int, ...]:
    value = state.env_map.get((SID, name))
    return () if value is None else tuple(value.v_exact)


def _block_states(result: FixpointResult, block: BlockId) -> tuple[tuple[str, LocalExecState], ...]:
    return tuple((tag, state) for (bid, tag), state in result.states.items() if bid == block)


def test_ranked_solver_visits_predecessors_before_join_under_step_budget() -> None:
    links = ((ENTRY, JOIN), (ENTRY, LEFT), (ENTRY, EXC), (LEFT, JOIN), (JOIN, EXIT))
    edges = tuple(
        CFGEdge(src, dst, EdgeChannel.EXCEPTION if dst == EXC else EdgeChannel.NORMAL)
        for src, dst in links
    )
    graph = build_statement_cfg(SID, ENTRY, EXIT, EXC, (LEFT, JOIN), edges)
    intern = SessionInternTable()
    opts = AbstractInterpOptions(trace_partition_mode=TracePartitionMode.UNPARTITIONED)
    norm = ConstantQuotientNormalizer(intern)
    worklist = PartitionedCFGWorklist(graph, SCOPE, opts, intern, norm)
    visits: list[BlockId] = []

    def transfer(block: BlockId, state: LocalExecState) -> Iterable[tuple[BlockId, LocalExecState]]:
        visits.append(block)
        if block == ENTRY:
            return (
                (JOIN, _write(state, "flag", TRUE_ATOM_ID)),
                (LEFT, _write(state, "flag", FALSE_ATOM_ID)),
                (EXC, _write(state, "flag", FALSE_ATOM_ID)),
            )
        return tuple((edge.dst, state) for edge in graph.succs(block))

    result = run_two_phase_fixpoint(worklist, _state(), transfer, max_steps=5)
    assert visits[:5] == [ENTRY, LEFT, JOIN, EXIT, EXC]
    assert result.post_fixpoint and not result.watchdog_hit
    [(_, normal)] = _block_states(result, EXIT)
    [(_, exception)] = _block_states(result, EXC)
    assert _atoms(normal, "flag") == (TRUE_ATOM_ID, FALSE_ATOM_ID)
    assert _atoms(exception, "flag") == (FALSE_ATOM_ID,)


@pytest.mark.parametrize(
    ("mode", "policy", "cap", "partitions", "galois", "merges"),
    [
        (TracePartitionMode.UNPARTITIONED, PartitionStrategy.CONST_KEY, 8, 1, 0, 0),
        (TracePartitionMode.HEURISTIC_FIXED, PartitionStrategy.ZERO_INSENSITIVE, 8, 2, 0, 0),
        (TracePartitionMode.GALOIS_STRAT_GUIDED, PartitionStrategy.CONST_KEY, 8, 2, 2, 0),
        (TracePartitionMode.GALOIS_STRAT_GUIDED, PartitionStrategy.ZERO_INSENSITIVE, 8, 1, 0, 0),
        (TracePartitionMode.GALOIS_STRAT_GUIDED, PartitionStrategy.CONST_KEY, 1, 1, 0, 1),
    ],
)
def test_wrap_keeps_feasible_branch_values_and_folds_at_the_partition_cap(
    mode: TracePartitionMode,
    policy: PartitionStrategy,
    cap: int,
    partitions: int,
    galois: int,
    merges: int,
) -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    a = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "probe.A", class_qualname="probe.A"))
    b = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "probe.B", class_qualname="probe.B"))
    opts = AbstractInterpOptions(
        trace_partition_mode=mode, max_partitions_per_block=cap, enable_narrowing=False
    )
    worklist = PartitionedCFGWorklist(
        _graph(), SCOPE, opts, intern, norm, strategy=policy, inputs=PartitionInputs(key_var="flag")
    )

    def step(block: BlockId, state: LocalExecState) -> Iterable[tuple[BlockId, LocalExecState]]:
        if block == ENTRY:
            return (
                (LEFT, _write(state, "flag", TRUE_ATOM_ID)),
                (RIGHT, _write(state, "flag", FALSE_ATOM_ID)),
            )
        if block in (LEFT, RIGHT):
            return ((JOIN, _write(state, "y", a if block == LEFT else b)),)
        return ((EXIT, state),) if block == JOIN else ()

    state = _state()
    initial = replace(state, alloc_counts=state.alloc_counts.put(a, AllocCount.ONE))
    result = run_two_phase_fixpoint(worklist, initial, step)
    output = _block_states(result, EXIT)
    assert result.post_fixpoint and not result.watchdog_hit
    assert len(output) == partitions
    assert result.galois_partitions_applied == galois and result.partition_merges == merges
    assert {_atoms(state, "y") for _, state in output} == (
        {(a,), (b,)} if partitions == 2 else {(a, b)}
    )
    assert all(
        state.alloc_counts.get(a) is (AllocCount.OMEGA if merges else AllocCount.ONE)
        for _, state in output
    )


def test_guided_partition_uses_live_class_exact_field_and_explicit_origins() -> None:
    intern = SessionInternTable()
    addr = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "allocation", class_qualname="probe.A")
    )
    live_class = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "probe.B"))
    key = intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, "'name'", const_val="name"))
    raw = _write(_state(), "receiver", addr)
    field = FieldSlotKey(addr, "attr", "kind")
    evidence = ProductLatticeVal.from_exact_atom(key), ImmutableSet.singleton(WriteEventId(1))
    selected = replace(
        raw,
        live_class_map=raw.live_class_map.put(addr, AdaptiveBitSet.singleton(live_class)),
        heap_ver_map=raw.heap_ver_map.put(field, evidence),
    )
    opts = AbstractInterpOptions(trace_partition_mode=TracePartitionMode.GALOIS_STRAT_GUIDED)
    inputs = PartitionInputs(
        receiver_var="receiver",
        key_attr="kind",
        call_site=StmtId(0),
        argument_origin="fixture:slot",
    )
    strategies = {
        PartitionStrategy.ONE_RECV_CLS: "class:probe.B",
        PartitionStrategy.CONST_KEY: "key:ConstStr:'name'",
        PartitionStrategy.RECV_AND_CONST_KEY: repr(("class:probe.B", "key:ConstStr:'name'")),
        PartitionStrategy.ONE_CALL_SITE: "call:0",
        PartitionStrategy.ARG_ORIGIN: "origin:fixture:slot",
        PartitionStrategy.ZERO_INSENSITIVE: "",
    }
    for strategy, expected in strategies.items():
        assert compute_partition_tag(selected, SCOPE, strategy, opts, intern, inputs) == expected
    for strategy in (
        PartitionStrategy.ONE_CALL_SITE,
        PartitionStrategy.ARG_ORIGIN,
        PartitionStrategy.CONST_KEY,
    ):
        assert compute_partition_tag(selected, SCOPE, strategy, opts, intern) == ""
    nonliteral = PartitionInputs(key_var="receiver")
    assert (
        compute_partition_tag(
            selected, SCOPE, PartitionStrategy.CONST_KEY, opts, intern, nonliteral
        )
        == ""
    )
    summarized = replace(
        selected,
        heap_ver_map=selected.heap_ver_map.put(FieldSlotKey(addr, "any_key", "*"), evidence),
    )
    assert (
        compute_partition_tag(summarized, SCOPE, PartitionStrategy.CONST_KEY, opts, intern, inputs)
        == ""
    )
    ambiguous = replace(
        selected, live_class_map=selected.live_class_map.put(addr, AdaptiveBitSet.empty())
    )
    assert (
        compute_partition_tag(
            ambiguous, SCOPE, PartitionStrategy.ONE_RECV_CLS, opts, intern, inputs
        )
        == ""
    )


@pytest.mark.parametrize("distinct_blocks", [False, True])
def test_watchdog_coarsens_siblings_and_preserves_different_cfg_blocks(
    distinct_blocks: bool,
) -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    opts = AbstractInterpOptions(trace_partition_mode=TracePartitionMode.GALOIS_STRAT_GUIDED)
    receiver = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "receiver", class_qualname="probe.A")
    )
    inputs = PartitionInputs(receiver_var="receiver", key_var="flag")
    worklist = PartitionedCFGWorklist(
        _graph(),
        SCOPE,
        opts,
        intern,
        norm,
        strategy=PartitionStrategy.RECV_AND_CONST_KEY,
        inputs=lambda _block, _state: inputs,
        max_local_states=1,
    )

    def step(block: BlockId, state: LocalExecState) -> Iterable[tuple[BlockId, LocalExecState]]:
        if block == ENTRY:
            return (
                (JOIN, _write(state, "flag", TRUE_ATOM_ID)),
                (EXC if distinct_blocks else JOIN, _write(state, "flag", FALSE_ATOM_ID)),
            )
        return ()

    result = run_two_phase_fixpoint(worklist, _write(_state(), "receiver", receiver), step)
    assert result.watchdog_hit and result.post_fixpoint
    kept = _block_states(result, JOIN)
    if distinct_blocks:
        assert _atoms(kept[0][1], "flag") == (TRUE_ATOM_ID,)
        assert _atoms(_block_states(result, EXC)[0][1], "flag") == (FALSE_ATOM_ID,)
    else:
        assert kept[0][0] == "class:probe.A"
        assert _atoms(kept[0][1], "flag") == (TRUE_ATOM_ID, FALSE_ATOM_ID)
        assert result.partition_merges == 1


def test_partition_cap_counts_retained_keys_after_watchdog_coarsening() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    opts = AbstractInterpOptions(
        trace_partition_mode=TracePartitionMode.GALOIS_STRAT_GUIDED, max_partitions_per_block=2
    )
    receivers = tuple(
        intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, name, class_qualname=name))
        for name in ("probe.A", "probe.B", "probe.C")
    )
    states = [
        _write(_write(_state(), "receiver", atom), "flag", TRUE_ATOM_ID) for atom in receivers
    ]
    first, second, third = states
    worklist = PartitionedCFGWorklist(
        _graph(),
        SCOPE,
        opts,
        intern,
        norm,
        strategy=PartitionStrategy.RECV_AND_CONST_KEY,
        inputs=PartitionInputs(receiver_var="receiver", key_var="flag"),
        max_local_states=2,
    )
    worklist.enqueue(JOIN, first)
    worklist.enqueue(JOIN, _write(first, "flag", FALSE_ATOM_ID))
    worklist.enqueue(EXC, first)
    assert worklist._watchdog and worklist._merges == 1
    assert worklist._strategy is PartitionStrategy.ONE_RECV_CLS
    assert {worklist._pop()[0], worklist._pop()[0]} == {JOIN, EXC}

    worklist.enqueue(JOIN, second)
    assert {(block, tag) for block, tag in worklist._states if block == JOIN} == {
        (JOIN, "class:probe.A"),
        (JOIN, "class:probe.B"),
    }
    worklist.enqueue(JOIN, third)
    assert tuple(key for key in worklist._states if key[0] == JOIN) == ((JOIN, ""),)
    assert _atoms(worklist._states[JOIN, ""], "receiver") == receivers
    assert worklist._merges == 2


@pytest.mark.parametrize(
    ("enabled", "passes", "delay", "finite"),
    [
        (False, 2, 1, False),
        (True, 0, 1, False),
        (True, 2, 1, True),
        (False, 2, 2, True),
    ],
)
def test_true_descending_phase_recovers_a_finite_loop_bound(
    enabled: bool,
    passes: int,
    delay: int,
    finite: bool,
) -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    zero = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "0", const_val=0))
    one = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "1", const_val=1))
    loop_witnesses: list[tuple[BlockId, tuple[int, ...], tuple[int, ...]]] = []

    def widen(
        _old: LocalExecState, joined: LocalExecState, _norm: ConstantQuotientNormalizer
    ) -> LocalExecState:
        return _write(joined, "i", INT_TOP_ID)

    def observe(block: BlockId, old: LocalExecState, widened: LocalExecState) -> None:
        loop_witnesses.append((block, _atoms(old, "i"), _atoms(widened, "i")))

    def step(block: BlockId, state: LocalExecState) -> Iterable[tuple[BlockId, LocalExecState]]:
        if block == ENTRY:
            return ((JOIN, state),)
        if block == JOIN:
            return ((JOIN, _write(state, "i", one)), (EXIT, state))
        return ()

    opts = AbstractInterpOptions(
        trace_partition_mode=TracePartitionMode.UNPARTITIONED,
        widening_delay=delay,
        enable_narrowing=enabled,
        narrowing_iterations=passes,
    )
    worklist = PartitionedCFGWorklist(
        _graph(header=JOIN), SCOPE, opts, intern, norm, widen=widen, on_widen=observe
    )
    result = run_two_phase_fixpoint(worklist, _write(_state(), "i", zero), step)
    assert result.post_fixpoint and not result.watchdog_hit
    expected = (zero, one) if finite else (INT_TOP_ID,)
    header = result.states.get((JOIN, ""))
    assert header is not None and _atoms(header, "i") == expected
    assert result.widening_steps == int(delay == 1)
    assert loop_witnesses == ([(JOIN, (zero,), (INT_TOP_ID,))] if delay == 1 else [])
    assert result.narrowing_passes_run == (2 if enabled and passes and delay == 1 else 0)
    exit_state = result.states.get((EXIT, ""))
    assert exit_state is not None and _atoms(exit_state, "i") == expected


@pytest.mark.parametrize("forget", ["incoming", "successor", "heap"])
def test_narrowing_checks_truthful_step_coverage_and_preserves_write_events(forget: str) -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    zero, one, two = tuple(
        intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, str(i), const_val=i))
        for i in range(3)
    )
    old = _write(_state(), "i", zero)
    event = WriteEventId(9)
    field = FieldSlotKey(one, "attr", "seen")
    value = ProductLatticeVal.from_exact_atom(one), ImmutableSet.singleton(event)
    initial = replace(old, heap_ver_map=old.heap_ver_map.put(field, value))

    def widen(
        _old: LocalExecState, joined: LocalExecState, _norm: ConstantQuotientNormalizer
    ) -> LocalExecState:
        return _write(joined, "i", INT_TOP_ID)

    def step(block: BlockId, state: LocalExecState) -> Iterable[tuple[BlockId, LocalExecState]]:
        if block == ENTRY:
            return ((JOIN, state),)
        if block == JOIN:
            if forget == "successor" and _atoms(state, "i") == (zero, one):
                return ((EXC, _write(state, "i", two)),)
            return ((JOIN, _write(state, "i", one)),)
        return ()

    def narrow(
        previous: LocalExecState, incoming: LocalExecState, _norm: ConstantQuotientNormalizer
    ) -> LocalExecState:
        candidate = replace(previous, env_map=incoming.env_map, heap_ver_map=ImmutableMap.empty())
        return _write(candidate, "i", one) if forget == "incoming" else candidate

    opts = AbstractInterpOptions(widening_delay=1)
    worklist = PartitionedCFGWorklist(_graph(header=JOIN), SCOPE, opts, intern, norm, widen=widen)
    result = run_two_phase_fixpoint(worklist, initial, step, narrow=narrow)
    header = result.states.get((JOIN, ""))
    assert header is not None
    assert result.post_fixpoint and header.heap_ver_map.get(field) == value
    assert _atoms(header, "i") == ((zero, one) if forget == "heap" else (INT_TOP_ID,))
    assert result.narrowing_passes_run == int(forget == "heap") and not _block_states(result, EXC)


def test_invalid_widener_and_step_limit_cannot_claim_a_post_fixpoint() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    opts = AbstractInterpOptions(widening_delay=1)
    graph = _graph(header=JOIN)

    def step(block: BlockId, state: LocalExecState) -> Iterable[tuple[BlockId, LocalExecState]]:
        return ((JOIN, state if block == ENTRY else _write(state, "flag", FALSE_ATOM_ID)),)

    invalid = PartitionedCFGWorklist(
        graph, SCOPE, opts, intern, norm, widen=lambda old, _joined, _norm: old
    )
    with pytest.raises(ValueError, match="must cover"):
        run_two_phase_fixpoint(invalid, _write(_state(), "flag", TRUE_ATOM_ID), step)
    bounded = PartitionedCFGWorklist(graph, SCOPE, opts, intern, norm)
    result = run_two_phase_fixpoint(
        bounded, _write(_state(), "flag", TRUE_ATOM_ID), step, max_steps=1
    )
    assert result.watchdog_hit and not result.post_fixpoint and result.narrowing_passes_run == 0
    fresh = PartitionedCFGWorklist(graph, SCOPE, opts, intern, norm)
    with pytest.raises(ValueError, match="non-CFG"):
        run_two_phase_fixpoint(fresh, _state(), lambda _block, state: ((EXIT, state),))


def test_enqueue_checks_state_change_and_keeps_widening_and_event_order() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    key = FieldSlotKey(TRUE_ATOM_ID, "attr", "evidence")
    payload = ProductLatticeVal.from_exact_atom(FALSE_ATOM_ID)
    witnesses: list[tuple[BlockId, tuple[WriteEventId, ...]]] = []

    def state_with(event: int) -> LocalExecState:
        initial = _write(_state(), "flag", TRUE_ATOM_ID)
        events = ImmutableSet.singleton(WriteEventId(event))
        return replace(initial, heap_ver_map=initial.heap_ver_map.put(key, (payload, events)))

    def observe(block: BlockId, _before: LocalExecState, after: LocalExecState) -> None:
        record = after.heap_ver_map.get(key)
        assert record is not None and record[0] == payload
        witnesses.append((block, record[1].to_tuple()))

    worklist = PartitionedCFGWorklist(
        _graph(header=JOIN),
        SCOPE,
        AbstractInterpOptions(widening_delay=1),
        intern,
        norm,
        on_widen=observe,
    )
    base, incoming = state_with(1), state_with(2)
    worklist.enqueue(JOIN, base)
    worklist.enqueue(LEFT, base)
    assert worklist._pop() == (JOIN, base)
    worklist.enqueue(JOIN, replace(base))
    assert not witnesses
    worklist.enqueue(JOIN, incoming)
    assert worklist._pop() == (LEFT, base)
    block, merged = worklist._pop()
    assert block == JOIN and _atoms(merged, "flag") == (TRUE_ATOM_ID,)
    evidence = merged.heap_ver_map.get(key)
    assert evidence is not None and evidence[1].to_tuple() == (WriteEventId(1), WriteEventId(2))
    assert witnesses == [(JOIN, (WriteEventId(1), WriteEventId(2)))]
    worklist.enqueue(JOIN, merged)
    assert not worklist._pending and worklist._widenings == 1


@pytest.mark.parametrize(
    "left_hamt,right_hamt", [(True, True), (False, True), (True, False), (False, False)]
)
@pytest.mark.parametrize("inject_widen", [False, True])
def test_enqueue_distinguishes_copied_environment_from_new_port(
    left_hamt: bool, right_hamt: bool, inject_widen: bool
) -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    exact = ProductLatticeVal.from_exact_atom(TRUE_ATOM_ID)
    entries = tuple(((SID, f"binding_{index}"), exact) for index in range(70))
    original = replace(_state(), env_map=immutable_map_from_pairs(entries, prefer_c_hamt=left_hamt))
    copied = replace(original, env_map=immutable_map_from_pairs(entries, prefer_c_hamt=right_hamt))
    assert original.env_map is not copied.env_map and original == copied
    witnessed: list[LocalExecState] = []

    def widen(
        _old: LocalExecState, joined: LocalExecState, _norm: ConstantQuotientNormalizer
    ) -> LocalExecState:
        reconstructed = immutable_map_from_pairs(joined.env_map.items(), prefer_c_hamt=False)
        updated = replace(joined, env_map=reconstructed)
        witnessed.append(updated)
        return updated

    worklist = PartitionedCFGWorklist(
        _graph(header=JOIN if inject_widen else None),
        SCOPE,
        AbstractInterpOptions(widening_delay=1),
        intern,
        norm,
        widen=widen if inject_widen else None,
    )
    worklist.enqueue(JOIN, original)
    assert worklist._pop() == (JOIN, original)
    worklist.enqueue(JOIN, copied)
    assert not worklist._pending

    site = StmtId(19)
    port = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, site))
    evidence = exact.join(ProductLatticeVal.from_open_port(port), norm)
    key = entries[0][0]
    worklist.enqueue(JOIN, replace(copied, env_map=copied.env_map.put(key, evidence)))
    block, changed = worklist._pop()
    assert block == JOIN and changed.env_map.get(key) == evidence
    assert changed.env_map.get(entries[-1][0]) == exact
    worklist.enqueue(JOIN, changed)
    assert not worklist._pending
    assert witnessed == ([changed] if inject_widen else [])


def test_enqueue_honors_external_environment_equality() -> None:
    class ProjectedEnvironment(ImmutableMap[tuple[ScopeId, str], ProductLatticeVal]):
        def __eq__(self, other: object) -> bool:
            key = SID, "flag"
            return isinstance(other, ImmutableMap) and self.get(key) == other.get(key)

    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    original = replace(_state(), env_map=ProjectedEnvironment.empty())
    changed = _write(original, "unobserved", TRUE_ATOM_ID)
    assert type(original.env_map) is ProjectedEnvironment
    assert changed.env_map is not original.env_map and changed == original
    worklist = PartitionedCFGWorklist(_graph(), SCOPE, AbstractInterpOptions(), intern, norm)
    worklist.enqueue(JOIN, original)
    assert worklist._pop() == (JOIN, original)
    worklist.enqueue(JOIN, changed)
    assert not worklist._pending


def test_native_heap_widening_preserves_members_and_event_coverage() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    owner = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "dict"))
    truth = ProductLatticeVal.from_exact_atom(TRUE_ATOM_ID)
    fields = immutable_map_from_pairs(
        (FieldSlotKey(owner, "const_key", str(n)), (truth, ImmutableSet.singleton(WriteEventId(n))))
        for n in range(17)
    )

    def step(block: BlockId, state: LocalExecState) -> Iterable[tuple[BlockId, LocalExecState]]:
        if block == ENTRY:
            return ((JOIN, state),)
        return ((JOIN, replace(state, heap_ver_map=fields)),) if block == JOIN else ()

    opts = AbstractInterpOptions(widening_delay=1)
    worklist = PartitionedCFGWorklist(_graph(header=JOIN), SCOPE, opts, intern, norm)
    result = run_two_phase_fixpoint(worklist, _state(), step)
    assert result.post_fixpoint and result.widening_steps > 0
    header = result.states.get((JOIN, ""))
    assert header is not None
    summary = header.heap_ver_map.get(FieldSlotKey(owner, "any_key", "*"))
    assert summary is not None and summary[0] == truth
    assert summary[1].to_tuple() == tuple(WriteEventId(n) for n in range(17))


SPAN = SourceSpan("probe.py", 1, 0)


class _StaticLLM:
    def __init__(self, payload: str) -> None:
        self._payload = payload

    def complete(self, _req: LLMRequest) -> LLMResponse:
        return LLMResponse(self._payload, 24, 8, False)


class _Sink:
    def __init__(self) -> None:
        self.events: list[tm.TelemetryEvent] = []

    def record(self, event: tm.TelemetryEvent) -> None:
        self.events.append(event)


def _union(
    state: LocalExecState, name: str, atoms: Iterable[AtomId], norm: ConstantQuotientNormalizer
) -> LocalExecState:
    val = ProductLatticeVal.bottom()
    for atom in atoms:
        val = val.join(ProductLatticeVal.from_exact_atom(atom), norm)
    return replace(state, env_map=state.env_map.put((SID, name), val))


def _telemetry_scope() -> IRScopeUnit:
    stmts: tuple[ir.IRStmt, ...] = (
        ir.IRAssignConst(StmtId(1), SPAN, "k_const", ir.LiteralKind.STR, "route"),
        ir.IRCopyVar(StmtId(2), SPAN, "k_alias", "k_const"),
        ir.IRAssignConst(StmtId(3), SPAN, "reassigned", ir.LiteralKind.STR, "first"),
        ir.IRAssignConst(StmtId(4), SPAN, "reassigned", ir.LiteralKind.INT, 0),
        ir.IRLoadAttr(StmtId(5), SPAN, "fn", "self", "lookup"),
        ir.IRLoadSubscr(StmtId(6), SPAN, "slot", "table", "key"),
        ir.IRStoreAttr(StmtId(7), SPAN, "self", "last", "slot"),
        ir.IRStoreSubscr(StmtId(8), SPAN, "table", "key", "slot"),
        ir.IRCallStmt(
            StmtId(9),
            SPAN,
            "res",
            "fn",
            (("k_const", False), ("k_alias", False), ("key", False), ("rest", True)),
            (("label", "reassigned"), (None, "kw")),
        ),
        ir.IRJumpCond(StmtId(10), SPAN, "flag", "truth", ("flag",), BlockId(5), BlockId(11)),
        ir.IRJumpCond(StmtId(11), SPAN, "flag", "truth", ("flag",), BlockId(12), BlockId(12)),
        ir.IRGoto(StmtId(12), SPAN, BlockId(6)),
    )
    sig = ParamSigSpec(("self",), ("key",), "rest", ("flag",), "kw", ())
    locals_set = frozenset({"self", "key", "rest", "flag", "kw", "k_const", "k_alias", "fn"})
    return IRScopeUnit(
        SID,
        None,
        ScopeKind.FUNCTION,
        "probe.dispatch",
        "probe",
        "probe.py",
        sig,
        stmts,
        locals_set,
        frozenset(),
        (),
        (),
    )


def test_build_live_slice_telemetry_measures_dynamic_width_ratios_and_control_structure() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    scope = _telemetry_scope()
    with pytest.raises(ValueError, match="positive"):
        build_live_slice_telemetry(scope, _state(), intern, 0)
    r1 = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "r1", class_qualname="probe.Alpha"))
    r2 = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "r2", class_qualname="probe.Beta"))
    r3 = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "r3", class_qualname="probe.Gamma"))
    k1 = intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, "'mode'", const_val="mode"))
    st1 = _write(_union(_state(), "self", (r1, r2, r3), norm), "key", k1)
    dto1 = build_live_slice_telemetry(scope, st1, intern, 96)
    assert dto1.hotspot_qualname == "probe.dispatch" and dto1.state_budget == 96
    assert dto1.max_candidate_width == 3 and dto1.current_state_count == 1
    assert dto1.const_str_arg_ratio == pytest.approx(3 / 6)
    assert dto1.attr_dict_op_ratio == pytest.approx(4 / 12)
    assert "(2 conditional branches, 2 loop headers)" in dto1.signature_snippet

    classes = tuple(
        intern.intern_atom(AtomDescriptor(AtomKind.CLASS, f"probe.C{i}")) for i in range(4)
    )
    bits = AdaptiveBitSet.empty()
    for cid in classes:
        bits = bits.add(cid)
    st2 = replace(
        _write(_state(), "self", r1), live_class_map=_state().live_class_map.put(r1, bits)
    )
    dto2 = build_live_slice_telemetry(scope, st2, intern, 64)
    assert dto2.max_candidate_width == 4
    assert dto2.const_str_arg_ratio == pytest.approx(2 / 6)
    module_scope = replace(scope, param_sig=None, local_vars=frozenset({"key"}))
    dto_mod = build_live_slice_telemetry(module_scope, _write(_state(), "key", k1), intern, 32)
    assert dto_mod.max_candidate_width == 1


def test_galois_strat_guided_eliminates_cross_branch_cartesian_pollution() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    alpha = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "a", class_qualname="probe.Alpha"))
    beta = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "b", class_qualname="probe.Beta"))
    out_a = intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, "'out_a'", const_val="out_a"))
    out_b = intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, "'out_b'", const_val="out_b"))
    initial = _union(_state(), "receiver", (alpha, beta), norm)

    def correlated_step(
        block: BlockId, state: LocalExecState
    ) -> Iterable[tuple[BlockId, LocalExecState]]:
        recv_atoms = _atoms(state, "receiver")
        if block == ENTRY:
            out: list[tuple[BlockId, LocalExecState]] = []
            if alpha in recv_atoms:
                out.append((LEFT, _write(state, "flag", TRUE_ATOM_ID)))
            if beta in recv_atoms:
                out.append((RIGHT, _write(state, "flag", FALSE_ATOM_ID)))
            return tuple(out)
        if block in (LEFT, RIGHT):
            return ((JOIN, state),)
        if block == JOIN:
            flags = _atoms(state, "flag")
            exits: list[tuple[BlockId, LocalExecState]] = []
            if TRUE_ATOM_ID in flags:
                exits.append((EXIT, _write(state, "y", out_a)))
            if FALSE_ATOM_ID in flags:
                exits.append((EXIT, _write(state, "y", out_b)))
            return tuple(exits)
        return ()

    unpart_opts = AbstractInterpOptions(trace_partition_mode=TracePartitionMode.UNPARTITIONED)
    unpart_wl = PartitionedCFGWorklist(_graph(), SCOPE, unpart_opts, intern, norm)
    unpart_res = run_two_phase_fixpoint(unpart_wl, initial, correlated_step)
    [(_, unpart_exit)] = _block_states(unpart_res, EXIT)
    assert set(_atoms(unpart_exit, "receiver")) == {alpha, beta}
    assert set(_atoms(unpart_exit, "y")) == {out_a, out_b}

    cache = SQLiteResponseCache(":memory:")
    try:
        agent = GaloisStratAgent(
            _StaticLLM('{"strategy":"1-RecvCls"}'),
            PriorityTokenBudgetLedger(1000),
            cache,
            SoundAbstractionGate(),
            "unit-model",
        )
        dto = build_live_slice_telemetry(
            _telemetry_scope(), _union(_state(), "self", (alpha, beta), norm), intern, 64
        )
        chosen = agent.select_strategy(dto)
    finally:
        cache.close()
    assert chosen is PartitionStrategy.ONE_RECV_CLS
    guided_opts = AbstractInterpOptions(trace_partition_mode=TracePartitionMode.GALOIS_STRAT_GUIDED)
    guided_wl = PartitionedCFGWorklist(
        _graph(),
        SCOPE,
        guided_opts,
        intern,
        norm,
        strategy=chosen,
        inputs=PartitionInputs(receiver_var="receiver"),
    )
    seeds = split_guided_entry_states(guided_wl, initial)
    assert len(seeds) == 2
    guided_res = run_two_phase_fixpoint(guided_wl, initial, correlated_step, entry_states=seeds)
    exit_arms = dict(_block_states(guided_res, EXIT))
    assert set(exit_arms) == {"class:probe.Alpha", "class:probe.Beta"}
    assert _atoms(exit_arms["class:probe.Alpha"], "receiver") == (alpha,)
    assert _atoms(exit_arms["class:probe.Alpha"], "y") == (out_a,)
    assert _atoms(exit_arms["class:probe.Beta"], "receiver") == (beta,)
    assert _atoms(exit_arms["class:probe.Beta"], "y") == (out_b,)
    joined_query = join_local_states(
        exit_arms["class:probe.Alpha"], exit_arms["class:probe.Beta"], norm, opts=guided_opts
    )
    assert joined_query is not None and not _block_states(guided_res, EXC)


def test_guided_narrowing_prunes_guard_refuted_partition_at_query_join() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    zero = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "0", const_val=0))
    one = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "1", const_val=1))
    leak = intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, "'leak'", const_val="leak"))
    clean = intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, "'ok'", const_val="ok"))
    opts = AbstractInterpOptions(
        trace_partition_mode=TracePartitionMode.GALOIS_STRAT_GUIDED,
        widening_delay=1,
        enable_narrowing=True,
        narrowing_iterations=2,
    )
    worklist = PartitionedCFGWorklist(
        _graph(header=JOIN),
        SCOPE,
        opts,
        intern,
        norm,
        strategy=PartitionStrategy.CONST_KEY,
        inputs=PartitionInputs(key_var="y"),
        widen=lambda _old, joined, _norm: _write(joined, "i", INT_TOP_ID),
    )

    def step(block: BlockId, state: LocalExecState) -> Iterable[tuple[BlockId, LocalExecState]]:
        if block == ENTRY:
            return ((JOIN, state),)
        if block == JOIN:
            outs: list[tuple[BlockId, LocalExecState]] = [
                (JOIN, _write(state, "i", one)),
                (EXIT, _write(state, "y", clean)),
            ]
            if INT_TOP_ID in _atoms(state, "i"):
                outs.append((EXIT, _write(state, "y", leak)))
            return tuple(outs)
        return ()

    res = run_two_phase_fixpoint(worklist, _write(_state(), "i", zero), step)
    assert res.post_fixpoint and res.narrowing_passes_run >= 1
    exits = _block_states(res, EXIT)
    assert len(exits) == 1 and _atoms(exits[0][1], "y") == (clean,)


def test_interproc_coordinator_galois_guided_partitions_and_prunes_refuted_exit_channels() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    callee_sid = ScopeId(1)
    call_stmt = ir.IRCallStmt(StmtId(20), SPAN, "out", "callee", (("flag", False),), ())
    root_scope = replace(SCOPE, stmts=(call_stmt,))
    callee_scope = IRScopeUnit(
        callee_sid,
        SID,
        ScopeKind.FUNCTION,
        "probe.callee",
        "probe",
        "probe.py",
        ParamSigSpec((), ("flag",), None, (), None, ()),
        (),
        frozenset({"flag"}),
        frozenset(),
        (),
        (),
    )
    b_slice = BackwardSlice(StmtId(20), SID, (SID, callee_sid), (SID,), False, (), 2)
    ok_atom = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "7", const_val=7))
    err_atom = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "ValueError"))
    calls_seen: list[SliceTelemetryDTO] = []

    class _Advisor:
        def select_strategy(self, telemetry: SliceTelemetryDTO) -> PartitionStrategy:
            calls_seen.append(telemetry)
            return PartitionStrategy.ONE_RECV_CLS

    entry = _union(_state(), "flag", (TRUE_ATOM_ID, FALSE_ATOM_ID), norm)

    def evaluate(
        sc: IRScopeUnit, st: LocalExecState, resolve: runner.ResolveSliceCall
    ) -> runner.FunctionTransferSummary | None:
        if sc.scope_id == SID:
            hop = runner.ResolvedSliceCall(SID, call_stmt, callee_scope)
            callee_in = replace(
                _state(),
                env_map=_state().env_map.put(
                    (callee_sid, "flag"),
                    st.env_map.get((SID, "flag")) or ProductLatticeVal.bottom(),
                ),
            )
            return resolve(hop, callee_in).summary
        val = st.env_map.get((callee_sid, "flag"))
        atoms = () if val is None else tuple(val.v_exact)
        exits: list[tuple[runner._ExitKind, ProductLatticeVal, LocalExecState]] = []
        if TRUE_ATOM_ID in atoms:
            exits.append(
                ("Norm", ProductLatticeVal.from_exact_atom(ok_atom), _write(st, "y", ok_atom))
            )
        if FALSE_ATOM_ID in atoms:
            exits.append(
                ("Exc", ProductLatticeVal.from_exact_atom(err_atom), _write(st, "y", err_atom))
            )
        return runner.summarize_scope_exits(exits, norm, AbstractInterpOptions())

    for non_guided in (TracePartitionMode.UNPARTITIONED, TracePartitionMode.HEURISTIC_FIXED):
        calls_seen.clear()
        opts = AbstractInterpOptions(
            trace_partition_mode=non_guided,
            interprocedural_slice_mode=InterprocSliceMode.BOUNDED_INLINE_PLUS_SUMMARIES,
        )
        coord = runner.InterprocSliceCoordinator(
            b_slice, opts, partition_advisor=_Advisor(), intern=intern, norm=norm
        )
        res = coord.run(root_scope, entry, evaluate)
        assert res is not None and not calls_seen

    sink = _Sink()
    guided_opts = AbstractInterpOptions(
        trace_partition_mode=TracePartitionMode.GALOIS_STRAT_GUIDED,
        interprocedural_slice_mode=InterprocSliceMode.BOUNDED_INLINE_PLUS_SUMMARIES,
    )
    coord = runner.InterprocSliceCoordinator(
        b_slice,
        guided_opts,
        telemetry=sink,
        partition_advisor=_Advisor(),
        intern=intern,
        norm=norm,
    )
    summary = coord.run(root_scope, entry, evaluate)
    assert summary is not None and len(calls_seen) >= 1
    assert tuple(summary.return_value.v_exact) == (ok_atom,)
    assert summary.normal is not None and _atoms(summary.normal, "y") == (ok_atom,)
    assert summary.exception is not None and _atoms(summary.exception, "y") == (err_atom,)
    by_name = {ev.event_name: dict(ev.counters) for ev in sink.events}
    assert by_name["interproc_partitions"]["galois_partitions_applied"] >= 1


def test_coerce_on_watchdog_above_128_cap_and_rss_limit_saturates_alloc_count_to_omega(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = SoundAbstractionGate()
    with pytest.raises(ValueError, match="positive"):
        coerce_on_watchdog(PartitionStrategy.RECV_AND_CONST_KEY, 1, 0, gate)
    assert (
        coerce_on_watchdog(PartitionStrategy.RECV_AND_CONST_KEY, 128, 256, gate)
        is PartitionStrategy.RECV_AND_CONST_KEY
    )
    step1 = coerce_on_watchdog(PartitionStrategy.RECV_AND_CONST_KEY, 129, 256, gate)
    assert step1 is PartitionStrategy.ONE_RECV_CLS
    step2 = coerce_on_watchdog(step1, 129, 256, gate)
    assert step2 is PartitionStrategy.ZERO_INSENSITIVE
    assert coerce_on_watchdog(step2, 500, 256, gate) is PartitionStrategy.ZERO_INSENSITIVE

    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    recvs = tuple(
        intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, f"r{i}", class_qualname=f"probe.R{i}"))
        for i in range(2)
    )
    keys = tuple(
        intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, f"'k{i}'", const_val=f"k{i}"))
        for i in range(2)
    )
    fresh_obj = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "fresh_alloc"))
    mids = tuple(BlockId(10 + i) for i in range(35))
    edges = [
        CFGEdge(ENTRY, mids[0], EdgeChannel.NORMAL),
        CFGEdge(ENTRY, EXC, EdgeChannel.EXCEPTION),
    ]
    for idx, bid in enumerate(mids):
        nxt = mids[idx + 1] if idx + 1 < len(mids) else EXIT
        edges.append(CFGEdge(bid, nxt, EdgeChannel.NORMAL))
    big_cfg = build_statement_cfg(SID, ENTRY, EXIT, EXC, mids, edges)
    opts = AbstractInterpOptions(
        trace_partition_mode=TracePartitionMode.GALOIS_STRAT_GUIDED, max_partitions_per_block=8
    )
    wl = PartitionedCFGWorklist(
        big_cfg,
        SCOPE,
        opts,
        intern,
        norm,
        strategy=PartitionStrategy.RECV_AND_CONST_KEY,
        inputs=PartitionInputs(receiver_var="receiver", key_var="key"),
        max_local_states=256,
    )
    base = replace(_state(), alloc_counts=_state().alloc_counts.put(fresh_obj, AllocCount.ONE))
    seed = _union(_union(base, "receiver", recvs, norm), "key", keys, norm)
    entry_arms = split_guided_entry_states(wl, seed)
    assert len(entry_arms) == 4
    res = run_two_phase_fixpoint(
        wl,
        seed,
        lambda blk, st: tuple((e.dst, st) for e in big_cfg.succs(blk) if e.dst != EXC),
        entry_states=entry_arms,
    )
    assert res.post_fixpoint and res.watchdog_hit and res.partition_merges > 0
    assert wl._strategy is PartitionStrategy.ONE_RECV_CLS
    exit_states = _block_states(res, EXIT)
    assert len(exit_states) == 2
    assert all(st.alloc_counts.get(fresh_obj) is AllocCount.OMEGA for _, st in exit_states)

    huge_rss = SimpleNamespace(ru_maxrss=int(2.3 * 1024 * 1024 * 1024))
    monkeypatch.setattr(resource, "getrusage", lambda _who: huge_rss)
    sink = _Sink()
    b_slice = BackwardSlice(StmtId(1), SID, (SID,), (SID,), False, (), 1)

    class _DualAdvisor:
        def select_strategy(self, _dto: SliceTelemetryDTO) -> PartitionStrategy:
            return PartitionStrategy.RECV_AND_CONST_KEY

    coord = runner.InterprocSliceCoordinator(
        b_slice,
        opts,
        telemetry=sink,
        partition_advisor=_DualAdvisor(),
        intern=intern,
        norm=norm,
        state_budget=256,
    )
    merged_summary = coord.run(
        SCOPE,
        seed,
        lambda _sc, st, _res: runner.summarize_scope_exits(
            (("Norm", ProductLatticeVal.from_exact_atom(TRUE_ATOM_ID), st),), norm, opts
        ),
    )
    assert merged_summary is not None and merged_summary.normal is not None
    assert merged_summary.normal.alloc_counts.get(fresh_obj) is AllocCount.OMEGA
    by_name = {ev.event_name: dict(ev.counters) for ev in sink.events}
    assert by_name["partition_merges"]["sound_gate_merges"] >= 2
