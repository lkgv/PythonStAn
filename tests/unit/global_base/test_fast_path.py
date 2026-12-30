"""Test projected query coverage and evidence-sensitive routing."""

from __future__ import annotations

from dataclasses import replace

import pytest
from tests.fixtures.contract_mocks import StubPointsToGraphView

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core.global_base.fast_path import (
    FastPathRouter,
    QueryMode,
    QueryObsKind,
    QuerySpec,
    compute_downstream_impact_score,
)
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.intern_table import (
    STR_TOP_ID,
    AtomDescriptor,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    SessionInternTable,
    SlotId,
)
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal

QUERY = QuerySpec(StmtId(1), ScopeId(0), SlotId(1), QueryObsKind.CALLEE)


def test_heuristic_only_candidates_close_upper_bounds_but_not_witnesses() -> None:
    intern = SessionInternTable()
    target = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "app.target"))
    heuristic = ProductLatticeVal(v_heur=bitset_from_ints((target,)))
    graph = StubPointsToGraphView(slot_values={QUERY.target_slot: heuristic})
    router = FastPathRouter()
    upper = router.evaluate_query(QUERY, graph, intern, consumer_count=3)
    witness = router.evaluate_query(
        replace(QUERY, mode=QueryMode.WITNESS), graph, intern, consumer_count=3
    )
    assert upper.is_fast_path and upper.projected_cardinality == 1 and upper.priority_score == 0
    assert not witness.is_fast_path and witness.reason == "heuristic_witness"
    assert witness.priority_score == 2.0

    graph.slot_values[QUERY.target_slot] = replace(heuristic, v_exact=heuristic.v_heur)
    assert router.evaluate_query(
        replace(QUERY, mode=QueryMode.WITNESS), graph, intern, consumer_count=3
    ).is_fast_path


def test_cardinality_projects_candidates_to_requested_observation() -> None:
    intern = SessionInternTable()
    first = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "first", StmtId(2), "pkg.Class"))
    second = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "second", StmtId(3), "pkg.Class"))
    graph = StubPointsToGraphView(
        slot_values={
            QUERY.target_slot: ProductLatticeVal(v_exact=bitset_from_ints((first, second)))
        }
    )
    router = FastPathRouter()
    alloc_query = replace(QUERY, obs_kind=QueryObsKind.ALLOC_SITE)
    type_query = replace(QUERY, obs_kind=QueryObsKind.RUNTIME_TYPE)
    alloc = router.evaluate_query(alloc_query, graph, intern, consumer_count=7)
    observed_type = router.evaluate_query(type_query, graph, intern, consumer_count=7)
    assert not alloc.is_fast_path and alloc.projected_cardinality == 2 and alloc.priority_score == 6
    assert observed_type.is_fast_path and observed_type.projected_cardinality == 1
    assert router.evaluate_query(alloc_query, graph, intern, 2, poly_threshold=2).is_fast_path

    literal = intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, "x", const_val="x"))
    graph.slot_values[QUERY.target_slot] = ProductLatticeVal.from_exact_atom(literal)
    assert router.evaluate_query(alloc_query, graph, intern, 2).projected_cardinality == 1
    assert router.evaluate_query(type_query, graph, intern, 2).projected_cardinality == 1


def test_open_ports_coarse_values_and_empty_queries_need_refinement() -> None:
    intern = SessionInternTable()
    router = FastPathRouter()
    graph = StubPointsToGraphView()
    empty = router.evaluate_query(QUERY, graph, intern, consumer_count=3)
    assert empty.reason == "cardinality_out_of_range" and empty.projected_cardinality == 0

    graph.slot_values[QUERY.target_slot] = ProductLatticeVal.from_exact_atom(STR_TOP_ID)
    coarse = router.evaluate_query(QUERY, graph, intern, consumer_count=3)
    assert not coarse.is_fast_path and coarse.reason == "coarse_projection"

    external = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, StmtId(1)))
    config = intern.intern_port(OpenBoundaryPort(OpenPortKind.UNRESOLVED_CONFIG, StmtId(2)))
    graph.slot_values[QUERY.target_slot] = ProductLatticeVal.from_open_port(external)
    external_decision = router.evaluate_query(QUERY, graph, intern, consumer_count=3)
    assert external_decision.reason == "open_boundary" and external_decision.priority_score == 2

    graph.slot_values[QUERY.target_slot] = ProductLatticeVal(
        v_exact=bitset_from_ints((STR_TOP_ID,)), omega_open=bitset_from_ints((external, config))
    )
    config_decision = router.evaluate_query(QUERY, graph, intern, consumer_count=3)
    assert config_decision.reason == "open_boundary" and config_decision.priority_score == 6
    assert not config_decision.is_fast_path


