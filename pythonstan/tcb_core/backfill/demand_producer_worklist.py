"""Cluster demand queries by root producer and bridge metaclass/dict facts."""
from __future__ import annotations
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import takewhile
from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops, options
from pythonstan.tcb_core.backfill.producer_backfill import (
    lexical_slot_desc as _lex_desc, merge_protocol_exact_summary, method_receiver_bits, module_export_bits, mro_super_member_bits,
)
from pythonstan.tcb_core.global_base.fast_path import FastPathRouter, QuerySpec, QueryTargetKind
from pythonstan.tcb_core.lattice.adaptive_bitset import AdaptiveBitSet, bitset_from_ints
from pythonstan.tcb_core.lattice.intern_table import (
    NONE_ATOM_ID, AtomDescriptor, AtomId, AtomKind, OpenPortKind, PortId, SessionInternTable,
    SlotDescriptor, SlotId, SlotKind, make_anchor_slot_desc, make_call_target_slot_desc, make_var_slot_desc,
)
from pythonstan.tcb_core.lattice.product_lattice import ConstantQuotientNormalizer, ProductLatticeVal
from pythonstan.tcb_core.local_refine.backward_slicer import MethodSafeBackwardSlicer
from pythonstan.tcb_core.local_refine.domains.dict_view_domain import DictMapVal, KeySig, Presence
from pythonstan.tcb_core.local_refine.local_meta_ai import LocalMetaInterpreter
from pythonstan.tcb_core.local_refine.local_state import FieldSlotKey, LocalExecState, WriteEventId, write_weak_heap_entry
from pythonstan.tcb_core.local_refine.transfer_engine import SliceRefinementSummary
from pythonstan.tcb_core.protocols import PointsToGraphView, SymbolIndexView
from pythonstan.utils.immutable_map import ImmutableMap, ImmutableSet
_EMPTY, _AI_OPTS = AdaptiveBitSet(), options.AbstractInterpOptions()
_SCOPED, _ALIAS = frozenset({SlotKind.VAR, SlotKind.PARAM, SlotKind.RET}), frozenset({SlotKind.VAR, SlotKind.CELL, SlotKind.CALL_TARGET_ANCHOR})
_HEAP = frozenset({SlotKind.FIELD_CONST, SlotKind.FIELD_ANY, SlotKind.TUPLE_IDX, SlotKind.DICT_IDENTITY_KEY})
_MUTATORS = frozenset({"pop", "popitem", "clear", "update", "setdefault"})

@dataclass(frozen=True, slots=True)
class ProducerClusterTask:
    producer_anchor: SlotId
    producer_scope: ScopeId
    representative_query: QuerySpec
    dependent_consumers: tuple[QuerySpec, ...]
    priority_score: float
def _stmt_owners(slicer: MethodSafeBackwardSlicer) -> Mapping[StmtId, ScopeId]:
    if slicer._anchor_snapshot is not None and (snap := slicer._anchor_snapshot()) is not None:
        return snap
    sym = slicer._native_symbols
    return {} if sym is None else {st.stmt_id: sid for sid in sym.scope_ids_in_project() for st in sym.get_scope_unit(sid).stmts}
def _slot_scope(slot: SlotId, owners: Mapping[StmtId, ScopeId], intern: SessionInternTable, fallback: ScopeId) -> ScopeId:
    if not 0 <= slot < intern.slot_count():
        return fallback
    desc = intern.get_slot(slot)
    if desc.kind in _SCOPED and desc.owner_id >= 0:
        return ScopeId(desc.owner_id)
    if desc.kind in (SlotKind.PRODUCER_ANCHOR, SlotKind.CALL_TARGET_ANCHOR, SlotKind.VERSIONED_PROD):
        return owners.get(StmtId(desc.owner_id), fallback)
    if desc.kind in _HEAP and 0 <= desc.owner_id < intern.atom_count():
        asite = intern.get_atom(AtomId(desc.owner_id)).alloc_stmt_id
        return owners.get(asite, fallback) if asite is not None and int(asite) >= 0 else fallback
    return fallback
