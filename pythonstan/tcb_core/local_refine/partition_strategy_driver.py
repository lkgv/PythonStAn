"""Drive live slice telemetry extraction, guided entry splitting, and watchdog coarsening."""

from __future__ import annotations

import resource
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Final, TypeAlias

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import sound_abstraction_gate as sag
from pythonstan.tcb_core.gates.sound_abstraction_gate import SoundAbstractionGate
from pythonstan.tcb_core.ir_nodes import IRScopeUnit
from pythonstan.tcb_core.lattice.intern_table import AtomId, AtomKind, SessionInternTable
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.local_refine.local_state import LocalExecState, _unique_exact
from pythonstan.tcb_core.options import AbstractInterpOptions, TracePartitionMode
from pythonstan.tcb_core.protocols import PartitionStrategy, SliceTelemetryDTO

_Val: TypeAlias = ProductLatticeVal
_S: TypeAlias = PartitionStrategy
_Exp: TypeAlias = Callable[[LocalExecState], str] | None
_ArmCtx: TypeAlias = tuple[_S, str, str, SessionInternTable, _Exp]
_SplitSpec: TypeAlias = tuple[IRScopeUnit, AbstractInterpOptions, SessionInternTable, Sequence[str]]
_WATCHDOG_STATE_CAP: Final = 128
_ATTR_DICT_OPS: Final = (ir.IRLoadAttr, ir.IRStoreAttr, ir.IRLoadSubscr, ir.IRStoreSubscr)
_SYM_KINDS: Final = frozenset({AtomKind.FUNCTION, AtomKind.CLASS, AtomKind.BOUND_METHOD})
_FINE_MODES: Final = frozenset(
    {TracePartitionMode.GALOIS_STRAT_GUIDED, TracePartitionMode.UNIFORM_FULL}
)


def _is_fine_partition_mode(mode: TracePartitionMode) -> bool:
    return mode in _FINE_MODES


def _scope_subscr_keys(scope: IRScopeUnit) -> tuple[str, ...]:
    names = (
        s.index_var
        for s in scope.stmts
        if isinstance(s, (ir.IRLoadSubscr, ir.IRStoreSubscr)) and not s.index_var.startswith("$")
    )
    return tuple(dict.fromkeys(names))


def _is_rss_limit_exceeded() -> bool:
    scale = 1024**3 if sys.platform == "darwin" else 1024**2
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss > 2.2 * scale


def _scope_param_names(scope: IRScopeUnit) -> tuple[str, ...]:
    sig, extra = scope.param_sig, (("self",) if "self" in scope.local_vars else ())
    if sig is None:
        return extra
    va = (sig.vararg_name,) if sig.vararg_name else ()
    kw = (sig.kwarg_name,) if sig.kwarg_name else ()
    raw = (*sig.posonly_params, *sig.pos_or_kw_params, *va, *sig.kwonly_params, *kw, *extra)
    return tuple(dict.fromkeys(raw))


def _const_str_locals(stmts: Sequence[ir.IRStmt]) -> set[str]:
    w: Counter[str] = Counter()
    for s in stmts:
        w.update(ir.stmt_write_vars(s))
    A, Copy, Str = ir.IRAssignConst, ir.IRCopyVar, ir.LiteralKind.STR
    known = {s.target for s in stmts if type(s) is A and s.lit_kind is Str and w[s.target] == 1}
    for s in stmts:
        if type(s) is Copy and not s.may_read_unbound and w[s.target] == 1 and s.source in known:
            known.add(s.target)
    return known


def _is_str_val(v: _Val | None, tbl: SessionInternTable) -> bool:
    ok = v is not None and bool(v.v_exact) and v.is_closed_exact()
    return ok and all(tbl.get_atom(AtomId(a)).kind is AtomKind.CONST_STR for a in v.v_exact)  # type: ignore[union-attr]


def _const_str_ratio(scope: IRScopeUnit, st: LocalExecState, tbl: SessionInternTable) -> float:
    known, sid, env = _const_str_locals(scope.stmts), scope.scope_id, st.env_map
    calls = (s for s in scope.stmts if isinstance(s, ir.IRCallStmt))
    args = [a for s in calls for a in (*s.pos_args, *((n, k is None) for k, n in s.kw_args))]
    hits = sum(not u and (n in known or _is_str_val(env.get((sid, n)), tbl)) for n, u in args)
    return hits / max(1, len(args))


