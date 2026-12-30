"""Observe actual CFG features, scoped tamper proofs, and certificate rollback."""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from runpy import run_path

import pytest

from pythonstan.graph.cfg_model import (
    BlockId,
    CFGEdge,
    ControlFlowGraph,
    EdgeChannel,
    ScopeId,
    StmtId,
)
from pythonstan.tcb_core import ir_nodes as ir, slice_telemetry_collector, telemetry
from pythonstan.tcb_core.backfill.producer_backfill import (
    BackfillMode,
    BackfillRecord,
    DualModeBackfillBridge,
    ModeACallOverlay,
    OverlayInputs,
    build_overlay,
    publish_call_consumer_views,
)
from pythonstan.tcb_core.global_base.fast_path import QueryTargetKind, collect_session_queries
from pythonstan.tcb_core.global_base.incremental_solver import (
    DependencyFingerprint,
    EdgeKind,
    IncrementalPointsToSolver,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.local_refine.backward_slicer import BackwardSlice
from pythonstan.tcb_core.local_refine.transfer_engine import SliceRefinementSummary
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, SessionOutput
from pythonstan.tcb_core.slice_telemetry_collector import (
    LocalTamperCoverage,
    SliceTelemetryCollector,
    collect_slice_telemetry,
    compute_locally_disproved_tamper_sites,
)
from pythonstan.tcb_core.smt_seal.module_sealer import (
    ModuleSealCertificate,
    SealStatus,
    StratifiedModuleSealer,
)
from pythonstan.tcb_core.telemetry import InMemoryTelemetryRecorder
from pythonstan.utils.immutable_map import ImmutableMap, immutable_map_from_pairs

_Val = ProductLatticeVal


@pytest.mark.parametrize(
    ("hook", "smt", "contextual", "accepted"),
    (
        (True, True, False, True),
        (False, True, False, False),
        (True, False, False, False),
        (True, True, True, False),
    ),
)
def test_mode_a_publishes_only_visible_direct_deltas(
    tmp_path: Path, hook: bool, smt: bool, contextual: bool, accepted: bool
) -> None:
    source = "def a(): return 11\ndef b(): return 23\n"
    if hook:
        source += "def __getattr__(name): return None\n"
    source += "def _go():\n    selected = a if True else b\n    probe = selected()\n_go()\n"
    (tmp_path / "main.py").write_text(source, encoding="utf-8")
    out = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_smt=smt, enable_backfill=False
    )
    solver, intern = out.pt_solver, out.intern
    queries = collect_session_queries(out.sym_index, solver, intern, 100)
    (site,) = (item for item in queries if item.target_kind is QueryTargetKind.CALL_CALLEE)
    if contextual:
        anchor = intern.get_slot(site.target_slot)
        intern.intern_slot(replace(anchor, version_tag=(1,)))
    raw = solver.get_slot_val(site.target_slot)
    metrics = InMemoryTelemetryRecorder()
    publication = publish_call_consumer_views(
        tuple(out.call_target_refinements.items()),
        queries,
        out.sym_index,
        solver,
        intern,
        out.tamper_indexer,
        metrics,
    )
    receipt = publication.overlays.get(site.stmt_id)
    assert bool(receipt) is accepted
    assert publication.targets == out.call_target_refinements
    assert solver.get_slot_val(site.target_slot) == raw
    assert metrics.build_activation_counters().mode_a_consumer_overlays == int(accepted)
    if receipt is not None:
        assert receipt.raw == raw and receipt.scope_id == site.scope_id
        assert receipt.selected == frozenset({"main:a"})
        assert receipt.excluded == frozenset({"main:b"})