@pytest.mark.parametrize(
    ("consumers", "width", "open_port", "score"),
    ((-2, 8, True, 0.0), (1, 0, False, 1.0), (3, 5, True, 14.0)),
)
def test_downstream_impact_score_uses_clamped_counts(
    consumers: int, width: int, open_port: bool, score: float
) -> None:
    assert compute_downstream_impact_score(consumers, width, open_port) == score


def test_zero_target_open_breakthrough_and_dynamic_exclusion() -> None:
    from pythonstan.tcb_core.global_base.fast_path import QueryTargetKind, _eligible_query

    intern = SessionInternTable()
    callee_q = replace(QUERY, target_kind=QueryTargetKind.CALL_CALLEE)
    load_q = replace(QUERY, obs_kind=QueryObsKind.ALLOC_SITE, target_kind=QueryTargetKind.LOAD_RESULT)
    for kind in (
        OpenPortKind.OPEN_CONTAINER_LOOKUP,
        OpenPortKind.OPEN_DECORATOR_CLOSURE,
        OpenPortKind.OPEN_STAR_KWARG,
        OpenPortKind.OPEN_LOOP_ACCUM,
        OpenPortKind.UNRESOLVED_CONFIG,
        OpenPortKind.UNRESOLVED_PARAM,
    ):
        pid = intern.intern_port(OpenBoundaryPort(kind, StmtId(10)))
        graph = StubPointsToGraphView(slot_values={QUERY.target_slot: ProductLatticeVal.from_open_port(pid)})
        assert _eligible_query(callee_q, QueryTargetKind.CALL_CALLEE, graph, intern)
        assert _eligible_query(load_q, QueryTargetKind.LOAD_RESULT, graph, intern)
    for blocked in (OpenPortKind.DYNAMIC_EVAL, OpenPortKind.EXTERNAL_MUT, OpenPortKind.EXT_OPEN_TOP):
        pid = intern.intern_port(OpenBoundaryPort(blocked, StmtId(11)))
        graph = StubPointsToGraphView(slot_values={QUERY.target_slot: ProductLatticeVal.from_open_port(pid)})
        assert not _eligible_query(callee_q, QueryTargetKind.CALL_CALLEE, graph, intern, allow_ext=False)
    neg_trunc = intern.intern_port(OpenBoundaryPort(OpenPortKind.TRUNCATED_SLICE, StmtId(-1)))
    neg_graph = StubPointsToGraphView(slot_values={QUERY.target_slot: ProductLatticeVal.from_open_port(neg_trunc)})
    assert not _eligible_query(callee_q, QueryTargetKind.CALL_CALLEE, neg_graph, intern)


