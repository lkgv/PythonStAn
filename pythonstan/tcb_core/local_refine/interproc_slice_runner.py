"""Coordinate local interprocedural transfer and trusted one-step loop replay."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import TYPE_CHECKING, Literal, TypeAlias

from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import ir_nodes as ir, options as opt, protocols, telemetry as tm
from pythonstan.tcb_core.gates.sound_abstraction_gate import SoundAbstractionGate
from pythonstan.tcb_core.lattice import intern_table as ids, product_lattice as lattice
from pythonstan.tcb_core.local_refine import local_state, partition_strategy_driver as driver
from pythonstan.tcb_core.local_refine.backward_slicer import BackwardSlice
from pythonstan.tcb_core.local_refine.interproc_loop_bridge import (
    LoopVerifier as LoopVerifier,
    ProposalCheck as ProposalCheck,
    ReplayStatement as ReplayStatement,
    _build_trusted_loop_verify_callback,
    _exception_checked_blocks as _exception_checked_blocks,
    _loop_members as _loop_members,
    _Outcome as _Outcome,
    _Replay as _Replay,
)
from pythonstan.utils.immutable_map import ImmutableMap, merge_immutable_maps

if TYPE_CHECKING:
    from pythonstan.tcb_core.local_refine.transfer_engine import ObservedHeapRead

_CannotReplay = cfg.LoopReplayUnavailable
_State: TypeAlias = local_state.LocalExecState
_Arms: TypeAlias = tuple[_State, ...]
_Scope: TypeAlias = ir.IRScopeUnit
_Active: TypeAlias = frozenset[cfg.ScopeId]
_Norm: TypeAlias = lattice.ConstantQuotientNormalizer
_Value: TypeAlias = lattice.ProductLatticeVal
_Opts: TypeAlias = opt.AbstractInterpOptions
_WriteSources: TypeAlias = ImmutableMap[local_state.WriteEventId, _Value]
_Collab: TypeAlias = tuple[
    protocols.GatedPartitionAdvisor | None, ids.SessionInternTable | None, _Norm | None, int
]


@dataclass(frozen=True, slots=True)
class FunctionTransferSummary:
    """A bound input's return evidence and channel-specific final states."""

    return_value: _Value
    normal: _State | None = None
    exception: _State | None = None
    suspended_yield: _State | None = None
    exception_value: _Value | None = None
    yielded_value: _Value | None = None
    write_event_sources: _WriteSources = field(default_factory=ImmutableMap.empty)


_ExitKind = Literal["Norm", "Exc", "Yield"]


def summarize_scope_exits(
    exits: Iterable[tuple[_ExitKind, _Value, _State]], norm: _Norm, opts: _Opts
) -> FunctionTransferSummary | None:
    """Join covered exits by channel. Missing payload evidence cannot certify a call."""
    bottom, channels = _Value.bottom(), dict[_ExitKind, tuple[_State, _Value]]()
    strong = opts.enable_strong_updates
    for channel, payload, committed in exits:
        if payload == bottom:
            return None
        if not strong:
            committed = local_state.weaken_allocations(committed)
        before, value = channels.get(channel, (None, bottom))
        joined = local_state.join_local_states(before, committed, norm, opts=opts)
        assert joined is not None
        channels[channel] = joined, value.join(payload, norm)
    if not channels:
        return None
    normal, returned = channels.get("Norm", (None, bottom))
    exception, raised = channels.get("Exc", (None, None))
    suspended, yielded = channels.get("Yield", (None, None))
    return FunctionTransferSummary(returned, normal, exception, suspended, raised, yielded)


def discard_scope_frame(state: _State, scope_id: cfg.ScopeId) -> _State:
    """Clear frame bindings without dropping shared cells, heap, or escaping shapes."""
    env, sc = state.env_map, state.scalar_map
    for k, _ in state.env_map.items():
        env = env.remove(k) if k[0] == scope_id else env
    for k, _ in state.scalar_map.items():
        sc = sc.remove(k) if k[0] == scope_id else sc
    return replace(state, env_map=env, scalar_map=sc)