def _step_cand(cur: SlotId, depth: int, preds: tuple[SlotId, ...], intern: SessionInternTable) -> tuple[SlotId | None, int]:
    if depth <= 0 or not 0 <= cur < intern.slot_count():
        return None, -1
    desc = intern.get_slot(cur)
    if desc.kind is SlotKind.PRODUCER_ANCHOR and desc.owner_id >= 0:
        return cur, depth
    if desc.kind in _HEAP and 0 <= desc.owner_id < intern.atom_count():
        if (asite := intern.get_atom(AtomId(desc.owner_id)).alloc_stmt_id) is not None and int(asite) >= 0:
            return intern._slot_map.get(make_anchor_slot_desc(asite)), depth + 4
    return (cur, 0) if not preds and desc.kind in (SlotKind.VAR, SlotKind.PARAM, SlotKind.CELL) else (None, -1)
def _port_origin(query: QuerySpec, owners: Mapping[StmtId, ScopeId], pt_view: PointsToGraphView, intern: SessionInternTable) -> tuple[SlotId, ScopeId] | None:
    for raw_pid in pt_view.get_slot_val(query.target_slot).omega_open:
        port = intern.get_port(PortId(raw_pid))
        if port.kind is not OpenPortKind.TRUNCATED_SLICE and int(port.site_stmt_id) > 0 and port.site_stmt_id != query.stmt_id:
            adesc = make_anchor_slot_desc(port.site_stmt_id)
            slot = intern._slot_map.get(adesc)
            return (intern.intern_slot(adesc) if slot is None else slot), owners.get(port.site_stmt_id, query.scope_id)
    return None
def _trace_root(query: QuerySpec, owners: Mapping[StmtId, ScopeId], pt_view: PointsToGraphView, intern: SessionInternTable) -> tuple[SlotId, ScopeId]:
    queue, visited, best_slot, best_rank = deque([(query.target_slot, 0)]), set[SlotId](), None, -1
    while queue and len(visited) < 24:
        cur, depth = queue.popleft()
        if cur not in visited:
            visited.add(cur)
            preds = pt_view.incoming_producers(cur)
            cand, rank = _step_cand(cur, depth, preds, intern)
            if cand is not None and rank >= best_rank:
                best_slot, best_rank = cand, rank
            if depth < 6:
                queue.extend((p, depth + 1) for p in preds if p not in visited)
    if best_slot is not None:
        return best_slot, _slot_scope(best_slot, owners, intern, query.scope_id)
    return _port_origin(query, owners, pt_view, intern) or (query.target_slot, _slot_scope(query.target_slot, owners, intern, query.scope_id))
def cluster_queries_by_root_producer(queries: Sequence[QuerySpec], slicer: MethodSafeBackwardSlicer, pt_view: PointsToGraphView, intern: SessionInternTable, max_clusters: int = 250) -> tuple[ProducerClusterTask, ...]:
    """Group consumer queries sharing an upstream producer anchor or initializer scope."""
    if not queries or max_clusters <= 0:
        return ()
    owners, grouped = _stmt_owners(slicer), dict[tuple[SlotId, ScopeId], list[QuerySpec]]()
    for query in queries:
        grouped.setdefault(_trace_root(query, owners, pt_view, intern), []).append(query)
    router, tasks = FastPathRouter(), list[ProducerClusterTask]()
    for (anchor, scope), members in grouped.items():
        rep = next((q for q in members if q.target_slot == anchor), None) or next((q for q in members if q.target_kind is not QueryTargetKind.CALL_CALLEE), members[0])
        deps = tuple(q for q in members if q != rep)
        score = router.evaluate_query(rep, pt_view, intern, len(members)).priority_score + 0.5 * len(deps)
        tasks.append(ProducerClusterTask(anchor, scope, rep, deps, score))
    tasks.sort(key=lambda t: (-t.priority_score, int(t.representative_query.stmt_id), int(t.producer_anchor)))
    return tuple(tasks[:max_clusters])