@pytest.mark.parametrize(
    "uncertainty",
    [
        None,
        "missing_allocation",
        "foreign_port",
        "heuristic",
        "unknown_receiver",
        "foreign_allocation",
        "wrong_owner",
        "mixed_call",
        "same_method",
        "versioned",
    ],
)
def test_mode_a_bound_receipt_requires_exact_receiver_and_local_constructor_ports(
    tmp_path: Path, uncertainty: str | None
) -> None:
    source = (
        "class A:\n    def run(self): return 11\nclass B:\n    def run(self): return 23\n"
        "def __getattr__(name): return None\n"
        "x = A() if True else B()\nprobe = x.run()\n"
    )
    if uncertainty == "same_method":
        source = source.replace("else B()", "else A()")
    out, scopes = _project(tmp_path, source)
    solver, intern = out.pt_solver, out.intern
    queries = collect_session_queries(out.sym_index, solver, intern, 100)
    (call,) = (
        stmt
        for stmt in scopes["main"].stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.target == "probe"
    )
    site = next(
        query
        for query in queries
        if query.stmt_id == call.stmt_id and query.target_kind is QueryTargetKind.CALL_CALLEE
    )
    coarse = solver.get_slot_val(site.target_slot)
    assert len(coarse.v_exact) == 2 and len(coarse.omega_open) == 2
    local = out.call_target_refinements.get(site.stmt_id)
    assert local is not None and local.is_closed_exact()
    (member,) = local.v_exact
    method = intern.get_atom(ids.AtomId(member))
    receiver_atom = method.receiver_atom
    assert receiver_atom is not None
    receiver = intern.get_atom(receiver_atom)
    constructor = receiver.alloc_stmt_id
    assert constructor is not None
    allocations = out.refined_queries
    if uncertainty == "missing_allocation":
        allocations = allocations.remove(constructor)
    if uncertainty == "foreign_port":
        foreign = intern.intern_port(
            ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, site.stmt_id)
        )
        solver.add_base_fact(site.target_slot, _Val.from_open_port(foreign))
    if uncertainty == "heuristic":
        solver.add_base_fact(
            site.target_slot, _Val(v_heur=_Val.from_exact_atom(ids.NONE_ATOM_ID).v_exact)
        )
    targets = out.call_target_refinements
    if uncertainty in {"unknown_receiver", "foreign_allocation", "wrong_owner"}:
        if uncertainty == "unknown_receiver":
            bad_receiver = None
        elif uncertainty == "foreign_allocation":
            foreign_site = scopes["main.A.run"].stmts[0].stmt_id
            bad_receiver = intern.intern_atom(replace(receiver, alloc_stmt_id=foreign_site))
        else:
            bad_receiver = intern.intern_atom(replace(receiver, class_qualname="main.B"))
        target = _Val.from_exact_atom(
            intern.intern_atom(replace(method, receiver_atom=bad_receiver))
        )
        solver.add_base_fact(site.target_slot, target)
        targets = targets.put(site.stmt_id, target)
    if uncertainty == "mixed_call":
        direct = out.sym_index.resolve_qualname("main.A.run")
        assert direct is not None
        solver.add_base_fact(site.target_slot, _Val.from_exact_atom(direct))
    if uncertainty == "versioned":
        slot = intern.intern_slot(replace(intern.get_slot(site.target_slot), version_tag=(1,)))
        queries = (replace(site, target_slot=slot),)
    solver.solve_to_fixpoint()
    raw = solver.get_slot_val(site.target_slot)
    metrics = InMemoryTelemetryRecorder()
    publication = publish_call_consumer_views(
        tuple(targets.items()),
        queries,
        out.sym_index,
        solver,
        intern,
        out.tamper_indexer,
        metrics,
        allocations=allocations,
    )
    assert solver.get_slot_val(site.target_slot) == raw
    receipt = publication.overlays.get(site.stmt_id)
    if uncertainty is None:
        assert receipt is not None
        (allocation,) = receipt.allocations
        assert allocation[:2] == (constructor, receiver_atom)
        assert receipt.matches_constructors(solver)
        assert receipt.selected == frozenset({"main:A.run"})
        assert receipt.excluded == frozenset({"main:B.run"})
    else:
        assert receipt is None
    assert metrics.build_activation_counters().mode_a_consumer_overlays == int(uncertainty is None)


def _forged_associations(
    output: SessionOutput, receipt: ModeACallOverlay, revision: str
) -> ModeACallOverlay:
    first, second = receipt.constructors
    match revision:
        case "duplicated":
            return replace(receipt, constructors=(first, first))
        case "missing_constructor":
            return replace(receipt, constructors=(first,))
        case "swapped_names":
            return replace(receipt, selected=receipt.excluded, excluded=receipt.selected)
        case "substituted":
            scope = output.sym_index.get_scope_unit(receipt.scope_id)
            (spare,) = (
                stmt
                for stmt in scope.stmts
                if isinstance(stmt, ir.IRCallStmt) and stmt.target == "spare"
            )
            spare_value = output.refined_queries.get(spare.stmt_id)
            assert spare_value is not None and spare_value.is_closed_exact()
            (receiver,) = spare_value.v_exact
            anchor = output.intern.intern_slot(ids.make_call_target_slot_desc(spare.stmt_id))
            target = output.pt_solver.get_slot_val(anchor)
            assert target.is_closed_exact()
            (cls,) = target.v_exact
            substitute = spare.stmt_id, ids.AtomId(receiver), anchor, ids.AtomId(cls)
            forged = replace(receipt, allocations=(substitute,), constructors=(substitute, second))
            assert forged.matches_allocations(output.refined_queries)
            assert forged.matches_constructors(output.pt_solver)
            return forged
    return receipt


