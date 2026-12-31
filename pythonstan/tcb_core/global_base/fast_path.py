"""Decide whether a query needs demand-driven refinement and prioritize it."""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum
from itertools import chain, islice
from math import log2
from types import MappingProxyType
from typing import Final

from pythonstan.tcb_core.global_base.provenance_contexts import SPECULATIVE_VERSION
from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor, AtomId, AtomKind, OpenPortKind, PortId, SessionInternTable,
    SlotDescriptor, SlotId, SlotKind, make_anchor_slot_desc, make_call_target_slot_desc, make_var_slot_desc,
)
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.protocols import PointsToGraphView, SymbolIndexView

class QueryObsKind(Enum):
    ALLOC_SITE = "AllocSite"
    RUNTIME_TYPE = "RuntimeType"
    CALLEE = "Callee"
class QueryMode(Enum):
    UPPER_BOUND = "UpperBound"
    WITNESS = "Witness"
class QueryTargetKind(Enum):
    VALUE = "Value"
    CALL_CALLEE = "CallCallee"
    LOAD_RESULT = "LoadResult"
    REFLECT_ARGUMENT = "ReflectArgument"

@dataclass(frozen=True, slots=True)
class QuerySpec:
    stmt_id: StmtId
    scope_id: ScopeId
    target_slot: SlotId
    obs_kind: QueryObsKind
    mode: QueryMode = QueryMode.UPPER_BOUND
    target_kind: QueryTargetKind = QueryTargetKind.VALUE
    routing_revision: object | None = field(default=None, compare=False, repr=False, kw_only=True)

@dataclass(frozen=True, slots=True)
class FastPathDecision:
    is_fast_path: bool
    reason: str
    projected_cardinality: int
    priority_score: float

_COARSE_KINDS: Final = frozenset({AtomKind.STR_TOP, AtomKind.INT_TOP, AtomKind.CLASS_REP})
_RESOLVABLE_PORTS: Final = frozenset({
    OpenPortKind.UNRESOLVED_CONFIG, OpenPortKind.TRUNCATED_SLICE, OpenPortKind.OPEN_STAR_KWARG,
    OpenPortKind.OPEN_CONTAINER_LOOKUP, OpenPortKind.OPEN_LOOP_ACCUM, OpenPortKind.OPEN_DECORATOR_CLOSURE,
})
_BREAKTHROUGH_HIGH: Final = (_RESOLVABLE_PORTS - {OpenPortKind.UNRESOLVED_CONFIG}) | {OpenPortKind.UNRESOLVED_PARAM}
_STRICT_HIGH: Final = _BREAKTHROUGH_HIGH - {OpenPortKind.OPEN_CONTAINER_LOOKUP}
_EXPLICIT_OPEN_PORTS: Final = frozenset({OpenPortKind.DYNAMIC_EVAL, OpenPortKind.UNRESOLVED_CONFIG, OpenPortKind.DESERIALIZE_TAINT})
_DYNAMIC_BLOCK: Final = frozenset({OpenPortKind.DYNAMIC_EVAL, OpenPortKind.EXTERNAL_MUT})
_EXPLICIT_CALLABLE_KINDS: Final = frozenset({AtomKind.FUNCTION, AtomKind.BOUND_METHOD, AtomKind.BUILTIN_FUNC, AtomKind.CLASS})
_REFLECTION_ARGUMENTS = MappingProxyType({"builtins.getattr": (1, None), "importlib.import_module": (0, "name")})
_PRIMITIVE_TYPE_LABELS = MappingProxyType({
    AtomKind.CONST_INT: "builtins.int", AtomKind.CONST_STR: "builtins.str",
    AtomKind.CONST_FLOAT: "builtins.float", AtomKind.CONST_BOOL: "builtins.bool",
    AtomKind.CONST_NONE: "builtins.NoneType", AtomKind.CONST_BYTES: "builtins.bytes",
    AtomKind.STR_TOP: "builtins.str", AtomKind.INT_TOP: "builtins.int",
    AtomKind.CLASS: "builtins.type", AtomKind.MODULE: "module",
    AtomKind.FUNCTION: "function", AtomKind.BOUND_METHOD: "method",
    AtomKind.GENERATOR: "generator", AtomKind.BUILTIN_FUNC: "builtin_function_or_method",
})