def order_clusters_for_execution(tasks: Sequence[ProducerClusterTask]) -> tuple[ProducerClusterTask, ...]:
    calls = [t for t in tasks if t.representative_query.target_kind is QueryTargetKind.CALL_CALLEE]
    prods = [t for t in tasks if t.representative_query.target_kind is not QueryTargetKind.CALL_CALLEE]
    if len(tasks) <= 64:
        return (*prods, *calls)
    out, ci, pi = list[ProducerClusterTask](), 0, 0
    while ci < len(calls) or pi < len(prods):
        out.extend(prods[pi : pi + 2])
        out.extend(calls[ci : ci + 2])
        ci, pi = ci + 2, pi + 2
    return tuple(out)
def can_reuse_cluster_summary(task: ProducerClusterTask, rep_summary: SliceRefinementSummary, consumer: QuerySpec, pt_view: PointsToGraphView, intern: SessionInternTable) -> bool:
    if rep_summary.hit_state_watchdog or rep_summary.target_slot_val.v_exact.is_empty() or not rep_summary.target_slot_val.is_closed_exact():
        return False
    cur, rep = consumer.target_slot, task.representative_query
    if (cur, consumer.target_kind) == (rep.target_slot, rep.target_kind):
        return True
    for _ in range(4):
        if not (0 <= cur < intern.slot_count() and intern.get_slot(cur).kind in _ALIAS) or len(preds := pt_view.incoming_producers(cur)) != 1:
            break
        if (cur := preds[0]) == rep.target_slot:
            return True
    return False