@pytest.mark.parametrize(
    "revision",
    (
        "matches",
        "duplicated",
        "missing_constructor",
        "substituted",
        "swapped_names",
        "wrong_owner",
        "wrong_descriptor",
        "missing_descriptor",
        "negative_slot",
        "after_last_slot",
        "missing_allocation",
        "stale_epoch",
        "open_local",
        "foreign_port",
        "constructor_value",
    ),
)
def test_mode_a_rebuilds_bound_receipt_through_read_only_lookups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, revision: str
) -> None:
    source = (
        "class A:\n    def run(self): return 11\nclass B:\n    def run(self): return 23\n"
        "def __getattr__(name): return None\n"
        "def _go():\n    spare = A()\n    x = A() if True else B()\n"
        "    probe = x.run()\n    return probe\nprobe = _go()\n"
    )
    output, scopes = _project(tmp_path, source)
    assert run_path(str(tmp_path / "main.py"))["probe"] == 11
    ((site, original),) = tuple(output.mode_a_overlays.items())
    engine, intern = output.pt_solver, output.intern
    query = next(
        q
        for q in collect_session_queries(output.sym_index, engine, intern, 100)
        if q.stmt_id == site and q.target_kind is QueryTargetKind.CALL_CALLEE
    )
    assert query.target_slot == original.anchor
    raw = engine.get_slot_val(original.anchor)
    local = output.call_target_refinements.get(site)
    assert local is not None and local == original.local and raw == original.raw
    allocations = output.refined_queries
    first, second = original.constructors
    claim = _forged_associations(output, original, revision)

    match revision:
        case "wrong_owner":
            query = replace(query, scope_id=scopes["main.A.run"].scope_id)
            claim = replace(original, scope_id=query.scope_id)
        case "missing_allocation":
            allocations = allocations.remove(first[0])
        case "stale_epoch":
            assert output.tamper_indexer.notify_points_to_delta(
                site, True, False, (ids.AtomDescriptor(ids.AtomKind.MODULE, "main"),)
            ) == ("main",)
        case "open_local":
            local = raw
            claim = replace(original, local=raw)
        case "foreign_port":
            port = intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, site))
            engine.add_base_fact(original.anchor, _Val.from_open_port(port))
            raw = engine.get_slot_val(original.anchor)
            claim = replace(original, raw=raw)

    slots = {intern.get_slot(anchor): anchor for _, _, anchor, _ in claim.constructors}
    descriptor = ids.make_call_target_slot_desc(first[0])
    if revision == "wrong_descriptor":
        slots[descriptor] = second[2]
    if revision == "missing_descriptor":
        slots.pop(descriptor)
    values = {anchor: engine.get_slot_val(anchor) for anchor in slots.values()}
    invalid_slots = {"negative_slot": -1, "after_last_slot": intern.slot_count()}
    if revision in invalid_slots:
        slots[descriptor] = ids.SlotId(invalid_slots[revision])
    if revision == "constructor_value":
        values[first[2]] = values[second[2]]

    before = intern.slot_count(), intern.atom_count(), engine.call_edges()

    def fail_mutation(*_args: object, **_kwargs: object) -> None:
        pytest.fail("Association replay attempted mutation or telemetry")

    with monkeypatch.context() as pure:
        pure.setattr(intern, "intern_slot", fail_mutation)
        pure.setattr(intern, "intern_atom", fail_mutation)
        pure.setattr(intern, "intern_port", fail_mutation)
        pure.setattr(engine, "get_slot_val", fail_mutation)
        pure.setattr(telemetry, "emit_metric_safe", fail_mutation)
        evidence = OverlayInputs(
            scopes, output.sym_index, values.__getitem__, intern, allocations, slots.get
        )
        rebuilt = build_overlay(query, raw, local, evidence, output.tamper_indexer.current_epoch())
    assert (claim == rebuilt) is (revision == "matches")
    if revision in {"matches", "swapped_names", "stale_epoch"}:
        assert rebuilt is not None
    assert (intern.slot_count(), intern.atom_count(), engine.call_edges()) == before


@pytest.mark.parametrize(
    "case",
    (
        "complete",
        "missing_root",
        "missing_constructor",
        "contextual",
    ),
)
def test_mode_a_publication_reuses_read_only_constructor_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    source = (
        "class A:\n    def run(self): return 11\nclass B:\n    def run(self): return 23\n"
        "def __getattr__(name): return None\n"
        "def _go():\n    x = A() if True else B()\n"
        "    probe = x.run()\n    return probe\nprobe = _go()\n"
    )
    output, _ = _project(tmp_path, source)
    assert run_path(str(tmp_path / "main.py"))["probe"] == 11
    ((site, receipt),) = tuple(output.mode_a_overlays.items())
    solver, intern = output.pt_solver, output.intern
    query = next(
        item
        for item in collect_session_queries(output.sym_index, solver, intern, 100)
        if item.stmt_id == site and item.target_kind is QueryTargetKind.CALL_CALLEE
    )
    slots = {slot for _, _, slot, _ in receipt.constructors} | {receipt.anchor}
    captured = {slot: solver.get_slot_val(slot) for slot in slots}
    if case == "missing_root":
        del captured[receipt.anchor]
    if case == "missing_constructor":
        del captured[receipt.constructors[0][2]]
    if case == "contextual":
        intern.intern_slot(replace(intern.get_slot(receipt.anchor), version_tag=(1,)))
    descriptors = {intern.get_slot(slot): slot for slot in captured}
    counts = intern.slot_count(), intern.atom_count(), solver.call_edges()
    metrics = InMemoryTelemetryRecorder()

    def unexpected(*_args: object, **_kwargs: object) -> None:
        pytest.fail("Snapshot replay attempted a write or a live solver read")

    def observed(slot: ids.SlotId) -> _Val:
        return captured.get(slot, _Val.bottom())

    with monkeypatch.context() as guard:
        guard.setattr(intern, "intern_slot", unexpected)
        guard.setattr(intern, "intern_atom", unexpected)
        guard.setattr(intern, "intern_port", unexpected)
        guard.setattr(solver, "get_slot_val", unexpected)
        publication = publish_call_consumer_views(
            tuple(output.call_target_refinements.items()),
            (query,),
            output.sym_index,
            solver,
            intern,
            output.tamper_indexer,
            metrics,
            allocations=output.refined_queries,
            readback=(observed, descriptors.get),
        )
    proved = publication.overlays.get(site)
    assert proved == (receipt if case == "complete" else None)
    assert publication.targets == output.call_target_refinements
    assert (intern.slot_count(), intern.atom_count(), solver.call_edges()) == counts
    assert metrics.events() == ()