def compute_downstream_impact_score(consumer_count: int, ambiguity_width: int, has_resolvable_open_port: bool) -> float:
    """Weight ambiguity and resolvable open boundaries by downstream consumers."""
    return log2(1 + max(0, consumer_count)) * (max(1, ambiguity_width) + (2.0 if has_resolvable_open_port else 0.0))
def _project(atom: AtomDescriptor, obs_kind: QueryObsKind) -> str | StmtId:
    if obs_kind is QueryObsKind.ALLOC_SITE:
        return atom.qualname if atom.alloc_stmt_id is None else atom.alloc_stmt_id
    if obs_kind is QueryObsKind.CALLEE:
        return atom.qualname
    return _PRIMITIVE_TYPE_LABELS.get(atom.kind) or atom.class_qualname or atom.qualname
def _slot_val_for_routing(slot: SlotId, view: PointsToGraphView) -> tuple[ProductLatticeVal, bool]:
    if isinstance(view, IncrementalPointsToSolver) and view._budget_exhausted:
        return view.cone_isolated_slot_val(slot), view.is_in_unsettled_budget_cone(slot)
    return view.get_slot_val(slot), False
def _has_resolvable_port(val: ProductLatticeVal, intern: SessionInternTable) -> bool:
    for raw_pid in val.omega_open:
        port = intern.get_port(PortId(raw_pid))
        if port.kind is OpenPortKind.TRUNCATED_SLICE and int(port.site_stmt_id) < 0:
            continue
        if port.kind in _RESOLVABLE_PORTS:
            return True
    return False
def _open_port_kinds(val: ProductLatticeVal, intern: SessionInternTable) -> set[OpenPortKind] | None:
    kinds = set[OpenPortKind]()
    for raw_pid in val.omega_open:
        port = intern.get_port(PortId(raw_pid))
        if port.kind in _DYNAMIC_BLOCK or (port.kind is OpenPortKind.TRUNCATED_SLICE and int(port.site_stmt_id) < 0):
            return None
        kinds.add(port.kind)
    return kinds
def _breakthrough_weight(val: ProductLatticeVal, intern: SessionInternTable, allow_ext: bool) -> float:
    if not val.omega_open or (kinds := _open_port_kinds(val, intern)) is None:
        return 0.0
    no_exact = len(val.v_exact) == 0
    lookup_or_ext = (OpenPortKind.OPEN_CONTAINER_LOOKUP in kinds) or (allow_ext and OpenPortKind.EXT_OPEN_TOP in kinds)
    if not kinds.isdisjoint(_STRICT_HIGH) or (no_exact and lookup_or_ext):
        return 1.5
    return 0.05 if no_exact and OpenPortKind.UNRESOLVED_CONFIG in kinds else 0.0

class FastPathRouter:
    """Return immediately only when the requested projection meets the closure gate."""
    def evaluate_query(self, query: QuerySpec, graph: PointsToGraphView, intern: SessionInternTable, consumer_count: int, poly_threshold: int = 1) -> FastPathDecision:
        value, unsettled = _slot_val_for_routing(query.target_slot, graph)
        descriptors = tuple(intern.get_atom(AtomId(atom)) for atom in value.all_known_atoms())
        obs = QueryObsKind.CALLEE if query.target_kind is QueryTargetKind.CALL_CALLEE else query.obs_kind
        cardinality = len({_project(d, obs) for d in descriptors})
        reason = _defer_reason(query, value, descriptors, cardinality, poly_threshold)
        if reason is None:
            return FastPathDecision(True, "closed_projection", cardinality, 0.0)
        score = compute_downstream_impact_score(consumer_count, cardinality, _has_resolvable_port(value, intern))
        return FastPathDecision(False, reason, cardinality, score * (0.1 if unsettled else 1.0))