def _val_width(st: LocalExecState, v: _Val) -> int:
    a = _unique_exact(v)
    live = st.live_class_map.get(a) if a is not None else None
    return max(len(v.all_known_atoms()), 0 if live is None else len(live))


def _loop_headers(stmts: Sequence[ir.IRStmt]) -> int:
    seen, headers = set[int](), set[int]()
    for s in stmts:
        seen.add(int(s.stmt_id))
        if isinstance(s, ir.IRGoto) and int(s.target_block) in seen:
            headers.add(int(s.target_block))
        elif isinstance(s, ir.IRJumpCond):
            headers.update(t for t in (int(s.true_target), int(s.false_target)) if t in seen)
    return len(headers)


def build_live_slice_telemetry(
    scope: IRScopeUnit,
    entry_state: LocalExecState,
    intern: SessionInternTable,
    state_budget: int,
) -> SliceTelemetryDTO:
    """Measure actual max_candidate_width across parameters/self, const_str_arg_ratio,
    and attr_dict_op_ratio in scope.stmts."""
    if state_budget < 1:
        raise ValueError("state_budget must be positive")
    params, sid, stmts = _scope_param_names(scope), scope.scope_id, scope.stmts
    bound = [v for name in params if (v := entry_state.env_map.get((sid, name))) is not None]
    pool = bound or [v for (sc, _), v in entry_state.env_map.items() if sc == sid]
    width = max((_val_width(entry_state, v) for v in pool), default=0)
    str_ratio = _const_str_ratio(scope, entry_state, intern)
    op_ratio = sum(isinstance(s, _ATTR_DICT_OPS) for s in stmts) / max(1, len(stmts))
    br, lp = sum(isinstance(s, ir.IRJumpCond) for s in stmts), _loop_headers(stmts)
    sig = f"{scope.qualname}({', '.join(params)}) ({br} conditional branches, {lp} loop headers)"
    return SliceTelemetryDTO(scope.qualname, sig, width, str_ratio, op_ratio, 1, state_budget)


def coerce_on_watchdog(
    current: PartitionStrategy,
    active_states: int,
    state_budget: int,
    gate: SoundAbstractionGate,
) -> PartitionStrategy:
    """Monotonically coarsen (1-RecvCls+ConstKey -> 1-RecvCls -> 0-Insensitive) when
    active_states > min(128, state_budget), lifting merged AllocCount via 1 (+) 1 = OMEGA."""
    if state_budget < 1:
        raise ValueError("state_budget must be positive")
    if active_states <= min(_WATCHDOG_STATE_CAP, state_budget) and not _is_rss_limit_exceeded():
        return current
    coarsened = gate.coarsen_on_watchdog(current)
    assert sag.is_monotone_coarsening(current, coarsened)
    return coarsened


def _atom_receiver_tag(st: LocalExecState, atom: AtomId, tbl: SessionInternTable) -> str:
    d = tbl.get_atom(atom)
    if d.kind is AtomKind.CONST_BOOL:
        return f"guard:{d.const_val!r}"
    if (live := st.live_class_map.get(atom)) is not None:
        cls = tbl.get_atom(AtomId(next(iter(live)))).qualname if len(live) == 1 else ""
        return f"class:{cls}" if cls else ""
    if d.class_qualname:
        return f"class:{d.class_qualname}"
    return f"sym:{d.qualname}" if d.kind in _SYM_KINDS else ""


def _atom_key_tag(atom: AtomId | None, tbl: SessionInternTable) -> str:
    if atom is None:
        return ""
    d = tbl.get_atom(atom)
    ok = d.const_val is not None or d.kind is AtomKind.CONST_NONE
    return f"key:{d.kind.value}:{d.qualname}" if ok else ""


def _compose_guided_tag(s: _S, r: str, k: str, site: StmtId | None, orig: str | None) -> str:
    rk = repr((r, k)) if r or k else ""
    cs, ao = ("" if site is None else f"call:{site}"), ("" if orig is None else f"origin:{orig}")
    m = {_S.ONE_RECV_CLS: r, _S.CONST_KEY: k, _S.RECV_AND_CONST_KEY: rk, _S.ONE_CALL_SITE: cs}
    return ao if s is _S.ARG_ORIGIN else m.get(s, "")