def test_mode_a_live_publication_retains_raw_lookup_rebinding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = (
        "def a(): return 11\ndef b(): return 23\ndef __getattr__(name): return None\n"
        "def _go():\n    selected = a if True else b\n    probe = selected()\n_go()\n"
    )
    output, _ = _project(tmp_path, source)
    solver, intern = output.pt_solver, output.intern
    queries = collect_session_queries(output.sym_index, solver, intern, 100)
    (query,) = (item for item in queries if item.target_kind is QueryTargetKind.CALL_CALLEE)
    real_lookup = solver.get_slot_val
    raw_reads: list[tuple[str, ids.SlotId]] = []

    def resumed(slot: ids.SlotId) -> _Val:
        raw_reads.append(("resumed", slot))
        return real_lookup(slot)

    def first(slot: ids.SlotId) -> _Val:
        raw_reads.append(("first", slot))
        monkeypatch.setattr(solver, "get_slot_val", resumed)
        return real_lookup(slot)

    monkeypatch.setattr(solver, "get_slot_val", first)
    metrics = InMemoryTelemetryRecorder()
    publication = publish_call_consumer_views(
        tuple(output.call_target_refinements.items()),
        (query, query),
        output.sym_index,
        solver,
        intern,
        output.tamper_indexer,
        metrics,
    )
    assert raw_reads == [("first", query.target_slot), ("resumed", query.target_slot)]
    assert publication.overlays == output.mode_a_overlays
    assert metrics.build_activation_counters().mode_a_consumer_overlays == 1


def _project(tmp_path: Path, source: str) -> tuple[SessionOutput, dict[str, ir.IRScopeUnit]]:
    (tmp_path / "main.py").write_text(source, encoding="utf-8")
    out = DemandDrivenOrchestrator().run_project(str(tmp_path))
    scopes = (out.sym_index.get_scope_unit(sid) for sid in out.sym_index.scope_ids_in_project())
    return out, {scope.qualname: scope for scope in scopes}


def _slice(scope: ir.IRScopeUnit, target: StmtId) -> BackwardSlice:
    return BackwardSlice(
        target, scope.scope_id, (scope.scope_id,), (scope.scope_id,), False, (), len(scope.stmts)
    )


def _strings(intern: ids.SessionInternTable, *names: str) -> _Val:
    value = _Val.bottom()
    for name in names:
        atom = intern.intern_atom(
            ids.AtomDescriptor(ids.AtomKind.CONST_STR, repr(name), const_val=name)
        )
        value = replace(value, v_exact=value.v_exact.add(atom))
    return value


