"""Sound Exact-First slot, return-fallthrough, dominating-guard, and call-return type projection."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from types import MappingProxyType
from typing import Final

from pythonstan.graph.cfg_model import (
    BlockId, CFGEdge, ControlFlowGraph, EdgeChannel, EdgeGuardSpec, GuardPredKind, ScopeId, StmtId,
)
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.intern_table import (
    FALSE_ATOM_ID, INT_TOP_ID, NONE_ATOM_ID, STR_TOP_ID, TRUE_ATOM_ID,
    AtomDescriptor, AtomId, AtomKind, SlotDescriptor, SlotId, SlotKind,
)
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.orchestrator import SessionOutput

_CALLABLE_OR_CLS: Final = frozenset(
    (AtomKind.FUNCTION, AtomKind.BOUND_METHOD, AtomKind.BUILTIN_FUNC, AtomKind.CLASS)
)
_FN_KINDS: Final = frozenset((AtomKind.FUNCTION, AtomKind.BOUND_METHOD))
_INT_ATOMS: Final = frozenset((AtomKind.CONST_INT, AtomKind.INT_TOP, AtomKind.CONST_BOOL))
_STR_ATOMS: Final = frozenset((AtomKind.CONST_STR, AtomKind.STR_TOP))
_BOOL_IDS: Final = frozenset((int(TRUE_ATOM_ID), int(FALSE_ATOM_ID)))
_INT_BINOPS: Final = frozenset((
    ops.BinOpKind.ADD, ops.BinOpKind.SUB, ops.BinOpKind.MUL, ops.BinOpKind.FLOORDIV,
    ops.BinOpKind.MOD, ops.BinOpKind.LSHIFT, ops.BinOpKind.RSHIFT,
    ops.BinOpKind.BIT_OR, ops.BinOpKind.BIT_XOR, ops.BinOpKind.BIT_AND,
))
_CMP_BINOPS: Final = frozenset((
    ops.BinOpKind.EQ, ops.BinOpKind.NE, ops.BinOpKind.LT, ops.BinOpKind.LE,
    ops.BinOpKind.GT, ops.BinOpKind.GE, ops.BinOpKind.IS, ops.BinOpKind.IS_NOT,
    ops.BinOpKind.IN, ops.BinOpKind.NOT_IN,
))
_TRIVIAL: Final = frozenset(("Any", "typing.Any", "builtins.object", "object", "Top"))
_FLOW_CHANS: Final = (EdgeChannel.NORMAL, EdgeChannel.LOOP_BACK)
_BOTTOM: Final = ProductLatticeVal.bottom()
_BOOL_VAL: Final = ProductLatticeVal.from_exact_atom(TRUE_ATOM_ID)
_INT_VAL: Final = ProductLatticeVal.from_exact_atom(INT_TOP_ID)
_STR_VAL: Final = ProductLatticeVal.from_exact_atom(STR_TOP_ID)
_SCALAR_CLS: Final = MappingProxyType({
    AtomKind.CONST_INT: "builtins.int", AtomKind.INT_TOP: "builtins.int",
    AtomKind.CONST_STR: "builtins.str", AtomKind.STR_TOP: "builtins.str",
    AtomKind.CONST_FLOAT: "builtins.float", AtomKind.FLOAT_TOP: "builtins.float",
    AtomKind.CONST_BOOL: "builtins.bool", AtomKind.CONST_BYTES: "builtins.bytes",
    AtomKind.CONST_NONE: "NoneType",
})
_BUILTIN_GUARD_NAMES: Final = MappingProxyType({
    "str": "builtins.str", "bytes": "builtins.bytes", "int": "builtins.int",
    "float": "builtins.float", "bool": "builtins.bool", "dict": "builtins.dict",
    "list": "builtins.list", "tuple": "builtins.tuple", "set": "builtins.set",
})
_LIT_FIXED: Final = MappingProxyType({
    ir.LiteralKind.NONE: ProductLatticeVal.from_exact_atom(NONE_ATOM_ID),
    ir.LiteralKind.INT: _INT_VAL, ir.LiteralKind.STR: _STR_VAL, ir.LiteralKind.BOOL: _BOOL_VAL,
})

def valid_value_query(
    output: SessionOutput, stmt_id: StmtId, coarse: ProductLatticeVal
) -> ProductLatticeVal | None:
    """Filter 0/1 truthiness-only overlay markers on non-boolean producers."""
    rq = output.refined_queries.get(stmt_id)
    if rq is None or not rq.v_exact or not set(rq.v_exact).issubset(_BOOL_IDS):
        return rq
    has_bool = any(output.intern.get_atom(AtomId(a)).kind is AtomKind.CONST_BOOL for a in coarse.all_known_atoms())
    return rq if has_bool else None

def _is_valid_instance_atom(desc: AtomDescriptor, scopes: Mapping[str, ir.IRScopeUnit]) -> bool:
    if desc.alloc_stmt_id != -1 or not desc.class_qualname:
        return True
    sc = scopes.get(desc.class_qualname.replace(":", "."))
    return sc is None or sc.kind is ir.ScopeKind.CLASS

def select_exact_first_atoms(
    output: SessionOutput, value: ProductLatticeVal, atom_type_fn: Callable[[AtomId], str],
    scopes: Mapping[str, ir.IRScopeUnit],
) -> Iterable[int]:
    """Prefer exact atoms, then solver-derived non-seed concrete atoms, over raw heuristic seeds."""
    if value.v_exact:
        return value.v_exact
    valid_h = [a for a in value.v_heur if _is_valid_instance_atom(output.intern.get_atom(AtomId(a)), scopes)]
    if len(valid_h) <= 1:
        return valid_h or value.v_heur
    real, inst = list[int](), list[int]()
    for aid in valid_h:
        desc = output.intern.get_atom(AtomId(aid))
        if desc.kind not in _CALLABLE_OR_CLS and atom_type_fn(AtomId(aid)) not in _TRIVIAL:
            inst.append(aid)
            if desc.alloc_stmt_id != -1:
                real.append(aid)
    return real or inst or valid_h

def retain_yields(scope: ir.IRScopeUnit, returns: Mapping[tuple[StmtId, ...], object]) -> bool:
    return not returns and any(isinstance(s, ir.IRYieldStmt) for s in scope.stmts)
def has_implicit_none_fallthrough(
    graph: ControlFlowGraph, explicit: Mapping[tuple[StmtId, ...], object]
) -> bool:
    """Return True iff normal_exit_block is reachable from entry without crossing an explicit return."""
    queue, seen = [graph.entry_block], {graph.entry_block}
    while queue:
        bid = queue.pop()
        if bid == graph.normal_exit_block:
            return True
        if bid == graph.uncaught_exc_exit_block or graph.get_block(bid).stmts[-1:] in explicit:
            continue
        # Handlers can rejoin normal flow. Yield edges resume at the next statement.
        for edge in graph.succs(bid):
            if edge.dst not in seen:
                seen.add(edge.dst)
                queue.append(edge.dst)
    return False

def should_append_implicit_none(
    graph: ControlFlowGraph, explicit: Mapping[tuple[StmtId, ...], object],
    observed: Sequence[ProductLatticeVal], atom_type_fn: Callable[[AtomId], str],
) -> bool:
    """Suppress dead post-branch None fallthrough only when non-trivial return evidence exists."""
    has_nontrivial = any(
        any(atom_type_fn(AtomId(a)) not in _TRIVIAL for a in v.all_known_atoms()) for v in observed
    )
    if has_nontrivial:
        return has_implicit_none_fallthrough(graph, explicit)
    return any(
        graph.get_block(e.src).stmts[-1:] not in explicit for e in graph.preds(graph.normal_exit_block)
    )

def _index_single_writers(scope: ir.IRScopeUnit) -> tuple[dict[str, ir.IRStmt], set[str]]:
    writers: dict[str, list[ir.IRStmt]] = {}
    none_vars: set[str] = set()
    for st in scope.stmts:
        if isinstance(st, ir.IRAssignConst) and st.lit_kind is ir.LiteralKind.NONE:
            none_vars.add(st.target)
        for w in ir.stmt_write_vars(st):
            writers.setdefault(w, []).append(st)
    return {k: v[0] for k, v in writers.items() if len(v) == 1}, none_vars

def _guard_from_binop(st: ops.IRBinOp, pol: bool, none_vars: set[str]) -> EdgeGuardSpec | None:
    if st.op not in (ops.BinOpKind.IS, ops.BinOpKind.IS_NOT):
        return None
    eff_pol = pol if st.op is ops.BinOpKind.IS else (not pol)
    subj = st.left_var if st.right_var in none_vars else (st.right_var if st.left_var in none_vars else None)
    return None if subj is None else EdgeGuardSpec(st.stmt_id, GuardPredKind.IS_NONE, eff_pol, subj)

def _synthesize_edge_guard(
    edge: CFGEdge, sw: Mapping[str, ir.IRStmt], none_vars: set[str]
) -> EdgeGuardSpec | None:
    if edge.guard_spec is not None or edge.guard_var is None or edge.guard_polarity is None:
        return edge.guard_spec
    var, pol = edge.guard_var, edge.guard_polarity
    while isinstance(st := sw.get(var), ops.IRUnaryOp) and st.op is ops.UnaryOpKind.NOT:
        var, pol = st.operand_var, not pol
    st = sw.get(var)
    if isinstance(st, ir.IRCallStmt) and st.func_var == "isinstance" and len(st.pos_args) == 2:
        (a0, s0), (a1, s1) = st.pos_args
        return None if (s0 or s1) else EdgeGuardSpec(st.stmt_id, GuardPredKind.ISINSTANCE, pol, a0, a1)
    return _guard_from_binop(st, pol, none_vars) if isinstance(st, ops.IRBinOp) else None

def _incoming_guard_sets(
    graph: ControlFlowGraph, bid: BlockId, dom: Mapping[BlockId, frozenset[EdgeGuardSpec]],
    sw: Mapping[str, ir.IRStmt], none_vars: set[str],
) -> list[frozenset[EdgeGuardSpec]]:
    sets: list[frozenset[EdgeGuardSpec]] = []
    for ch in _FLOW_CHANS:
        for edge in graph.preds(bid, ch):
            if edge.src in dom:
                gs = _synthesize_edge_guard(edge, sw, none_vars)
                sets.append(dom[edge.src] | (frozenset((gs,)) if gs is not None else frozenset()))
    return sets

def compute_dominating_guards(
    graph: ControlFlowGraph, scope: ir.IRScopeUnit | None = None
) -> dict[BlockId, frozenset[EdgeGuardSpec]]:
    """Compute dataflow must-hold EdgeGuardSpecs on every block reachable via flow edges."""
    sw, none_vars = _index_single_writers(scope) if scope is not None else ({}, set())
    dom: dict[BlockId, frozenset[EdgeGuardSpec]] = {graph.entry_block: frozenset()}
    changed = True
    while changed:
        changed = False
        for blk in graph.blocks:
            if blk.block_id != graph.entry_block and (
                inc := _incoming_guard_sets(graph, blk.block_id, dom, sw, none_vars)
            ):
                meet = frozenset.intersection(*inc)
                if dom.get(blk.block_id) != meet:
                    dom[blk.block_id], changed = meet, True
    return dom

def _tuple_class_atoms(output: SessionOutput, tup_aid: AtomId) -> list[str]:
    out: list[str] = []
    for idx in range(output.intern.slot_count()):
        d = output.intern.get_slot(SlotId(idx))
        if d.kind in (SlotKind.FIELD_ANY, SlotKind.TUPLE_IDX) and AtomId(d.owner_id) == tup_aid:
            val = output.pt_solver.get_slot_val(SlotId(idx))
            if not val.is_closed_exact():
                return []
            for a in val.v_exact:
                ad = output.intern.get_atom(AtomId(a))
                if ad.kind is not AtomKind.CLASS:
                    return []
                out.append(ad.qualname.replace(":", "."))
    return out

def _resolve_guard_classes(
    output: SessionOutput, values: Mapping[str, ProductLatticeVal], rhs_var: str | None
) -> frozenset[str]:
    if not rhs_var:
        return frozenset()
    rhs_val = values.get(rhs_var, _BOTTOM)
    if not (rhs_val.v_exact and rhs_val.is_closed_exact()):
        b = _BUILTIN_GUARD_NAMES.get(rhs_var)
        return frozenset((b,)) if b is not None else frozenset()
    out: set[str] = set()
    for aid in rhs_val.v_exact:
        desc = output.intern.get_atom(AtomId(aid))
        if desc.kind is AtomKind.CLASS:
            out.add(desc.qualname.replace(":", "."))
        elif desc.class_qualname == "builtins.tuple" and (els := _tuple_class_atoms(output, AtomId(aid))):
            out.update(els)
        else:
            return frozenset()
    return frozenset(out)

def _atom_matches_classes(
    desc: AtomDescriptor, targets: frozenset[str], mro_fn: Callable[[str], Sequence[str] | None]
) -> bool:
    cls_name = _SCALAR_CLS.get(desc.kind) or (desc.class_qualname or "").replace(":", ".")
    if not cls_name or cls_name in targets:
        return True
    if "builtins.int" in targets and cls_name == "builtins.bool":
        return True
    if cls_name.startswith("builtins.") or cls_name == "NoneType":
        return False
    mro = mro_fn(cls_name)
    return True if mro is None else not targets.isdisjoint(mro)

def _filter_val_atoms(
    output: SessionOutput, val: ProductLatticeVal, pred: Callable[[AtomDescriptor], bool]
) -> ProductLatticeVal:
    ex = bitset_from_ints(a for a in val.v_exact if pred(output.intern.get_atom(AtomId(a))))
    hr = bitset_from_ints(a for a in val.v_heur if pred(output.intern.get_atom(AtomId(a))))
    return ProductLatticeVal(ex, hr, val.omega_open) if (ex or hr or val.omega_open) else val

def _apply_one_guard(
    output: SessionOutput, val: ProductLatticeVal, guard: EdgeGuardSpec,
    values: Mapping[str, ProductLatticeVal], mro_fn: Callable[[str], Sequence[str] | None],
) -> ProductLatticeVal:
    is_non_none = (guard.pred_kind is GuardPredKind.IS_NOT_NONE and guard.polarity) or (
        guard.pred_kind is GuardPredKind.IS_NONE and not guard.polarity
    )
    if is_non_none:
        return _filter_val_atoms(output, val, lambda d: d.kind is not AtomKind.CONST_NONE)
    if guard.pred_kind is GuardPredKind.ISINSTANCE and guard.polarity:
        targets = _resolve_guard_classes(output, values, guard.rhs_var)
        if targets:
            return _filter_val_atoms(output, val, lambda d: _atom_matches_classes(d, targets, mro_fn))
    return val

def narrow_by_dominating_guards(
    output: SessionOutput, var_name: str, val: ProductLatticeVal, guards: Iterable[EdgeGuardSpec],
    values: Mapping[str, ProductLatticeVal], mro_fn: Callable[[str], Sequence[str] | None],
) -> ProductLatticeVal:
    """Soundly filter impossible atoms from `val` using dominating positive CFG type/None guards."""
    cur = val
    for g in guards:
        if g.subject_var == var_name:
            cur = _apply_one_guard(output, cur, g, values, mro_fn)
    return cur

def _call_anchor_val(output: SessionOutput, stmt_id: StmtId) -> ProductLatticeVal:
    ref = output.call_target_refinements.get(stmt_id)
    if ref is not None and ref.v_exact and ref.is_closed_exact():
        return ref
    ct_slot = output.intern._slot_map.get(SlotDescriptor(SlotKind.CALL_TARGET_ANCHOR, int(stmt_id), ""))
    return output.pt_solver.get_slot_val(ct_slot) if ct_slot is not None else _BOTTOM

def _exact_call_return(
    output: SessionOutput, stmt: ir.IRCallStmt, scopes: Mapping[str, ir.IRScopeUnit],
    rets: Mapping[ScopeId, ProductLatticeVal],
) -> ProductLatticeVal | None:
    cval = _call_anchor_val(output, stmt.stmt_id)
    if not cval.v_exact or cval.v_heur or len(cval.v_exact) > 8:
        return None
    ex, hr, om = _BOTTOM.v_exact, _BOTTOM.v_heur, cval.omega_open
    for aid in cval.v_exact:
        desc = output.intern.get_atom(AtomId(aid))
        sc = scopes.get(desc.qualname.replace(":", ".")) if desc.kind in _FN_KINDS else None
        rv = rets.get(sc.scope_id) if sc is not None else None
        if rv is None or not rv.v_exact:
            return None
        ex, hr, om = ex.union(rv.v_exact), hr.union(rv.v_heur), om.union(rv.omega_open)
    return ProductLatticeVal(ex, hr, om)

def _target_fn_seeds(
    output: SessionOutput, target: str | None, values: Mapping[str, ProductLatticeVal]
) -> list[AtomDescriptor]:
    if not target:
        return []
    out: list[AtomDescriptor] = []
    for a in values.get(target, _BOTTOM).v_heur:
        desc = output.intern.get_atom(AtomId(a))
        if desc.kind in _FN_KINDS:
            out.append(desc)
    return out

def _heur_callee_scopes(
    output: SessionOutput, scope: ir.IRScopeUnit, stmt: ir.IRCallStmt,
    values: Mapping[str, ProductLatticeVal], scopes: Mapping[str, ir.IRScopeUnit],
) -> list[ir.IRScopeUnit]:
    fatoms = [output.intern.get_atom(AtomId(a)) for a in values.get(stmt.func_var, _BOTTOM).all_known_atoms()]
    if any(d.kind is AtomKind.CLASS for d in fatoms):
        return []
    cands = [d for d in fatoms if d.kind in _FN_KINDS] or _target_fn_seeds(output, stmt.target, values)
    out: list[ir.IRScopeUnit] = []
    for d in cands:
        sc = scopes.get(d.qualname.replace(":", "."))
        if sc is not None and sc.scope_id != scope.scope_id:
            out.append(sc)
    return out

def _heuristic_call_return(
    output: SessionOutput, scope: ir.IRScopeUnit, stmt: ir.IRCallStmt,
    values: Mapping[str, ProductLatticeVal], scopes: Mapping[str, ir.IRScopeUnit],
    rets: Mapping[ScopeId, ProductLatticeVal],
) -> ProductLatticeVal | None:
    if not stmt.target:
        return None
    orig = values.get(stmt.target, _BOTTOM)
    if orig.v_exact or not orig.omega_open:
        return None
    hr = _BOTTOM.v_heur
    for sc in _heur_callee_scopes(output, scope, stmt, values, scopes):
        if (rv := rets.get(sc.scope_id)) is not None:
            atoms = [
                a for a in rv.all_known_atoms()
                if a in rv.v_exact or output.intern.get_atom(AtomId(a)).kind not in _CALLABLE_OR_CLS
            ]
            hr = hr.union(bitset_from_ints(atoms))
    return ProductLatticeVal(_BOTTOM.v_exact, hr, orig.omega_open) if hr else None

def _all_atoms_in(output: SessionOutput, aids: Iterable[int], allowed: frozenset[AtomKind]) -> bool:
    seq = tuple(aids)
    return bool(seq) and all(output.intern.get_atom(AtomId(a)).kind in allowed for a in seq)

def _closed_kind_pair(
    output: SessionOutput, lv: ProductLatticeVal, rv: ProductLatticeVal, allowed: frozenset[AtomKind]
) -> bool:
    return (
        lv.is_closed_exact() and rv.is_closed_exact()
        and _all_atoms_in(output, lv.v_exact, allowed) and _all_atoms_in(output, rv.v_exact, allowed)
    )

def _binop_refinement(
    output: SessionOutput, stmt: ops.IRBinOp, values: Mapping[str, ProductLatticeVal]
) -> ProductLatticeVal | None:
    if stmt.op in _CMP_BINOPS:
        return _BOOL_VAL
    lv, rv = values.get(stmt.left_var, _BOTTOM), values.get(stmt.right_var, _BOTTOM)
    if stmt.op is ops.BinOpKind.ADD and _closed_kind_pair(output, lv, rv, _STR_ATOMS):
        return _STR_VAL
    if stmt.op not in _INT_BINOPS:
        return None
    if _closed_kind_pair(output, lv, rv, _INT_ATOMS):
        return _INT_VAL
    om = lv.omega_open.union(rv.omega_open)
    lk, rk = tuple(lv.all_known_atoms()), tuple(rv.all_known_atoms())
    one_int = (_all_atoms_in(output, lk, _INT_ATOMS) and not rk) or (_all_atoms_in(output, rk, _INT_ATOMS) and not lk)
    return ProductLatticeVal(_BOTTOM.v_exact, bitset_from_ints((int(INT_TOP_ID),)), om) if (om and one_int) else None

def _copy_refinement(
    output: SessionOutput, scope: ir.IRScopeUnit, stmt: ir.IRCopyVar, shared: set[str],
    writers: Mapping[str, Sequence[ir.IRStmt]], values: Mapping[str, ProductLatticeVal],
    scopes: Mapping[str, ir.IRScopeUnit], rets: Mapping[ScopeId, ProductLatticeVal],
    guards: Iterable[EdgeGuardSpec], mro_fn: Callable[[str], Sequence[str] | None],
) -> ProductLatticeVal | None:
    if stmt.may_read_unbound:
        return None
    sw = writers.get(stmt.source, ()) if (stmt.source in scope.local_vars and stmt.source not in shared) else ()
    base = (
        resolve_stmt_refinement(output, scope, sw[0], shared, writers, values, scopes, rets, (), mro_fn)
        if len(sw) == 1 else values.get(stmt.source)
    )
    return None if base is None else narrow_by_dominating_guards(output, stmt.source, base, guards, values, mro_fn)

def resolve_stmt_refinement(
    output: SessionOutput, scope: ir.IRScopeUnit, stmt: ir.IRStmt, shared: set[str],
    writers: Mapping[str, Sequence[ir.IRStmt]], values: Mapping[str, ProductLatticeVal],
    scopes: Mapping[str, ir.IRScopeUnit], rets: Mapping[ScopeId, ProductLatticeVal],
    guards: Iterable[EdgeGuardSpec] = (),
    mro_fn: Callable[[str], Sequence[str] | None] = lambda _: None,
) -> ProductLatticeVal | None:
    """Resolve local statement refinement from TCB queries, literals, guarded copies, binops, or call returns."""
    wvars = ir.stmt_write_vars(stmt)
    coarse = values.get(next(iter(wvars)), _BOTTOM) if len(wvars) == 1 else _BOTTOM
    if (rq := valid_value_query(output, stmt.stmt_id, coarse)) is not None:
        return rq
    if isinstance(stmt, ir.IRAssignConst):
        return _LIT_FIXED.get(stmt.lit_kind) or values.get(stmt.target)
    if isinstance(stmt, ops.IRBinOp):
        return _binop_refinement(output, stmt, values)
    if isinstance(stmt, ir.IRCopyVar):
        return _copy_refinement(output, scope, stmt, shared, writers, values, scopes, rets, guards, mro_fn)
    if isinstance(stmt, ir.IRCallStmt) and rets:
        framed = output.pt_solver.framed_return(stmt.stmt_id)
        if framed is not None:
            return framed if framed != _BOTTOM else None
        return _exact_call_return(output, stmt, scopes, rets) or _heuristic_call_return(
            output, scope, stmt, values, scopes, rets
        )
    return None

def _override_for_var(
    orig: ProductLatticeVal, rqs: Sequence[ProductLatticeVal | None],
    combine_fn: Callable[[Iterable[ProductLatticeVal]], ProductLatticeVal],
) -> ProductLatticeVal | None:
    non_null = [rq for rq in rqs if rq is not None]
    if len(non_null) != len(rqs):
        return None
    if all(bool(rq.v_exact) for rq in non_null):
        merged = combine_fn(non_null)
        om = _BOTTOM.omega_open if all(rq.is_closed_exact() for rq in non_null) else merged.omega_open.union(orig.omega_open)
        return ProductLatticeVal(merged.v_exact, merged.v_heur, om)
    return non_null[0] if (len(non_null) == 1 and not orig.v_exact and bool(non_null[0].v_heur)) else None

def compute_local_overrides(
    output: SessionOutput, scope: ir.IRScopeUnit, shared: set[str],
    writers: Mapping[str, Sequence[ir.IRStmt]], values: Mapping[str, ProductLatticeVal],
    scopes: Mapping[str, ir.IRScopeUnit], rets: Mapping[ScopeId, ProductLatticeVal],
    combine_fn: Callable[[Iterable[ProductLatticeVal]], ProductLatticeVal],
    mro_fn: Callable[[str], Sequence[str] | None] = lambda _: None,
) -> dict[str, ProductLatticeVal]:
    """Override non-shared locals when all local writers provide exact or open-preserved narrowed values."""
    graph = output.sym_index.get_cfg(scope.scope_id)
    dom = compute_dominating_guards(graph, scope)
    bmap = {sid: b.block_id for b in graph.blocks for sid in b.stmts}
    cur_vals, out = dict(values), dict[str, ProductLatticeVal]()
    for name, wstmts in writers.items():
        if name not in shared and wstmts:
            rqs = [
                resolve_stmt_refinement(
                    output, scope, s, shared, writers, cur_vals, scopes, rets,
                    dom.get(bmap.get(s.stmt_id, graph.entry_block), ()), mro_fn,
                )
                for s in wstmts
            ]
            if (ov := _override_for_var(cur_vals.get(name, _BOTTOM), rqs, combine_fn)) is not None:
                out[name] = cur_vals[name] = ov
    return out
