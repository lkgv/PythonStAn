"""CFG worklist driver and unverified-loop widening for closed-entry overlays."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from pythonstan.graph import cfg_model as cfg
from pythonstan.graph.cfg_model import BlockId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops, options, protocols
from pythonstan.tcb_core.backfill.closed_entry_interp import invoke_callable_item
from pythonstan.tcb_core.backfill.closed_entry_ops import (
    LoopGateFn,
    ScopeFrame,
    eval_truthiness,
    route_exc_block,
)
from pythonstan.tcb_core.backfill.closed_entry_state import (
    AItem,
    AVal,
    OverlayRuntime,
)
from pythonstan.tcb_core.backfill.closed_entry_stmts import (
    exec_nonjump_stmt,
    read_frame_var,
)
from pythonstan.tcb_core.gates.sound_abstraction_gate import SoundAbstractionGate

_LIFECYCLE_METHODS = frozenset({
    "__init__", "__new__", "__post_init__", "__set_name__", "__init_subclass__",
    "__enter__", "__exit__", "__aenter__", "__aexit__",
})
_SENSITIVE_STRATEGIES = frozenset({
    protocols.PartitionStrategy.RECV_AND_CONST_KEY,
    protocols.PartitionStrategy.CONST_KEY,
    protocols.PartitionStrategy.ONE_RECV_CLS,
    protocols.PartitionStrategy.ONE_CALL_SITE,
    protocols.PartitionStrategy.ARG_ORIGIN,
})


def _allow_inline_expr_loop(rt: OverlayRuntime, scope: ir.IRScopeUnit, bid: BlockId, loc: dict[str, AVal]) -> bool:
    return rt.steps <= rt.max_steps and bool(scope.qualname or bid >= -999999 or loc)


def _build_cell_table(rt: OverlayRuntime, scope: ir.IRScopeUnit, free_cells: Mapping[str, int]) -> dict[str, int]:
    out = {name: rt.alloc_id(True) for name, _ in scope.cell_bindings}
    for name, cid in scope.free_bindings:
        out[name] = free_cells.get(name, int(cid))
    return out


def _should_keep_exact_frame(rt: OverlayRuntime, scope: ir.IRScopeUnit, peer_count: int) -> bool:
    if peer_count < 2 or scope.is_comprehension:
        return True
    if scope.qualname.rsplit(".", 1)[-1] in _LIFECYCLE_METHODS:
        return True
    mode = rt.ai_opts.trace_partition_mode
    if mode is options.TracePartitionMode.UNIFORM_FULL:
        return True
    if mode is options.TracePartitionMode.GALOIS_STRAT_GUIDED and rt.partition_advisor is not None:
        return _select_partition_strategy(rt, scope, peer_count) in _SENSITIVE_STRATEGIES
    return False


def _peer_sig(rt: OverlayRuntime, snap: Mapping[str, AVal]) -> tuple[object, ...]:
    parts: list[object] = []
    for k, v in sorted(snap.items()):
        its = tuple(sorted(("inst_c", tuple(sorted(map(str, rt.inst_cls.get(int(x[1]), ()))))) if x[0] == "inst" else repr(x) for x in v.items))  # type: ignore[arg-type]
        parts.append((k, its, v.is_open))
    return tuple(parts)


def _record_dynamic_peer(rt: OverlayRuntime, sid: cfg.ScopeId, loc: dict[str, AVal]) -> list[dict[str, AVal]]:
    peers = rt.static_caller_frames.setdefault(sid, [])
    snap = {k: v for k, v in loc.items() if not k.startswith("$")}
    sigs = {_peer_sig(rt, p) for p in peers}
    if snap and _peer_sig(rt, snap) not in sigs and len(peers) < 8:
        peers.append(snap)
    return peers


def _apply_partition_frame(
    rt: OverlayRuntime, scope: ir.IRScopeUnit, init_locals: dict[str, AVal], site: StmtId,
) -> dict[str, AVal]:
    del site
    peers = _record_dynamic_peer(rt, scope.scope_id, init_locals)
    if _should_keep_exact_frame(rt, scope, len(peers)):
        return dict(init_locals)
    merged = dict(init_locals)
    for pframe in peers:
        for k, v in pframe.items():
            merged[k] = merged[k].join(v) if k in merged else v
    return merged


def _select_partition_strategy(
    rt: OverlayRuntime, scope: ir.IRScopeUnit, width: int,
) -> protocols.PartitionStrategy:
    cached = rt.partition_decisions.get(scope.scope_id)
    if cached is not None:
        return cached
    assert rt.partition_advisor is not None
    ps = (*scope.param_sig.posonly_params, *scope.param_sig.pos_or_kw_params) if scope.param_sig else ()
    has_recv = bool(ps and ps[0] in ("self", "cls"))
    attrs = sum(isinstance(s, (ir.IRLoadAttr, ir.IRLoadSubscr)) for s in scope.stmts)
    total = max(1, len(scope.stmts))
    dto = protocols.SliceTelemetryDTO(
        hotspot_qualname=scope.qualname,
        signature_snippet=f"def {scope.qualname.rsplit('.', 1)[-1]}({', '.join(ps)})",
        max_candidate_width=max(4, width * 2),
        const_str_arg_ratio=0.75 if len(ps) >= (2 if has_recv else 1) else 0.35,
        attr_dict_op_ratio=max(0.65 if has_recv else 0.45, min(1.0, attrs / total)),
        current_state_count=width,
        state_budget=256,
    )
    strat = SoundAbstractionGate().validate_initial_strategy(rt.partition_advisor.select_strategy(dto).value)
    rt.partition_decisions[scope.scope_id] = strat
    return strat


def _make_frame(
    rt: OverlayRuntime, scope: ir.IRScopeUnit, init_locals: dict[str, AVal],
    init_mod: Callable[[str], None], loop_gate: LoopGateFn, free_cells: Mapping[str, int] | None = None,
) -> ScopeFrame:
    def _run_sub(
        sc: ir.IRScopeUnit, loc: dict[str, AVal], extra: Mapping[str, AVal], site: StmtId = StmtId(-1), fcells: Mapping[str, int] | None = None,
    ) -> tuple[AVal, list[AVal], AVal | None]:
        part_loc = _apply_partition_frame(rt, sc, loc, site)
        part_loc.update(extra)
        return run_scope_cfg(rt, sc, part_loc, init_mod, loop_gate, free_cells=fcells)

    def _inv(s: StmtId, it: AItem, p: list[AVal], k: dict[str, AVal]) -> AVal:
        return invoke_callable_item(rt, s, it, p, k, _run_sub, init_mod)

    cells = _build_cell_table(rt, scope, free_cells or {})
    for cname, cid in cells.items():
        if cname in init_locals:
            rt.write_slot(("cell", cid), "val", 0, init_locals[cname])
    return ScopeFrame(rt, scope, dict(init_locals), cells, init_mod, loop_gate, run_scope_cfg, _inv)


def _widen_loop_stmt(fr: ScopeFrame, st: ir.IRStmt) -> None:
    if isinstance(st, ir.IRStoreSubscr):
        for bit in read_frame_var(fr, st.base_var).items:
            if bit[0] == "dict":
                fr.rt.write_slot(int(bit[1]), "dkey_any", "*", AVal.top(), strong_ok=False)  # type: ignore[arg-type]
    elif isinstance(st, ir.IRCallStmt) and st.func_var == "setattr" and st.pos_args:
        for bit in read_frame_var(fr, st.pos_args[0][0]).items:
            if bit[0] == "inst":
                fr.rt.write_slot(int(bit[1]), "attr_any", "*", AVal.top(), strong_ok=False)  # type: ignore[arg-type]
    for w in ir.stmt_write_vars(st):
        if not w.startswith("$") and w in fr.locals_map:
            fr.locals_map[w] = AVal.top()


def _skip_unverified_loop(
    fr: ScopeFrame, cgraph: cfg.ControlFlowGraph, stmt_map: Mapping[StmtId, ir.IRStmt], header: BlockId,
) -> BlockId | None:
    checked = frozenset(
        b.block_id for b in cgraph.blocks
        if b.stmts and isinstance(stmt_map.get(b.stmts[-1]), (ops.IRUnaryOp, ir.IRJumpCond))
    )
    try:
        members = cfg.natural_loop_members(cgraph, header, checked)
    except cfg.LoopReplayUnavailable:
        return None
    for bid in members:
        for sid in cgraph.get_block(bid).stmts:
            st = stmt_map.get(sid)
            if st is not None:
                _widen_loop_stmt(fr, st)
    for bid in members:
        for e in (*cgraph.succs(bid, cfg.EdgeChannel.NORMAL), *cgraph.succs(bid, cfg.EdgeChannel.EXCEPTION)):
            if e.dst not in members and e.dst != cgraph.uncaught_exc_exit_block:
                return e.dst
    return None


def _exec_jump_cond(fr: ScopeFrame, st: ir.IRJumpCond) -> tuple[str, AVal | None, BlockId | None]:
    ts = eval_truthiness(fr, st.stmt_id, read_frame_var(fr, st.cond_var))
    if len(ts) > 1 and fr.rt.call_depth <= 18:
        fr.rt.call_depth += 2
        try:
            r_f, y_f, _ = run_scope_cfg(fr.rt, fr.scope, dict(fr.locals_map), fr.init_mod, fr.loop_gate, start_block=st.false_target, free_cells=fr.cells)
            r_t, y_t, _ = run_scope_cfg(fr.rt, fr.scope, dict(fr.locals_map), fr.init_mod, fr.loop_gate, start_block=st.true_target, free_cells=fr.cells)
        finally:
            fr.rt.call_depth -= 2
        fr.yields.extend((*y_f, *y_t))
        return "ret", r_t.join(r_f), None
    if len(ts) == 1:
        fr.rt.record_val(st.stmt_id, AVal.const(next(iter(ts))))
    return "jump", None, (st.false_target if ts == {False} else st.true_target)


def _exec_single_block_stmt(
    fr: ScopeFrame, cgraph: cfg.ControlFlowGraph, cur: BlockId, st: ir.IRStmt, stop_yield: bool,
) -> tuple[str, AVal | None, BlockId | None]:
    if isinstance(st, ir.IRJumpCond):
        return _exec_jump_cond(fr, st)
    if isinstance(st, ir.IRGoto):
        return "jump", None, st.target_block
    status, payload = exec_nonjump_stmt(fr, st)
    if status == "ret":
        return "ret", payload or AVal.const(None), None
    if status == "yield" and stop_yield:
        return "ret", AVal.const(None), None
    if status == "raise" and payload is not None:
        nxt = route_exc_block(fr.rt, cgraph, cur, payload)
        return ("uncaught", payload, None) if nxt is None else ("jump", None, nxt)
    return "cont", None, None


def _handle_resume_yield(
    fr: ScopeFrame, cgraph: cfg.ControlFlowGraph, cur: BlockId, st: ir.IRStmt,
    skip_state: list[bool], resume_exc: AVal | None,
) -> tuple[str, AVal | None, BlockId | None]:
    if not isinstance(st, ir.IRYieldStmt):
        return "cont", None, None
    skip_state[0] = False
    if resume_exc is None:
        return "cont", None, None
    fr.active_exc = resume_exc
    nxt = route_exc_block(fr.rt, cgraph, cur, resume_exc)
    return ("uncaught", resume_exc, None) if nxt is None else ("jump", None, nxt)


def _step_block_stmts(
    fr: ScopeFrame, cgraph: cfg.ControlFlowGraph, cur: BlockId,
    stmts: tuple[StmtId, ...], stmt_map: Mapping[StmtId, ir.IRStmt],
    stop_yield: bool, skip_state: list[bool], resume_exc: AVal | None,
) -> tuple[str, AVal | None, BlockId | None]:
    for sid in stmts:
        st = stmt_map.get(sid)
        if st is None:
            continue
        res = _handle_resume_yield(fr, cgraph, cur, st, skip_state, resume_exc) if skip_state[0] else _exec_single_block_stmt(fr, cgraph, cur, st, stop_yield)
        if res[0] != "cont":
            return res
    return "fallthrough", None, None


def _default_succ(cgraph: cfg.ControlFlowGraph, cur: BlockId) -> BlockId | None:
    succs = (*cgraph.succs(cur, cfg.EdgeChannel.NORMAL), *cgraph.succs(cur, cfg.EdgeChannel.LOOP_BACK))
    return succs[0].dst if succs else None


def _check_header_gate(fr: ScopeFrame, cgraph: cfg.ControlFlowGraph, stmt_map: Mapping[StmtId, ir.IRStmt], cur: BlockId) -> tuple[bool, BlockId | None]:
    cnt = fr.visit_counts.get(cur, 0) + 1
    fr.visit_counts[cur] = cnt
    blk = cgraph.get_block(cur)
    if blk.is_loop_header and cnt == 1 and not fr.loop_gate(fr.rt, fr.scope, cur, fr.locals_map):
        return False, _skip_unverified_loop(fr, cgraph, stmt_map, cur)
    return (cnt <= 32), cur


def _comprehension_allowed(rt: OverlayRuntime, scope: ir.IRScopeUnit, init_locals: dict[str, AVal], loop_gate: LoopGateFn) -> bool:
    return (not scope.is_comprehension) or loop_gate(rt, scope, BlockId(0), init_locals)


def _deferred_inline_stmt_ids(scope: ir.IRScopeUnit) -> set[StmtId]:
    anchors = [s for s in scope.stmts if isinstance(s, ir.IRCallStmt) and s.func_var in ("$opaque_Lambda", "$opaque_DictComp")]
    out: set[StmtId] = set()
    for anc in anchors:
        for s in scope.stmts:
            if s.span.start_line == anc.span.start_line and s.stmt_id < anc.stmt_id and s.span.start_col >= anc.span.start_col:
                out.add(s.stmt_id)
    return out


def _pick_entry_block(cgraph: cfg.ControlFlowGraph, start_block: BlockId | None) -> BlockId | None:
    return cgraph.entry_block if start_block is None else start_block


def run_scope_cfg(
    rt: OverlayRuntime, scope: ir.IRScopeUnit, init_locals: dict[str, AVal],
    init_mod: Callable[[str], None], loop_gate: LoopGateFn,
    *, stop_at_first_yield: bool = False, resume_after_yield_exc: AVal | None = None, start_block: BlockId | None = None, free_cells: Mapping[str, int] | None = None,
) -> tuple[AVal, list[AVal], AVal | None]:
    """Execute `scope` over its CFG with branch pruning, typed exception routing, and loop gating."""
    if not _comprehension_allowed(rt, scope, init_locals, loop_gate):
        return AVal.top(), [], None
    cgraph = rt.symbols.get_cfg(scope.scope_id)
    defer = _deferred_inline_stmt_ids(scope)
    stmt_map = {s.stmt_id: s for s in scope.stmts if s.stmt_id not in defer}
    fr = _make_frame(rt, scope, init_locals, init_mod, loop_gate, free_cells)
    cur = _pick_entry_block(cgraph, start_block)
    skip_state = [resume_after_yield_exc is not None]
    exits = {cgraph.normal_exit_block, cgraph.uncaught_exc_exit_block}
    while cur not in (None, *exits) and rt.steps <= rt.max_steps:
        assert cur is not None
        ok, nxt_cur = _check_header_gate(fr, cgraph, stmt_map, cur)
        if not ok:
            if nxt_cur == cur:
                break
            cur = nxt_cur
            continue
        kind, payload, dst = _step_block_stmts(
            fr, cgraph, cur, cgraph.get_block(cur).stmts, stmt_map, stop_at_first_yield, skip_state, resume_after_yield_exc,
        )
        if kind == "ret":
            return payload or AVal.const(None), fr.yields, None
        if kind == "uncaught":
            return AVal.bottom(), fr.yields, payload
        cur = dst if kind == "jump" else _default_succ(cgraph, cur)
    return AVal.const(None), fr.yields, fr.active_exc