def test_numeric_features_use_real_support_and_operand_denominators(tmp_path: Path) -> None:
    source = """
def outer():
    def inner(obj, text, receiver, extras, named, flag, second):
        while flag:
            while second:
                obj.status
                obj['read'] = receiver
                notify(text, receiver, *extras, **named)
                second = False
            flag = False
        return obj
    return inner
"""
    out, scopes = _project(tmp_path, source)
    scope = next(scope for name, scope in scopes.items() if name.endswith(".inner"))
    arguments = _slice(scope, scope.stmts[-1].stmt_id), out.sym_index, out.pt_solver, 100

    receiver_atoms = tuple(
        out.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, name, class_qualname=name))
        for name in ("Alpha", "Beta")
    )
    receivers = _Val.from_exact_atom(receiver_atoms[0]).join(
        _Val.from_exact_atom(receiver_atoms[1]), out.norm
    )
    for name, value in (
        ("obj", receivers),
        ("text", _strings(out.intern, "left", "right")),
        ("receiver", _Val.from_exact_atom(receiver_atoms[0])),
        ("extras", _strings(out.intern, "unpacked")),
        ("named", _strings(out.intern, "unpacked")),
    ):
        slot = out.intern.intern_slot(ids.make_var_slot_desc(scope.scope_id, name))
        out.pt_solver.add_base_fact(slot, value)
    out.pt_solver.solve_to_fixpoint()
    measured = collect_slice_telemetry(*arguments, intern=out.intern, current_state_count=7)
    assert measured.hotspot_qualname == scope.qualname
    assert measured.max_candidate_width == 2
    assert measured.const_str_arg_ratio == 1 / 4
    assert measured.attr_dict_op_ratio == 2 / len(scope.stmts)
    assert (measured.current_state_count, measured.state_budget) == (7, 100)
    assert "branches=2" in measured.signature_snippet
    assert "natural_loop_depth=2" in measured.signature_snippet
    assert "lexical_scope_depth=1 closure_depth=1" in measured.signature_snippet
    partial = collect_slice_telemetry(*arguments)
    assert "points_to=unavailable" in partial.signature_snippet
    assert partial.attr_dict_op_ratio == measured.attr_dict_op_ratio
    assert partial.current_state_count == 0
    with pytest.raises(ValueError):
        collect_slice_telemetry(*arguments, current_state_count=-1)


def test_loop_telemetry_reuses_only_immutable_graphs_in_one_collector(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output, scopes = _project(
        tmp_path,
        "def visit(obj, flag):\n    while flag:\n        obj.attribute\n        flag = False\n",
    )
    scope = next(scope for name, scope in scopes.items() if name.endswith(".visit"))
    symbols = output.sym_index
    graph = symbols.get_cfg(scope.scope_id)
    cut = _slice(scope, scope.stmts[-1].stmt_id)
    axes = cut, symbols, output.pt_solver, 20
    changed = replace(
        graph,
        out_edges=immutable_map_from_pairs(
            (bid, tuple(edge for edge in edges if edge.channel is not EdgeChannel.LOOP_BACK))
            for bid, edges in graph.out_edges.items()
        ),
        in_edges=immutable_map_from_pairs(
            (bid, tuple(edge for edge in edges if edge.channel is not EdgeChannel.LOOP_BACK))
            for bid, edges in graph.in_edges.items()
        ),
    )
    active = [graph]

    class LiveGraph(ControlFlowGraph):
        def succs(
            self, block_id: BlockId, channel: EdgeChannel | None = None
        ) -> tuple[CFGEdge, ...]:
            return active[0].succs(block_id, channel)

        def preds(
            self, block_id: BlockId, channel: EdgeChannel | None = None
        ) -> tuple[CFGEdge, ...]:
            return active[0].preds(block_id, channel)

    live = LiveGraph(
        graph.scope_id,
        graph.entry_block,
        graph.normal_exit_block,
        graph.uncaught_exc_exit_block,
        graph.blocks,
        graph.block_index,
        graph.out_edges,
        graph.in_edges,
    )
    original = slice_telemetry_collector._natural_loop_depth
    computations: list[int] = []

    def measured(current: ControlFlowGraph) -> int:
        computations.append(id(current))
        return original(current)

    monkeypatch.setattr(slice_telemetry_collector, "_natural_loop_depth", measured)
    monkeypatch.setattr(slice_telemetry_collector, "_LOOP_DEPTH_GRAPH_LIMIT", 1)
    collector = SliceTelemetryCollector()
    first = collector(*axes, intern=output.intern)
    assert "natural_loop_depth=1" in first.signature_snippet
    slot = output.intern.intern_slot(ids.make_var_slot_desc(scope.scope_id, "obj"))
    inside = output.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, "New"))
    output.pt_solver.add_base_fact(slot, _Val.from_exact_atom(inside))
    output.pt_solver.solve_to_fixpoint()
    second = collector(*axes, intern=output.intern, current_state_count=4)
    assert second.max_candidate_width > first.max_candidate_width
    assert second.current_state_count == 4 and computations == [id(graph)]

    symbols.register_module_units((), (changed,), output.intern)
    assert "natural_loop_depth=0" in collector(*axes).signature_snippet
    assert "natural_loop_depth=0" in collector(*axes).signature_snippet
    assert computations == [id(graph), id(changed), id(changed)]
    symbols.register_module_units((), (live,), output.intern)
    assert "natural_loop_depth=1" in collector(*axes).signature_snippet
    active[0] = changed
    assert "natural_loop_depth=0" in collector(*axes).signature_snippet
    assert computations[-2:] == [id(live), id(live)]
    fresh = SliceTelemetryCollector()
    assert "natural_loop_depth=0" in fresh(*axes).signature_snippet
    active[0] = graph
    assert "natural_loop_depth=1" in fresh(*axes).signature_snippet
    assert computations[-2:] == [id(live), id(live)]