def project_call_exit(state: _State, callee: cfg.ScopeId, caller: _State) -> _State:
    """Retain committed effects and restore the caller's path and partition context."""
    projected = discard_scope_frame(state, callee)
    return replace(projected, path_guards=caller.path_guards, partition_tag=caller.partition_tag)


@dataclass(frozen=True, slots=True)
class ResolvedSliceCall:
    """One callable candidate already resolved by the trusted call transfer."""

    caller_scope: cfg.ScopeId
    call_stmt: ir.IRCallStmt
    callee_scope: _Scope
    receiver_atom: ids.AtomId | None = None
    guard_preds: tuple[tuple[ir.IRJumpCond, bool], ...] = ()
    heap_read: ObservedHeapRead | None = field(default=None, kw_only=True)


class SliceCallDisposition(Enum):
    INLINE = "inline"
    SUMMARY = "summary"
    OUTSIDE_SLICE = "outside_slice"
    RECURSION = "recursion"
    INFEASIBLE = "infeasible"


@dataclass(frozen=True, slots=True)
class SliceCallResult:
    """Preserve the attempted mode and leave fallback pending when no summary is available."""

    disposition: SliceCallDisposition
    summary: FunctionTransferSummary | None = None


ResolveSliceCall = Callable[[ResolvedSliceCall, _State], SliceCallResult]
_Done: TypeAlias = FunctionTransferSummary | None
EvaluateSliceScope = Callable[[_Scope, _State, ResolveSliceCall], _Done]
CheckCallChain = Callable[[Sequence[ResolvedSliceCall], _State], bool]
_Path = tuple[ResolvedSliceCall, ...]
_MAX_SUMMARIES_PER_SCOPE = 8
_CachedSummary = tuple[_Path, _State, FunctionTransferSummary]


def _jv(a: _Value | None, ap: object, b: _Value | None, bp: object, norm: _Norm) -> _Value:
    bot = _Value.bottom()
    va = bot if ap is None or a is None else a
    return va.join(bot if bp is None or b is None else b, norm)


def _join_summaries(
    items: Sequence[FunctionTransferSummary], norm: _Norm, opts: _Opts
) -> FunctionTransferSummary:
    acc, jv = items[0], lattice.make_environment_join(norm)
    for s in items[1:]:
        n = local_state.join_local_states(acc.normal, s.normal, norm, opts=opts)
        e = local_state.join_local_states(acc.exception, s.exception, norm, opts=opts)
        y = local_state.join_local_states(acc.suspended_yield, s.suspended_yield, norm, opts=opts)
        rv = _jv(acc.return_value, acc.normal, s.return_value, s.normal, norm)
        ev = _jv(acc.exception_value, acc.exception, s.exception_value, s.exception, norm)
        yv = _jv(acc.yielded_value, acc.suspended_yield, s.yielded_value, s.suspended_yield, norm)
        w = merge_immutable_maps(acc.write_event_sources, s.write_event_sources, jv)
        acc = FunctionTransferSummary(rv, n, e, y, ev if e else None, yv if y else None, w)
    return acc


def _is_direct_leaf_callee(hop: ResolvedSliceCall, path: _Path, truncated: bool) -> bool:
    callee = hop.callee_scope
    if truncated:
        return False
    if callee.qualname.endswith(".__init__"):
        return True
    if hop.receiver_atom is not None or len(path) > 2 or len(callee.stmts) > 24:
        return False
    if callee.cell_vars or callee.free_vars:
        return False
    return not any(w in callee.global_vars for s in callee.stmts for w in ir.stmt_write_vars(s))