def _defer_reason(query: QuerySpec, value: ProductLatticeVal, atoms: tuple[AtomDescriptor, ...], width: int, threshold: int) -> str | None:
    is_callee = query.target_kind is QueryTargetKind.CALL_CALLEE
    if value.omega_open:
        return "open_boundary"
    if any(atom.kind in _COARSE_KINDS for atom in atoms):
        return "coarse_projection"
    if is_callee and any(atom.kind not in _EXPLICIT_CALLABLE_KINDS for atom in atoms):
        return "unresolved_callable"
    if not 1 <= width <= threshold:
        return "cardinality_out_of_range"
    if (is_callee or query.mode is QueryMode.WITNESS) and value.relies_on_heuristic():
        return "heuristic_witness"
    return None
def _lexical_slot(scope: ir.IRScopeUnit, module: ScopeId, name: str) -> SlotDescriptor:
    for var, cell in (*scope.cell_bindings, *scope.free_bindings):
        if name == var:
            return SlotDescriptor(SlotKind.CELL, cell, "")
    s = scope.param_sig
    if s is not None and name in (*s.posonly_params, *s.pos_or_kw_params, *s.kwonly_params, s.vararg_name, s.kwarg_name):
        return SlotDescriptor(SlotKind.PARAM, scope.scope_id, name)
    return make_var_slot_desc(module if name in scope.global_vars else scope.scope_id, name)
def _reflection_names(stmt: ir.IRCallStmt, symbols: Iterator[AtomDescriptor]) -> set[str]:
    names: set[str] = set()
    for symbol in symbols:
        arg = _REFLECTION_ARGUMENTS.get(symbol.qualname) if symbol.kind is AtomKind.BUILTIN_FUNC else None
        if arg is None:
            continue
        pos, kw = arg
        if pos < len(stmt.pos_args) and not any(flag for _, flag in stmt.pos_args[: pos + 1]):
            names.add(stmt.pos_args[pos][0])
        elif kw is not None:
            names.update(name for key, name in stmt.kw_args if key == kw)
    return names
def _call_queries(stmt: ir.IRCallStmt, scope: ir.IRScopeUnit, module: ScopeId, view: PointsToGraphView, intern: SessionInternTable) -> Iterator[QuerySpec]:
    slot = intern.intern_slot(make_call_target_slot_desc(stmt.stmt_id))
    yield QuerySpec(stmt.stmt_id, scope.scope_id, slot, QueryObsKind.CALLEE, target_kind=QueryTargetKind.CALL_CALLEE)
    descriptors = (intern.get_atom(AtomId(a)) for a in view.get_slot_val(slot).all_known_atoms())
    for name in sorted(_reflection_names(stmt, descriptors)):
        pslot = intern.intern_slot(_lexical_slot(scope, module, name))
        yield QuerySpec(stmt.stmt_id, scope.scope_id, pslot, QueryObsKind.ALLOC_SITE, target_kind=QueryTargetKind.REFLECT_ARGUMENT)
def _scope_allows_ext(scope: ir.IRScopeUnit) -> bool:
    if scope.kind is ir.ScopeKind.CLASS:
        return True
    return any(isinstance(s, ops.IRSuperResolve) or (isinstance(s, ir.IRCallStmt) and s.func_var == "super") for s in scope.stmts)