def test_collect_session_queries_tiered_quota_and_small_limit_compat() -> None:
    from tests.fixtures.contract_mocks import StubSymbolIndexView

    from pythonstan.graph.cfg_model import SourceSpan
    from pythonstan.tcb_core.global_base.fast_path import QueryTargetKind, collect_session_queries
    from pythonstan.tcb_core.ir_nodes import IRCallStmt, IRLoadSubscr, IRScopeUnit, ScopeKind
    from pythonstan.tcb_core.lattice.intern_table import make_anchor_slot_desc, make_call_target_slot_desc

    intern = SessionInternTable()
    span = SourceSpan("m.py", 1, 0, 1, 8)
    port = intern.intern_port(OpenBoundaryPort(OpenPortKind.OPEN_CONTAINER_LOOKUP, StmtId(99)))
    open_val = ProductLatticeVal.from_open_port(port)
    slot_values: dict[SlotId, ProductLatticeVal] = {}
    units: dict[ScopeId, IRScopeUnit] = {}
    for m_idx in (1, 2):
        stmts = []
        base = m_idx * 30
        for idx in range(base + 1, base + 5):
            sid = StmtId(idx)
            stmts.append(IRCallStmt(sid, span, f"r{idx}", f"fn{idx}", (), ()))
            slot_values[intern.intern_slot(make_call_target_slot_desc(sid))] = open_val
            slot_values[intern.intern_slot(make_anchor_slot_desc(sid))] = open_val
        for idx in range(base + 10, base + 14):
            sid = StmtId(idx)
            stmts.append(IRLoadSubscr(sid, span, f"v{idx}", "tbl", "k"))
            slot_values[intern.intern_slot(make_anchor_slot_desc(sid))] = open_val
        sc = ScopeId(m_idx)
        units[sc] = IRScopeUnit(
            sc, None, ScopeKind.MODULE, f"pkg.m{m_idx}", f"pkg.m{m_idx}", f"m{m_idx}.py",
            None, tuple(stmts), frozenset(), frozenset(), (), (),
        )
    sym = StubSymbolIndexView(scope_units=units)
    view = StubPointsToGraphView(slot_values=slot_values)
    small = collect_session_queries(sym, view, intern, 3)
    assert len(small) == 3 and all(q.target_kind is QueryTargetKind.VALUE for q in small)
    regular = collect_session_queries(sym, view, intern, 10)
    callees = [q for q in regular if q.target_kind is QueryTargetKind.CALL_CALLEE]
    values = [q for q in regular if q.target_kind is QueryTargetKind.VALUE]
    assert len(regular) == 10 and len(callees) == 6 and len(values) == 4


def test_eligible_weight_prioritizes_closed_poly_and_deprioritizes_same_qualname_dynamic() -> None:
    from tests.fixtures.contract_mocks import StubSymbolIndexView

    from pythonstan.graph.cfg_model import SourceSpan
    from pythonstan.tcb_core.global_base.fast_path import (
        QueryTargetKind,
        _eligible_weight,
        collect_prioritized_queries,
    )
    from pythonstan.tcb_core.ir_nodes import IRCallStmt, IRLoadAttr, IRScopeUnit, ScopeKind
    from pythonstan.tcb_core.lattice.intern_table import make_anchor_slot_desc, make_call_target_slot_desc

    intern = SessionInternTable()
    span = SourceSpan("m.py", 1, 0, 1, 8)
    fn_a = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "pkg.fn_a"))
    fn_b = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "pkg.fn_b"))
    r1 = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "pkg.W", StmtId(1), "pkg.W"))
    r2 = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "pkg.W", StmtId(2), "pkg.W"))
    bm1 = intern.intern_atom(AtomDescriptor(AtomKind.BOUND_METHOD, "pkg.W.run", receiver_atom=r1))
    bm2 = intern.intern_atom(AtomDescriptor(AtomKind.BOUND_METHOD, "pkg.W.run", receiver_atom=r2))
    ext_mut = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXTERNAL_MUT, StmtId(5)))
    ext_top = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, StmtId(6)))

    s_same_dyn, s_open_poly, s_closed_poly, s_closed_load = StmtId(10), StmtId(11), StmtId(12), StmtId(13)
    sl_same = intern.intern_slot(make_call_target_slot_desc(s_same_dyn))
    sl_open = intern.intern_slot(make_call_target_slot_desc(s_open_poly))
    sl_closed = intern.intern_slot(make_call_target_slot_desc(s_closed_poly))
    sl_load = intern.intern_slot(make_anchor_slot_desc(s_closed_load))

    val_same_dyn = ProductLatticeVal(v_exact=bitset_from_ints((bm1, bm2)), omega_open=bitset_from_ints((ext_mut,)))
    val_open_poly = ProductLatticeVal(v_exact=bitset_from_ints((fn_a, fn_b)), omega_open=bitset_from_ints((ext_top,)))
    val_closed_poly = ProductLatticeVal(v_exact=bitset_from_ints((fn_a, fn_b)))
    val_closed_load = ProductLatticeVal(v_exact=bitset_from_ints((r1, r2)))

    graph = StubPointsToGraphView(
        slot_values={
            sl_same: val_same_dyn,
            sl_open: val_open_poly,
            sl_closed: val_closed_poly,
            sl_load: val_closed_load,
        }
    )
    q_same = QuerySpec(s_same_dyn, ScopeId(1), sl_same, QueryObsKind.CALLEE, target_kind=QueryTargetKind.CALL_CALLEE)
    q_open = QuerySpec(s_open_poly, ScopeId(1), sl_open, QueryObsKind.CALLEE, target_kind=QueryTargetKind.CALL_CALLEE)
    q_closed = QuerySpec(s_closed_poly, ScopeId(1), sl_closed, QueryObsKind.CALLEE, target_kind=QueryTargetKind.CALL_CALLEE)
    q_load = QuerySpec(s_closed_load, ScopeId(1), sl_load, QueryObsKind.ALLOC_SITE, target_kind=QueryTargetKind.LOAD_RESULT)

    assert _eligible_weight(q_closed, QueryTargetKind.CALL_CALLEE, graph, intern) == 3.5
    assert _eligible_weight(q_load, QueryTargetKind.LOAD_RESULT, graph, intern) == 3.5
    assert _eligible_weight(q_open, QueryTargetKind.CALL_CALLEE, graph, intern) == 2.0
    assert _eligible_weight(q_same, QueryTargetKind.CALL_CALLEE, graph, intern) == 0.5

    stmts = (
        IRCallStmt(s_same_dyn, span, "o1", "f1", (), ()),
        IRCallStmt(s_open_poly, span, "o2", "f2", (), ()),
        IRCallStmt(s_closed_poly, span, "o3", "f3", (), ()),
        IRLoadAttr(s_closed_load, span, "o4", "obj", "val"),
    )
    unit = IRScopeUnit(ScopeId(1), None, ScopeKind.MODULE, "pkg.m", "pkg.m", "m.py", None, stmts, frozenset(), frozenset(), (), ())
    sym = StubSymbolIndexView(scope_units={ScopeId(1): unit})
    ordered = collect_prioritized_queries(sym, graph, intern, 3, target_kind=QueryTargetKind.CALL_CALLEE)
    assert [q.stmt_id for q in ordered] == [s_closed_poly, s_open_poly, s_same_dyn]