@dataclass(eq=False, slots=True)
class _SliceRun:
    included: _Active
    opts: _Opts
    evaluate: EvaluateSliceScope
    check_chain: CheckCallChain | None
    root_entry: _State
    work: dict[str, int] | None
    collab: _Collab = (None, None, None, 256)
    slice_truncated: bool = False
    gate: SoundAbstractionGate = field(default_factory=SoundAbstractionGate)
    active_states: int = 0
    galois_splits: int = 0
    gate_merges: int = 0
    summaries: dict[cfg.ScopeId, list[_CachedSummary]] = field(default_factory=dict)

    def _count(self, name: str, summary: _Done) -> None:
        if self.work is not None and summary is not None:
            self.work[name] += 1

    def _coarsen(self, arms: _Arms, strat: protocols.PartitionStrategy, norm: _Norm) -> _Arms:
        cap, merge = self.collab[3], self.gate.merge_partition_states
        while len(arms) > 1:
            nxt = driver.coerce_on_watchdog(strat, self.active_states + len(arms), cap, self.gate)
            if nxt is strat:
                break
            groups = dict[str, list[_State]]()
            for arm in arms:
                r, k, other = driver._unpack_stored_tag(nxt, arm.partition_tag)
                tag = driver._compose_guided_tag(nxt, r, k, None, None) or other
                groups.setdefault(tag, []).append(replace(arm, partition_tag=tag))
            gs = tuple(groups.values())
            self.gate_merges += sum(len(g) > 1 for g in gs)
            arms = tuple(merge(g, (0,) * len(g), norm)[0] if len(g) > 1 else g[0] for g in gs)
            strat = nxt
        return arms

    def _eval_once(self, scope: _Scope, entry: _State, active: _Active, path: _Path) -> _Done:
        def resolve(hop: ResolvedSliceCall, bound: _State) -> SliceCallResult:
            if hop.caller_scope != scope.scope_id or hop.call_stmt not in scope.stmts:
                raise ValueError("call witness does not belong to its evaluating scope")
            ok = hop.heap_read is None or (not path and hop.heap_read.matches_binding(hop, bound))
            hop = hop if ok else replace(hop, heap_read=None)
            return self.resolve_call(hop, bound, active, (*path, hop))

        return self.evaluate(scope, entry, resolve)

    def evaluate_bound(self, scope: _Scope, entry: _State, active: _Active, path: _Path) -> _Done:
        if not self.opts.enable_strong_updates:
            entry = local_state.weaken_allocations(entry)
        adv, intern, norm, budget = self.collab
        mode = self.opts.trace_partition_mode
        uniform = mode is opt.TracePartitionMode.UNIFORM_FULL
        guided = mode is opt.TracePartitionMode.GALOIS_STRAT_GUIDED and adv is not None
        if not (uniform or guided) or intern is None or norm is None:
            return self._eval_once(scope, entry, active, path)
        if uniform:
            strat = protocols.PartitionStrategy.RECV_AND_CONST_KEY
        else:
            assert adv is not None
            dto = driver.build_live_slice_telemetry(scope, entry, intern, budget)
            strat = self.gate.validate_initial_strategy(adv.select_strategy(dto).value)
        raw = driver._split_entry_arms((scope, self.opts, intern, ()), entry, strat)
        return self._eval_arms(scope, self._coarsen(raw, strat, norm), active, path, norm)

    def _eval_arms(self, sc: _Scope, arms: _Arms, act: _Active, path: _Path, norm: _Norm) -> _Done:
        prev, delta = self.root_entry, (len(arms) if len(arms) > 1 else 0)
        self.galois_splits += len(arms) - 1
        self.active_states += delta
        try:
            outs: list[FunctionTransferSummary] = []
            for arm in arms:
                self.root_entry = arm if not path else prev
                if (out := self._eval_once(sc, arm, act, path)) is None:
                    return None
                outs.append(out)
        finally:
            self.active_states -= delta
            self.root_entry = prev
        return _join_summaries(outs, norm, self.opts)

    def _boundary_chain_eligible(self, hop: ResolvedSliceCall, path: _Path, in_slice: bool) -> bool:
        if in_slice:
            return True
        if len(path) < 2 and not hop.guard_preds:
            return False
        call = hop.call_stmt
        return not (any(s for _, s in call.pos_args) or any(k is None for k, _ in call.kw_args))

    def resolve_call(
        self, hop: ResolvedSliceCall, entry: _State, act: _Active, path: _Path
    ) -> SliceCallResult:
        callee, mode = hop.callee_scope, self.opts.interprocedural_slice_mode
        if mode is opt.InterprocSliceMode.ROOT_SCOPE_ONLY:
            return SliceCallResult(SliceCallDisposition.OUTSIDE_SLICE)
        in_slice = callee.scope_id in self.included or _is_direct_leaf_callee(hop, path, self.slice_truncated)
        if self.check_chain is not None and self._boundary_chain_eligible(hop, path, in_slice):
            if not self.check_chain(path, self.root_entry):
                return SliceCallResult(SliceCallDisposition.INFEASIBLE)
        if not in_slice:
            return SliceCallResult(SliceCallDisposition.OUTSIDE_SLICE)
        if callee.scope_id in act:
            return SliceCallResult(SliceCallDisposition.RECURSION)
        nxt = act | {callee.scope_id}
        inline_mode = opt.InterprocSliceMode.BOUNDED_INLINE_PLUS_SUMMARIES
        if mode is inline_mode and len(path) <= self.opts.max_inline_depth:
            res = self.evaluate_bound(callee, entry, nxt, path)
            self._count("inline_evaluations", res)
            return SliceCallResult(SliceCallDisposition.INLINE, res)
        eff = self._summarize(callee, entry, nxt, path)
        return SliceCallResult(SliceCallDisposition.SUMMARY, eff)

    def _summarize(self, callee: _Scope, entry: _State, active: _Active, path: _Path) -> _Done:
        known = self.summaries.setdefault(callee.scope_id, [])
        for c_path, c_entry, c_eff in known:
            if c_path == path and c_entry == entry:
                self._count("summary_reuses", c_eff)
                return c_eff
        eff = self.evaluate_bound(callee, entry, active, path)
        self._count("summary_evaluations", eff)
        if eff is not None and len(known) < _MAX_SUMMARIES_PER_SCOPE:
            known.append((path, entry, eff))
        return eff


