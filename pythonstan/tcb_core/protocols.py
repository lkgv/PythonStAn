"""Frozen data and runtime interfaces shared by analysis components."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Literal, Protocol, TypeVar, runtime_checkable

from pythonstan.graph.cfg_model import BlockId, ControlFlowGraph, ScopeId, StmtId
from pythonstan.tcb_core import options
from pythonstan.tcb_core.errors import TCBInvariantViolationError
from pythonstan.tcb_core.ir_nodes import IRScopeUnit
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    SessionInternTable,
    SlotId,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)


class SolveStatus(Enum):
    """Outcome of a bounded satisfiability query."""

    SAT = "SAT"
    UNSAT = "UNSAT"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class DiffConstraint:
    """Integer difference inequality u - v <= max_diff."""

    u_var: str
    v_var: str
    max_diff: int


@dataclass(frozen=True, slots=True)
class UFApplication:
    """Term naming the result of an uninterpreted function application."""

    result_term: str
    func_name: str
    arg_terms: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EqLiteral:
    """Equality or disequality between terms and their associated applications."""

    lhs_term: str
    rhs_term: str
    is_equal: bool
    uf_apps: tuple[UFApplication, ...] = ()


@dataclass(frozen=True, slots=True)
class DisjunctiveClause:
    """Alternatives consisting of conjunctions of differences and equalities."""

    branches: tuple[tuple[tuple[DiffConstraint, ...], tuple[EqLiteral, ...]], ...]


@dataclass(frozen=True, slots=True)
class QFUFIDLFormula:
    """Conjunction of integer differences, term literals, and disjunctions."""

    diff_constraints: tuple[DiffConstraint, ...]
    eq_literals: tuple[EqLiteral, ...]
    disjunctions: tuple[DisjunctiveClause, ...] = ()


class PartitionStrategy(Enum):
    """Context partition permitted at a local analysis hotspot."""

    RECV_AND_CONST_KEY = "1-RecvCls+ConstKey"
    ONE_RECV_CLS = "1-RecvCls"
    CONST_KEY = "ConstKey"
    ONE_CALL_SITE = "1-CallSite"
    ARG_ORIGIN = "ArgOrigin"
    ZERO_INSENSITIVE = "0-Insensitive"


@dataclass(frozen=True, slots=True)
class SliceTelemetryDTO:
    """Features and budget available when choosing a context partition."""

    hotspot_qualname: str
    signature_snippet: str
    max_candidate_width: int
    const_str_arg_ratio: float
    attr_dict_op_ratio: float
    current_state_count: int
    state_budget: int


@dataclass(frozen=True, slots=True)
class SeedCandidateDTO:
    """Untrusted suggestion of a symbol that could reach a target slot."""

    target_slot: SlotId
    site_stmt_id: StmtId
    proposed_qualname: str
    clue_source: str


@dataclass(frozen=True, slots=True)
class VerifiedSeedReceipt:
    """Outcome of evaluating a proposed seed through the symbol gate."""

    accepted: bool
    target_slot: SlotId
    verified_atom: AtomId | None
    injected_val: ProductLatticeVal | None


@dataclass(frozen=True, slots=True)
class RelInvProposal:
    """Header and postcondition expressions submitted to the loop proof gate."""

    header_inv_dsl: str
    post_summary_dsl: str


@dataclass(frozen=True, slots=True)
class LeakageSlotDiff:
    """Slot evidence missing from a proposed inductive summary."""

    obligation: Literal["initiation", "consecution", "exit_entailment"]
    slot_label: str
    leaked_atoms: tuple[str, ...]
    leaked_open_ports: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RawCallEdgeDTO:
    """A projected call edge and the provenance of its candidate target."""

    caller_module: str
    caller_scope: str
    callsite_line: int
    callee_qualname: str
    provenance: Literal["Exact", "HeuristicSeed"]


@runtime_checkable
class SymbolIndexView(Protocol):
    """Readonly symbol, scope, and control-flow lookup."""

    def resolve_qualname(self, qual_spec: str) -> AtomId | None:
        """Resolve the qualified symbol if it is known."""
        ...

    def get_scope_unit(self, scope_id: ScopeId) -> IRScopeUnit:
        """Return the scope and its statements."""
        ...

    def get_cfg(self, scope_id: ScopeId) -> ControlFlowGraph:
        """Return the control-flow graph of the scope."""
        ...

    def all_module_qualnames(self) -> tuple[str, ...]:
        """Return qualified module names in deterministic order."""
        ...

    def scope_ids_in_project(self) -> tuple[ScopeId, ...]:
        """Return scope identifiers in deterministic order."""
        ...


@runtime_checkable
class TamperIndexView(Protocol):
    """Monotonic module tamper observations and late points-to updates."""

    def has_escaped_globals(self, mod_qual: str) -> bool:
        """Return whether the module's globals have escaped."""
        ...

    def get_dyn_attr_write_sites(self, mod_qual: str) -> tuple[StmtId, ...]:
        """Return sources of possible dynamic attribute writes."""
        ...

    def has_sys_modules_write(self, mod_qual: str) -> bool:
        """Return whether the module binding may be overwritten."""
        ...

    def has_pep562_hook(self, mod_qual: str) -> bool:
        """Return whether the module exposes a dynamic PEP 562 hook."""
        ...

    def current_epoch(self) -> int:
        """Return the latest module tamper epoch."""
        ...

    def notify_points_to_delta(
        self,
        stmt_id: StmtId,
        is_dyn_setattr_target: bool,
        is_external_escape_arg: bool,
        newly_reached_atoms: Sequence[AtomDescriptor],
    ) -> tuple[str, ...]:
        """Index new tamper evidence and return affected qualified modules."""
        ...


