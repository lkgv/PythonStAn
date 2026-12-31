"""Solve a single CFG with bounded trace partitions and rechecked narrowing."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from typing import TypeAlias

from pythonstan.graph.cfg_model import BlockId, ControlFlowGraph, StmtId
from pythonstan.tcb_core.gates.sound_abstraction_gate import (
    SoundAbstractionGate,
    is_monotone_coarsening,
)
from pythonstan.tcb_core.ir_nodes import IRScopeUnit
from pythonstan.tcb_core.lattice import intern_table as ids, product_lattice as pl
from pythonstan.tcb_core.local_refine import (
    certified_loop_narrowing as cert_narrow,
    local_state as ls,
    partition_strategy_driver as driver,
)
from pythonstan.tcb_core.options import AbstractInterpOptions, TracePartitionMode
from pythonstan.tcb_core.protocols import PartitionStrategy
from pythonstan.utils.immutable_map import ImmutableMap, immutable_map_from_pairs

_State: TypeAlias = ls.LocalExecState
_Norm: TypeAlias = pl.ConstantQuotientNormalizer
_Opts: TypeAlias = AbstractInterpOptions
_Table: TypeAlias = ids.SessionInternTable
StateKey: TypeAlias = tuple[BlockId, str]
TransferStep: TypeAlias = Callable[[BlockId, _State], Iterable[tuple[BlockId, _State]]]
NarrowState: TypeAlias = Callable[[_State, _State, _Norm], _State]
WidenState: TypeAlias = NarrowState
WidenObserver: TypeAlias = Callable[[BlockId, _State, _State], None]


@dataclass(frozen=True, slots=True)
class PartitionInputs:
    """Identifiers for trusted receiver, key, call-site, and argument-origin evidence."""

    receiver_var: str | None = None
    key_var: str | None = None
    key_attr: str | None = None
    call_site: StmtId | None = None
    argument_origin: str | None = None


_Inputs: TypeAlias = PartitionInputs | Callable[[BlockId, _State], PartitionInputs]


@dataclass(frozen=True, slots=True)
class FixpointResult:
    """Abstract block entries and the work actually performed to compute them."""

    states: ImmutableMap[StateKey, _State]
    post_fixpoint: bool
    watchdog_hit: bool
    widening_steps: int
    partition_merges: int
    narrowing_passes_run: int
    galois_partitions_applied: int


def _receiver_atom(state: _State, scope: IRScopeUnit, given: str | None) -> ids.AtomId | None:
    sig = scope.param_sig
    params = () if sig is None else (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params)
    val = state.env_map.get((scope.scope_id, given if given is not None else next(iter(params), "")))
    return ls._unique_exact(val) if val is not None else None


def _dict_const_str_key(state: _State, scope: IRScopeUnit, intern: _Table) -> ids.AtomId | None:
    for name in driver._scope_subscr_keys(scope):
        val = state.env_map.get((scope.scope_id, name))
        aid = ls._unique_exact(val) if val is not None else None
        if aid is not None and intern.get_atom(aid).kind is ids.AtomKind.CONST_STR:
            return aid
    return None


def _key_value(
    state: _State, scope: IRScopeUnit, inputs: PartitionInputs, receiver: ids.AtomId | None, intern: _Table,
) -> ids.AtomId | None:
    if inputs.key_var is not None:
        val = state.env_map.get((scope.scope_id, inputs.key_var))
        return ls._unique_exact(val) if val is not None else None
    if inputs.key_attr is None:
        return _dict_const_str_key(state, scope, intern)
    if receiver is None or ls.FieldSlotKey(receiver, "any_key", "*") in state.heap_ver_map:
        return None
    field = state.heap_ver_map.get(ls.FieldSlotKey(receiver, "attr", inputs.key_attr))
    return ls._unique_exact(field[0]) if field is not None else None


def compute_partition_tag(
    state: _State, scope: IRScopeUnit, strategy: PartitionStrategy, opts: _Opts, intern: _Table,
    inputs: PartitionInputs = PartitionInputs(),
) -> str:
    """Choose a stable trace key from available exact evidence."""
    if opts.trace_partition_mode is TracePartitionMode.UNPARTITIONED:
        return ""
    atom = _receiver_atom(state, scope, inputs.receiver_var)
    receiver = "" if atom is None else driver._atom_receiver_tag(state, atom, intern)
    if opts.trace_partition_mode is TracePartitionMode.HEURISTIC_FIXED:
        return receiver
    key = driver._atom_key_tag(_key_value(state, scope, inputs, atom, intern), intern)
    s_recv, s_key, s_other = driver._unpack_stored_tag(strategy, state.partition_tag)
    tag = driver._compose_guided_tag(
        strategy, receiver or s_recv, key or s_key, inputs.call_site, inputs.argument_origin
    )
    return tag or s_other


def _watchdog_tripped(guided: bool, active: int, budget: int) -> bool:
    cap = min(driver._WATCHDOG_STATE_CAP, budget) if guided else budget
    return active > cap or driver._is_rss_limit_exceeded()


class PartitionedCFGWorklist:
    """Coarsen pending partitions under queue pressure, retaining discovered CFG blocks."""

    def __init__(
        self, graph: ControlFlowGraph, scope: IRScopeUnit, opts: _Opts, intern: _Table, norm: _Norm, *,
        strategy: PartitionStrategy = PartitionStrategy.ZERO_INSENSITIVE, inputs: _Inputs = PartitionInputs(),
        max_local_states: int = 256, on_widen: WidenObserver | None = None, widen: WidenState | None = None,
    ) -> None:
        if max_local_states < 1 or graph.scope_id != scope.scope_id:
            raise ValueError("A positive queue budget and matching CFG/IR scope are required")
        self._graph, self._scope, self._budget = graph, scope, max_local_states
        self.opts, self._intern, self._norm = opts, intern, norm
        self._gate = SoundAbstractionGate()
        self._strategy = self._initial_strategy(strategy)
        self._inputs, self._on_widen, self._widen_override = inputs, on_widen, widen
        self._states, self._pending = dict[StateKey, _State](), dict[StateKey, None]()
        self._split_count = 0
        self._processed, self._partition_counts = dict[StateKey, int](), dict[BlockId, int]()
        self._folded_blocks, self._observed_widening = set[BlockId](), set[StateKey]()
        self._watchdog, self._widenings, self._merges, self._galois_splits = False, 0, 0, 0

    def _initial_strategy(self, choice: PartitionStrategy) -> PartitionStrategy:
        if self.opts.trace_partition_mode is TracePartitionMode.UNPARTITIONED:
            return PartitionStrategy.ZERO_INSENSITIVE
        if self.opts.trace_partition_mode is TracePartitionMode.HEURISTIC_FIXED:
            return PartitionStrategy.ONE_RECV_CLS
        if self.opts.trace_partition_mode is TracePartitionMode.UNIFORM_FULL:
            return PartitionStrategy.RECV_AND_CONST_KEY
        return self._gate.validate_initial_strategy(choice.value)

    def _key(self, block: BlockId, state: _State) -> StateKey:
        if block in self._folded_blocks or self._strategy is PartitionStrategy.ZERO_INSENSITIVE:
            return block, ""
        inp = self._inputs(block, state) if callable(self._inputs) else self._inputs
        return block, compute_partition_tag(state, self._scope, self._strategy, self.opts, self._intern, inp)

    def _widen(self, key: StateKey, old: _State, joined: _State, visits: int) -> _State:
        if self._widen_override is None:
            widened = ls.widen_local_states(old, joined, visits, self._norm, opts=self.opts)
        else:
            widened = self._widen_override(old, joined, self._norm)
            if not _below(joined, widened, self):
                raise ValueError("A widening must cover its joined input")
        self._widenings += 1
        if self._on_widen is not None and key not in self._observed_widening:
            self._observed_widening.add(key)
            self._on_widen(key[0], old, widened)
        return widened

    def enqueue(self, block: BlockId, state: _State) -> None:
        """Use unchanged-map reuse for native states and environment maps."""
        if not self.opts.enable_strong_updates:
            state = ls.weaken_allocations(state)
        header, key = self._graph.get_block(block).is_loop_header, self._key(block, state)
        old = self._states.get(key)
        joined = ls.join_local_states(old, state, self._norm, opts=self.opts)
        assert joined is not None
        visits = self._processed.get(key, 0)
        env = old.env_map if type(old) is _State else None
        env_changed = type(env) is ImmutableMap and env is not joined.env_map
        if old is not None and header and visits >= self.opts.widening_delay:
            if not env_changed and old == joined:
                return
            joined, env_changed = self._widen(key, old, joined, visits), False
        if env_changed or old != joined:
            self._states[key], self._pending[key] = joined, None
            self._enforce_partition_cap(key, old is None)
            self._enforce_queue_cap()

    def _enforce_partition_cap(self, key: StateKey, fresh: bool) -> None:
        if not fresh or self._strategy is PartitionStrategy.ZERO_INSENSITIVE:
            return
        block = key[0]
        count = self._partition_counts.get(block, 0) + 1
        self._partition_counts[block] = count
        self._split_count += 2 if count == 2 else int(count > 2)
        if count > self.opts.max_partitions_per_block:
            self._folded_blocks.add(block)
            assert is_monotone_coarsening(self._strategy, PartitionStrategy.ZERO_INSENSITIVE)
            self._merge((block, ""), tuple(c for c in self._states if c[0] == block))
            self._split_count -= count if count > 1 else 0
            self._partition_counts[block] = 1
        elif count > 1 and driver._is_fine_partition_mode(self.opts.trace_partition_mode):
            self._galois_splits += 1

    def _merge(self, target: StateKey, keys: tuple[StateKey, ...]) -> None:
        states = [self._states.pop(key) for key in keys]
        counts = [self._processed.pop(key, 0) for key in keys]
        for key in keys:
            self._pending.pop(key, None)
        state, visits = self._fold(states, counts)
        self._states[target], self._processed[target], self._pending[target] = state, visits, None

    def _fold(self, states: Sequence[_State], counts: Sequence[int]) -> tuple[_State, int]:
        if len(states) == 1:
            return states[0], counts[0]
        self._merges += 1
        return self._gate.merge_partition_states(states, counts, self._norm)

    def _active_count(self, guided: bool) -> int:
        if not guided:
            return len(self._pending)
        return max(len(self._pending), self._split_count)

    def _enforce_queue_cap(self) -> None:
        guided = driver._is_fine_partition_mode(self.opts.trace_partition_mode)
        while _watchdog_tripped(guided, active := self._active_count(guided), self._budget):
            self._watchdog = True
            nxt = (
                driver.coerce_on_watchdog(self._strategy, active, self._budget, self._gate)
                if guided else self._gate.coarsen_on_watchdog(self._strategy)
            )
            assert is_monotone_coarsening(self._strategy, nxt)
            if nxt is self._strategy:
                return
            self._rekey(nxt)

    def _rekey(self, strategy: PartitionStrategy) -> None:
        self._strategy, groups = strategy, dict[StateKey, list[StateKey]]()
        for key, state in self._states.items():
            groups.setdefault(self._key(key[0], state), []).append(key)
        states, visits, pending = self._states, self._processed, self._pending
        self._states, self._processed, self._pending = {}, {}, {}
        self._partition_counts.clear()
        for target, keys in groups.items():
            merged, count = self._fold([states[k] for k in keys], [visits.get(k, 0) for k in keys])
            self._states[target], self._processed[target] = merged, count
            self._partition_counts[target[0]] = self._partition_counts.get(target[0], 0) + 1
            if len(keys) > 1 or any(key in pending for key in keys):
                self._pending[target] = None
        self._split_count = sum(c for c in self._partition_counts.values() if c > 1)

    def _pop(self, rank: Callable[[StateKey], int] | None = None) -> tuple[BlockId, _State]:
        key = next(iter(self._pending)) if rank is None else min(self._pending, key=rank)
        del self._pending[key]
        self._processed[key] = self._processed.get(key, 0) + 1
        return key[0], self._states[key]

    def _successors(self, block: BlockId, state: _State, transfer: TransferStep) -> Iterable[tuple[BlockId, _State]]:
        allowed = {edge.dst for edge in self._graph.succs(block)}
        strong = self.opts.enable_strong_updates
        for destination, stepped in transfer(block, state):
            if destination not in allowed:
                raise ValueError(f"Transfer emitted a non-CFG successor: {block} -> {destination}")
            yield destination, (stepped if strong else ls.weaken_allocations(stepped))


def _below(left: _State, right: _State, worklist: PartitionedCFGWorklist) -> bool:
    norm, opts = worklist._norm, worklist.opts
    if ls.join_local_states(left, right, norm, opts=opts) == right:
        return True
    heap = left.heap_ver_map
    for key, (val, ev) in heap.items():
        if key.key_kind != "const_key" or key in right.heap_ver_map:
            continue
        sup = right.heap_ver_map.get(ls.FieldSlotKey(key.owner_atom, "any_key", "*"))
        if sup is not None and val.join(sup[0], norm) == sup[0] and ev.union(sup[1]) == sup[1]:
            heap = heap.remove(key)
    if heap is left.heap_ver_map:
        return False
    return ls.join_local_states(replace(left, heap_ver_map=heap), right, norm, opts=opts) == right


def _narrow_environment(widened: _State, incoming: _State, _norm: _Norm) -> _State:
    env = widened.env_map
    for slot, value in incoming.env_map.items():
        if slot in env:
            env = env.put(slot, value)
    return replace(widened, env_map=env)


def _image(
    wl: PartitionedCFGWorklist, states: Mapping[StateKey, _State],
    initial: _State | Sequence[_State], transfer: TransferStep,
) -> dict[StateKey, _State]:
    seeds = (initial,) if isinstance(initial, _State) else tuple(initial)
    image: dict[StateKey, _State] = {}
    for seed in seeds:
        if not wl.opts.enable_strong_updates:
            seed = ls.weaken_allocations(seed)
        k = wl._key(wl._graph.entry_block, seed)
        joined_seed = ls.join_local_states(image.get(k), seed, wl._norm, opts=wl.opts)
        assert joined_seed is not None
        image[k] = joined_seed
    for (block, _), state in states.items():
        for succ, stepped in wl._successors(block, state, transfer):
            key = wl._key(succ, stepped)
            joined = ls.join_local_states(image.get(key), stepped, wl._norm, opts=wl.opts)
            assert joined is not None
            image[key] = joined
    return image


def _covers(states: Mapping[StateKey, _State], image: Mapping[StateKey, _State], wl: PartitionedCFGWorklist) -> bool:
    return all(key in states and _below(state, states[key], wl) for key, state in image.items())


def _descend(
    wl: PartitionedCFGWorklist, initial: _State | Sequence[_State],
    transfer: TransferStep, narrow: NarrowState, incoming: dict[StateKey, _State],
) -> tuple[int, dict[StateKey, _State]]:
    norm, accepted = wl._norm, 0
    guided = driver._is_fine_partition_mode(wl.opts.trace_partition_mode)
    for _ in range(wl.opts.narrowing_iterations):
        current = wl._states
        trial = {k: current[k] for k in incoming} if guided else dict(current)
        for key, succ in incoming.items():
            old, n = current[key], narrow(current[key], succ, norm)
            rev = replace(
                n, heap_ver_map=old.heap_ver_map, cell_map=old.cell_map,
                alloc_counts=old.alloc_counts, gen_phase_map=old.gen_phase_map,
                live_class_map=old.live_class_map, path_guards=old.path_guards,
            )
            if rev != old and _below(rev, old, wl) and _below(succ, rev, wl):
                trial[key] = rev
        if trial == current or not _covers(trial, nxt := _image(wl, trial, initial, transfer), wl):
            break
        wl._states, incoming, accepted = trial, nxt, accepted + 1
    return accepted, incoming


def _conclude(
    wl: PartitionedCFGWorklist, initial: _State | Sequence[_State],
    transfer: TransferStep, narrow: NarrowState,
) -> tuple[bool, int]:
    if wl._pending or not _covers(wl._states, inc := _image(wl, wl._states, initial, transfer), wl):
        return False, 0
    guided = driver._is_fine_partition_mode(wl.opts.trace_partition_mode)
    accepted = 0
    if wl.opts.enable_narrowing and wl.opts.narrowing_iterations > 0:
        accepted, inc = _descend(wl, initial, transfer, narrow, inc)
    while guided and len(inc) < len(wl._states):
        wl._states = {k: wl._states[k] for k in inc}
        inc = _image(wl, wl._states, initial, transfer)
    if wl.opts.enable_narrowing:
        accepted += cert_narrow.apply_certified_narrowing(
            wl, initial, transfer, partial(_below, worklist=wl)
        )
    return True, accepted


def split_guided_entry_states(wl: PartitionedCFGWorklist, initial: _State) -> tuple[_State, ...]:
    """Distributively split polymorphic entry bindings under fine trace partitioning."""
    entry = wl._graph.entry_block
    inputs = wl._inputs(entry, initial) if callable(wl._inputs) else wl._inputs
    prefix = tuple(n for n in (inputs.receiver_var, inputs.key_var) if n)
    spec = (wl._scope, wl.opts, wl._intern, prefix)
    return driver._split_entry_arms(spec, initial, wl._strategy, lambda st: wl._key(entry, st)[1])


def _select_seeds(
    wl: PartitionedCFGWorklist, initial: _State, entry_states: Sequence[_State] | None
) -> tuple[_State, ...]:
    if entry_states:
        return tuple(entry_states)
    if driver._is_fine_partition_mode(wl.opts.trace_partition_mode) and wl._strategy is not PartitionStrategy.ZERO_INSENSITIVE:
        return split_guided_entry_states(wl, initial)
    return (initial,)


def run_two_phase_fixpoint(
    wl: PartitionedCFGWorklist, initial: _State, transfer: TransferStep, *,
    narrow: NarrowState = _narrow_environment, max_steps: int | None = None,
    entry_states: Sequence[_State] | None = None,
) -> FixpointResult:
    """Solve and check a channel-complete CFG in reverse postorder priority."""
    if wl._states:
        raise ValueError("Use a fresh worklist for each fixpoint run")
    steps = max(len(wl._graph.blocks) * 8, wl._budget) if max_steps is None else max_steps
    if steps < 1:
        raise ValueError("The step budget must be positive")
    ranks = {block: rank for rank, block in enumerate(wl._graph.reverse_postorder())}
    seeds = _select_seeds(wl, initial, entry_states)
    for seed in seeds:
        wl.enqueue(wl._graph.entry_block, seed)
    for _ in range(steps):
        if not wl._pending:
            break
        block, state = wl._pop(lambda key: ranks[key[0]])
        for successor, stepped in wl._successors(block, state, transfer):
            wl.enqueue(successor, stepped)
    ok, acc = _conclude(wl, seeds, transfer, narrow)
    out, hit = immutable_map_from_pairs(wl._states.items()), wl._watchdog or bool(wl._pending)
    return FixpointResult(out, ok, hit, wl._widenings, wl._merges, acc, wl._galois_splits)