def _reached_after_false_guard(output: SessionOutput, scope: ir.IRScopeUnit) -> frozenset[BlockId]:
    graph = output.sym_index.get_cfg(scope.scope_id)
    jump = next(stmt for stmt in scope.stmts if isinstance(stmt, ir.IRJumpCond))
    definition = next(
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, ir.IRAssignConst) and stmt.target == jump.cond_var
    )
    assert definition.lit_val is False
    reached = {graph.entry_block}
    pending = [graph.entry_block]
    while pending:
        block = pending.pop()
        for edge in graph.succs(block):
            if block == BlockId(jump.stmt_id) and edge.dst == jump.true_target:
                continue
            if edge.dst not in reached:
                reached.add(edge.dst)
                pending.append(edge.dst)
    return frozenset(reached)


def test_real_dead_branch_proof_and_mandatory_dominator_upgrade_seal(tmp_path: Path) -> None:
    out, scopes = _project(
        tmp_path,
        """
import main as own
if False:
    copied = own
    setattr(copied, 'other', 1)
""",
    )
    module = scopes["main"]
    sites = frozenset(out.tamper_indexer.get_dyn_attr_write_sites("main"))
    (site,) = sites
    graph = out.sym_index.get_cfg(module.scope_id)
    inferred = _reached_after_false_guard(out, module)
    copy = next(stmt for stmt in module.stmts if isinstance(stmt, ir.IRCopyVar))
    dead_dominator = BlockId(copy.stmt_id)
    assert dead_dominator not in inferred and BlockId(site) not in inferred
    evidence = LocalTamperCoverage(True, inferred, frozenset({dead_dominator}))
    cut = _slice(module, site)
    args = cut, out.sym_index, "main", sites
    proved = compute_locally_disproved_tamper_sites(*args, {module.scope_id: evidence})
    assert proved == sites
    sealer = StratifiedModuleSealer()
    assert (
        sealer.evaluate_module("main", out.tamper_indexer, sites, frozenset()).status
        is SealStatus.UNSEALED
    )
    assert (
        sealer.evaluate_module("main", out.tamper_indexer, sites, proved).status
        is SealStatus.SEALED
    )
    incomplete = replace(evidence, all_entries_covered=False)
    assert not compute_locally_disproved_tamper_sites(*args, {module.scope_id: incomplete})
    loose = replace(evidence, unreachable_blocks=frozenset())
    assert not compute_locally_disproved_tamper_sites(*args, {module.scope_id: loose})
    contradiction = replace(evidence, reached_blocks=inferred | {dead_dominator})
    assert not compute_locally_disproved_tamper_sites(*args, {module.scope_id: contradiction})
    truncated = replace(cut, is_truncated=True)
    assert not compute_locally_disproved_tamper_sites(
        truncated, out.sym_index, "main", sites, {module.scope_id: evidence}
    )
    assert any(edge.channel is EdgeChannel.EXCEPTION for edge in graph.succs(BlockId(site)))


@pytest.mark.parametrize(
    ("names", "queried", "port", "ordinary", "expected"),
    (
        (("other",), ("target",), False, True, True),
        (("other", "alias"), ("target",), False, True, True),
        (("other", "target"), ("target",), False, True, False),
        (("other",), ("target",), True, True, False),
        (("other",), (), False, True, False),
        ((), ("target",), False, True, False),
        (("other",), ("target",), False, False, False),
    ),
)
def test_name_disproof_requires_non_intercepting_closed_string_support(
    tmp_path: Path,
    names: tuple[str, ...],
    queried: tuple[str, ...],
    port: bool,
    ordinary: bool,
    expected: bool,
) -> None:
    out, scopes = _project(tmp_path, "import main as own\nsetattr(own, 'other', 1)\n")
    module = scopes["main"]
    sites = frozenset(out.tamper_indexer.get_dyn_attr_write_sites("main"))
    (site,) = sites
    graph = out.sym_index.get_cfg(module.scope_id)
    names_value = _strings(out.intern, *names)
    if port:
        opening = out.intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, site))
        names_value = names_value.join(_Val.from_open_port(opening), out.norm)
    evidence = LocalTamperCoverage(
        True,
        frozenset(graph.reverse_postorder()),
        ordinary_setattr_names=((site, names_value),) if ordinary else (),
    )
    cut = _slice(module, site)
    proved = compute_locally_disproved_tamper_sites(
        cut,
        out.sym_index,
        "main",
        sites,
        {module.scope_id: evidence},
        frozenset(queried),
        intern=out.intern,
    )
    assert proved == (sites if expected else frozenset())
    certificate = StratifiedModuleSealer().evaluate_module(
        "main", out.tamper_indexer, sites, proved
    )
    assert (certificate.status is SealStatus.SEALED) == expected