def _scope_queries(scope: ir.IRScopeUnit, module: ScopeId, view: PointsToGraphView, intern: SessionInternTable) -> Iterator[tuple[QuerySpec, SlotDescriptor | None]]:
    for stmt in scope.stmts:
        if isinstance(stmt, ir.IRCallStmt) and not stmt.func_var.startswith("$opaque_"):
            target = _lexical_slot(scope, module, stmt.target) if stmt.target is not None else None
            for query in _call_queries(stmt, scope, module, view, intern):
                yield query, target
        elif isinstance(stmt, ir.IRLoadAttr | ir.IRLoadSubscr):
            anchor = intern.intern_slot(make_anchor_slot_desc(stmt.stmt_id))
            q = QuerySpec(stmt.stmt_id, scope.scope_id, anchor, QueryObsKind.ALLOC_SITE, target_kind=QueryTargetKind.LOAD_RESULT)
            yield q, _lexical_slot(scope, module, stmt.target)
def _scopes_by_module(sym_index: SymbolIndexView) -> tuple[tuple[ir.IRScopeUnit, ScopeId], ...]:
    scopes = tuple(map(sym_index.get_scope_unit, sym_index.scope_ids_in_project()))
    mods = {s.module_qualname: s.scope_id for s in scopes if s.kind is ir.ScopeKind.MODULE}
    return tuple((s, mods.get(s.module_qualname, s.scope_id)) for s in scopes)
def _read_usage(by_scope: Sequence[tuple[ir.IRScopeUnit, ScopeId]]) -> tuple[Counter[SlotDescriptor], set[SlotDescriptor]]:
    reads, called = Counter[SlotDescriptor](), set[SlotDescriptor]()
    for scope, module in by_scope:
        for stmt in scope.stmts:
            for name in ir.stmt_read_vars(stmt):
                reads[_lexical_slot(scope, module, name)] += 1
            if isinstance(stmt, ir.IRCallStmt) and not stmt.func_var.startswith("$opaque_"):
                called.add(_lexical_slot(scope, module, stmt.func_var))
    return reads, called
def _poly_weight(val: ProductLatticeVal, kind: QueryTargetKind, intern: SessionInternTable | None) -> float:
    if val.is_closed_exact():
        return 3.5
    if kind is QueryTargetKind.CALL_CALLEE and intern is not None:
        same_qn = len({intern.get_atom(AtomId(a)).qualname for a in val.v_exact}) == 1
        if same_qn and any(intern.get_port(PortId(p)).kind in _DYNAMIC_BLOCK for p in val.omega_open):
            return 0.5
    return 2.0
def _eligible_weight(query: QuerySpec, target_kind: QueryTargetKind | None, pt_view: PointsToGraphView, intern: SessionInternTable | None = None, allow_ext: bool = False) -> float:
    if target_kind is None:
        return 1.0
    if query.target_kind is not target_kind:
        return 0.0
    if target_kind in (QueryTargetKind.CALL_CALLEE, QueryTargetKind.LOAD_RESULT):
        val, _ = _slot_val_for_routing(query.target_slot, pt_view)
        if len(val.v_exact) >= 2:
            return _poly_weight(val, target_kind, intern)
        return _breakthrough_weight(val, intern, allow_ext) if len(val.v_exact) <= 1 and intern is not None else 0.0
    return 1.0
def _eligible_query(query: QuerySpec, target_kind: QueryTargetKind | None, pt_view: PointsToGraphView, intern: SessionInternTable | None = None, allow_ext: bool = False) -> bool:
    return _eligible_weight(query, target_kind, pt_view, intern, allow_ext) > 0.0

def collect_prioritized_queries(sym_index: SymbolIndexView, pt_view: PointsToGraphView, intern: SessionInternTable, limit: int, *, target_kind: QueryTargetKind | None = None) -> tuple[QuerySpec, ...]:
    """Collect unresolved producer queries ordered by deterministic downstream fan-out."""
    if limit <= 0:
        return ()
    by_scope = _scopes_by_module(sym_index)
    reads, _ = _read_usage(by_scope)
    router, ranked = FastPathRouter(), list[tuple[float, StmtId, SlotId, QuerySpec]]()
    for scope, module in by_scope:
        allow_ext = _scope_allows_ext(scope)
        for query, target in _scope_queries(scope, module, pt_view, intern):
            if (weight := _eligible_weight(query, target_kind, pt_view, intern, allow_ext)) > 0.0:
                decision = router.evaluate_query(query, pt_view, intern, 1 + (reads[target] if target else 0))
                if not decision.is_fast_path:
                    ranked.append((-(decision.priority_score * weight), query.stmt_id, query.target_slot, query))
    return tuple(item[-1] for item in sorted(ranked, key=lambda item: item[:3])[:limit])
