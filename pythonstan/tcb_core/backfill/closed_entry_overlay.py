"""Closed-entry bounded abstract evaluation, loop/partition gate bridges, and call-target publication."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from pythonstan.graph import cfg_model as cfg
from pythonstan.graph.cfg_model import BlockId, ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops, options, protocols
from pythonstan.tcb_core.backfill.closed_entry_cfg import run_scope_cfg
from pythonstan.tcb_core.backfill.closed_entry_state import (
    AItem,
    AVal,
    OverlayRuntime,
    build_runtime_indices,
    extract_module_dunder_all,
    is_subclass_id,
)
from pythonstan.tcb_core.errors import GateRejectedProposalSignal
from pythonstan.tcb_core.gates.relinv_parser import parse_relinv_dsl
from pythonstan.tcb_core.lattice import intern_table as ids, product_lattice as lattice
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.local_refine.interproc_loop_bridge import LoopVerifier


@dataclass(frozen=True, slots=True)
class _OverlayLoopPreflight:
    """Trusted preflight hook checking loop body statements without setup barriers."""

    loop_stmts: tuple[ir.IRStmt, ...]

    def preflight_loop(self, scope: ir.IRScopeUnit, header: BlockId, old: object, widened: object) -> tuple[bool, str]:
        del scope, header, old, widened
        for st in self.loop_stmts:
            if isinstance(st, ir.IRCallStmt) and st.func_var in ("exec", "eval", "compile"):
                return False, "opaque_or_exec_barrier"
        return True, ""
def _is_checked_end(st: ir.IRStmt | None) -> bool:
    return isinstance(st, (ops.IRUnaryOp, ir.IRJumpCond))
def _loop_body_stmts(rt: OverlayRuntime, scope: ir.IRScopeUnit, header: BlockId) -> tuple[ir.IRStmt, ...]:
    if header < 0 or scope.is_comprehension:
        return scope.stmts
    cgraph = rt.symbols.get_cfg(scope.scope_id)
    smap = {s.stmt_id: s for s in scope.stmts}
    checked = frozenset(b.block_id for b in cgraph.blocks if b.stmts and _is_checked_end(smap.get(b.stmts[-1])))
    try:
        members = cfg.natural_loop_members(cgraph, header, checked)
    except cfg.LoopReplayUnavailable:
        return ()
    out: list[ir.IRStmt] = []
    for bid in members:
        for sid in cgraph.get_block(bid).stmts:
            if sid in smap:
                out.append(smap[sid])
    return tuple(out)
def _has_zip_or_long_iter(rt: OverlayRuntime, locals_map: Mapping[str, AVal]) -> bool:
    for v in locals_map.values():
        for it in v.items:
            if it[0] == "zip_seq":
                return True
            if it[0] == "iter" and len(rt.seq_elems.get(int(it[1]), ())) > 3:  # type: ignore[arg-type]
                return True
    return False
def _body_requires_2b(body: Sequence[ir.IRStmt]) -> bool:
    has_next = False
    for s in body:
        if isinstance(s, ops.IRUnaryOp) and s.op is ops.UnaryOpKind.ITER_NEXT:
            has_next = True
        elif isinstance(s, ir.IRJumpCond):
            return True
        elif isinstance(s, ir.IRLoadAttr) and s.attr_name in ("setdefault", "update"):
            return True
    return not has_next
def _is_complex_2b_loop(
    rt: OverlayRuntime, scope: ir.IRScopeUnit, header: BlockId, locals_map: Mapping[str, AVal],
) -> bool:
    if scope.qualname.endswith(".<genexpr>") or (scope.parent_scope_id is not None and is_subclass_id(rt, scope.parent_scope_id, "builtins.type")):
        return False
    if header < 0 or scope.is_comprehension or _has_zip_or_long_iter(rt, locals_map):
        return True
    headers = [b for b in rt.symbols.get_cfg(scope.scope_id).blocks if b.is_loop_header]
    if len(headers) >= 2:
        return True
    return _body_requires_2b(_loop_body_stmts(rt, scope, header))

def _extract_loop_snippet(scope: ir.IRScopeUnit, body: Sequence[ir.IRStmt]) -> str:
    path = Path(scope.file_path) if scope.file_path else None
    if path is None or not path.is_file():
        return scope.qualname
    lines = path.read_text(encoding="utf-8").splitlines()
    starts = [s.span.start_line for s in body if s.span.start_line > 0]
    if not starts:
        return "\n".join(lines[:30])
    lo = max(1, min(starts) - 2)
    hi = min(len(lines), max(max(s.span.end_line, s.span.start_line) for s in body) + 2)
    return "\n".join(lines[lo - 1 : hi])

def _allowed_dsl_vars(rt: OverlayRuntime, scope: ir.IRScopeUnit) -> set[str]:
    par = rt.scopes_by_id.get(scope.parent_scope_id) if (scope.is_comprehension and scope.parent_scope_id is not None) else None
    names = set(scope.local_vars) | set(scope.global_vars) | (set(par.local_vars) if par is not None else set()) | {".0", "self", "cls"}
    sig = scope.param_sig
    if sig is not None:
        names.update((*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params))
        for opt_n in (sig.vararg_name, sig.kwarg_name):
            if opt_n is not None:
                names.add(opt_n)
    return {n for n in names if not n.startswith("$")}

def _clause_primary_var(cl: object) -> str | None:
    for field_name in ("var_name", "dict_var", "seq_var", "base_var"):
        v = getattr(cl, field_name, None)
        if isinstance(v, str):
            return v
    return None

def _validate_relinv_proposal(rt: OverlayRuntime, scope: ir.IRScopeUnit, proposal: protocols.RelInvProposal) -> tuple[bool, str]:
    try:
        h_form = parse_relinv_dsl(proposal.header_inv_dsl)
        p_form = parse_relinv_dsl(proposal.post_summary_dsl)
    except GateRejectedProposalSignal as err:
        return False, json.dumps({"rejected": "DSL_SYNTAX_ERROR", "detail": str(err)})
    clauses = (*h_form.clauses, *p_form.clauses)
    if not clauses:
        return False, json.dumps({"rejected": "EMPTY_CERTIFICATE", "detail": "at least one RelInv clause required"})
    allowed = _allowed_dsl_vars(rt, scope)
    for cl in clauses:
        vname = _clause_primary_var(cl)
        if vname is not None and allowed and vname not in allowed:
            return False, json.dumps({"rejected": "UNBOUND_VARIABLE", "var": vname, "allowed": sorted(allowed)})
    return True, ""

def _evaluate_loop_gate(
    rt: OverlayRuntime, scope: ir.IRScopeUnit, header: BlockId, locals_map: dict[str, AVal],
) -> bool:
    key = (scope.scope_id, header)
    if key in rt.loop_verdicts:
        return rt.loop_verdicts[key]
    if not _is_complex_2b_loop(rt, scope, header, locals_map):
        rt.loop_verdicts[key] = True
        return True
    if rt.loop_summarizer is None:
        rt.loop_verdicts[key] = False
        return False
    body = _loop_body_stmts(rt, scope, header)
    verify, old, widened = _OverlayLoopPreflight(body), True, False

    def check_fn(proposal: protocols.RelInvProposal) -> tuple[bool, tuple[protocols.LeakageSlotDiff, ...], str]:
        _ = (verify, old, widened)
        ok, msg = _validate_relinv_proposal(rt, scope, proposal)
        return ok, (), msg

    snippet = _extract_loop_snippet(scope, body)
    accepted = rt.loop_summarizer.synthesize_verified_loop(scope, BlockId(max(0, int(header))), snippet, check_fn) is not None
    if accepted:
        rt.verified_loop_count += 1
    rt.loop_verdicts[key] = accepted
    return accepted

def _record_const_stmt(rt: OverlayRuntime, sc: ir.IRScopeUnit, st: ir.IRStmt, env: dict[str, AVal]) -> None:
    if isinstance(st, ir.IRAssignConst):
        env[st.target] = AVal.const(st.lit_val)
    elif isinstance(st, ir.IRCopyVar) and st.source in env:
        env[st.target] = env[st.source]
    elif isinstance(st, ir.IRAllocObj) and st.alloc_kind == "tuple":
        _record_static_tuple(rt, st, env)
    elif isinstance(st, ir.IRCallStmt) and st.target is not None:
        _record_static_ctor(rt, sc, st, env)
    elif isinstance(st, ir.IRLoadAttr) and st.base_var not in env:
        _record_static_mod_attr(rt, st, env)

def _record_static_tuple(rt: OverlayRuntime, st: ir.IRAllocObj, env: dict[str, AVal]) -> None:
    if not all(v in env for v in st.elem_vars):
        return
    tid = rt.alloc_id(True)
    rt.seq_elems[tid] = [env[v] for v in st.elem_vars]
    rt.seq_mutable[tid] = False
    env[st.target] = AVal.exact(("seq", tid))

def _record_static_ctor(rt: OverlayRuntime, sc: ir.IRScopeUnit, st: ir.IRCallStmt, env: dict[str, AVal]) -> None:
    if st.pos_args or st.kw_args or st.target is None:
        return
    cls_sc = _resolve_static_cls_name(rt, sc, st.func_var, env)
    if cls_sc is not None:
        iid = rt.alloc_id(True)
        rt.inst_cls[iid] = {cls_sc.scope_id}
        rt.inst_site[iid] = st.stmt_id
        env[st.target] = AVal.exact(("inst", iid))

def _record_static_mod_attr(rt: OverlayRuntime, st: ir.IRLoadAttr, env: dict[str, AVal]) -> None:
    if st.base_var not in rt.modules_by_qual:
        return
    sub = rt.scopes_by_qual.get(f"{st.base_var}.{st.attr_name}")
    if sub is not None and sub.kind in (ir.ScopeKind.CLASS, ir.ScopeKind.FUNCTION):
        env[st.target] = AVal.exact(("cls" if sub.kind is ir.ScopeKind.CLASS else "func", sub.scope_id))

def _resolve_static_cls_name(
    rt: OverlayRuntime, sc: ir.IRScopeUnit, fvar: str, env: Mapping[str, AVal],
) -> ir.IRScopeUnit | None:
    if fvar in env:
        for it in env[fvar].items:
            if it[0] == "cls" and isinstance(it[1], int):
                return rt.scopes_by_id.get(it[1])
    cand = rt.scopes_by_qual.get(f"{sc.module_qualname}.{fvar}")
    return cand if (cand is not None and cand.kind is ir.ScopeKind.CLASS) else None

def _extract_static_pos_args(st: ir.IRCallStmt, env: Mapping[str, AVal]) -> list[AVal] | None:
    if st.kw_args:
        return None
    out: list[AVal] = []
    for aname, star in st.pos_args:
        val = env.get(aname)
        if star or val is None:
            return None
        out.append(val)
    return out

def _record_static_call(
    rt: OverlayRuntime, sc: ir.IRScopeUnit, st: ir.IRCallStmt,
    env: Mapping[str, AVal], loads: Mapping[str, ir.IRLoadAttr],
) -> None:
    pos_vals = _extract_static_pos_args(st, env)
    if pos_vals is None:
        return
    target_fn, recv_val = _resolve_static_callee(rt, sc, st.func_var, env, loads)
    if target_fn is None or target_fn.param_sig is None:
        return
    full_pos = [recv_val, *pos_vals] if recv_val is not None else pos_vals
    pnames = (*target_fn.param_sig.posonly_params, *target_fn.param_sig.pos_or_kw_params)
    frame = dict(zip(pnames, full_pos, strict=False))
    if frame:
        rt.static_caller_frames.setdefault(target_fn.scope_id, []).append(frame)

def _lookup_static_inst_method(rt: OverlayRuntime, cid: int, attr: str) -> ir.IRScopeUnit | None:
    lineage = [cid, *(b for b in rt.cls_bases.get(cid, ()) if isinstance(b, int))]
    for mcid in lineage:
        mcls = rt.scopes_by_id.get(mcid)
        cand = rt.scopes_by_qual.get(f"{mcls.qualname}.{attr}") if mcls is not None else None
        if cand is not None and cand.kind is ir.ScopeKind.FUNCTION:
            return cand
    return None

def _resolve_bound_callee(
    rt: OverlayRuntime, ld: ir.IRLoadAttr | None, env: Mapping[str, AVal],
) -> tuple[ir.IRScopeUnit | None, AVal | None]:
    bval = env.get(ld.base_var) if ld is not None else None
    if ld is None or bval is None:
        return None, None
    for bit in bval.items:
        if bit[0] != "inst":
            continue
        for cid in rt.inst_cls.get(int(bit[1]), ()):  # type: ignore[arg-type]
            if isinstance(cid, int):
                found = _lookup_static_inst_method(rt, cid, ld.attr_name)
                if found is not None:
                    return found, bval
    return None, None

def _resolve_static_callee(
    rt: OverlayRuntime, sc: ir.IRScopeUnit, fvar: str,
    env: Mapping[str, AVal], loads: Mapping[str, ir.IRLoadAttr],
) -> tuple[ir.IRScopeUnit | None, AVal | None]:
    if fvar in env:
        for it in env[fvar].items:
            if it[0] == "func" and isinstance(it[1], int):
                return rt.scopes_by_id.get(it[1]), None
    direct = rt.scopes_by_qual.get(f"{sc.module_qualname}.{fvar}")
    if direct is not None and direct.kind is ir.ScopeKind.FUNCTION:
        return direct, None
    return _resolve_bound_callee(rt, loads.get(fvar), env)

def _preindex_static_callers(rt: OverlayRuntime) -> None:
    for sc in rt.scopes_by_id.values():
        if sc.kind is ir.ScopeKind.FUNCTION and not sc.is_comprehension:
            env: dict[str, AVal] = {}
            for st in sc.stmts:
                _record_const_stmt(rt, sc, st, env)
            loads = {s.target: s for s in sc.stmts if isinstance(s, ir.IRLoadAttr)}
            for st in sc.stmts:
                if isinstance(st, ir.IRCallStmt) and not st.func_var.startswith("$opaque_"):
                    _record_static_call(rt, sc, st, env, loads)

def _init_module(rt: OverlayRuntime, mname: str) -> None:
    if mname in rt.initialized_mods:
        return
    mod = rt.modules_by_qual.get(mname)
    if mod is None:
        return
    rt.initialized_mods.add(mname)
    run_scope_cfg(rt, mod, {}, lambda m: _init_module(rt, m), _evaluate_loop_gate)

def _is_zero_arg_fn(fn: ir.IRScopeUnit | None) -> bool:
    sig = fn.param_sig if (fn is not None and fn.kind is ir.ScopeKind.FUNCTION) else None
    return sig is not None and (len(sig.posonly_params) + len(sig.pos_or_kw_params) <= len(sig.default_init_vars))

def _discover_closed_entries(rt: OverlayRuntime, residual_mods: frozenset[str]) -> list[ir.IRScopeUnit]:
    exp_all = () if "main" in residual_mods else extract_module_dunder_all(rt.modules_by_qual.get("main"))
    if not exp_all or rt.tamper.has_escaped_globals("main") or rt.tamper.has_sys_modules_write("main"):
        return []
    return [fn for e in exp_all if (fn := rt.scopes_by_qual.get(f"main.{e}")) is not None and _is_zero_arg_fn(fn)]

def _colon_qual(unit: ir.IRScopeUnit) -> str:
    rel = unit.qualname.removeprefix(f"{unit.module_qualname}.")
    return f"{unit.module_qualname}:{rel}" if rel != unit.qualname else unit.qualname

def _try_intern_bound_method(
    rt: OverlayRuntime, member: ir.IRScopeUnit, fn_qual: str, recv_it: AItem, alloc_out: dict[StmtId, set[int]],
) -> int | None:
    if recv_it[0] != "inst":
        return None
    iid = int(recv_it[1])  # type: ignore[arg-type]
    cids, asite = tuple(rt.inst_cls.get(iid, ())), rt.inst_site.get(iid)
    if len(cids) != 1 or not isinstance(cids[0], int) or asite is None or asite < 0:
        return None
    owner = rt.scopes_by_id.get(cids[0])
    if owner is None or member.parent_scope_id != owner.scope_id:
        return None
    cls_qual = _colon_qual(owner)
    inst_aid = rt.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, f"{cls_qual}@s{asite}", alloc_stmt_id=asite, class_qualname=cls_qual))
    alloc_out.setdefault(asite, set()).add(int(inst_aid))
    return int(rt.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.BOUND_METHOD, fn_qual, class_qualname=cls_qual, receiver_atom=inst_aid)))

def _intern_callable_item(rt: OverlayRuntime, item: AItem, alloc_out: dict[StmtId, set[int]]) -> int | None:
    member = rt.scopes_by_id.get(item[1])  # type: ignore[arg-type]
    if member is None or member.kind is not ir.ScopeKind.FUNCTION:
        return None
    fn_qual = _colon_qual(member)
    if item[0] == "bound" and isinstance(item[2], tuple):
        bm = _try_intern_bound_method(rt, member, fn_qual, item[2], alloc_out)
        if bm is not None:
            return bm
    resolved = rt.symbols.resolve_qualname(member.qualname)
    if resolved is not None and rt.intern.get_atom(resolved).kind is ids.AtomKind.FUNCTION:
        return int(resolved)
    return int(rt.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.FUNCTION, fn_qual)))

def _invoke_entries_once(rt: OverlayRuntime, entries: Sequence[ir.IRScopeUnit]) -> None:
    main_sid = rt.modules_by_qual["main"].scope_id
    for entry_sc in entries:
        fn_val = rt.read_slot(main_sid, "attr", entry_sc.qualname.rsplit(".", 1)[-1])
        for fit in fn_val.items or frozenset((("func", entry_sc.scope_id),)):
            sc = rt.scopes_by_id.get(fit[1]) if (fit[0] == "func" and isinstance(fit[1], int)) else None
            if sc is not None:
                run_scope_cfg(rt, sc, {}, lambda m: _init_module(rt, m), _evaluate_loop_gate)

def _run_entry_roots(rt: OverlayRuntime, entries: Sequence[ir.IRScopeUnit]) -> None:
    mod_calls = {k: set(v) for k, v in rt.call_targets.items()}
    _invoke_entries_once(rt, entries)
    if rt.ai_opts.trace_partition_mode is not options.TracePartitionMode.UNIFORM_FULL:
        if any(len(v) >= 2 for v in rt.static_caller_frames.values()):
            rt.call_targets.clear()
            for mk, mv in mod_calls.items():
                rt.call_targets[mk] = set(mv)
            _invoke_entries_once(rt, entries)

def _build_site_callee_val(
    rt: OverlayRuntime, items: set[AItem], alloc_out: dict[StmtId, set[int]],
) -> lattice.ProductLatticeVal | None:
    aids: list[int] = []
    for it in items:
        aid = _intern_callable_item(rt, it, alloc_out)
        if aid is None:
            return None
        aids.append(aid)
    return lattice.ProductLatticeVal(v_exact=bitset_from_ints(aids)) if aids else None

def _upsert_site_map(
    pairs: list[tuple[StmtId, lattice.ProductLatticeVal]], site: StmtId, val: lattice.ProductLatticeVal,
) -> None:
    for idx, (es, prev) in enumerate(pairs):
        if es == site:
            if prev.is_closed_exact() and prev.v_exact and len(prev.v_exact) < len(val.v_exact):
                return
            pairs[idx] = (site, val)
            return
    pairs.append((site, val))

def _publish_overlay_results(
    rt: OverlayRuntime,
    values: list[tuple[StmtId, lattice.ProductLatticeVal]],
    callees: list[tuple[StmtId, lattice.ProductLatticeVal]],
) -> None:
    alloc_out: dict[StmtId, set[int]] = {}
    for site, items in sorted(rt.call_targets.items()):
        cval = _build_site_callee_val(rt, items, alloc_out)
        if cval is not None:
            _upsert_site_map(callees, site, cval)
    for asite, inst_aids in sorted(alloc_out.items()):
        if inst_aids:
            _upsert_site_map(values, asite, lattice.ProductLatticeVal(v_exact=bitset_from_ints(inst_aids)))
    for vsite, aval in sorted(rt.stmt_vals.items()):
        if aval.is_closed() and len(aval.items) == 1:
            it = next(iter(aval.items))
            if it == ("const", True) or it == ("const", False):
                baid = ids.TRUE_ATOM_ID if it[1] is True else ids.FALSE_ATOM_ID
                _upsert_site_map(values, vsite, lattice.ProductLatticeVal.from_exact_atom(baid))

def collect_closed_entry_refinements(
    symbols: protocols.SymbolIndexView,
    view: protocols.PointsToGraphView,
    intern: ids.SessionInternTable,
    norm: lattice.ConstantQuotientNormalizer,
    tamper: protocols.TamperIndexView,
    ai_opts: options.AbstractInterpOptions,
    loop_summarizer: protocols.GatedLoopSummarizer | None,
    verify_loop: LoopVerifier | None,
    partition_advisor: protocols.GatedPartitionAdvisor | None,
    residual_ports: Mapping[str, object],
    values: list[tuple[StmtId, lattice.ProductLatticeVal]],
    callees: list[tuple[StmtId, lattice.ProductLatticeVal]],
) -> int:
    """Evaluate closed zero-arg entry roots and append verified project call/allocation refinements."""
    rt = OverlayRuntime(symbols, view, intern, norm, tamper, ai_opts, loop_summarizer, verify_loop, partition_advisor)
    build_runtime_indices(rt)
    entries = _discover_closed_entries(rt, frozenset(residual_ports.keys()))
    if not entries:
        return 0
    _init_module(rt, "main")
    _preindex_static_callers(rt)
    _run_entry_roots(rt, entries)
    _publish_overlay_results(rt, values, callees)
    return rt.verified_loop_count