class _RecordingSolver(IncrementalPointsToSolver):
    def __init__(
        self,
        out: SessionOutput,
        root: ScopeId,
        host: ScopeId,
        call: StmtId,
        *,
        root_closed: bool = False,
    ) -> None:
        super().__init__(out.intern, out.norm, out.sym_index, out.tamper_indexer)
        self.root, self.host, self.call = root, host, call
        self.root_closed = root_closed
        self.invalidated: list[ids.CertId] = []

    def callers_of_scope(self, scope_id: ScopeId) -> tuple[tuple[ScopeId, StmtId], ...]:
        return ((self.host, self.call),) if scope_id == self.root else ()

    def is_all_callers_closed(self, scope_id: ScopeId) -> bool:
        return scope_id == self.host or (scope_id == self.root and self.root_closed)

    def invalidate_certificate(self, cert_id: ids.CertId) -> None:
        self.invalidated.append(cert_id)
        super().invalidate_certificate(cert_id)


@pytest.mark.parametrize("root_closed", (False, True))
@pytest.mark.parametrize(
    "revision", ("legacy", "sibling_hash", "sibling_removed", "sibling_added", "selective_added")
)
def test_source_revision_revokes_exact_redirect_or_additive_fallback(
    tmp_path: Path, root_closed: bool, revision: str
) -> None:
    out, scopes = _project(
        tmp_path, "def root():\n    return 1\n\ndef host():\n    return root()\n"
    )
    root, parent = scopes["main.root"], scopes["main.host"]
    target = root.stmts[-1].stmt_id
    call = next(stmt.stmt_id for stmt in parent.stmts if isinstance(stmt, ir.IRCallStmt))
    solver = _RecordingSolver(out, root.scope_id, parent.scope_id, call, root_closed=root_closed)
    root_anchor, lifted = (
        out.intern.intern_slot(ids.make_anchor_slot_desc(site)) for site in (target, call)
    )
    source = out.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.VAR, root.scope_id, "coarse"))
    port = out.intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, call))
    coarse = _Val.from_open_port(port)
    solver.add_base_fact(source, coarse)
    solver.add_edge(source, root_anchor, EdgeKind.DEFAULT_COARSE_SUB)
    solver.add_edge(source, lifted, EdgeKind.DEFAULT_COARSE_SUB)
    solver.solve_to_fixpoint()
    replacement = _Val.from_exact_atom(ids.TRUE_ATOM_ID)
    summary = SliceRefinementSummary(
        replacement, frozenset(), ImmutableMap.empty(), (), False, False
    )
    epoch = out.tamper_indexer.current_epoch()
    cut = replace(_slice(root, target), included_scopes=(root.scope_id, parent.scope_id))
    fp = DependencyFingerprint((("main", "before"),), frozenset({"main"}), epoch, "config")
    seal = ModuleSealCertificate("main", SealStatus.SEALED, epoch, ())
    bridge = DualModeBackfillBridge()
    if revision != "legacy":
        summary = replace(summary, source_inventory=frozenset({"main", "sibling"}))
        assert (
            bridge.apply_refinement(
                root_anchor, cut, summary, (seal,), fp, solver, out.intern, epoch
            )
            is None
        )
        assert solver.get_slot_val(root_anchor) == coarse
        fp = replace(fp, ast_hashes=(*fp.ast_hashes, ("sibling", "before")))
    record = bridge.apply_refinement(
        root_anchor, cut, summary, (seal,), fp, solver, out.intern, epoch
    )
    assert record is not None and record.target_slot == root_anchor
    assert record.source_inventory == summary.source_inventory
    solver.solve_to_fixpoint()
    if root_closed:
        assert record.mode is BackfillMode.CERTIFIED_ANCHOR_REDIRECT
        assert record.eliminated_open_ports == (port,)
        assert solver.get_slot_val(root_anchor) == replacement
    else:
        assert record.mode is BackfillMode.ADDITIVE_EXPAND
        assert not record.eliminated_open_ports
        assert solver.get_slot_val(root_anchor) == coarse.join(replacement, out.norm)
    assert solver.get_slot_val(lifted) == coarse
    added = replace(fp, ast_hashes=(*fp.ast_hashes, ("new", "new")))
    unchanged = added if revision == "legacy" else fp
    assert bridge.revalidate_or_revoke_records((record,), unchanged, solver) == (record,)
    assert bridge.revalidate_or_revoke_records((record,), {"main": "before"}, solver) == (record,)
    assert not solver.invalidated
    revisions = {
        "legacy": replace(fp, ast_hashes=(("main", "after"),)),
        "sibling_hash": replace(fp, ast_hashes=(("main", "before"), ("sibling", "after"))),
        "sibling_removed": replace(fp, ast_hashes=(("main", "before"),)),
        "sibling_added": added,
    }
    revised: DependencyFingerprint | dict[str, str | None]
    if revision == "selective_added":
        new_source = tmp_path / "new.py"
        new_source.write_text("from main import root\nvalue = root()\n", encoding="utf-8")
        revised = {"new": sha256(new_source.read_bytes()).hexdigest()}
    else:
        revised = revisions[revision]
    assert bridge.revalidate_or_revoke_records((record, record), revised, solver) == ()
    assert solver.invalidated == [record.cert_id]
    assert solver.get_slot_val(root_anchor) == coarse
    assert solver.get_slot_val(lifted) == coarse
    if root_closed and revision == "legacy":
        retry = bridge.apply_refinement(
            root_anchor, cut, summary, (seal,), revisions["legacy"], solver, out.intern, epoch
        )
        assert retry is not None and retry.mode is BackfillMode.ADDITIVE_EXPAND
        assert retry.target_slot == root_anchor and not retry.eliminated_open_ports
        assert solver.get_slot_val(root_anchor) == coarse.join(replacement, out.norm)
        assert solver.get_slot_val(lifted) == coarse