def _is_runtime_producer(stmt: ir.IRStmt) -> bool:
    if not isinstance(stmt, (ir.IRLoadAttr, ir.IRLoadSubscr, ir.IRCallStmt)) or stmt.target is None:
        return False
    return not (isinstance(stmt, ir.IRCallStmt) and stmt.func_var.startswith("$opaque_"))
def _loop_backs(scope: ir.IRScopeUnit) -> list[tuple[int, int]]:
    if scope.kind is not ir.ScopeKind.FUNCTION or scope.is_comprehension:
        return []
    return [(int(s.target_block), int(s.stmt_id)) for s in scope.stmts if isinstance(s, ir.IRGoto) and int(s.target_block) <= int(s.stmt_id)]
def _loop_cand_vars(scope: ir.IRScopeUnit, backs: Sequence[tuple[int, int]]) -> dict[str, bool]:
    cands: dict[str, bool] = {}
    for st in scope.stmts:
        if any(lo <= int(st.stmt_id) <= hi for lo, hi in backs):
            if isinstance(st, (ir.IRStoreSubscr, ir.IRStoreAttr)):
                cands[st.base_var] = True
            for name in ir.stmt_write_vars(st):
                cands.setdefault(name, False)
    return cands
def _qualifies_loop_var(val: ProductLatticeVal, is_store: bool, has_caller: bool, intern: SessionInternTable) -> bool:
    if not val.omega_open:
        return len({_project(intern.get_atom(AtomId(a)), QueryObsKind.RUNTIME_TYPE) for a in val.v_exact}) >= 2
    if is_store or not has_caller or len(val.v_exact) >= 2:
        return True
    return any(intern.get_port(PortId(p)).kind in _BREAKTHROUGH_HIGH for p in val.omega_open)
def _loop_eligible_vars(scope: ir.IRScopeUnit, module: ScopeId, backs: Sequence[tuple[int, int]], view: PointsToGraphView, intern: SessionInternTable) -> dict[str, SlotId]:
    has_caller = bool(view.callers_of_scope(scope.scope_id))
    out: dict[str, SlotId] = {}
    for name, is_store in _loop_cand_vars(scope, backs).items():
        vdesc = make_var_slot_desc(scope.scope_id, name)
        if not name.startswith("$") and _lexical_slot(scope, module, name) == vdesc:
            vslot = intern.intern_slot(vdesc)
            if _qualifies_loop_var(_slot_val_for_routing(vslot, view)[0], is_store, has_caller, intern):
                out[name] = vslot
    return out
def _reader_matches_var(stmt: ir.IRStmt, name: str) -> bool:
    if _is_runtime_producer(stmt) or name not in ir.stmt_read_vars(stmt):
        return False
    return ir.stmt_write_vars(stmt) in ((), (name,)) or (isinstance(stmt, ir.IRCopyVar) and stmt.source == name)
