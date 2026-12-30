"""Session-scoped storage and post-fixpoint RPO narrowing for certified loop exits."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Protocol, TypeAlias, TypeVar

from pythonstan.graph.cfg_model import BlockId, ControlFlowGraph, ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.ir_nodes import IRScopeUnit
from pythonstan.tcb_core.lattice import intern_table as ids, product_lattice as pl
from pythonstan.tcb_core.local_refine import local_state as ls
from pythonstan.tcb_core.local_refine.domains import dict_view_domain as dictionaries
from pythonstan.tcb_core.options import AbstractInterpOptions
from pythonstan.utils.immutable_map import ImmutableMap, ImmutableSet

_State: TypeAlias = ls.LocalExecState
_Table: TypeAlias = ids.SessionInternTable
StateKey: TypeAlias = tuple[BlockId, str]
TransferStep: TypeAlias = Callable[[BlockId, _State], Iterable[tuple[BlockId, _State]]]
_V = TypeVar("_V")
_DICT_SEAL = "$dict_closed"


class _WorklistView(Protocol):
    _graph: ControlFlowGraph
    _scope: IRScopeUnit
    _intern: _Table
    _norm: pl.ConstantQuotientNormalizer
    opts: AbstractInterpOptions
    _states: dict[StateKey, _State]

    def _key(self, block: BlockId, state: _State) -> StateKey: ...
    def _successors(self, block: BlockId, state: _State, transfer: TransferStep) -> Iterable[tuple[BlockId, _State]]: ...


@dataclass(frozen=True, slots=True)
class CertifiedLoopExit:
    """InductiveProofGate-verified loop exit facts scoped to one session intern table."""

    header: BlockId
    members: frozenset[BlockId]
    entry_checked: _State
    post_state: _State
    user_writes: frozenset[str]
    heap_bases: frozenset[str]


def record_certified_loop_exit(intern: _Table, scope_id: ScopeId, cert: CertifiedLoopExit) -> None:
    """Attach a verified loop post-state certificate to the session intern table."""
    store: dict[tuple[ScopeId, BlockId], CertifiedLoopExit] | None = getattr(intern, "_certified_loops", None)
    if store is None:
        store = {}
        setattr(intern, "_certified_loops", store)
    store[(scope_id, cert.header)] = cert


def _seed_closed_entry_dict_keys(
    heap: ls._Heap, entry_dicts: ImmutableMap[ids.AtomId, dictionaries.DictMapVal], owner: ids.AtomId
) -> ls._Heap:
    bot = pl.ProductLatticeVal.bottom()
    any_e, ed = heap.get(ls.FieldSlotKey(owner, "any_key", "*")), entry_dicts.get(owner)
    if (any_e is not None and any_e[0] != bot) or ed is None or ed.unknown_key_val != bot:
        return heap
    empty_ev: ImmutableSet[ls.WriteEventId] = ImmutableSet.empty()
    heap = heap.put(ls.FieldSlotKey(owner, "tuple_idx", _DICT_SEAL), (bot, empty_ev))
    for sig, ent in ed.entries.items():
        if ent.presence & dictionaries.Presence.PRESENT:
            ck = ls.FieldSlotKey(owner, "const_key", repr(sig.payload))
            cur = heap.get(ck)
            if cur is None or cur[0] == bot:
                heap = heap.put(ck, (ent.value, empty_ev))
    return heap


def _project_heap_owners(
    heap: ls._Heap, post_heap: ls._Heap, entry_dicts: ImmutableMap[ids.AtomId, dictionaries.DictMapVal], owners: set[ids.AtomId]
) -> ls._Heap:
    for fk, _ in list(heap.items()):
        if fk.owner_atom in owners:
            heap = heap.remove(fk)
    for fk, entry in post_heap.items():
        if fk.owner_atom in owners:
            heap = heap.put(fk, entry)
    for owner in owners:
        heap = _seed_closed_entry_dict_keys(heap, entry_dicts, owner)
    return heap


def _drop_certified_dicts(
    cur_dicts: ImmutableMap[ids.AtomId, dictionaries.DictMapVal], post_heap: ls._Heap, owners: set[ids.AtomId]
) -> ImmutableMap[ids.AtomId, dictionaries.DictMapVal]:
    bot = pl.ProductLatticeVal.bottom()
    for owner in owners:
        any_e, dshape = post_heap.get(ls.FieldSlotKey(owner, "any_key", "*")), cur_dicts.get(owner)
        if dshape is not None and ((any_e is not None and any_e[0] != bot) or dshape.unknown_key_val != bot):
            cur_dicts = cur_dicts.remove(owner)
    return cur_dicts


def _drop_certified_tuples(
    cur_map: ImmutableMap[ids.AtomId, _V], post_heap: ls._Heap, owners: set[ids.AtomId]
) -> ImmutableMap[ids.AtomId, _V]:
    cert_containers = {
        fk.owner_atom for fk, _ in post_heap.items()
        if fk.owner_atom in owners and fk.key_kind in ("any_key", "const_key")
    }
    for owner in cert_containers:
        cur_map = cur_map.remove(owner)
    return cur_map


def _owners_for_heap_bases(
    env: ImmutableMap[tuple[ScopeId, str], pl.ProductLatticeVal], cert: CertifiedLoopExit, scope_id: ScopeId
) -> set[ids.AtomId]:
    return {
        ids.AtomId(aid)
        for hb in cert.heap_bases
        if (bv := cert.entry_checked.env_map.get((scope_id, hb)) or cert.post_state.env_map.get((scope_id, hb)) or env.get((scope_id, hb))) is not None
        for aid in bv.v_exact
    }


def _restore_unreassigned_heap_bases(
    env: ImmutableMap[tuple[ScopeId, str], pl.ProductLatticeVal],
    cert: CertifiedLoopExit, scope_id: ScopeId, intern: _Table,
) -> ImmutableMap[tuple[ScopeId, str], pl.ProductLatticeVal]:
    for hb in cert.heap_bases - cert.user_writes:
        key = (scope_id, hb)
        cval = cert.post_state.env_map.get(key) or cert.entry_checked.env_map.get(key)
        if cval is not None and cval.is_closed_exact() and not cval.v_exact.is_empty():
            env = env.put(key, cval)
            continue
        oval = env.get(key)
        if oval is None or oval.v_exact.is_empty() or not oval.omega_open:
            continue
        kept = [p for p in oval.omega_open if intern.get_port(ids.PortId(p)).kind is not ids.OpenPortKind.OPEN_LOOP_ACCUM]
        if len(kept) < len(oval.omega_open):
            env = env.put(key, replace(oval, omega_open=pl.bitset_from_ints(kept)))
    return env


def _canon_unbound_state(intern: _Table, st: _State) -> _State:
    canon = intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.UNBOUND_LOCAL, StmtId(0)))
    env = st.env_map
    for k, val in st.env_map.items():
        if not val.omega_open:
            continue
        ports = [canon if intern.get_port(ids.PortId(p)).kind is ids.OpenPortKind.UNBOUND_LOCAL else p for p in val.omega_open]
        nval = replace(val, omega_open=pl.bitset_from_ints(ports))
        if nval != val:
            env = env.put(k, nval)
    return st if env is st.env_map else replace(st, env_map=env)


def _project_certified_exit(
    base: _State, cert: CertifiedLoopExit, scope_id: ScopeId, norm: pl.ConstantQuotientNormalizer, intern: _Table
) -> _State:
    env, scalars = base.env_map, base.scalar_map
    for var in cert.user_writes:
        cval = cert.post_state.env_map.get((scope_id, var))
        if cval is None or not cval.is_closed_exact():
            continue
        oval = env.get((scope_id, var))
        keep_old = oval is not None and oval.is_closed_exact() and oval.join(cval, norm) == cval
        env = env.put((scope_id, var), oval if keep_old and oval is not None else cval)
        scalars = scalars.remove((scope_id, var))
    env = _restore_unreassigned_heap_bases(env, cert, scope_id, intern)
    owners = _owners_for_heap_bases(env, cert, scope_id)
    if not owners:
        return replace(base, env_map=env, scalar_map=scalars)
    heap = _project_heap_owners(base.heap_ver_map, cert.post_state.heap_ver_map, cert.entry_checked.dict_map, owners)
    dicts = _drop_certified_dicts(base.dict_map, cert.post_state.heap_ver_map, owners)
    tuples = _drop_certified_tuples(base.tuple_map, cert.post_state.heap_ver_map, owners)
    return replace(base, env_map=env, scalar_map=scalars, heap_ver_map=heap, dict_map=dicts, tuple_map=tuples)


def _header_initiation_holds(
    wl: _WorklistView, cert: CertifiedLoopExit, transfer: TransferStep, below_fn: Callable[[_State, _State], bool]
) -> bool:
    seen, checked = False, _canon_unbound_state(wl._intern, cert.entry_checked)
    for (blk, _), st in wl._states.items():
        if blk in cert.members:
            continue
        for succ, stepped in wl._successors(blk, st, transfer):
            if succ == cert.header:
                seen = True
                if not below_fn(_canon_unbound_state(wl._intern, stepped), checked):
                    return False
    return seen


def _loop_exit_blocks(wl: _WorklistView, cert: CertifiedLoopExit) -> set[BlockId]:
    uncaught = wl._graph.uncaught_exc_exit_block
    return {e.dst for mb in cert.members for e in wl._graph.succs(mb) if e.dst not in cert.members and e.dst != uncaught}


def _var_strictly_improves(wl: _WorklistView, st: _State, cert: CertifiedLoopExit, var: str) -> bool:
    key = wl._scope.scope_id, var
    cval, oval = cert.post_state.env_map.get(key), st.env_map.get(key)
    if cval is None or not cval.is_closed_exact():
        return False
    return oval is None or not oval.is_closed_exact() or oval.join(cval, wl._norm) != cval


def _heap_owner_improves(st: _State, cert: CertifiedLoopExit, owner: ids.AtomId) -> bool:
    post, dshape = cert.post_state, st.dict_map.get(owner)
    if (dshape is not None and dshape.unknown_key_val != pl.ProductLatticeVal.bottom()) or owner in st.tuple_map:
        return True
    post_slots = {fk: v[0] for fk, v in post.heap_ver_map.items() if fk.owner_atom == owner}
    cur_slots = {fk: v[0] for fk, v in st.heap_ver_map.items() if fk.owner_atom == owner}
    return post_slots != cur_slots


def _heap_bases_improve(st: _State, cert: CertifiedLoopExit, scope_id: ScopeId) -> bool:
    if not cert.heap_bases:
        return False
    for hb in cert.heap_bases - cert.user_writes:
        oval = st.env_map.get((scope_id, hb))
        if oval is not None and not oval.is_closed_exact():
            return True
    return any(_heap_owner_improves(st, cert, owner) for owner in _owners_for_heap_bases(st.env_map, cert, scope_id))


def _has_unsealed_iter_cursor(wl: _WorklistView, cert: CertifiedLoopExit) -> bool:
    smap = {s.stmt_id: s for s in wl._scope.stmts}
    top_int = pl.ProductLatticeVal.from_exact_atom(ids.INT_TOP_ID)
    for (blk, _), st in wl._states.items():
        stmts = wl._graph.get_block(blk).stmts if blk in cert.members else ()
        hit = _iter_next_range_owner(wl, st, smap.get(stmts[-1])) if stmts else None
        if hit is not None:
            stop_e = st.heap_ver_map.get(ls.FieldSlotKey(hit[1], "iterator", "stop"))
            if st.alloc_counts.get(hit[1]) is not ls.AllocCount.ONE or (stop_e is not None and stop_e[0] == top_int):
                return True
    return False


def _cert_strictly_improves(wl: _WorklistView, cert: CertifiedLoopExit) -> bool:
    if _has_unsealed_iter_cursor(wl, cert):
        return True
    exits = _loop_exit_blocks(wl, cert)
    exit_states = [st for (blk, _), st in wl._states.items() if blk in exits]
    if not exit_states:
        return True
    sid = wl._scope.scope_id
    if any(_var_strictly_improves(wl, st, cert, var) for st in exit_states for var in cert.user_writes):
        return True
    return any(_heap_bases_improve(st, cert, sid) for st in exit_states)


def _valid_scope_certs(
    wl: _WorklistView, transfer: TransferStep, below_fn: Callable[[_State, _State], bool]
) -> dict[BlockId, CertifiedLoopExit]:
    raw: dict[tuple[ScopeId, BlockId], CertifiedLoopExit] | None = getattr(wl._intern, "_certified_loops", None)
    if not raw:
        return {}
    sid = wl._scope.scope_id
    return {
        hdr: cert for (sc, hdr), cert in raw.items()
        if sc == sid and _cert_strictly_improves(wl, cert) and _header_initiation_holds(wl, cert, transfer, below_fn)
    }


def _iter_next_range_owner(
    wl: _WorklistView, st: _State, stmt: ir.IRStmt | None
) -> tuple[ops.IRUnaryOp, ids.AtomId] | None:
    if not isinstance(stmt, ops.IRUnaryOp) or stmt.op is not ops.UnaryOpKind.ITER_NEXT:
        return None
    raw = st.env_map.get((wl._scope.scope_id, stmt.operand_var))
    owner = ls._unique_exact(raw) if raw is not None else None
    if owner is None or wl._intern.get_atom(owner).class_qualname != "builtins.range_iterator":
        return None
    return stmt, owner


def _seal_iter_next_cursor(wl: _WorklistView, st: _State, owner: ids.AtomId) -> _State:
    stop_e = st.heap_ver_map.get(ls.FieldSlotKey(owner, "iterator", "stop"))
    ver: ImmutableSet[ls.WriteEventId] = stop_e[1] if stop_e is not None else ImmutableSet.empty()
    zero = pl.ProductLatticeVal.from_exact_atom(wl._intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_INT, "0", const_val=0)))
    one = pl.ProductLatticeVal.from_exact_atom(wl._intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_INT, "1", const_val=1)))
    heap = st.heap_ver_map
    for key in ("stride_length", "start", "step"):
        heap = heap.remove(ls.FieldSlotKey(owner, "iterator", key))
    heap = heap.put(ls.FieldSlotKey(owner, "iterator", "stop"), (one, ver))
    heap = heap.put(ls.FieldSlotKey(owner, "iterator", "position"), (zero.join(one, wl._norm), ver))
    return replace(st, heap_ver_map=heap, alloc_counts=st.alloc_counts.put(owner, ls.AllocCount.ONE))


def _seal_range_induction_vars(
    wl: _WorklistView, block: BlockId, st: _State, iter_target: str | None, smap: Mapping[StmtId, ir.IRStmt]
) -> _State:
    if not iter_target:
        return st
    sid, top_int, env = wl._scope.scope_id, pl.ProductLatticeVal.from_exact_atom(ids.INT_TOP_ID), st.env_map
    if (sid, iter_target) in env:
        env = env.put((sid, iter_target), top_int)
    for stmt_id in wl._graph.get_block(block).stmts:
        cp = smap.get(stmt_id)
        if isinstance(cp, ir.IRCopyVar) and cp.source == iter_target and (sid, cp.target) in env:
            env = env.put((sid, cp.target), top_int)
    return st if env is st.env_map else replace(st, env_map=env)


def _seal_one_member_cursor(
    wl: _WorklistView, mb: BlockId, trial: dict[StateKey, _State], smap: Mapping[StmtId, ir.IRStmt]
) -> str | None:
    stmts = wl._graph.get_block(mb).stmts
    if not stmts:
        return None
    st_any = next((st for k, st in trial.items() if k[0] == mb), None)
    hit = _iter_next_range_owner(wl, st_any, smap.get(stmts[-1])) if st_any is not None else None
    if hit is None:
        return None
    for k in [key for key in trial if key[0] == mb]:
        trial[k] = _seal_iter_next_cursor(wl, trial[k], hit[1])
    return hit[0].target


def _seal_certified_members(
    wl: _WorklistView, trial: dict[StateKey, _State], certs: Mapping[BlockId, CertifiedLoopExit]
) -> None:
    smap = {s.stmt_id: s for s in wl._scope.stmts}
    for cert in certs.values():
        iter_target: str | None = None
        for mb in cert.members:
            found = _seal_one_member_cursor(wl, mb, trial, smap)
            if found is not None:
                iter_target = found
        for k in [key for key in trial if key[0] in cert.members]:
            trial[k] = _seal_range_induction_vars(wl, k[0], trial[k], iter_target, smap)


def _seed_trial_states(
    wl: _WorklistView, seeds: Sequence[_State], all_members: set[BlockId]
) -> dict[StateKey, _State]:
    trial: dict[StateKey, _State] = {}
    for seed in seeds:
        st = seed if wl.opts.enable_strong_updates else ls.weaken_allocations(seed)
        k = wl._key(wl._graph.entry_block, st)
        joined = ls.join_local_states(trial.get(k), st, wl._norm, opts=wl.opts)
        assert joined is not None
        trial[k] = joined
    for k, st in wl._states.items():
        if k[0] in all_members:
            trial[k] = st
    return trial


def _propagate_rpo_block(
    wl: _WorklistView, block: BlockId, trial: dict[StateKey, _State],
    certs: Mapping[BlockId, CertifiedLoopExit], all_members: set[BlockId], transfer: TransferStep,
) -> None:
    sid = wl._scope.scope_id
    active = next((c for c in certs.values() if block in c.members), None)
    for k in [key for key in list(trial) if key[0] == block]:
        cur = trial[k]
        for succ, stepped in wl._successors(block, cur, transfer):
            if succ in all_members:
                continue
            if active is not None and succ not in active.members:
                stepped = _project_certified_exit(cur, active, sid, wl._norm, wl._intern)
            sk = wl._key(succ, stepped)
            joined = ls.join_local_states(trial.get(sk), stepped, wl._norm, opts=wl.opts)
            assert joined is not None
            trial[sk] = joined


def apply_certified_narrowing(
    wl: _WorklistView, initial: _State | Sequence[_State], transfer: TransferStep, below_fn: Callable[[_State, _State], bool]
) -> int:
    """Propagate verified loop post-states across post-loop CFG blocks in RPO order."""
    certs = _valid_scope_certs(wl, transfer, below_fn)
    if not certs:
        return 0
    seeds = (initial,) if isinstance(initial, _State) else tuple(initial)
    all_members = set[BlockId]().union(*(c.members for c in certs.values()))
    trial = _seed_trial_states(wl, seeds, all_members)
    _seal_certified_members(wl, trial, certs)
    for block in wl._graph.reverse_postorder():
        _propagate_rpo_block(wl, block, trial, certs, all_members, transfer)
    sealed_heap_members = {b for c in certs.values() if c.heap_bases for b in c.members}
    if sealed_heap_members:
        trial = {k: v for k, v in trial.items() if k[0] not in sealed_heap_members}
    changed = int(trial != wl._states)
    wl._states = trial
    return changed
