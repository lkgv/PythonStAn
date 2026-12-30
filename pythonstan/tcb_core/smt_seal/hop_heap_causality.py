"""Encode calling-convention, receiver-class, and heap causality for call chains."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise, takewhile
from typing import TYPE_CHECKING, Final, TypeAlias

from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import ir_nodes as ir, protocols as pr
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.local_refine import local_state as ls

if TYPE_CHECKING:
    from pythonstan.tcb_core.local_refine.interproc_slice_runner import ResolvedSliceCall

_WRITE_HOOKS: Final = frozenset(("__setattr__", "__set__", "__delete__"))
_Hop: TypeAlias = "CallChainHop | ResolvedSliceCall"
_Hooks: TypeAlias = Mapping[str, frozenset[str]]
_State: TypeAlias = ls.LocalExecState
_Intern: TypeAlias = ids.SessionInternTable
_Diffs: TypeAlias = tuple[pr.DiffConstraint, ...]
_Eqs: TypeAlias = tuple[pr.EqLiteral, ...]
_Clauses: TypeAlias = tuple[pr.DisjunctiveClause, ...]


@dataclass(frozen=True, slots=True)
class CallChainHop:
    """Describe a statically identified caller-to-callee hop and its guards."""

    caller_scope: cfg.ScopeId
    call_stmt: ir.IRCallStmt
    callee_scope: ir.IRScopeUnit
    receiver_atom: ids.AtomId | None
    guard_preds: tuple[tuple[ir.IRJumpCond, bool], ...] = ()
    read_version: tuple[ls.FieldSlotKey, ls.WriteEventId, int] | None = field(
        default=None, kw_only=True
    )


def _bind_keywords(keywords: tuple[str, ...], sig: ir.ParamSigSpec, bound: set[str]) -> str | None:
    seen: set[str] = set()
    for kw in keywords:
        if kw in seen:
            return "DUPLICATE_ARGUMENT"
        seen.add(kw)
        if kw in sig.posonly_params:
            if sig.kwarg_name is None:
                return "POSONLY_PASSED_AS_KW"
        elif kw in sig.pos_or_kw_params or kw in sig.kwonly_params:
            if kw in bound:
                return "DUPLICATE_ARGUMENT"
            bound.add(kw)
        elif sig.kwarg_name is None:
            return "UNEXPECTED_KEYWORD"
    return None


def _positional_bounds(
    call: ir.IRCallStmt, is_bound: bool, star_len: int | None
) -> tuple[int | None, int, int]:
    explicit = sum(not star for _, star in call.pos_args)
    base = explicit + int(is_bound)
    if explicit == len(call.pos_args):
        return base, base, base
    if star_len is not None:
        return base + star_len, base + star_len, base + star_len
    lead = int(is_bound) + sum(1 for _ in takewhile(lambda p: not p[1], call.pos_args))
    return None, base, lead


def _missing_required(
    sig: ir.ParamSigSpec, pos: tuple[str, ...], bound: set[str], exact: int | None, kw_closed: bool
) -> bool:
    if exact is None and not kw_closed:
        return False
    req = set(sig.kwonly_params) if kw_closed else set()
    if exact is not None:
        req |= set(pos if kw_closed else sig.posonly_params)
    return bool(req - bound - {name for name, _ in sig.default_init_vars})


def encode_pep570_binding(
    call_stmt: ir.IRCallStmt,
    sig: ir.ParamSigSpec,
    is_bound_method: bool,
    star_args_closed_len: int | None,
    dstar_kwargs_closed_keys: frozenset[str] | None,
) -> tuple[bool, str | None]:
    """Check definite argument-binding errors while admitting open unpacking."""
    exact_pos, min_pos, lead = _positional_bounds(call_stmt, is_bound_method, star_args_closed_len)
    positional = (*sig.posonly_params, *sig.pos_or_kw_params)
    if min_pos > len(positional) and sig.vararg_name is None:
        return False, "TOO_MANY_POSITIONAL_ARGUMENTS"
    kws = tuple(name for name, _ in call_stmt.kw_args if name is not None)
    kw_closed = len(kws) == len(call_stmt.kw_args) or dstar_kwargs_closed_keys is not None
    all_kws = (*kws, *sorted(dstar_kwargs_closed_keys)) if dstar_kwargs_closed_keys else kws
    bound = set(positional[: exact_pos if exact_pos is not None else lead])
    if (error := _bind_keywords(all_kws, sig, bound)) is not None:
        return False, error
    missing = _missing_required(sig, positional, bound, exact_pos, kw_closed)
    return (False, "MISSING_REQUIRED_ARGUMENT") if missing else (True, None)


def encode_heap_version_causality(
    target_write: ls.WriteEventId,
    read_site_id: int,
    competing_writes: Sequence[tuple[ls.WriteEventId, bool]],
    cfg_precedence_diffs: Sequence[pr.DiffConstraint],
) -> pr.QFUFIDLFormula:
    """Model a write's visibility before a read using only proven killing writes."""
    write, read = f"w{target_write}", f"r{read_site_id}"
    killers = (f"w{ev}" for ev, kill in competing_writes if kill and ev != target_write)
    clauses = tuple(
        pr.DisjunctiveClause(
            (((pr.DiffConstraint(k, write, -1),), ()), ((pr.DiffConstraint(read, k, -1),), ()))
        )
        for k in killers
    )
    return pr.QFUFIDLFormula(
        (*cfg_precedence_diffs, pr.DiffConstraint(write, read, -1)), (), clauses
    )


