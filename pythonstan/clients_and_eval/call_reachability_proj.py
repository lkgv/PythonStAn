"""CFG block reachability, closed-entry scope pruning, operator dunders, and TCB arity/guard filters."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from pythonstan.graph import cfg_model as cfg
from pythonstan.graph.cfg_model import BlockId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.protocols import RawCallEdgeDTO

if TYPE_CHECKING:
    from pythonstan.clients_and_eval.call_graph_client import _Calls

_BINOP_DUNDERS: Final = MappingProxyType({
    ops.BinOpKind.ADD: ("__add__", "__radd__"),
    ops.BinOpKind.BIT_OR: ("__or__", "__ror__"),
    ops.BinOpKind.TRUEDIV: ("__truediv__", "__rtruediv__"),
})
_GEN_CONSUMERS: Final = frozenset({
    "next", "anext", "list", "tuple", "set", "sum", "sorted", "min", "max", "dict", "enumerate", "zip",
})

def _dot(name: str) -> str:
    return name.replace(":", ".").removesuffix(".<module>")

def _cls_of(atom: ids.AtomDescriptor) -> str | None:
    return (atom.class_qualname or atom.qualname) if atom.kind is ids.AtomKind.CLASS else atom.class_qualname

def _query_bool(calls: _Calls, qid: StmtId | None) -> bool | None:
    rq = calls.output.refined_queries.get(qid) if qid is not None else None
    if rq is None or not rq.is_closed_exact() or len(rq.v_exact) != 1:
        return None
    aid = next(iter(rq.v_exact))
    return True if aid == int(ids.TRUE_ATOM_ID) else (False if aid == int(ids.FALSE_ATOM_ID) else None)

def _const_bool_polarity(
    calls: _Calls, scope: ir.IRScopeUnit, smap: dict[StmtId, ir.IRStmt], jump: ir.IRJumpCond, s2: bool,
) -> bool | None:
    wid = calls.single_local_writers.get((scope.scope_id, jump.cond_var))
    wstmt = smap.get(wid) if wid is not None else None
    if isinstance(wstmt, ir.IRAssignConst) and isinstance(wstmt.lit_val, bool):
        return wstmt.lit_val
    if not s2:
        return None
    res = _query_bool(calls, jump.stmt_id)
    return res if res is not None else _query_bool(calls, wid)

def _allowed_jump_targets(
    calls: _Calls, scope: ir.IRScopeUnit, smap: dict[StmtId, ir.IRStmt], blk: cfg.BasicBlock, s2: bool,
) -> set[BlockId] | None:
    last = smap.get(blk.stmts[-1]) if blk.stmts else None
    if not isinstance(last, ir.IRJumpCond):
        return None
    pol = _const_bool_polarity(calls, scope, smap, last, s2)
    return None if pol is None else {last.true_target if pol else last.false_target}

def _scan_block_live(blk: cfg.BasicBlock, smap: dict[StmtId, ir.IRStmt], live: set[StmtId]) -> bool:
    for sid in blk.stmts:
        live.add(sid)
        if isinstance(smap.get(sid), (ir.IRRaiseStmt, ir.IRReturnStmt)):
            return True
    return False

def _raised_exc_classes(calls: _Calls, scope: ir.IRScopeUnit, blk: cfg.BasicBlock, smap: dict[StmtId, ir.IRStmt]) -> set[str] | None:
    for sid in blk.stmts:
        st = smap.get(sid)
        if isinstance(st, ir.IRRaiseStmt) and st.exc_var is not None and not calls.is_open(scope, st.exc_var):
            cands = calls.candidates(scope, st.exc_var)
            clss = {_dot(cn) for a, t in cands if t == "Exact" and (cn := _cls_of(a)) is not None}
            return clss if (cands and len(clss) == len(cands)) else None
    return None

def _exc_edge_matches(calls: _Calls, edge: cfg.CFGEdge, raised: set[str] | None) -> bool:
    if raised is None or not edge.caught_exc_names:
        return True
    caught = {_dot(n) for n in edge.caught_exc_names}
    return any(not ({_dot(c) for c in calls.lineage(rc)} & caught).isdisjoint(caught) for rc in raised)

def _edge_allowed(calls: _Calls, edge: cfg.CFGEdge, halted: bool, allowed: set[BlockId] | None, raised: set[str] | None) -> bool:
    if halted:
        return edge.channel is cfg.EdgeChannel.EXCEPTION and _exc_edge_matches(calls, edge, raised)
    if allowed is not None and edge.channel in (cfg.EdgeChannel.NORMAL, cfg.EdgeChannel.LOOP_BACK):
        return edge.dst in allowed
    return True

def reachable_scope_stmt_ids(calls: _Calls, scope: ir.IRScopeUnit, s2: bool) -> frozenset[StmtId]:
    """Return StmtIds in CFG blocks reachable from `entry_block` after dead-branch and post-raise pruning."""
    cgraph = calls.output.sym_index.get_cfg(scope.scope_id)
    smap = {s.stmt_id: s for s in scope.stmts}
    seen_blocks, live_stmts = set[BlockId](), set[StmtId]()
    queue = [cgraph.entry_block]
    while queue:
        bid = queue.pop()
        if bid in seen_blocks:
            continue
        seen_blocks.add(bid)
        blk = cgraph.get_block(bid)
        halted = _scan_block_live(blk, smap, live_stmts)
        allowed = _allowed_jump_targets(calls, scope, smap, blk, s2)
        raised = _raised_exc_classes(calls, scope, blk, smap) if (s2 and halted) else None
        for edge in cgraph.succs(bid):
            if _edge_allowed(calls, edge, halted, allowed, raised) and edge.dst not in seen_blocks:
                queue.append(edge.dst)
    return frozenset(live_stmts)

def _edge_isinstance_cls(calls: _Calls, scope: ir.IRScopeUnit, edge: cfg.CFGEdge, subj_var: str) -> list[str]:
    gs = edge.guard_spec
    if gs is None or gs.pred_kind is not cfg.GuardPredKind.ISINSTANCE or not gs.polarity:
        return []
    if gs.subject_var != subj_var or gs.rhs_var is None:
        return []
    out: list[str] = []
    for atom, _ in calls.candidates(scope, gs.rhs_var):
        cn = _cls_of(atom)
        if atom.kind is ids.AtomKind.CLASS and cn is not None:
            out.append(_dot(cn))
    return out

def _dominating_isinstance_classes(calls: _Calls, scope: ir.IRScopeUnit, site: StmtId, subj_var: str) -> set[str]:
    cgraph = calls.output.sym_index.get_cfg(scope.scope_id)
    out: set[str] = set()
    for blk in cgraph.blocks:
        if site in blk.stmts:
            for edge in cgraph.preds(blk.block_id):
                out.update(_edge_isinstance_cls(calls, scope, edge, subj_var))
    return out

def _passes_isinstance_guard(calls: _Calls, allowed_bases: set[str], callee: str) -> bool:
    if not allowed_bases:
        return True
    owner = _dot(callee).rpartition(".")[0]
    if owner not in calls.names:
        return True
    return not {_dot(c) for c in calls.lineage(owner)}.isdisjoint(allowed_bases)

def filter_heuristic_site_edges(
    calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRCallStmt, load: ir.IRLoadAttr | None,
    pep570_ok_fn: Callable[[_Calls, ir.IRScopeUnit, ir.IRCallStmt, ir.IRLoadAttr | None, str, bool], bool],
    site_edges: set[RawCallEdgeDTO],
) -> set[RawCallEdgeDTO]:
    """Enforce TCB PEP-570 callsite arity and dominating `isinstance` guards on `HeuristicSeed` edges."""
    if not any(e.provenance == "HeuristicSeed" for e in site_edges):
        return site_edges
    guards = _dominating_isinstance_classes(calls, scope, stmt.stmt_id, load.base_var) if load is not None else set()
    kept: set[RawCallEdgeDTO] = set()
    for e in site_edges:
        if e.provenance != "HeuristicSeed":
            kept.add(e)
        elif pep570_ok_fn(calls, scope, stmt, load, e.callee_qualname, False) and _passes_isinstance_guard(calls, guards, e.callee_qualname):
            kept.add(e)
    return kept

def _method_returns_not_implemented(calls: _Calls, method_qual: str) -> bool:
    sc = calls.names.get(_dot(method_qual))
    if sc is None:
        return True
    consts = {s.target for s in sc.stmts if isinstance(s, ir.IRCopyVar) and s.source == "NotImplemented"}
    return any(isinstance(s, ir.IRReturnStmt) and s.value_var in consts for s in sc.stmts)

def _binop_pair_targets(calls: _Calls, l_cls: str, r_cls: str, lop: str, rop: str) -> list[str]:
    l_m = calls.method(l_cls, lop) if _dot(l_cls) in calls.names else None
    r_m = calls.method(r_cls, rop) if _dot(r_cls) in calls.names else None
    if l_cls != r_cls and r_m is not None and _dot(l_cls) in {_dot(c) for c in calls.lineage(r_cls)}:
        return [r_m]
    if l_m is None:
        return [r_m] if r_m is not None else []
    if r_m is not None and _method_returns_not_implemented(calls, l_m):
        return [l_m, r_m]
    return [l_m]

def _membership_edges(
    calls: _Calls, line: int, caller: tuple[str, str], rcands: Sequence[tuple[ids.AtomDescriptor, str]],
) -> list[RawCallEdgeDTO]:
    out: list[RawCallEdgeDTO] = []
    for ra, tag in rcands:
        cn = _cls_of(ra)
        if ra.kind is ids.AtomKind.INSTANCE and cn and _dot(cn) in calls.names:
            tgt = calls.method(cn, "__contains__") or calls.method(cn, "__iter__")
            if tgt is not None:
                out.append(RawCallEdgeDTO(*caller, line, tgt, tag))  # type: ignore[arg-type]
    return out

def _project_binop_dunders(
    calls: _Calls, scope: ir.IRScopeUnit, stmt: ops.IRBinOp | ops.IRAugAssign,
    caller: tuple[str, str], narrowed_fn: Callable[..., Sequence[tuple[ids.AtomDescriptor, str]]],
) -> list[RawCallEdgeDTO]:
    lv = stmt.left_var if isinstance(stmt, ops.IRBinOp) else stmt.base_var
    rv = stmt.right_var if isinstance(stmt, ops.IRBinOp) else stmt.rhs_var
    rcands = narrowed_fn(calls, scope, stmt, rv)
    if stmt.op in (ops.BinOpKind.IN, ops.BinOpKind.NOT_IN):
        return _membership_edges(calls, stmt.span.start_line, caller, rcands)
    pair = _BINOP_DUNDERS.get(stmt.op)
    if pair is None:
        return []
    return _arith_binop_edges(calls, stmt.span.start_line, caller, narrowed_fn(calls, scope, stmt, lv), rcands, pair)

def _arith_binop_edges(
    calls: _Calls, line: int, caller: tuple[str, str],
    lcands: Sequence[tuple[ids.AtomDescriptor, str]], rcands: Sequence[tuple[ids.AtomDescriptor, str]],
    pair: tuple[str, str],
) -> list[RawCallEdgeDTO]:
    out: list[RawCallEdgeDTO] = []
    for la, ltag in lcands:
        for ra, rtag in rcands:
            if la.kind is not ids.AtomKind.INSTANCE and ra.kind is not ids.AtomKind.INSTANCE:
                continue
            tag = "Exact" if (ltag == "Exact" and rtag == "Exact") else "HeuristicSeed"
            for tgt in _binop_pair_targets(calls, _cls_of(la) or "", _cls_of(ra) or "", pair[0], pair[1]):
                out.append(RawCallEdgeDTO(*caller, line, tgt, tag))  # type: ignore[arg-type]
    return out

def _truth_or_missing_edges(
    calls: _Calls, line: int, caller: tuple[str, str], cands: Sequence[tuple[ids.AtomDescriptor, str]], is_truth: bool,
) -> list[RawCallEdgeDTO]:
    out: list[RawCallEdgeDTO] = []
    for a, tag in cands:
        cn = _cls_of(a)
        if a.kind is not ids.AtomKind.INSTANCE or not cn or _dot(cn) not in calls.names:
            continue
        if is_truth:
            tgt = calls.method(cn, "__bool__") or calls.method(cn, "__len__")
        else:
            tgt = calls.method(cn, "__missing__") if calls.method(cn, "__getitem__") is None else None
        if tgt is not None:
            out.append(RawCallEdgeDTO(*caller, line, tgt, tag))  # type: ignore[arg-type]
    return out

def _overlay_stmt_edges(calls: _Calls, stmt: ir.IRStmt, caller: tuple[str, str]) -> list[RawCallEdgeDTO]:
    val = calls.output.call_target_refinements.get(stmt.stmt_id)
    if val is None or not val.v_exact or not val.is_closed_exact():
        return []
    out: list[RawCallEdgeDTO] = []
    for aid in val.v_exact:
        desc = calls.output.intern.get_atom(ids.AtomId(aid))
        if desc.kind in (ids.AtomKind.FUNCTION, ids.AtomKind.BOUND_METHOD) and not desc.qualname.startswith("$opaque_"):
            out.append(RawCallEdgeDTO(*caller, stmt.span.start_line, calls.canonical_target(desc.qualname), "Exact"))
    return out

def _methodcaller_attr_name(scope: ir.IRScopeUnit, fvar: str) -> str | None:
    consts = {s.target: s.lit_val for s in scope.stmts if isinstance(s, ir.IRAssignConst) and isinstance(s.lit_val, str)}
    for s in scope.stmts:
        if isinstance(s, ir.IRCallStmt) and s.target == fvar and s.func_var.rsplit(".", 1)[-1] == "methodcaller" and s.pos_args:
            return consts.get(s.pos_args[0][0])
    return None

def _project_methodcaller_call(
    calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRCallStmt,
    caller: tuple[str, str], narrowed_fn: Callable[..., Sequence[tuple[ids.AtomDescriptor, str]]],
) -> list[RawCallEdgeDTO]:
    mname = _methodcaller_attr_name(scope, stmt.func_var)
    if mname is None or len(stmt.pos_args) != 1 or stmt.pos_args[0][1]:
        return []
    raw: set[RawCallEdgeDTO] = set()
    for a, tag in narrowed_fn(calls, scope, stmt, stmt.pos_args[0][0]):
        cn = _cls_of(a)
        if a.kind in (ids.AtomKind.INSTANCE, ids.AtomKind.CLASS) and cn and _dot(cn) in calls.names:
            tgt = calls.method(cn, mname)
            if tgt is not None:
                raw.add(RawCallEdgeDTO(*caller, stmt.span.start_line, tgt, tag))  # type: ignore[arg-type]
    guards = _dominating_isinstance_classes(calls, scope, stmt.stmt_id, stmt.pos_args[0][0])
    return [e for e in raw if e.provenance != "HeuristicSeed" or _passes_isinstance_guard(calls, guards, e.callee_qualname)]

def project_stage2_implicit_ops(
    calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRStmt,
    caller: tuple[str, str], narrowed_fn: Callable[..., Sequence[tuple[ids.AtomDescriptor, str]]],
) -> Iterable[RawCallEdgeDTO]:
    """Project Stage-2 implicit operator magic methods (`+`, `|`, `/`, `in`, `bool`, `__missing__`)."""
    ov_edges = _overlay_stmt_edges(calls, stmt, caller)
    if ov_edges:
        return ov_edges
    if isinstance(stmt, (ops.IRBinOp, ops.IRAugAssign)):
        return _project_binop_dunders(calls, scope, stmt, caller, narrowed_fn)
    if isinstance(stmt, ops.IRUnaryOp) and stmt.op in (ops.UnaryOpKind.TRUTH, ops.UnaryOpKind.NOT):
        return _truth_or_missing_edges(calls, stmt.span.start_line, caller, narrowed_fn(calls, scope, stmt, stmt.operand_var), True)
    if isinstance(stmt, ir.IRJumpCond):
        return _truth_or_missing_edges(calls, stmt.span.start_line, caller, narrowed_fn(calls, scope, stmt, stmt.cond_var), True)
    if isinstance(stmt, ir.IRLoadSubscr):
        return _truth_or_missing_edges(calls, stmt.span.start_line, caller, narrowed_fn(calls, scope, stmt, stmt.base_var), False)
    if isinstance(stmt, ir.IRCallStmt):
        return _project_methodcaller_call(calls, scope, stmt, caller, narrowed_fn)
    return ()

def _cand_is_foreign_inst(calls: _Calls, cls_qual: str, atom: ids.AtomDescriptor) -> bool:
    rcn = _cls_of(atom)
    if atom.kind is not ids.AtomKind.INSTANCE or rcn is None:
        return False
    return _dot(cls_qual) not in {_dot(c) for c in calls.lineage(rcn)}

def _class_new_returns_foreign(calls: _Calls, cls_qual: str) -> bool:
    new_m = calls.method(cls_qual, "__new__")
    new_sc = calls.names.get(_dot(new_m)) if new_m is not None else None
    if new_sc is None:
        return False
    rets = [s.value_var for s in new_sc.stmts if isinstance(s, ir.IRReturnStmt) and s.value_var is not None]
    if not rets:
        return False
    for rvar in rets:
        cands = calls.candidates(new_sc, rvar)
        if not cands or not all(_cand_is_foreign_inst(calls, cls_qual, a) for a, _ in cands):
            return False
    return True

def _init_definitely_sets_attr(calls: _Calls, cls_qual: str, attr: str) -> bool:
    init_m = calls.method(cls_qual, "__init__")
    init_sc = calls.names.get(_dot(init_m)) if init_m is not None else None
    if init_sc is None or any(isinstance(s, ir.IRJumpCond) for s in init_sc.stmts):
        return False
    return any(isinstance(s, ir.IRStoreAttr) and s.base_var == "self" and s.attr_name == attr for s in init_sc.stmts)

def _is_nondata_get(calls: _Calls, callee: str) -> bool:
    if not callee.endswith(".__get__"):
        return False
    owner = _dot(callee).rpartition(".")[0]
    return calls.method(owner, "__set__") is None and calls.method(owner, "__delete__") is None

def _drop_foreign_new_inits(
    calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRCallStmt,
    raw: list[RawCallEdgeDTO], narrowed_fn: Callable[..., Sequence[tuple[ids.AtomDescriptor, str]]],
) -> list[RawCallEdgeDTO]:
    drop: set[str] = set()
    for a, _ in narrowed_fn(calls, scope, stmt, stmt.func_var):
        cn = _cls_of(a)
        if a.kind is ids.AtomKind.CLASS and cn and _class_new_returns_foreign(calls, cn):
            im = calls.method(cn, "__init__")
            if im is not None:
                drop.add(im)
    return [e for e in raw if e.callee_qualname not in drop]

def filter_protocol_dunder_anomalies(
    calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRStmt,
    edges: Iterable[RawCallEdgeDTO], narrowed_fn: Callable[..., Sequence[tuple[ids.AtomDescriptor, str]]],
) -> list[RawCallEdgeDTO]:
    """Suppress `__init__` on foreign-returning `__new__` and shadowed non-data descriptor `__get__`."""
    raw = list(edges)
    if isinstance(stmt, ir.IRCallStmt):
        return _drop_foreign_new_inits(calls, scope, stmt, raw, narrowed_fn)
    if not isinstance(stmt, ir.IRLoadAttr):
        return raw
    recvs = narrowed_fn(calls, scope, stmt, stmt.base_var)
    if not recvs or not all(a.kind is ids.AtomKind.INSTANCE and _init_definitely_sets_attr(calls, _cls_of(a) or "", stmt.attr_name) for a, _ in recvs):
        return raw
    return [e for e in raw if not _is_nondata_get(calls, e.callee_qualname)]

def _stmt_consumes_gen(st: ir.IRStmt) -> bool:
    if isinstance(st, ops.IRWithEnter):
        return True
    if isinstance(st, ops.IRUnaryOp):
        return st.op is ops.UnaryOpKind.ITER_INIT
    if isinstance(st, ir.IRYieldStmt):
        return st.is_yield_from
    if isinstance(st, ops.IRYieldFromStmt):
        return not st.is_await
    if isinstance(st, ir.IRLoadAttr):
        return st.attr_name == "send"
    return isinstance(st, ir.IRCallStmt) and st.func_var.rsplit(".", 1)[-1] in _GEN_CONSUMERS

def _any_reachable_gen_consumer(calls: _Calls, reachable_scopes: set[str]) -> bool:
    for sname in reachable_scopes:
        sc = calls.names.get(sname)
        if sc is not None and any(_stmt_consumes_gen(st) for st in sc.stmts):
            return True
    return False

def _is_plain_lazy_gen(calls: _Calls, sc: ir.IRScopeUnit) -> bool:
    if sc.is_comprehension or sc.parent_scope_id is None:
        return False
    par = calls.by_id.get(sc.parent_scope_id)
    fdef = next((s for s in (par.stmts if par else ()) if isinstance(s, ir.IRFuncDef) and s.child_scope_id == sc.scope_id), None)
    if fdef is None or fdef.decorator_vars:
        return False
    return fdef.is_generator or any(isinstance(s, ir.IRYieldStmt) for s in sc.stmts)

def _unconsumed_generators(calls: _Calls, reachable_scopes: set[str]) -> set[str]:
    if _any_reachable_gen_consumer(calls, reachable_scopes):
        return set()
    return {_dot(sc.qualname) for sc in calls.scopes if _is_plain_lazy_gen(calls, sc)}

def _expand_reach_step(calls: _Calls, edge_set: frozenset[RawCallEdgeDTO], reach: set[str]) -> bool:
    added = False
    for e in edge_set:
        c_caller, c_callee = _dot(e.caller_scope), _dot(e.callee_qualname)
        if c_caller in reach and c_callee not in reach:
            reach.add(c_callee)
            added = True
            _add_class_hooks(calls, c_callee, reach)
    for sc in calls.scopes:
        p = calls.by_id.get(sc.parent_scope_id) if sc.parent_scope_id is not None else None
        q = _dot(sc.qualname)
        if p is not None and _dot(p.qualname) in reach and q not in reach and (sc.is_comprehension or "<lambda>" in q or "<genexpr>" in q):
            reach.add(q)
            added = True
    return added

def _add_class_hooks(calls: _Calls, cls_name: str, reach: set[str]) -> None:
    csc = calls.names.get(cls_name)
    if csc is None or csc.kind is not ir.ScopeKind.CLASS:
        return
    for h in ("__new__", "__init__"):
        hm = calls.method(cls_name, h)
        if hm is not None:
            reach.add(_dot(hm))

def explicit_main_exports(main_sc: ir.IRScopeUnit | None) -> tuple[str, ...]:
    """Extract explicit `__all__ = [...]` string exports from `main` module IR."""
    if main_sc is None:
        return ()
    if main_sc.exported_all:
        return main_sc.exported_all
    consts = {s.target: s.lit_val for s in main_sc.stmts if isinstance(s, ir.IRAssignConst) and isinstance(s.lit_val, str)}
    for st in main_sc.stmts:
        if isinstance(st, ir.IRAllocObj) and st.target == "__all__":
            return tuple(consts[v] for v in st.elem_vars if v in consts)
    return ()

def _overlay_refined_scopes(calls: _Calls) -> set[str]:
    ov = {s for s, v in calls.output.call_target_refinements.items() if not v.v_exact.is_empty() and v.is_closed_exact()}
    out: set[str] = set()
    for sc in calls.scopes:
        for st in sc.stmts:
            if st.stmt_id in ov:
                out.add(_dot(sc.qualname))
    return out

def prune_closed_entry_edges(calls: _Calls, s2: bool, edges: Iterable[RawCallEdgeDTO]) -> frozenset[RawCallEdgeDTO]:
    """Filter unreachable scopes and unconsumed lazy generator bodies when `main.__all__` is explicit."""
    edge_set = frozenset(edges)
    exports = explicit_main_exports(calls.names.get("main")) if s2 else ()
    if not exports:
        return edge_set
    reach = {_dot(sc.qualname) for sc in calls.scopes if sc.kind in (ir.ScopeKind.MODULE, ir.ScopeKind.CLASS)}
    reach.update(f"main.{exp}" for exp in exports)
    reach.update(_overlay_refined_scopes(calls))
    while _expand_reach_step(calls, edge_set, reach):
        pass
    live_scopes = reach - _unconsumed_generators(calls, reach)
    return frozenset(e for e in edge_set if _dot(e.caller_scope) in live_scopes)