def _loop_var_query(scope: ir.IRScopeUnit, module: ScopeId, view: PointsToGraphView, intern: SessionInternTable, reads: Mapping[SlotDescriptor, int], called: set[SlotDescriptor], router: FastPathRouter) -> tuple[float, StmtId, QuerySpec] | None:
    if not (backs := _loop_backs(scope)) or not (eligible := _loop_eligible_vars(scope, module, backs, view, intern)):
        return None
    min_lo = min(lo for lo, _ in backs)
    for stmt in reversed(scope.stmts):
        for name, vslot in (eligible.items() if int(stmt.stmt_id) > min_lo else ()):
            if _reader_matches_var(stmt, name):
                vdesc, q = make_var_slot_desc(scope.scope_id, name), QuerySpec(stmt.stmt_id, scope.scope_id, vslot, QueryObsKind.RUNTIME_TYPE)
                dec = router.evaluate_query(q, view, intern, 1 + reads.get(vdesc, 0) + (4 if vdesc in called else 0))
                if not dec.is_fast_path:
                    val, _ = _slot_val_for_routing(vslot, view)
                    w = 2.0 if len(val.v_exact) >= 2 else max(0.5, _breakthrough_weight(val, intern, _scope_allows_ext(scope)))
                    return (-(dec.priority_score * w), stmt.stmt_id, q)
    return None
def _runtime_queries(symbols: SymbolIndexView, view: PointsToGraphView, intern: SessionInternTable, limit: int) -> tuple[QuerySpec, ...]:
    by_scope = _scopes_by_module(symbols)
    reads, called = _read_usage(by_scope)
    router, deferred = FastPathRouter(), list[tuple[float, StmtId, QuerySpec]]()
    for scope, module in by_scope:
        for stmt in scope.stmts:
            if not _is_runtime_producer(stmt):
                continue
            assert isinstance(stmt, (ir.IRLoadAttr, ir.IRLoadSubscr, ir.IRCallStmt)) and stmt.target is not None
            slot = intern.intern_slot(make_anchor_slot_desc(stmt.stmt_id))
            query = QuerySpec(stmt.stmt_id, scope.scope_id, slot, QueryObsKind.RUNTIME_TYPE)
            tdesc = _lexical_slot(scope, module, stmt.target)
            val, _ = _slot_val_for_routing(slot, view)
            w = 2.0 if len(val.v_exact) >= 2 else max(0.05, _breakthrough_weight(val, intern, _scope_allows_ext(scope)))
            decision = router.evaluate_query(query, view, intern, 1 + reads[tdesc] + (4 if tdesc in called else 0))
            if not decision.is_fast_path:
                deferred.append((-(decision.priority_score * w), stmt.stmt_id, query))
        if (loop_q := _loop_var_query(scope, module, view, intern, reads, called, router)) is not None:
            deferred.append(loop_q)
    return tuple(item[2] for item in sorted(deferred, key=lambda item: item[:2])[:limit])
def _exact_getattr(stmt: ir.IRCallStmt, view: PointsToGraphView, intern: SessionInternTable) -> bool:
    if len(stmt.pos_args) != 2 or stmt.kw_args or any(star for _, star in stmt.pos_args):
        return False
    value = view.get_slot_val(intern.intern_slot(make_call_target_slot_desc(stmt.stmt_id)))
    if not value.is_closed_exact() or len(value.v_exact) != 1:
        return False
    atom = intern.get_atom(AtomId(next(iter(value.v_exact))))
    return atom.kind is AtomKind.BUILTIN_FUNC and atom.qualname == "builtins.getattr"
def _reflected_local_results(scope: ir.IRScopeUnit, view: PointsToGraphView, intern: SessionInternTable) -> Iterator[ir.IRCallStmt]:
    calls = [st for st in scope.stmts if isinstance(st, ir.IRCallStmt)]
    if len(calls) < 2:
        return
    used = {st.func_var for st in calls} & (scope.local_vars - scope.cell_vars)
    writes = Counter(chain.from_iterable(map(ir.stmt_write_vars, scope.stmts)))
    unique = frozenset(filter(lambda name: writes[name] == 1, used))
    reflected: set[str] = set()
    for stmt in calls:
        if stmt.func_var in reflected:
            yield stmt
        if stmt.target is not None and stmt.target in unique and _exact_getattr(stmt, view, intern):
            reflected.add(stmt.target)