def _closed_receiver_class(aid: ids.AtomId | None, state: _State, intern: _Intern) -> str | None:
    if aid is None or state.alloc_counts.get(aid) is None:
        return None
    atom, heap = intern.get_atom(aid), state.heap_ver_map
    if atom.class_qualname is None or (atom.alloc_stmt_id is not None and atom.alloc_stmt_id < 0):
        return None
    bad = ls.FieldSlotKey(aid, "any_key", "*"), ls.FieldSlotKey(aid, "attr", "__class__")
    return None if (bad[0] in heap or bad[1] in heap) else atom.class_qualname


def _immutable_self_param(callee: ir.IRScopeUnit) -> str | None:
    sig = callee.param_sig
    pos = (*sig.posonly_params, *sig.pos_or_kw_params) if sig is not None else ()
    if not pos or pos[0] in (callee.cell_vars | callee.global_vars):
        return None
    written = {var for st in callee.stmts for var in ir.stmt_write_vars(st)}
    mut = any(isinstance(s, ir.IRStoreAttr) and s.attr_name == "__class__" for s in callee.stmts)
    return None if (pos[0] in written or mut) else pos[0]


def _same_self_hop(left: _Hop, right: _Hop, state: _State, intern: _Intern) -> pr.EqLiteral | None:
    r0, r1 = left.receiver_atom, right.receiver_atom
    if r0 is None or r1 is None or r0 == r1 or right.caller_scope != left.callee_scope.scope_id:
        return None
    if not (
        _closed_receiver_class(r0, state, intern) and _closed_receiver_class(r1, state, intern)
    ):
        return None
    sv, fn = _immutable_self_param(left.callee_scope), right.call_stmt.func_var
    stmts = left.callee_scope.stmts
    lds = [s.base_var for s in stmts if isinstance(s, ir.IRLoadAttr) and s.target == fn]
    return pr.EqLiteral(f"receiver:{r0}", f"receiver:{r1}", True) if sv and lds == [sv] else None


def _class_neqs(active: set[str]) -> list[pr.EqLiteral]:
    oc = sorted(active)
    out: list[pr.EqLiteral] = []
    for i, a in enumerate(oc):
        out.extend(pr.EqLiteral(f"class:{a}", f"class:{b}", False) for b in oc[i + 1 :])
    return out


def _cross_hop_receiver_constraints(
    hops: Sequence[_Hop], state: _State, intern: _Intern, active: set[str]
) -> tuple[_Eqs, _Clauses]:
    clauses: list[pr.DisjunctiveClause] = []
    for hop in hops:
        rv = hop.receiver_atom
        ok = rv is not None and _closed_receiver_class(rv, state, intern) is not None
        live = state.live_class_map.get(rv) if (rv is not None and ok) else None
        if rv is not None and live:
            names = sorted({intern.get_atom(ids.AtomId(c)).qualname for c in live})
            active.update(names)
            arms = tuple(((), (pr.EqLiteral(f"typeof:{rv}", f"class:{c}", True),)) for c in names)
            clauses.append(pr.DisjunctiveClause(arms))
    eqs = [eq for a, b in pairwise(hops) if (eq := _same_self_hop(a, b, state, intern))]
    return (*eqs, *_class_neqs(active)), tuple(clauses)


def _state_heap_causality(
    hops: Sequence[_Hop], state: _State, intern: _Intern, hooks: _Hooks, order: _Diffs
) -> pr.QFUFIDLFormula | None:
    for hop in hops:
        ver = hop.read_version if isinstance(hop, CallChainHop) else None
        curr = state.heap_ver_map.get(ver[0]) if ver is not None else None
        if ver is not None and curr is not None and curr[0].is_closed_exact() and len(curr[1]) == 1:
            (w,) = curr[1].to_tuple()
            if w != ver[1]:
                own = ver[0].owner_atom
                cls = _closed_receiver_class(own, state, intern)
                one = state.alloc_counts.get(own) is ls.AllocCount.ONE
                must = (
                    cls is not None and one and hooks.get(cls, frozenset()).isdisjoint(_WRITE_HOOKS)
                )
                d1 = pr.DiffConstraint(f"w{ver[1]}", f"w{w}", -1)
                d2 = pr.DiffConstraint(f"w{w}", f"r{ver[2]}", -1)
                return encode_heap_version_causality(ver[1], ver[2], ((w, must),), (*order, d1, d2))
    return None


def _observed_root_heap(hops: Sequence[_Hop], order: _Diffs) -> pr.QFUFIDLFormula | None:
    if not hops or isinstance(hop := hops[0], CallChainHop):
        return None
    if (read := hop.heap_read) is None or not read.matches_binding(hop, read.bound):
        return None
    src, ws = read.origin.source, read.committed_writes
    seq = ("enter:0", *(f"w{w}" for w in ws))
    preds = tuple(pr.DiffConstraint(a, b, -1) for a, b in pairwise(seq))
    end = pr.DiffConstraint(f"r{src.read_site}", "enter:1", -1)
    kills = tuple((e, True) for e in ws[:-1])
    return encode_heap_version_causality(
        src.write_event, src.read_site, kills, (*order, *preds, end)
    )


def _chain_formula(
    hops: Sequence[_Hop],
    order: _Diffs,
    facts: _Eqs,
    st: _State | None = None,
    it: _Intern | None = None,
    hk: _Hooks | None = None,
    cls: _Clauses = (),
) -> pr.QFUFIDLFormula:
    heap = _observed_root_heap(hops, order)
    if heap is None and st is not None and it is not None:
        heap = _state_heap_causality(hops, st, it, hk or {}, order)
    if heap is None:
        return pr.QFUFIDLFormula(order, facts, cls)
    return pr.QFUFIDLFormula(heap.diff_constraints, facts, (*heap.disjunctions, *cls))