def test_native_caller_keeps_its_own_result_after_local_producer_refinement(tmp_path: Path) -> None:
    source = (
        "def _read():\n"
        "    values = {0: 13, 1: 'other'}\n"
        "    while True:\n"
        "        break\n"
        "        values = unresolved()\n"
        "    intermediate = values[0]\n"
        "    return 'native-final'\n"
        "answer = _read()\n"
    )
    path = tmp_path / "main.py"
    path.write_text(source, encoding="utf-8")
    native: dict[str, object] = {}
    exec(compile(source, str(path), "exec"), native)
    analyzer = DemandDrivenOrchestrator()
    baseline = analyzer.run_project(str(tmp_path), enable_smt=False, enable_backfill=False)
    refined = analyzer.run_project(str(tmp_path), enable_smt=False)
    for output in (baseline, refined):
        scopes = tuple(
            map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project())
        )
        module, reader = scopes
        (call,) = [stmt for stmt in module.stmts if isinstance(stmt, ir.IRCallStmt)]
        (load,) = [stmt for stmt in reader.stmts if isinstance(stmt, ir.IRLoadSubscr)]
        anchor = output.intern.intern_slot(ids.make_anchor_slot_desc(call.stmt_id))
        caller = output.pt_solver.get_slot_val(anchor)
        observed = {output.intern.get_atom(ids.AtomId(atom)).const_val for atom in caller.v_exact}
        assert caller.is_closed_exact() and observed == {native["answer"]}
        checked = output.refined_queries.get(load.stmt_id)
        assert checked is not None and checked.is_closed_exact()
        assert {output.intern.get_atom(ids.AtomId(atom)).const_val for atom in checked.v_exact} == {
            13
        }
        assert (len(output.backfill_records) == 1) is (output is refined)


def test_dead_sibling_is_not_a_disproof_for_a_live_join_site(tmp_path: Path) -> None:
    out, scopes = _project(
        tmp_path,
        """
import main as own
if False:
    unrelated = own
setattr(own, 'target', 1)
""",
    )
    scope = scopes["main"]
    inferred = _reached_after_false_guard(out, scope)
    (site,) = out.tamper_indexer.get_dyn_attr_write_sites("main")
    dead = next(stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCopyVar))
    assert BlockId(site) in inferred and BlockId(dead.stmt_id) not in inferred
    # Report only partial per-block facts, despite closed method entries.
    reach = inferred - {BlockId(site)}
    evidence = LocalTamperCoverage(True, reach, frozenset({BlockId(dead.stmt_id)}))
    arguments = _slice(scope, site), out.sym_index, "main", frozenset({site})
    assert not compute_locally_disproved_tamper_sites(*arguments, {scope.scope_id: evidence})
    assert not compute_locally_disproved_tamper_sites(*arguments, {})


@pytest.mark.parametrize("change", ("epoch", "seal", "config", "missing_source"))
def test_changed_dependency_never_keeps_an_additive_certificate(
    tmp_path: Path, change: str
) -> None:
    out, scopes = _project(tmp_path, "x = 1")
    scope = scopes["main"]
    site = scope.stmts[0].stmt_id
    solver = _RecordingSolver(out, scope.scope_id, scope.scope_id, site)
    cert = out.intern.alloc_cert_id()
    slot = out.intern.intern_slot(ids.make_anchor_slot_desc(site))
    value = _Val.from_exact_atom(ids.TRUE_ATOM_ID)
    solver.add_base_fact(slot, value, cert)
    solver.solve_to_fixpoint()
    original = DependencyFingerprint((("main", "hash"),), frozenset({"main"}), 0)
    revisions = {
        "epoch": replace(original, tamper_epoch=1),
        "seal": replace(original, sealed_modules=frozenset()),
        "config": replace(original, config_hash="new"),
        "missing_source": replace(original, ast_hashes=()),
    }
    record = BackfillRecord(cert, BackfillMode.ADDITIVE_EXPAND, slot, (), original)
    retained = DualModeBackfillBridge().revalidate_or_revoke_records(
        (record,), revisions[change], solver
    )
    assert not retained and solver.invalidated == [cert]
    assert solver.get_slot_val(slot) == _Val.bottom()
