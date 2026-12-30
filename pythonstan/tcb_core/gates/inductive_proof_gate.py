"""Verify loop invariants by initiation, one body step, and exit entailment."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from time import perf_counter_ns
from typing import Final, ParamSpec

from pythonstan.tcb_core.errors import GateRejectedProposalSignal
from pythonstan.tcb_core.gates.leakage_diff_computer import (
    _UNBOUND_LOCAL, _DictBound, _Obligation, _slot_diff,
    compute_state_leakage_diff as compute_state_leakage_diff,
)
from pythonstan.tcb_core.gates.relinv_dsl import (
    AttrElemSubClause, DictClosedKeysClause, DictEntrySubClause, DSLClause, GuardedClause,
    RelInvFormula, SeqElemSubClause, TypeSubClause, VarSubClause, _Candidate, _rejected,
    _singleton, compute_syntactic_mod_set, materialize_dsl_state, parse_relinv_dsl,
    prepare_widened_for_proposal,
)
from pythonstan.tcb_core.ir_nodes import IRScopeUnit, IRStmt
from pythonstan.tcb_core.lattice.intern_table import FALSE_ATOM_ID, TRUE_ATOM_ID, AtomId, SessionInternTable
from pythonstan.tcb_core.lattice.product_lattice import ConstantQuotientNormalizer, ProductLatticeVal
from pythonstan.tcb_core.local_refine.local_state import FieldSlotKey, LocalExecState, WriteEventId
from pythonstan.tcb_core.protocols import LeakageSlotDiff, RelInvProposal, SymbolIndexView
from pythonstan.tcb_core.telemetry import TelemetryEvent, TelemetryLevel, TelemetrySink

_ProofArgs = ParamSpec("_ProofArgs")
_OBLIGATION_TAXONOMY: Final[tuple[tuple[str, str], ...]] = (
    ("initiation", "INITIATION_FAILED"),
    ("consecution", "CONSECUTION_LEAKAGE"),
    ("exit_entailment", "EXIT_ENTAILMENT_FAILED"),
)


def _classify_feedback_dict(payload: Mapping[str, object], ob_map: Mapping[str, str]) -> str:
    if isinstance(rejected := payload.get("rejected"), str) and rejected:
        return rejected
    if isinstance(abstain := payload.get("abstain"), str) and abstain:
        return "YIELD_ESCAPE" if abstain == "yield_escape" else "CANNOT_REPLAY"
    raw_diffs = payload.get("leakage_diffs")
    first = raw_diffs[0] if isinstance(raw_diffs, list) and raw_diffs else None
    ob = first.get("obligation") if isinstance(first, dict) else None
    return ob_map[ob] if isinstance(ob, str) and ob in ob_map else "UNKNOWN_REJECTION"


def classify_gate_rejection(leakage_diffs: Sequence[LeakageSlotDiff], feedback_json: str) -> str:
    """Map structured leakage diffs or gate rejection JSON to canonical taxonomy codes."""
    ob_map = dict(_OBLIGATION_TAXONOMY)
    if leakage_diffs:
        return ob_map.get(leakage_diffs[0].obligation, "UNKNOWN_OBLIGATION")
    try:
        payload: object = json.loads(feedback_json)
    except (ValueError, RecursionError):
        return "INVALID_FEEDBACK"
    return _classify_feedback_dict(payload, ob_map) if isinstance(payload, dict) else "INVALID_FEEDBACK"


@dataclass(frozen=True, slots=True)
class InductiveCheckOutcome:
    """Report a certified state or structured evidence that prevents certification."""

    accepted: bool
    certified_post_state: LocalExecState | None
    leakage_diffs: tuple[LeakageSlotDiff, ...]
    feedback_json: str


@dataclass(slots=True)
class _ProofCandidate(_Candidate):
    """Track checked claims independently of the state returned by the DSL interpreter."""

    dict_bounds: set[_DictBound] = field(default_factory=set)
    entry_bounds: dict[FieldSlotKey, list[ProductLatticeVal]] = field(default_factory=dict)
    dict_key_sets: dict[AtomId, frozenset[str]] = field(default_factory=dict)
    variable_bounds: list[tuple[str, ProductLatticeVal]] = field(default_factory=list)
    guarded_bounds: list[GuardedClause] = field(default_factory=list)
    loop_write_ids: frozenset[WriteEventId] = field(default_factory=frozenset)

    def _projection(self, state: LocalExecState) -> _ProofCandidate:
        cand = _ProofCandidate(
            self.scope, self.entry, state, self.mods, self.allocs, self.symbols, self.intern, self.norm
        )
        cand.loop_write_ids = self.loop_write_ids
        return cand

    def materialize_formula(self, formula: RelInvFormula) -> _ProofCandidate:
        candidate = self._projection(self.state)
        for clause in formula.clauses:
            candidate.apply(clause)
        return candidate

    def materialize(self, text: str) -> _ProofCandidate:
        return self.materialize_formula(parse_relinv_dsl(text))

    def _stamp_loop_writes(self, fkey: FieldSlotKey) -> None:
        if not self.loop_write_ids or (cur := self.state.heap_ver_map.get(fkey)) is None:
            return
        vers = cur[1]
        for wid in self.loop_write_ids:
            vers = vers.add(wid)
        self.state = replace(self.state, heap_ver_map=self.state.heap_ver_map.put(fkey, (cur[0], vers)))

    def _apply_seq_stamped(self, clause: SeqElemSubClause) -> None:
        _Candidate.apply(self, clause)
        if (owner := _singleton(self.value(clause.seq_var))) is not None:
            self._stamp_loop_writes(FieldSlotKey(owner, "any_key", "*"))

    def _apply_attr_stamped(self, clause: AttrElemSubClause) -> None:
        _Candidate.apply(self, clause)
        base_v = self.value(clause.base_var)
        single = _singleton(base_v)
        owners = (
            (single,) if single is not None
            else tuple(AtomId(a) for a in base_v.v_exact) if 1 <= len(base_v.v_exact) <= 4 else ()
        )
        for owner in owners:
            akey = FieldSlotKey(owner, "attr", clause.attr_name)
            self._stamp_loop_writes(akey)
            cur_a = self.state.heap_ver_map.get(akey)
            if cur_a is not None and (cont := _singleton(cur_a[0])) is not None:
                self._stamp_loop_writes(FieldSlotKey(cont, "any_key", "*"))

    def apply(self, clause: DSLClause) -> None:
        if isinstance(clause, SeqElemSubClause):
            self._apply_seq_stamped(clause)
            return
        if isinstance(clause, AttrElemSubClause):
            self._apply_attr_stamped(clause)
            return
        if isinstance(clause, GuardedClause):
            self.guarded_bounds.append(clause)
        if not isinstance(clause, (TypeSubClause, VarSubClause)):
            _Candidate.apply(self, clause)
            return
        location = self.scope, clause.var_name
        check = self if location in self.mods else replace(self, mods=frozenset({location}))
        _Candidate.apply(check, clause)
        self.variable_bounds.append((clause.var_name, check.value(clause.var_name)))

    def narrow_entry(self, clause: DictEntrySubClause) -> None:
        if (owner := _singleton(self.value(clause.dict_var))) is None:
            raise _rejected("UNPROVED_DICT_OWNER", "Unresolved dictionary", clause.dict_var)
        _Candidate.narrow_entry(self, clause)
        slot = FieldSlotKey(owner, "const_key", repr(clause.const_key))
        upper = self.state.heap_ver_map.get(slot)
        assert upper is not None
        self.entry_bounds.setdefault(slot, []).append(upper[0])
        self.dict_bounds.add((owner, clause.const_key))

    def close_keys(self, clause: DictClosedKeysClause) -> None:
        _Candidate.close_keys(self, clause)
        owner = _singleton(self.value(clause.dict_var, initial=True))
        assert owner is not None
        self.dict_key_sets[owner] = self.dict_key_sets.get(owner, clause.closed_keys) & clause.closed_keys

    def _variable_leakage(
        self, obligation: _Obligation, observed: LocalExecState
    ) -> tuple[LeakageSlotDiff, ...]:
        for name, upper in self.variable_bounds:
            value = observed.env_map.get((self.scope, name)) or ProductLatticeVal.bottom()
            label = f"variable:{self.scope}:{name}"
            if value == ProductLatticeVal.bottom():
                return (LeakageSlotDiff(obligation, label, (), _UNBOUND_LOCAL),)
            if (leak := _slot_diff(obligation, label, value, upper, self.intern)) is not None:
                return (leak,)
        return ()

    def _guarded_leakage(
        self, obligation: _Obligation, observed: LocalExecState, scope: IRScopeUnit
    ) -> tuple[LeakageSlotDiff, ...]:
        for clause in self.guarded_bounds:
            location = self.scope, clause.pred_var
            required = TRUE_ATOM_ID if clause.polarity else FALSE_ATOM_ID
            condition = observed.env_map.get(location, ProductLatticeVal.bottom())
            assert condition is not None
            if condition.v_exact and condition.is_closed_exact() and not condition.v_exact.contains(required):
                continue
            assumed = replace(
                observed, env_map=observed.env_map.put(location, ProductLatticeVal.from_exact_atom(required))
            )
            shadow = self._projection(assumed)
            shadow.apply(clause.inner)
            if diffs := shadow.leakage_from(obligation, assumed, scope):
                return diffs
        return ()

    def leakage_from(
        self, obligation: _Obligation, observed: LocalExecState, scope: IRScopeUnit
    ) -> tuple[LeakageSlotDiff, ...]:
        if diffs := compute_state_leakage_diff(
            obligation, observed, self.state, self.intern, norm=self.norm, lexical_scope=scope,
            dict_bounds=self.dict_bounds, dict_key_sets=self.dict_key_sets.items(),
            entry_bounds=self.entry_bounds,
        ):
            return diffs
        return self._variable_leakage(obligation, observed) or self._guarded_leakage(obligation, observed, scope)


def _failed(diffs: tuple[LeakageSlotDiff, ...]) -> InductiveCheckOutcome:
    feedback = json.dumps({"leakage_diffs": [asdict(diff) for diff in diffs]}, sort_keys=True)
    return InductiveCheckOutcome(False, None, diffs, feedback)


class InductiveProofGate:
    """Authorize a post-state only after all three inductive obligations hold."""

    def __init__(self, telemetry: TelemetrySink | None = None) -> None:
        self._telemetry = telemetry
        self.elapsed_ns = self.checked_count = self.accepted_count = 0
        self.rejection_counts: dict[str, int] = {}
        self.first_rejection_counts: dict[str, int] = {}
        self._seen_rejected_sites: set[tuple[int, int]] = set()

    def _record_outcome(self, site_key: tuple[int, int], outcome: InductiveCheckOutcome) -> InductiveCheckOutcome:
        self.checked_count += 1
        if outcome.accepted:
            self.accepted_count += 1
            return outcome
        category = classify_gate_rejection(outcome.leakage_diffs, outcome.feedback_json)
        self.rejection_counts[category] = self.rejection_counts.get(category, 0) + 1
        if site_key not in self._seen_rejected_sites:
            self._seen_rejected_sites.add(site_key)
            self.first_rejection_counts[category] = self.first_rejection_counts.get(category, 0) + 1
        return outcome

    def measure_verifier(
        self, verify: Callable[_ProofArgs, InductiveCheckOutcome]
    ) -> Callable[_ProofArgs, InductiveCheckOutcome]:
        if (sink := self._telemetry) is None:
            return verify

        def measured(*args: _ProofArgs.args, **kwargs: _ProofArgs.kwargs) -> InductiveCheckOutcome:
            started = perf_counter_ns()
            try:
                return verify(*args, **kwargs)
            finally:
                elapsed = max(0, perf_counter_ns() - started)
                self.elapsed_ns += elapsed
                sink.record(
                    TelemetryEvent(
                        "Stage2_Local", "inductive_gate_check", TelemetryLevel.INFO,
                        elapsed / 1_000_000, (("inductive_gate_checked", 1),),
                    )
                )

        return measured

    def verify_proposal(
        self, proposal: RelInvProposal, scope: IRScopeUnit, loop_stmts: Sequence[IRStmt],
        entry_state: LocalExecState, widened_state: LocalExecState, loop_alloc_atoms: frozenset[AtomId],
        step_body_once_fn: Callable[[LocalExecState], tuple[LocalExecState, LocalExecState]],
        sym_index: SymbolIndexView, intern: SessionInternTable, norm: ConstantQuotientNormalizer,
    ) -> InductiveCheckOutcome:
        site_key = (int(scope.scope_id), int(loop_stmts[0].stmt_id) if loop_stmts else -1)
        mod_vars, heap_writes, suspends = compute_syntactic_mod_set(loop_stmts, scope.scope_id)
        if suspends and heap_writes:
            return self._record_outcome(
                site_key, InductiveCheckOutcome(False, None, (), '{"abstain":"yield_escape"}')
            )
        inputs = mod_vars, loop_alloc_atoms, sym_index, intern, norm
        try:
            inv_formula = parse_relinv_dsl(proposal.header_inv_dsl)
            post_formula = parse_relinv_dsl(proposal.post_summary_dsl)
            widened_adj = prepare_widened_for_proposal(
                (*inv_formula.clauses, *post_formula.clauses), scope.scope_id, loop_stmts,
                entry_state, widened_state, step_body_once_fn, intern, norm,
            )
            base = materialize_dsl_state(RelInvFormula(()), scope.scope_id, entry_state, widened_adj, *inputs)
            model = _ProofCandidate(scope.scope_id, entry_state, base, *inputs)
            model.loop_write_ids = frozenset(WriteEventId(st.stmt_id) for st in loop_stmts)
            invariant = model.materialize_formula(inv_formula)
            post_state = model.materialize_formula(post_formula)
            if initiation := invariant.leakage_from("initiation", entry_state, scope):
                return self._record_outcome(site_key, _failed(initiation))
            backedge, loop_exit = step_body_once_fn(invariant.state)
            if consecution := invariant.leakage_from("consecution", backedge, scope):
                return self._record_outcome(site_key, _failed(consecution))
            if entailment := post_state.leakage_from("exit_entailment", loop_exit, scope):
                return self._record_outcome(site_key, _failed(entailment))
        except GateRejectedProposalSignal as rejection:
            payload = {
                "rejected": rejection.reason_code, "detail": rejection.detail,
                "diagnostic_payload": rejection.diagnostic_payload,
            }
            return self._record_outcome(site_key, InductiveCheckOutcome(False, None, (), json.dumps(payload)))
        return self._record_outcome(site_key, InductiveCheckOutcome(True, post_state.state, (), "{}"))