@runtime_checkable
class PointsToGraphView(Protocol):
    """Readonly snapshot of points-to evidence and caller coverage."""

    def get_slot_val(self, slot: SlotId) -> ProductLatticeVal:
        """Return the value currently present at a slot."""
        ...

    def incoming_producers(self, slot: SlotId) -> tuple[SlotId, ...]:
        """Return the slots producing evidence at the requested slot."""
        ...

    def callers_of_scope(self, scope_id: ScopeId) -> tuple[tuple[ScopeId, StmtId], ...]:
        """Return caller scopes and statement identities."""
        ...

    def is_all_callers_closed(self, scope_id: ScopeId) -> bool:
        """Return whether caller coverage is closed at the scope."""
        ...


@runtime_checkable
class QFUFIDLSolverBackend(Protocol):
    """Bounded solver for the trusted quantifier-free formula language."""

    def solve(self, formula: QFUFIDLFormula, timeout_ms: int = 50) -> SolveStatus:
        """Return satisfiability, falling back to UNKNOWN when inconclusive."""
        ...


@runtime_checkable
class GatedLoopSummarizer(Protocol):
    """Producer of loop summaries that pass the caller's proof gate."""

    def synthesize_verified_loop(
        self,
        scope: IRScopeUnit,
        header_block: BlockId,
        loop_source_snippet: str,
        check_fn: Callable[[RelInvProposal], tuple[bool, tuple[LeakageSlotDiff, ...], str]],
    ) -> RelInvProposal | None:
        """Return a loop summary only if the supplied check accepts it."""
        ...


@runtime_checkable
class GatedPartitionAdvisor(Protocol):
    """Supplier of an analysis context partition from slice features."""

    def select_strategy(self, telemetry: SliceTelemetryDTO) -> PartitionStrategy:
        """Return the allowed partition for the given hotspot."""
        ...


@runtime_checkable
class GatedSeedInjector(Protocol):
    """Supplier of verified candidates for unresolved open ports."""

    def propose_verified_seeds(
        self,
        unresolved_ports: Sequence[tuple[SlotId, StmtId, str]],
        sym_index: SymbolIndexView,
        intern: SessionInternTable,
        norm: ConstantQuotientNormalizer,
    ) -> tuple[VerifiedSeedReceipt, ...]:
        """Return gate receipts for candidate evidence at unresolved ports."""
        ...


P = TypeVar("P")


def assert_protocol_compliance(instance: P, proto_cls: type[P]) -> P:
    """Return an instance after checking its runtime protocol.

    Raises:
        TCBInvariantViolationError: The required protocol is missing members.

    Invariants:
        Returns the caller's original instance by identity when compliant.
    """
    if not isinstance(instance, proto_cls):
        raise TCBInvariantViolationError(
            "PROTOCOL_MISMATCH",
            proto_cls.__module__,
            f"{type(instance).__name__} does not implement {proto_cls.__name__}",
        )
    return instance


@dataclass(frozen=True, slots=True)
class SessionConfiguration:
    """The stage switches, proof collaborators, and limits for one analysis."""

    enable_global_base: bool = True
    enable_local_refine: bool = True
    enable_smt: bool = True
    prefer_z3: bool = False
    enable_backfill: bool = True
    max_slice_funcs: int = 25
    max_slice_stmts: int = 4000
    max_local_states: int = 256
    smt_branch_timeout_ms: int = 50
    smt_chain_timeout_ms: int = 150
    max_refinement_queries: int = 500
    seed_injector: GatedSeedInjector | None = None
    loop_summarizer: GatedLoopSummarizer | None = None
    partition_advisor: GatedPartitionAdvisor | None = None
    pointer_opts: options.PointerAnalysisOptions = field(
        default_factory=options.PointerAnalysisOptions
    )
    ai_opts: options.AbstractInterpOptions | None = None

    def validate_collaborators(self) -> None:
        for agent, protocol in (
            (self.seed_injector, GatedSeedInjector),
            (self.loop_summarizer, GatedLoopSummarizer),
            (self.partition_advisor, GatedPartitionAdvisor),
        ):
            if agent is not None:
                assert_protocol_compliance(agent, protocol)

    def smt_timeouts(self, mode: options.InterprocSliceMode) -> tuple[int, int | None] | None:
        if not self.enable_smt:
            return None
        chain_ms = (
            None
            if mode is options.InterprocSliceMode.ROOT_SCOPE_ONLY
            else self.smt_chain_timeout_ms
        )
        return self.smt_branch_timeout_ms, chain_ms

    def partition_for(self, mode: options.TracePartitionMode) -> GatedPartitionAdvisor | None:
        return (
            self.partition_advisor
            if mode is options.TracePartitionMode.GALOIS_STRAT_GUIDED
            else None
        )

    @property
    def slice_budget(self) -> tuple[int, int]:
        return self.max_slice_funcs, self.max_slice_stmts

    @property
    def can_backfill(self) -> bool:
        return self.enable_global_base and self.enable_backfill


DEFAULT_SESSION_CONFIGURATION = SessionConfiguration()