def _reflective_callee_queries(symbols: SymbolIndexView, view: PointsToGraphView, intern: SessionInternTable) -> Iterator[QuerySpec]:
    for scope_id in symbols.scope_ids_in_project():
        for stmt in _reflected_local_results(symbols.get_scope_unit(scope_id), view, intern):
            anchor = intern.intern_slot(make_call_target_slot_desc(stmt.stmt_id))
            val = view.get_slot_val(anchor)
            if not val.v_exact and val.omega_open:
                yield QuerySpec(stmt.stmt_id, scope_id, anchor, QueryObsKind.CALLEE, target_kind=QueryTargetKind.CALL_CALLEE)
def _select_tiered_queries(symbols: SymbolIndexView, all_callees: Sequence[QuerySpec], refl_calls: Sequence[QuerySpec], all_values: Sequence[QuerySpec], limit: int) -> tuple[QuerySpec, ...]:
    seen, mod_counts, sc_counts = set[tuple[StmtId, SlotId]](), Counter[str](), Counter[ScopeId]()
    mod_cap, sc_cap = (max(6, limit // 5), max(4, limit // 15)) if limit > 4 else (limit, limit)
    def pick(pool: Sequence[QuerySpec], quota: int, cap: int | None = mod_cap) -> list[QuerySpec]:
        out: list[QuerySpec] = []
        for item in pool:
            if len(out) >= quota:
                break
            key, mod = (item.stmt_id, item.target_slot), symbols.get_scope_unit(item.scope_id).module_qualname
            if key not in seen and (cap is None or (mod_counts[mod] < cap and sc_counts[item.scope_id] < sc_cap)):
                seen.add(key); mod_counts[mod] += 1; sc_counts[item.scope_id] += 1; out.append(item)
        return out
    if limit <= 4:
        sel_v = pick(all_values, limit, None)
        sel_c = pick(all_callees, limit - len(sel_v), None)
        return tuple([*sel_v, *sel_c, *pick(refl_calls, limit - len(sel_v) - len(sel_c), None)])
    callee_budget = int(limit * 0.60)
    refl_reserve = min(len(refl_calls), max(1, int(limit * 0.15))) if refl_calls else 0
    sel_c = pick(all_callees, callee_budget - refl_reserve)
    sel_r = pick(refl_calls, callee_budget - len(sel_c))
    mod_counts.clear(); sc_counts.clear()
    sel_v = pick(all_values, limit - len(sel_c) - len(sel_r))
    for cap in (mod_cap * 2, None):
        if (spare := limit - len(sel_v) - len(sel_c) - len(sel_r)) > 0:
            for item in pick((*all_callees, *refl_calls, *all_values), spare, cap):
                (sel_v if item.target_kind is QueryTargetKind.VALUE else sel_c).append(item)
    return tuple([*sel_v, *sel_c, *sel_r])

def collect_session_queries(symbols: SymbolIndexView, view: PointsToGraphView, intern: SessionInternTable, limit: int) -> tuple[QuerySpec, ...]:
    """Schedule result queries, ambiguous/open-breakthrough calls, and open reflective calls."""
    if limit <= 0:
        return ()
    solver = view if isinstance(view, IncrementalPointsToSolver) else None
    revision, pool_cap = (solver.settled_publication() if solver is not None else None), max(limit * 16, 2000)
    callees = collect_prioritized_queries(symbols, view, intern, pool_cap, target_kind=QueryTargetKind.CALL_CALLEE)
    refl = tuple(islice(_reflective_callee_queries(symbols, view, intern), limit))
    queries = _select_tiered_queries(symbols, callees, refl, _runtime_queries(symbols, view, intern, pool_cap), limit)
    if solver is not None and revision is not None and solver.settled_publication() is revision:
        return tuple(replace(q, routing_revision=revision) for q in queries)
    return queries

_SeedSite = tuple[SlotId, StmtId, str]
def _seed_priority(kind: OpenPortKind, desc: SlotDescriptor, anchor: SlotId | None, view: PointsToGraphView, intern: SessionInternTable) -> tuple[int, bool]:
    if kind is OpenPortKind.DYNAMIC_EVAL:
        atoms = view.get_slot_val(anchor).v_exact if anchor is not None else ()
        refl = any(intern.get_atom(AtomId(a)).qualname in _REFLECTION_ARGUMENTS for a in atoms)
        return (0 if refl else 1), desc.kind is not SlotKind.VAR
    return (2 if kind is OpenPortKind.UNRESOLVED_CONFIG else 3), False
def _is_closed_non_refl_anchor(anc: SlotId | None, view: PointsToGraphView, intern: SessionInternTable) -> bool:
    if anc is None:
        return False
    aval = view.get_slot_val(anc)
    if not aval.v_exact or aval.omega_open:
        return False
    return not any(intern.get_atom(AtomId(a)).qualname in _REFLECTION_ARGUMENTS for a in aval.v_exact)
def _skip_seed_port(port_kind: OpenPortKind, site_id: StmtId, has_exact: bool, has_explicit: bool, anc: SlotId | None, view: PointsToGraphView, intern: SessionInternTable) -> bool:
    if int(site_id) < 0:
        return port_kind is OpenPortKind.TRUNCATED_SLICE or has_exact
    if port_kind is OpenPortKind.EXT_OPEN_TOP and _is_closed_non_refl_anchor(anc, view, intern):
        return True
    if not has_exact or port_kind is not OpenPortKind.EXT_OPEN_TOP or has_explicit:
        return False
    atoms = view.get_slot_val(anc).v_exact if anc is not None else ()
    return not any(intern.get_atom(AtomId(a)).qualname in _REFLECTION_ARGUMENTS for a in atoms)
def _slot_seed_ranks(slot_val: ProductLatticeVal, desc: SlotDescriptor, anchors: dict[StmtId, SlotId], view: PointsToGraphView, intern: SessionInternTable) -> dict[StmtId, tuple[int, bool]]:
    ranked: dict[StmtId, tuple[int, bool]] = {}
    has_exact = len(slot_val.v_exact) > 0
    has_exp = any(intern.get_port(PortId(p)).kind in _EXPLICIT_OPEN_PORTS for p in slot_val.omega_open)
    for port_id in slot_val.omega_open:
        port = intern.get_port(PortId(port_id))
        anc = anchors.get(port.site_stmt_id)
        if not _skip_seed_port(port.kind, port.site_stmt_id, has_exact, has_exp, anc, view, intern):
            prio = _seed_priority(port.kind, desc, anc, view, intern)
            ranked[port.site_stmt_id] = min(prio, ranked.get(port.site_stmt_id, prio))
    return ranked

def collect_prioritized_seed_sites(view: PointsToGraphView, intern: SessionInternTable) -> tuple[_SeedSite, ...]:
    """Rank solvable reflection before the remaining open ports, without closing any."""
    slots = tuple((SlotId(i), intern.get_slot(SlotId(i))) for i in range(intern.slot_count()))
    anchors = {StmtId(d.owner_id): s for s, d in slots if d.kind is SlotKind.CALL_TARGET_ANCHOR and not d.version_tag}
    groups: defaultdict[tuple[int, bool], list[_SeedSite]] = defaultdict(list)
    solver = view if isinstance(view, IncrementalPointsToSolver) and view._budget_exhausted else None
    for slot, desc in slots:
        if desc.version_tag == SPECULATIVE_VERSION:
            continue
        slot_val = solver._slot(slot) if solver is not None else view.get_slot_val(slot)
        for site, prio in _slot_seed_ranks(slot_val, desc, anchors, view, intern).items():
            groups[prio].append((slot, site, desc.key_label))
    return tuple(chain.from_iterable(groups[p] for p in sorted(groups)))