class InterprocSliceCoordinator:
    """Run trusted local transfer in scope, publishing summaries callees first."""

    def __init__(
        self,
        backward_slice: BackwardSlice,
        opts: _Opts,
        *,
        check_chain: CheckCallChain | None = None,
        telemetry: tm.TelemetrySink | None = None,
        partition_advisor: protocols.GatedPartitionAdvisor | None = None,
        intern: ids.SessionInternTable | None = None,
        norm: _Norm | None = None,
        state_budget: int = 256,
    ) -> None:
        self._slice, self._opts = backward_slice, opts
        self._check_chain, self._telemetry = check_chain, telemetry
        self._collab: _Collab = (partition_advisor, intern, norm, state_budget)

    def run(self, scope: _Scope, entry: _State, evaluate: EvaluateSliceScope) -> _Done:
        """Evaluate an entry, returning None when its exits cannot be certified."""
        included = frozenset(self._slice.included_scopes)
        if scope.scope_id not in included:
            raise ValueError("interprocedural entry is outside the backward slice")
        keys = ("inline_evaluations", "summary_evaluations", "summary_reuses")
        sink = self._telemetry
        work = dict.fromkeys(keys, 0) if sink is not None else None
        run = _SliceRun(
            included,
            self._opts,
            evaluate,
            self._check_chain,
            entry,
            work,
            self._collab,
            self._slice.is_truncated,
        )
        result = run.evaluate_bound(scope, entry, frozenset({scope.scope_id}), ())
        if sink is not None and work is not None:
            ev, lvl = tm.TelemetryEvent, tm.TelemetryLevel.INFO
            sink.record(ev("Stage2_Local", "interproc_calls", lvl, 0.0, tuple(work.items())))
            for name, key, cnt in (
                ("interproc_partitions", "galois_partitions_applied", run.galois_splits),
                ("partition_merges", "sound_gate_merges", run.gate_merges),
            ):
                if cnt:
                    sink.record(ev("Stage2_Local", name, lvl, 0.0, ((key, cnt),)))
        return result


def build_trusted_loop_verify_callback(
    symbols: protocols.SymbolIndexView,
    intern: ids.SessionInternTable,
    norm: _Norm,
    check_proposal: ProposalCheck,
    *,
    step_statement: ReplayStatement | None = None,
) -> LoopVerifier:
    """Connect real local IR transfer to initiation, consecution, and exit checks."""
    return _build_trusted_loop_verify_callback(
        symbols, intern, norm, check_proposal, step_statement=step_statement
    )