class DeterministicProtocolBridge:
    """Lazily resolve exact metaclass, MRO, super, constant-dict, and prefix-arg facts."""
    def __init__(self, sym_index: SymbolIndexView, pt_view: PointsToGraphView, intern: SessionInternTable, norm: ConstantQuotientNormalizer) -> None:
        self.sym_index, self.intern, self.norm, self.meta = sym_index, intern, norm, LocalMetaInterpreter()
        scope_seq = tuple(map(sym_index.get_scope_unit, sym_index.scope_ids_in_project()))
        self.by_id, self.by_qual = {u.scope_id: u for u in scope_seq}, {u.qualname: u for u in scope_seq}
        self.mod_sid = {u.module_qualname: u.scope_id for u in scope_seq if u.kind is ir.ScopeKind.MODULE}
        self.stmt_map = {st.stmt_id: (u.scope_id, st) for u in scope_seq for st in u.stmts}
        e = ImmutableMap.empty()
        self.meta_state, self.has_new_tamper = LocalExecState(e, e, e, e, e, e), False
        self.cls_defs: dict[AtomId, tuple[ir.IRScopeUnit, ir.IRClassDef, ir.IRScopeUnit]] = {}
        self.materialized, self.meta_classes, self.mutated_dicts = set[AtomId](), set[AtomId](), set[AtomId]()
        self.subclasses, self.dict_cache = dict[AtomId, list[AtomId]](), dict[AtomId, tuple[DictMapVal, bool] | None]()
        self.prefix_args = dict[tuple[ScopeId, int], list[tuple[ScopeId, str]]]()
        for unit in scope_seq:
            self._index_scope(unit, pt_view)
    def _exact(self, desc: SlotDescriptor, pt_view: PointsToGraphView) -> AdaptiveBitSet:
        slot = self.intern._slot_map.get(desc)
        return _EMPTY if slot is None else pt_view.get_slot_val(slot).v_exact
    def _index_scope(self, unit: ir.IRScopeUnit, pt_view: PointsToGraphView) -> None:
        msid, looped = self.mod_sid.get(unit.module_qualname, unit.scope_id), any(b.is_loop_header for b in self.sym_index.get_cfg(unit.scope_id).blocks)
        for st in unit.stmts:
            if isinstance(st, ir.IRClassDef) and (child := self.by_id.get(st.child_scope_id)) is not None:
                self._reg_cls(unit, msid, st, child, pt_view)
            elif isinstance(st, ir.IRCallStmt):
                self._reg_prefix(unit, st, pt_view)
            else:
                self._reg_mut(unit, msid, looped, st, pt_view)
    def _reg_cls(self, unit: ir.IRScopeUnit, msid: ScopeId, st: ir.IRClassDef, child: ir.IRScopeUnit, pt_view: PointsToGraphView) -> None:
        atom = self.intern.intern_atom(AtomDescriptor(AtomKind.CLASS, child.qualname))
        self.cls_defs[atom] = (unit, st, child)
        if st.metaclass_var is not None:
            self.meta_classes.add(atom)
        for bvar in st.base_vars:
            for ba in self._exact(_lex_desc(unit, msid, bvar), pt_view):
                self.subclasses.setdefault(AtomId(ba), []).append(atom)
    def _reg_mut(self, unit: ir.IRScopeUnit, msid: ScopeId, looped: bool, st: ir.IRStmt, pt_view: PointsToGraphView) -> None:
        if isinstance(st, ir.IRStoreAttr) and st.attr_name == "__new__":
            self.has_new_tamper = True
        elif (isinstance(st, ir.IRStoreSubscr) and (looped or unit.kind is ir.ScopeKind.FUNCTION)) or (isinstance(st, ir.IRLoadAttr) and st.attr_name in _MUTATORS):
            self.mutated_dicts.update(map(AtomId, self._exact(_lex_desc(unit, msid, st.base_var), pt_view)))
    def _reg_prefix(self, unit: ir.IRScopeUnit, st: ir.IRCallStmt, pt_view: PointsToGraphView) -> None:
        if any(s for _, s in st.pos_args) or any(k is None for k, _ in st.kw_args):
            prefix = tuple(n for n, _ in takewhile(lambda p: not p[1], st.pos_args))
            for aid in self._exact(make_call_target_slot_desc(st.stmt_id), pt_view) if prefix else ():
                cu = self.by_qual.get(self.intern.get_atom(AtomId(aid)).qualname.replace(":", "."))
                for idx, arg in enumerate(prefix) if cu is not None else ():
                    self.prefix_args.setdefault((cu.scope_id, idx), []).append((unit.scope_id, arg))
    def _seed_env(self, sc: ir.IRScopeUnit, pt_view: PointsToGraphView) -> None:
        msid, env = self.mod_sid.get(sc.module_qualname, sc.scope_id), self.meta_state.env_map
        for name in (*sc.local_vars, *sc.global_vars):
            if (slot := self.intern._slot_map.get(_lex_desc(sc, msid, name))) is not None and not (v := pt_view.get_slot_val(slot)).v_exact.is_empty():
                env = env.put((sc.scope_id, name), ProductLatticeVal(v_exact=v.v_exact, omega_open=v.omega_open))
        self.meta_state = replace(self.meta_state, env_map=env)
    def _ensure_class(self, atom: AtomId, pt_view: PointsToGraphView) -> None:
        if atom in self.materialized or (info := self.cls_defs.get(atom)) is None:
            return
        self.materialized.add(atom)
        parent, cdef, child = info
        p_msid = self.mod_sid.get(parent.module_qualname, parent.scope_id)
        for bvar in (*cdef.base_vars, *((cdef.metaclass_var,) if cdef.metaclass_var else ())):
            for ba in self._exact(_lex_desc(parent, p_msid, bvar), pt_view):
                self._ensure_class(AtomId(ba), pt_view)
        self._seed_env(parent, pt_view)
        state = self.meta.materialize_metaclass_effects(atom, cdef, self.meta_state, self.sym_index, self.intern, self.norm, namespace_metadata_complete=True)
        for name in (child.local_vars if state.class_namespace_events(atom) is None else ()):
            if name.isidentifier() and not (eb := self._exact(_lex_desc(child, p_msid, name), pt_view)).is_empty():
                state = write_weak_heap_entry(state, FieldSlotKey(atom, "attr", name), (ProductLatticeVal(v_exact=eb), ImmutableSet.singleton(WriteEventId(cdef.stmt_id))), self.norm)
        self.meta_state = state
        if any(b in self.meta_classes for b in self.meta.linearize_class_mro(atom, state, self.sym_index, self.intern).mro_classes):
            self.meta_classes.add(atom)
    def _ensure_owner(self, aid: AtomId, desc: AtomDescriptor, pt_view: PointsToGraphView) -> AtomId | None:
        qname = desc.qualname if desc.kind is AtomKind.CLASS else (desc.class_qualname or "")
        if (ca := self.sym_index.resolve_qualname(qname) if qname else None) is not None:
            self._ensure_class(ca, pt_view)
            if desc.kind is AtomKind.INSTANCE and aid not in self.meta_state.live_class_map:
                self.meta_state = replace(self.meta_state, live_class_map=self.meta_state.live_class_map.put(aid, AdaptiveBitSet.singleton(ca)))
        return ca
    def _dict_pairs(self, unit: ir.IRScopeUnit, alloc: ir.IRAllocObj, pt_view: PointsToGraphView) -> tuple[DictMapVal, bool] | None:
        msid, dmap, closed = self.mod_sid.get(unit.module_qualname, unit.scope_id), DictMapVal.empty(), True
        extra = [(s.index_var, s.value_var) for s in unit.stmts if isinstance(s, ir.IRStoreSubscr) and s.base_var == alloc.target]
        if not (pairs := (*zip(alloc.key_vars, alloc.elem_vars, strict=False), *extra)):
            return None
        for kv, vv in pairs:
            ks, vs = self.intern._slot_map.get(_lex_desc(unit, msid, kv)), self.intern._slot_map.get(_lex_desc(unit, msid, vv))
            if ks is None or vs is None:
                return None
            kval, vval = pt_view.get_slot_val(ks), pt_view.get_slot_val(vs)
            if (sig := KeySig.from_builtin_value(ProductLatticeVal(v_exact=kval.v_exact, omega_open=kval.omega_open), self.intern)) is None or vval.v_exact.is_empty():
                return None
            closed = closed and kval.is_closed_exact() and vval.is_closed_exact()
            dmap = dmap.store(sig, ProductLatticeVal(v_exact=kval.v_exact), ProductLatticeVal(v_exact=vval.v_exact, omega_open=vval.omega_open), _AI_OPTS, self.norm)
        return dmap, closed
    def _get_const_dict(self, datom: AtomId, pt_view: PointsToGraphView) -> tuple[DictMapVal, bool] | None:
        if datom in self.dict_cache:
            return self.dict_cache[datom]
        self.dict_cache[datom] = None
        asite = self.intern.get_atom(datom).alloc_stmt_id
        hit = self.stmt_map.get(asite) if asite is not None and datom not in self.mutated_dicts else None
        if hit is not None and isinstance(hit[1], ir.IRAllocObj) and hit[1].alloc_kind == "dict" and (unit := self.by_id[hit[0]]).kind in (ir.ScopeKind.MODULE, ir.ScopeKind.CLASS):
            self.dict_cache[datom] = self._dict_pairs(unit, hit[1], pt_view)
        return self.dict_cache[datom]
    def _prefix_bits(self, scope: ir.IRScopeUnit, name: str, pt_view: PointsToGraphView, depth: int) -> AdaptiveBitSet:
        pos, out = ((*scope.param_sig.posonly_params, *scope.param_sig.pos_or_kw_params) if scope.param_sig else ()), _EMPTY
        for c_sid, arg in self.prefix_args.get((scope.scope_id, pos.index(name)), ()) if name in pos else ():
            out = out.union(self.derive_var_exact(c_sid, arg, pt_view, depth - 1))
        return out
    def derive_var_exact(self, sid: ScopeId, name: str, pt_view: PointsToGraphView, depth: int = 3) -> AdaptiveBitSet:
        if (scope := self.by_id.get(sid)) is None:
            return _EMPTY
        msid = self.mod_sid.get(scope.module_qualname, sid)
        lval = pt_view.get_slot_val(ls) if (ls := self.intern._slot_map.get(_lex_desc(scope, msid, name))) is not None else ProductLatticeVal.bottom()
        if depth <= 0 or (not (bits := lval.v_exact).is_empty() and lval.is_closed_exact() and bits != bitset_from_ints((NONE_ATOM_ID,))):
            return lval.v_exact
        if scope.kind is ir.ScopeKind.CLASS and (name not in scope.local_vars or name in scope.global_vars):
            bits = bits.union(self._exact(make_var_slot_desc(msid, name), pt_view))
        bits = bits.union(method_receiver_bits(self.by_id, self.subclasses, self.sym_index, self.intern, pt_view, scope, name)).union(self._prefix_bits(scope, name, pt_view, depth))
        for st in scope.stmts:
            if name in ir.stmt_write_vars(st):
                bits = bits.union(self.derive_stmt_exact(sid, st, pt_view, depth - 1)[0])
        return bits
    def derive_stmt_exact(self, sid: ScopeId, stmt: ir.IRStmt, pt_view: PointsToGraphView, depth: int = 3) -> tuple[AdaptiveBitSet, bool]:
        if depth < 0:
            return _EMPTY, False
        if isinstance(stmt, ir.IRCopyVar):
            return self.derive_var_exact(sid, stmt.source, pt_view, depth - 1), False
        if isinstance(stmt, ir.IRLoadSubscr):
            return self._derive_subscr(sid, stmt, pt_view, depth)
        if isinstance(stmt, ir.IRLoadAttr):
            return self._derive_attr(sid, stmt, pt_view, depth), False
        if isinstance(stmt, ops.IRSuperResolve):
            return self._derive_super(sid, stmt.stmt_id, pt_view, depth), False
        return (self._derive_call(sid, stmt, pt_view, depth), False) if isinstance(stmt, ir.IRCallStmt) else (_EMPTY, False)
    def _var_closed(self, sid: ScopeId, name: str, pt_view: PointsToGraphView) -> bool:
        sc = self.by_id[sid]
        slot = self.intern._slot_map.get(_lex_desc(sc, self.mod_sid.get(sc.module_qualname, sid), name))
        return slot is not None and not (v := pt_view.get_slot_val(slot)).v_exact.is_empty() and v.is_closed_exact()
    def _dict_lookup(self, sid: ScopeId, bvar: str, kvar: str, pt_view: PointsToGraphView, depth: int) -> tuple[DictMapVal, bool, KeySig] | None:
        owners, keys = self.derive_var_exact(sid, bvar, pt_view, depth - 1), self.derive_var_exact(sid, kvar, pt_view, depth - 1)
        entry = self._get_const_dict(AtomId(next(iter(owners))), pt_view) if len(owners) == 1 and len(keys) == 1 else None
        sig = KeySig.from_atom(AtomId(next(iter(keys))), self.intern) if entry is not None else None
        closed = bool(entry and entry[1] and self._var_closed(sid, bvar, pt_view) and self._var_closed(sid, kvar, pt_view))
        return (entry[0], closed, sig) if entry is not None and sig is not None else None
    def _derive_subscr(self, sid: ScopeId, stmt: ir.IRLoadSubscr, pt_view: PointsToGraphView, depth: int) -> tuple[AdaptiveBitSet, bool]:
        if (hit := self._dict_lookup(sid, stmt.base_var, stmt.index_var, pt_view, depth)) is None:
            return _EMPTY, False
        val, pres = hit[0].lookup_getitem(hit[2], self.norm)
        return (val.v_exact, (hit[1] and pres is Presence.PRESENT and val.is_closed_exact())) if (pres & Presence.PRESENT) and not val.v_exact.is_empty() else (_EMPTY, False)
    def _derive_attr(self, sid: ScopeId, stmt: ir.IRLoadAttr, pt_view: PointsToGraphView, depth: int) -> AdaptiveBitSet:
        out = _EMPTY
        for raw_aid in self.derive_var_exact(sid, stmt.base_var, pt_view, depth - 1):
            aid, desc = AtomId(raw_aid), self.intern.get_atom(AtomId(raw_aid))
            if desc.kind is AtomKind.MODULE:
                out = out.union(module_export_bits(desc.qualname, stmt.attr_name, self.by_id, self.by_qual, self.mod_sid, self.sym_index, self.intern, pt_view))
                continue
            rc = self._ensure_owner(aid if desc.receiver_atom is None else desc.receiver_atom, desc if desc.receiver_atom is None else self.intern.get_atom(desc.receiver_atom), pt_view)
            val, _ = self.meta.resolve_attribute_read(ProductLatticeVal.from_exact_atom(aid), stmt.attr_name, self.meta_state, self.sym_index, self.intern, self.norm)
            fb = mro_super_member_bits(self.meta.linearize_class_mro(rc, self.meta_state, self.sym_index, self.intern).mro_classes, desc, stmt.attr_name, self.sym_index, self.intern) if val.v_exact.is_empty() and desc.class_qualname == "builtins.super" and rc is not None else _EMPTY
            out = out.union(val.v_exact).union(fb).union(self._exact(SlotDescriptor(SlotKind.FIELD_CONST, aid, stmt.attr_name), pt_view))
        return out
    def _super_header(self, sid: ScopeId) -> tuple[AtomId, str] | None:
        sc = self.by_id.get(sid)
        ow = self.by_id.get(sc.parent_scope_id) if sc and sc.parent_scope_id is not None else None
        pos = (*sc.param_sig.posonly_params, *sc.param_sig.pos_or_kw_params) if sc and sc.param_sig else ()
        ca = self.sym_index.resolve_qualname(ow.qualname) if ow and ow.kind is ir.ScopeKind.CLASS else None
        return (ca, pos[0]) if ca is not None and pos else None
    def _derive_super(self, sid: ScopeId, site: StmtId, pt_view: PointsToGraphView, depth: int) -> AdaptiveBitSet:
        if (hdr := self._super_header(sid)) is None:
            return _EMPTY
        cls_atom, p0 = hdr
        self._ensure_class(cls_atom, pt_view)
        out, def_val = _EMPTY, ProductLatticeVal.from_exact_atom(cls_atom)
        for raw_aid in self.derive_var_exact(sid, p0, pt_view, depth - 1):
            rc = self._ensure_owner(AtomId(raw_aid), self.intern.get_atom(AtomId(raw_aid)), pt_view)
            val, _ = self.meta.resolve_super(def_val, ProductLatticeVal.from_exact_atom(AtomId(raw_aid)), self.meta_state, self.sym_index, self.intern, self.norm, site=site)
            mro = self.meta.linearize_class_mro(rc, self.meta_state, self.sym_index, self.intern).mro_classes if val.v_exact.is_empty() and rc is not None else ()
            out = out.union(bitset_from_ints((self.intern.intern_super_proxy(cls_atom, mro[0], AtomId(raw_aid)),)) if cls_atom in mro else val.v_exact)
        return out
    def _dict_get_bits(self, sid: ScopeId, stmt: ir.IRCallStmt, pt_view: PointsToGraphView, depth: int) -> AdaptiveBitSet | None:
        if not (1 <= len(stmt.pos_args) <= 2) or stmt.kw_args or any(s for _, s in stmt.pos_args):
            return None
        load = next((s for s in self.by_id[sid].stmts if isinstance(s, ir.IRLoadAttr) and (s.target, s.attr_name) == (stmt.func_var, "get")), None)
        if (hit := self._dict_lookup(sid, load.base_var, stmt.pos_args[0][0], pt_view, depth) if load is not None else None) is None:
            return None
        dflt = ProductLatticeVal(v_exact=self.derive_var_exact(sid, stmt.pos_args[1][0], pt_view, depth - 1)) if len(stmt.pos_args) == 2 else ProductLatticeVal.from_exact_atom(NONE_ATOM_ID)
        return hit[0].lookup_get_with_default(hit[2], dflt, self.norm).v_exact
    def _derive_call(self, sid: ScopeId, stmt: ir.IRCallStmt, pt_view: PointsToGraphView, depth: int) -> AdaptiveBitSet:
        if (dget := self._dict_get_bits(sid, stmt, pt_view, depth)) is not None:
            return dget
        callees = self._exact(make_call_target_slot_desc(stmt.stmt_id), pt_view) or self.derive_var_exact(sid, stmt.func_var, pt_view, depth - 1)
        out = _EMPTY
        for raw_aid in callees:
            aid, desc = AtomId(raw_aid), self.intern.get_atom(AtomId(raw_aid))
            if desc.kind is AtomKind.BUILTIN_FUNC and desc.qualname == "builtins.super":
                out = out.union(self._derive_super(sid, stmt.stmt_id, pt_view, depth))
            elif desc.kind is AtomKind.CLASS and not self.has_new_tamper:
                self._ensure_class(aid, pt_view)
                if aid in self.meta_classes:
                    out = out.add(self.intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, desc.qualname, stmt.stmt_id, desc.qualname)))
        return out
    def augment_query_summary(self, query: QuerySpec, summary: SliceRefinementSummary, pt_view: PointsToGraphView) -> tuple[SliceRefinementSummary, tuple[SlotId, ProductLatticeVal] | None]:
        if (hit := self.stmt_map.get(query.stmt_id)) is None:
            return summary, None
        sid, stmt, coarse = hit[0], hit[1], pt_view.get_slot_val(query.target_slot)
        if query.target_kind is not QueryTargetKind.CALL_CALLEE or not isinstance(stmt, ir.IRCallStmt):
            bits, strict = self.derive_stmt_exact(sid, stmt, pt_view)
            upd = merge_protocol_exact_summary(summary.target_slot_val, coarse, bits, strict, summary, query.stmt_id, self.intern)
            return (summary if upd is None else upd), None
        scope = self.by_id[sid]
        writer = next((s for s in scope.stmts if stmt.func_var in ir.stmt_write_vars(s)), None)
        bits, strict = self.derive_stmt_exact(sid, writer, pt_view) if writer else (self.derive_var_exact(sid, stmt.func_var, pt_view), False)
        if (upd := merge_protocol_exact_summary(summary.target_slot_val, coarse, bits, strict, summary, query.stmt_id, self.intern)) is None:
            return summary, None
        udesc = make_anchor_slot_desc(writer.stmt_id) if isinstance(writer, (ir.IRLoadAttr, ir.IRLoadSubscr, ir.IRCallStmt)) else _lex_desc(scope, self.mod_sid.get(scope.module_qualname, sid), stmt.func_var)
        uslot = query.target_slot if (found := self.intern._slot_map.get(udesc)) is None else found
        return upd, (None if bits.issubset(coarse.v_exact) else (uslot, ProductLatticeVal(v_exact=bits, omega_open=coarse.omega_open)))