def _unpack_stored_tag(strat: _S, stored: str) -> tuple[str, str, str]:
    if not stored or stored.startswith(("class:", "guard:", "sym:")):
        return stored, "", ""
    if stored.startswith("key:"):
        return "", stored, ""
    if stored.startswith("('") and stored.endswith(")"):
        recv, sep, rest = stored[2:-1].partition("', ")
        ok = len(rest) >= 2 and rest[0] == rest[-1] and rest[0] in ("'", '"')
        return (recv, rest[1:-1] if ok else "", "") if sep else ("", "", "")
    return "", "", (stored if strat in (_S.ARG_ORIGIN, _S.ONE_CALL_SITE) else "")


def _phase_local_tag(ctx: _ArmCtx, st: LocalExecState, aid: AtomId | None) -> str:
    strat, ph, nm, tbl, _ = ctx
    if ph == "recv":
        r, k = ("" if aid is None else _atom_receiver_tag(st, aid, tbl)), _unpack_stored_tag(strat, st.partition_tag)[1]
        return repr((r, k)) if strat is _S.RECV_AND_CONST_KEY and (r or k) else r
    if ph == "key":
        k, r = _atom_key_tag(aid, tbl), _unpack_stored_tag(strat, st.partition_tag)[0]
        return k if strat is _S.CONST_KEY else (repr((r, k)) if r or k else "")
    return "" if aid is None else f"origin:{nm}:{tbl.get_atom(aid).qualname}"


def _arm_tag(ctx: _ArmCtx, st: LocalExecState, aid: AtomId | None) -> str:
    local = _phase_local_tag(ctx, st, aid)
    seeded = replace(st, partition_tag=local or st.partition_tag)
    exp = ctx[4]
    if exp is not None and (direct := exp(seeded)):
        return direct
    return local


def _phase_matches_atoms(ph: str, st: LocalExecState, val: _Val, tbl: SessionInternTable) -> bool:
    if ph == "recv":
        return any(bool(_atom_receiver_tag(st, AtomId(a), tbl)) for a in val.v_exact)
    if ph == "key":
        return any(bool(_atom_key_tag(AtomId(a), tbl)) for a in val.v_exact)
    return True


def _expand_items(
    st: LocalExecState, val: _Val | None, ph: str, tbl: SessionInternTable
) -> list[tuple[_Val, AtomId | None]] | None:
    if val is None or val.v_exact.is_empty() or not _phase_matches_atoms(ph, st, val, tbl):
        return None
    has_res = not (val.v_heur.is_empty() and val.omega_open.is_empty())
    if len(val.v_exact) < 2 and not has_res:
        return None
    items: list[tuple[_Val, AtomId | None]] = [(_Val.from_exact_atom(AtomId(a)), AtomId(a)) for a in val.v_exact]
    if has_res:
        items.append((_Val(v_heur=val.v_heur, omega_open=val.omega_open), None))
    return items


def _expand_var(
    sts: Sequence[LocalExecState], loc: tuple[ScopeId, str], cap: int, ctx: _ArmCtx
) -> tuple[LocalExecState, ...] | None:
    items = _expand_items(sts[0], sts[0].env_map.get(loc), ctx[1], ctx[3])
    if items is None or len(sts) * len(items) > cap:
        return None
    out: list[LocalExecState] = []
    for base in sts:
        for av, aid in items:
            arm = replace(base, env_map=base.env_map.put(loc, av))
            out.append(replace(arm, partition_tag=_arm_tag(ctx, arm, aid) or arm.partition_tag))
    return tuple(out) if len({s.partition_tag for s in out[: len(items)]}) > 1 else None


def _split_entry_arms(
    spec: _SplitSpec, init: LocalExecState, strat: _S, exp: _Exp = None
) -> tuple[LocalExecState, ...]:
    scope, opts, tbl, pre = spec
    if not _is_fine_partition_mode(opts.trace_partition_mode) or strat is _S.ZERO_INSENSITIVE:
        return (init,)
    sid, cap = scope.scope_id, opts.max_partitions_per_block
    env_v = (n for (sc, n), _ in init.env_map.items() if sc == sid)
    names = tuple(dict.fromkeys((*pre, *_scope_param_names(scope), *env_v)))
    p_map = {_S.ONE_RECV_CLS: ("recv",), _S.CONST_KEY: ("key",)}
    phs = ("recv", "key") if strat is _S.RECV_AND_CONST_KEY else p_map.get(strat, ("origin",))
    sts: tuple[LocalExecState, ...] = (init,)
    for ph in phs:
        for nm in names:
            if (nxt := _expand_var(sts, (sid, nm), cap, (strat, ph, nm, tbl, exp))) is not None:
                sts = nxt
                break
    return sts