def test_runtime_queries_enqueues_at_most_one_loop_var_query_and_triggers_large_project_loop_gate(
    tmp_path,
) -> None:
    from pythonstan.tcb_core.global_base.fast_path import collect_session_queries
    from pythonstan.tcb_core.lattice.intern_table import SlotKind
    from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
    from pythonstan.tcb_core.protocols import RelInvProposal

    for idx in range(11):
        (tmp_path / f"extra_{idx}.py").write_text(f"CONST_{idx} = {idx}\n", encoding="utf-8")
    (tmp_path / "loop_mod.py").write_text(
        "def build_map(n):\n"
        "    d = {'k': 1}\n"
        "    acc = 0\n"
        "    while acc != n:\n"
        "        d['k'] = 2\n"
        "        acc = acc + 1\n"
        "    return d\n",
        encoding="utf-8",
    )

    seen_loops: list[str] = []

    class _Summarizer:
        def synthesize_verified_loop(self, scope, header_block, loop_source_snippet, check_fn):
            seen_loops.append(scope.qualname)
            prop = RelInvProposal("DictClosedKeys(d, {'k'})", "DictClosedKeys(d, {'k'})")
            ok, _, _ = check_fn(prop)
            return prop if ok else None

    out = DemandDrivenOrchestrator().run_project(str(tmp_path), loop_summarizer=_Summarizer())
    queries = collect_session_queries(out.sym_index, out.pt_solver, out.intern, 100)
    var_queries = [
        q for q in queries
        if out.intern.get_slot(q.target_slot).kind is SlotKind.VAR
        and out.sym_index.get_scope_unit(q.scope_id).qualname == "loop_mod.build_map"
    ]
    assert len(var_queries) == 1
    assert out.intern.get_slot(var_queries[0].target_slot).key_label == "acc"
    assert "loop_mod.build_map" in seen_loops
    assert out.activation_counters.inductive_gate_checked >= 1
