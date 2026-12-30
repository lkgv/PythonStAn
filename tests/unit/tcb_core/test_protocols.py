"""Verify runtime protocols and reusable in-memory implementations."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest
from tests.fixtures.contract_mocks import (
    StubPointsToGraphView,
    StubSymbolIndexView,
    StubTamperIndexView,
)

from pythonstan.graph.cfg_model import BasicBlock, BlockId, ControlFlowGraph, ScopeId, StmtId
from pythonstan.tcb_core.errors import TCBInvariantViolationError
from pythonstan.tcb_core.ir_nodes import IRScopeUnit, ScopeKind
from pythonstan.tcb_core.lattice.intern_table import AtomDescriptor, AtomId, AtomKind, SlotId
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.protocols import (
    DiffConstraint,
    DisjunctiveClause,
    EqLiteral,
    GatedLoopSummarizer,
    GatedPartitionAdvisor,
    GatedSeedInjector,
    LeakageSlotDiff,
    PartitionStrategy,
    PointsToGraphView,
    QFUFIDLFormula,
    QFUFIDLSolverBackend,
    RawCallEdgeDTO,
    RelInvProposal,
    SeedCandidateDTO,
    SliceTelemetryDTO,
    SolveStatus,
    SymbolIndexView,
    TamperIndexView,
    UFApplication,
    VerifiedSeedReceipt,
    assert_protocol_compliance,
)
from pythonstan.utils.immutable_map import ImmutableMap, immutable_map_from_pairs


def test_symbol_protocol_and_fixture_storage() -> None:
    scope = IRScopeUnit(
        ScopeId(5),
        None,
        ScopeKind.MODULE,
        "pkg",
        "pkg",
        "pkg.py",
        None,
        (),
        frozenset(),
        frozenset(),
        (),
        (),
    )
    entry = BlockId(0)
    block = BasicBlock(entry, ())
    cfg = ControlFlowGraph(
        scope.scope_id,
        entry,
        entry,
        entry,
        (block,),
        immutable_map_from_pairs(((entry, block),)),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
    )
    stub = StubSymbolIndexView(
        qualnames={"pkg.callable": AtomId(11)},
        scope_units={scope.scope_id: scope},
        cfgs={scope.scope_id: cfg},
        modules=("z", "pkg", "a"),
    )
    assert assert_protocol_compliance(stub, SymbolIndexView) is stub
    assert stub.resolve_qualname("pkg.callable") == AtomId(11)
    assert stub.resolve_qualname("missing") is None
    assert stub.get_scope_unit(scope.scope_id) is scope
    assert stub.get_cfg(scope.scope_id) is cfg
    assert stub.all_module_qualnames() == ("a", "pkg", "z")
    assert stub.scope_ids_in_project() == (scope.scope_id,)
    with pytest.raises(KeyError):
        stub.get_cfg(ScopeId(0))


def test_tamper_protocol_and_delta_recording() -> None:
    stub = StubTamperIndexView(
        escaped_globals={"escaped"},
        dynamic_write_sites={"derived": (StmtId(2), StmtId(1), StmtId(1))},
        sys_modules_writes={"modules"},
        pep562_hooks={"hooked"},
        epoch=2,
        affected_modules=("z", "a", "z"),
    )
    assert assert_protocol_compliance(stub, TamperIndexView) is stub
    assert stub.has_escaped_globals("escaped")
    assert not stub.has_escaped_globals("missing")
    assert stub.get_dyn_attr_write_sites("derived") == (StmtId(1), StmtId(2))
    assert stub.get_dyn_attr_write_sites("missing") == ()
    assert stub.has_sys_modules_write("modules")
    assert stub.has_pep562_hook("hooked")
    assert stub.current_epoch() == 2
    module = AtomDescriptor(AtomKind.MODULE, "module")
    assert stub.notify_points_to_delta(StmtId(12), True, False, [module]) == ("a", "z")
    assert stub.deltas == [(StmtId(12), True, False, (module,))]
    assert stub.current_epoch() == 3
    assert stub.notify_points_to_delta(StmtId(12), False, False, ()) == ()
    assert stub.current_epoch() == 3


def test_points_to_protocol_and_producer_order() -> None:
    lattice_value = ProductLatticeVal.from_exact_atom(AtomId(11))
    callee = ScopeId(1)
    callsites = ((ScopeId(4), StmtId(4)), (ScopeId(3), StmtId(8)))
    stub = StubPointsToGraphView(
        slot_values={SlotId(0): lattice_value},
        producers={SlotId(0): (SlotId(8), SlotId(6), SlotId(8))},
        callers={callee: callsites},
        closed_scopes={callee},
    )
    assert assert_protocol_compliance(stub, PointsToGraphView) is stub
    assert stub.get_slot_val(SlotId(0)) is lattice_value
    assert stub.get_slot_val(SlotId(1)) == ProductLatticeVal.bottom()
    assert stub.incoming_producers(SlotId(0)) == (SlotId(6), SlotId(8))
    assert stub.incoming_producers(SlotId(1)) == ()
    assert stub.callers_of_scope(callee) == tuple(reversed(callsites))
    assert stub.callers_of_scope(ScopeId(2)) == ()
    assert stub.is_all_callers_closed(callee)
    assert not stub.is_all_callers_closed(ScopeId(2))


def test_incomplete_implementation_fails_with_immutable_invariant_diagnostic() -> None:
    class MissingMethods:
        def resolve_qualname(self, qual_spec: str) -> AtomId | None:
            return None

    with pytest.raises(TCBInvariantViolationError, match=r"MissingMethods.*SymbolIndexView") as exc:
        assert_protocol_compliance(MissingMethods(), SymbolIndexView)
    assert exc.value.code == "PROTOCOL_MISMATCH"
    assert exc.value.location == "pythonstan.tcb_core.protocols"


def test_cyclic_analysis_and_solver_contract_dtos_keep_exact_shape() -> None:
    inequality = DiffConstraint("left", "right", 3)
    function = UFApplication("result", "f", ("term",))
    equality = EqLiteral("result", "lhs", True, (function,))
    clause = DisjunctiveClause((((inequality,), (equality,)), ((), ())))
    formula = QFUFIDLFormula((inequality,), (equality,), (clause,))
    assert formula.disjunctions[0].branches[0] == ((inequality,), (equality,))
    assert EqLiteral("a", "b", False).uf_apps == ()
    assert QFUFIDLFormula((), ()).disjunctions == ()
    assert {status.value for status in SolveStatus} == {"SAT", "UNSAT", "UNKNOWN"}

    telemetry = SliceTelemetryDTO("module.scope", "x", 3, 0.1, 0.2, 30, 60)
    proposal = RelInvProposal("Header", "Post")
    leakage = LeakageSlotDiff("consecution", "value", ("atom",), ("port",))
    receipt = VerifiedSeedReceipt(False, SlotId(2), None, None)
    candidate = SeedCandidateDTO(receipt.target_slot, StmtId(3), "module.callable", "hint")
    edge = RawCallEdgeDTO("module", "module.scope", 5, candidate.proposed_qualname, "Exact")

    assert proposal.header_inv_dsl == "Header"
    assert leakage.leaked_open_ports == ("port",)
    assert telemetry.state_budget == 60 and telemetry.hotspot_qualname == edge.caller_scope
    assert receipt.injected_val is None and edge.provenance == "Exact"
    assert len(PartitionStrategy) == 6
    with pytest.raises(FrozenInstanceError):
        edge.callsite_line = 8


def test_all_agent_and_solver_interfaces_support_runtime_checks() -> None:
    class PipelineStubs:
        def solve(self, formula: QFUFIDLFormula, timeout_ms: int = 50) -> SolveStatus:
            return SolveStatus.UNKNOWN

        def select_strategy(self, telemetry: SliceTelemetryDTO) -> PartitionStrategy:
            return PartitionStrategy.ZERO_INSENSITIVE

        def synthesize_verified_loop(self) -> RelInvProposal | None:
            return None

        def propose_verified_seeds(self) -> tuple[VerifiedSeedReceipt, ...]:
            return ()

    stubs = PipelineStubs()
    assert isinstance(stubs, QFUFIDLSolverBackend)
    assert isinstance(stubs, GatedPartitionAdvisor)
    assert isinstance(stubs, GatedLoopSummarizer)
    assert isinstance(stubs, GatedSeedInjector)
