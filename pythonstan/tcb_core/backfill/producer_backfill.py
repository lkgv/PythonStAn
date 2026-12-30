"""Backfill local evidence with checked caller coverage and module seals."""
from __future__ import annotations
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum
from functools import cache
from time import perf_counter_ns
from typing import TypeAlias
from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, telemetry
from pythonstan.tcb_core.backfill.sealed_call_overlays import (
    ModeACallOverlay as ModeACallOverlay,
    ModeAOverlays as ModeAOverlays,
    _is_module_unsealed,
    lexical_slot_desc as lexical_slot_desc,
    publish_sealed_overlays,
)
from pythonstan.tcb_core.global_base.fast_path import QueryObsKind, QuerySpec, QueryTargetKind
from pythonstan.tcb_core.global_base.incremental_solver import (
    DependencyFingerprint,
    IncrementalPointsToSolver,
)
from pythonstan.tcb_core.lattice.adaptive_bitset import AdaptiveBitSet, bitset_from_ints
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor, AtomId, AtomKind, CertId, OpenBoundaryPort, OpenPortKind, PortId,
    SessionInternTable, SlotDescriptor, SlotId, SlotKind, make_anchor_slot_desc, make_call_target_slot_desc, make_var_slot_desc,
)
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.local_refine.backward_slicer import BackwardSlice
from pythonstan.tcb_core.local_refine.transfer_engine import SliceRefinementSummary
from pythonstan.tcb_core.protocols import PointsToGraphView, SymbolIndexView, TamperIndexView
from pythonstan.tcb_core.smt_seal.module_sealer import ModuleSealCertificate, SealStatus
from pythonstan.utils.immutable_map import ImmutableMap, immutable_map_from_pairs
_EMPTY_BITS = AdaptiveBitSet()
_CLS_HOOKS = frozenset(("__new__", "__init_subclass__", "__init_subclass_with_meta__"))
_IMMUT_BUILTINS = frozenset(("list", "builtins.list", "tuple", "builtins.tuple", "dict", "builtins.dict", "set", "builtins.set", "frozenset", "builtins.frozenset", "str", "builtins.str", "bytes", "builtins.bytes", "bytearray", "builtins.bytearray"))
_Scope: TypeAlias = ir.IRScopeUnit
_Val: TypeAlias = ProductLatticeVal
_Constructor: TypeAlias = tuple[StmtId, AtomId, SlotId, AtomId]
_Readback: TypeAlias = tuple[Callable[[SlotId], _Val], Callable[[SlotDescriptor], SlotId | None]]
class BackfillMode(Enum):
    ADDITIVE_EXPAND = "additive"
    CERTIFIED_ANCHOR_REDIRECT = "anchor_redirect"
@dataclass(frozen=True, slots=True)
class ClosureCheckReport:
    entry_untruncated: bool
    all_modules_sealed: bool
    three_channels_complete: bool
    fingerprint_valid: bool
    @property
    def can_eliminate_open_port(self) -> bool:
        return (
            self.entry_untruncated
            and self.all_modules_sealed
            and self.three_channels_complete
            and self.fingerprint_valid
        )
@dataclass(frozen=True, slots=True)
class BackfillRecord:
    cert_id: CertId
    mode: BackfillMode
    target_slot: SlotId
    eliminated_open_ports: tuple[PortId, ...]
    dep_fingerprint: DependencyFingerprint
    source_inventory: frozenset[str] = frozenset()
@dataclass(frozen=True, slots=True)
class CallConsumerPublication:
    targets: ImmutableMap[StmtId, _Val] = field(default_factory=ImmutableMap.empty)
    overlays: ModeAOverlays = field(default_factory=ImmutableMap.empty)
@dataclass(frozen=True, slots=True)
class OverlayInputs:
    scopes: Mapping[str, _Scope]
    symbols: SymbolIndexView
    slot_value: Callable[[SlotId], _Val]
    intern: SessionInternTable
    allocations: ImmutableMap[StmtId, _Val]
    slot_lookup: Callable[[SlotDescriptor], SlotId | None]
def _constructor_call(
    site: StmtId, owner: _Scope, scope: _Scope, evidence: OverlayInputs
) -> tuple[SlotId, AtomId] | None:
    if not any(isinstance(stmt, ir.IRCallStmt) and stmt.stmt_id == site for stmt in scope.stmts):
        return None
    class_atom = evidence.symbols.resolve_qualname(owner.qualname)
    desc = make_call_target_slot_desc(site)
    if class_atom is None or evidence.intern.get_atom(class_atom).kind is not AtomKind.CLASS:
        return None
    anchor = evidence.slot_lookup(desc)
    if anchor is None or not 0 <= anchor < evidence.intern.slot_count() or evidence.intern.get_slot(anchor) != desc:
        return None
    return (anchor, class_atom) if evidence.slot_value(anchor) == _Val.from_exact_atom(class_atom) else None
def _bound_receiver(
    method: AtomDescriptor, member: _Scope, scope: _Scope, evidence: OverlayInputs
) -> _Constructor | None:
    if (atom := method.receiver_atom) is None or not 0 <= atom < evidence.intern.atom_count():
        return None
    receiver = evidence.intern.get_atom(atom)
    site, owner = receiver.alloc_stmt_id, evidence.scopes.get(receiver.class_qualname or "")
    if receiver.kind is not AtomKind.INSTANCE or site is None or owner is None:
        return None
    if owner.kind is not ir.ScopeKind.CLASS or member.parent_scope_id != owner.scope_id:
        return None
    identity = _constructor_call(site, owner, scope, evidence)
    return (site, atom, *identity) if identity is not None else None
def _call_names(
    value: _Val, kind: AtomKind, scope: _Scope, evidence: OverlayInputs
) -> tuple[frozenset[str], tuple[_Constructor, ...]] | None:
    names, allocations = set[str](), list[_Constructor]()
    for atom in value.v_exact:
        desc = evidence.intern.get_atom(AtomId(atom))
        member = evidence.scopes.get(desc.qualname.replace(":", "."))
        if desc.kind is not kind or member is None or member.kind is not ir.ScopeKind.FUNCTION:
            return None
        if kind is AtomKind.BOUND_METHOD:
            if (allocation := _bound_receiver(desc, member, scope, evidence)) is None:
                return None
            allocations.append(allocation)
        names.add(f"{member.module_qualname}:{member.qualname.removeprefix(member.module_qualname + '.')}")
    return frozenset(names), tuple(allocations)
def _constructor_ports(raw: _Val, allocs: tuple[_Constructor, ...], intern: SessionInternTable) -> bool:
    sites = {site for site, *_ in allocs}
    ports = (intern.get_port(PortId(pid)) for pid in raw.omega_open)
    return all((p.kind, p.target_atom) == (OpenPortKind.EXT_OPEN_TOP, None) and p.site_stmt_id in sites for p in ports)
def build_overlay(
    query: QuerySpec, coarse: _Val, local: _Val, evidence: OverlayInputs, epoch: int
) -> ModeACallOverlay | None:
    if not (local.v_exact and local.is_closed_exact() and not coarse.relies_on_heuristic()):
        return None
    if not (len(local.v_exact) < len(coarse.v_exact) and local.v_exact.issubset(coarse.v_exact)):
        return None
    kind = evidence.intern.get_atom(AtomId(next(iter(local.v_exact)))).kind
    if kind not in (AtomKind.FUNCTION, AtomKind.BOUND_METHOD):
        return None
    scope = evidence.symbols.get_scope_unit(query.scope_id)
    exact, raw = _call_names(local, kind, scope, evidence), _call_names(coarse, kind, scope, evidence)
    if exact is None or raw is None or not _constructor_ports(coarse, raw[1], evidence.intern) or not (excluded := raw[0] - exact[0]):
        return None
    receipt = ModeACallOverlay(query.target_slot, query.scope_id, coarse, local, epoch, exact[0], excluded, exact[1], raw[1])
    return receipt if receipt.matches_allocations(evidence.allocations) else None
def _contextual_call_sites(intern: SessionInternTable) -> frozenset[StmtId]:
    return frozenset(
        StmtId(s.owner_id)
        for i in range(intern.slot_count())
        if (s := intern.get_slot(SlotId(i))).kind is SlotKind.CALL_TARGET_ANCHOR
        and s != make_call_target_slot_desc(StmtId(s.owner_id))
    )
def _overlay_queries(
    queries: Sequence[QuerySpec],
    targets: ImmutableMap[StmtId, _Val],
    symbols: SymbolIndexView,
    intern: SessionInternTable,
    tamper: TamperIndexView,
) -> Iterator[QuerySpec]:
    unsealed = cache(lambda mod: _is_module_unsealed(tamper, mod))
    for q in queries:
        if q.target_kind is QueryTargetKind.CALL_CALLEE and q.stmt_id in targets and intern.get_slot(q.target_slot) == make_call_target_slot_desc(q.stmt_id):
            sc = symbols.get_scope_unit(q.scope_id)
            if unsealed(sc.module_qualname) and any(isinstance(s, ir.IRCallStmt) and s.stmt_id == q.stmt_id for s in sc.stmts):
                yield q
def _collect_unsealed_overlays(
    active: Sequence[QuerySpec],
    targets: ImmutableMap[StmtId, _Val],
    units: Sequence[_Scope],
    symbols: SymbolIndexView,
    view: PointsToGraphView,
    intern: SessionInternTable,
    allocs: ImmutableMap[StmtId, _Val],
    contextual: frozenset[StmtId],
    epoch: int,
    readback: _Readback | None,
) -> dict[StmtId, ModeACallOverlay]:
    reader, lookup = readback if readback is not None else (view.get_slot_val, intern.intern_slot)
    evidence = OverlayInputs({s.qualname: s for s in units}, symbols, reader, intern, allocs, lookup)
    overlays: dict[StmtId, ModeACallOverlay] = {}
    for q in active:
        if (local := targets.get(q.stmt_id)) is not None and q.stmt_id not in contextual:
            coarse = (view.get_slot_val if readback is None else reader)(q.target_slot)
            if (receipt := build_overlay(q, coarse, local, evidence, epoch)) is not None:
                overlays[q.stmt_id] = receipt
    return overlays
def publish_call_consumer_views(
    pairs: Sequence[tuple[StmtId, _Val]],
    queries: Sequence[QuerySpec],
    symbols: SymbolIndexView,
    view: PointsToGraphView,
    intern: SessionInternTable,
    tamper: TamperIndexView,
    sink: telemetry.TelemetrySink,
    *,
    allocations: ImmutableMap[StmtId, _Val] | None = None,
    readback: _Readback | None = None,
) -> CallConsumerPublication:
    started, targets = perf_counter_ns(), immutable_map_from_pairs(pairs)
    active = tuple(_overlay_queries(queries, targets, symbols, intern, tamper))
    if not active and (readback is not None or not (queries or pairs)):
        return CallConsumerPublication(targets)
    units = tuple(map(symbols.get_scope_unit, symbols.scope_ids_in_project()))
    alloc_map, contextual, epoch = allocations or ImmutableMap.empty(), _contextual_call_sites(intern), tamper.current_epoch()
    overlays = _collect_unsealed_overlays(active, targets, units, symbols, view, intern, alloc_map, contextual, epoch, readback) if active else {}
    if readback is None:
        targets = publish_sealed_overlays(units, symbols, view, intern, tamper, contextual, alloc_map, epoch, targets, overlays)
        if overlays:
            telemetry.emit_metric_safe(sink, "Stage2_Local", "publish_mode_a", started, (("mode_a_consumer_overlays", len(overlays)),))
    return CallConsumerPublication(targets, immutable_map_from_pairs(overlays.items()))
def verify_four_closure_conditions(
    slice_obj: BackwardSlice,
    seal_certs: Sequence[ModuleSealCertificate],
    summary: SliceRefinementSummary,
    dep_fp: DependencyFingerprint,
    current_tamper_epoch: int,
) -> ClosureCheckReport:
    sealed = bool(seal_certs) and all(cert.status is SealStatus.SEALED for cert in seal_certs) and dep_fp.sealed_modules <= {cert.module_qualname for cert in seal_certs}
    current = dep_fp.tamper_epoch == current_tamper_epoch and {c.tamper_epoch for c in seal_certs} <= {current_tamper_epoch}
    return ClosureCheckReport(not slice_obj.is_truncated, sealed, not summary.hit_state_watchdog, current)
def _params_lack_entry_ports(unit: _Scope, solver: IncrementalPointsToSolver, intern: SessionInternTable) -> bool:
    if (sig := unit.param_sig) is None: return True
    names = (p for p in (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params, sig.vararg_name, sig.kwarg_name) if p)
    slots = (s for p in names if (s := intern._slot_map.get(SlotDescriptor(SlotKind.PARAM, unit.scope_id, p))) is not None)
    return all(int(intern.get_port(PortId(pid)).site_stmt_id) >= 0 for s in slots for pid in solver.get_slot_val(s).omega_open)
def _internally_closed_host(host: ScopeId, pt_view: PointsToGraphView, intern: SessionInternTable, seal_certs: Sequence[ModuleSealCertificate]) -> bool:
    if pt_view.is_all_callers_closed(host): return True
    if not isinstance(pt_view, IncrementalPointsToSolver) or pt_view._budget_exhausted or pt_view.settled_publication() is None: return False
    unit, sealed = pt_view._scopes.get(host), {c.module_qualname for c in seal_certs if c.status is SealStatus.SEALED}
    if unit is None or unit.kind is not ir.ScopeKind.FUNCTION or unit.module_qualname not in sealed: return False
    return pt_view._caller_closure.is_scope_callers_closed(host) and _params_lack_entry_ports(unit, pt_view, intern)
def select_highest_covered_anchor(
    root_anchor: SlotId, slice_obj: BackwardSlice, pt_view: PointsToGraphView, intern: SessionInternTable, *, seal_certs: Sequence[ModuleSealCertificate] = ()
) -> tuple[SlotId, ScopeId] | None:
    if (intern.get_slot(root_anchor).kind, intern.get_slot(root_anchor).owner_id) != (SlotKind.PRODUCER_ANCHOR, slice_obj.root_query_stmt): return None
    included, anchor, host, seen = frozenset(slice_obj.included_scopes), root_anchor, slice_obj.root_scope_id, set[ScopeId]()
    while host in included and host not in seen:
        seen.add(host)
        callers = pt_view.callers_of_scope(host)
        covered = tuple((scope, stmt) for scope, stmt in callers if scope in included)
        if _internally_closed_host(host, pt_view, intern, seal_certs) and len(callers) == len(covered): return anchor, host
        if len(covered) != 1: return None
        host, callsite = covered[0]
        anchor = intern.intern_slot(make_anchor_slot_desc(callsite))
    return None
def _try_redirect(
    root_anchor: SlotId, slice_obj: BackwardSlice, target: _Val, fingerprint: DependencyFingerprint,
    solver: IncrementalPointsToSolver, intern: SessionInternTable, seal_certs: Sequence[ModuleSealCertificate] = (),
) -> BackfillRecord | None:
    if select_highest_covered_anchor(root_anchor, slice_obj, solver, intern, seal_certs=seal_certs) != (root_anchor, slice_obj.root_scope_id): return None
    cert, owner = intern.alloc_cert_id(), intern.get_slot(root_anchor).owner_id
    version = intern.intern_slot(SlotDescriptor(SlotKind.VERSIONED_PROD, owner, "anchor", (cert,)))
    before = solver.get_slot_val(root_anchor).omega_open
    if not solver.redirect_producer_anchor(root_anchor, slice_obj.root_scope_id, (version,), target, cert, fingerprint, True, True):
        return None
    eliminated = tuple(map(PortId, before.difference(solver.get_slot_val(root_anchor).omega_open)))
    return BackfillRecord(cert, BackfillMode.CERTIFIED_ANCHOR_REDIRECT, root_anchor, eliminated, fingerprint)
def _record_matches(record: BackfillRecord, current: DependencyFingerprint | Mapping[str, str | None]) -> bool:
    fp = record.dep_fingerprint
    if not isinstance(current, DependencyFingerprint):
        inv_ok = not record.source_inventory or current.keys() <= record.source_inventory
        return inv_ok and all(current.get(module, digest) == digest for module, digest in fp.ast_hashes)
    hashes = dict(current.ast_hashes)
    meta_ok = fp.tamper_epoch == current.tamper_epoch and fp.sealed_modules <= current.sealed_modules and fp.config_hash == current.config_hash
    inv_ok = not record.source_inventory or record.source_inventory == hashes.keys()
    return meta_ok and inv_ok and all(hashes.get(module) == digest for module, digest in fp.ast_hashes)
def resolve_star_import_scope(mod_qual: str, unit: _Scope, st: ir.IRImportStmt, by_qual: Mapping[str, _Scope]) -> _Scope | None:
    if not st.relative_level:
        return by_qual.get(st.module_qualname)
    parts = mod_qual.split(".")
    drop = st.relative_level - int(unit.file_path.rsplit("/", 1)[-1] == "__init__.py")
    prefix = ".".join(parts[: max(0, len(parts) - drop)])
    return by_qual.get(".".join(p for p in (prefix, st.module_qualname) if p))
def _star_export_bits(
    mod_qual: str,
    unit: _Scope,
    st: ir.IRStmt,
    attr: str,
    by_qual: Mapping[str, _Scope],
    sym_index: SymbolIndexView,
    intern: SessionInternTable,
    pt_view: PointsToGraphView,
) -> AdaptiveBitSet:
    if not (isinstance(st, ir.IRImportStmt) and st.imported_symbol == "*"):
        return _EMPTY_BITS
    sub = resolve_star_import_scope(mod_qual, unit, st, by_qual)
    if sub is None or (sub.exported_all is not None and attr not in sub.exported_all):
        return _EMPTY_BITS
    sym = sym_index.resolve_qualname(f"{sub.qualname}.{attr}")
    eslot = intern._slot_map.get(make_var_slot_desc(sub.scope_id, attr))
    out = _EMPTY_BITS if sym is None else bitset_from_ints((sym,))
    return out if eslot is None else out.union(pt_view.get_slot_val(eslot).v_exact)
def module_export_bits(
    mod_qual: str,
    attr: str,
    by_id: Mapping[ScopeId, _Scope],
    by_qual: Mapping[str, _Scope],
    mod_sid: Mapping[str, ScopeId],
    sym_index: SymbolIndexView,
    intern: SessionInternTable,
    pt_view: PointsToGraphView,
) -> AdaptiveBitSet:
    sym, msid = sym_index.resolve_qualname(f"{mod_qual}.{attr}"), mod_sid.get(mod_qual)
    out = _EMPTY_BITS if sym is None else bitset_from_ints((sym,))
    if msid is None:
        return out
    if (slot := intern._slot_map.get(make_var_slot_desc(msid, attr))) is not None:
        out = out.union(pt_view.get_slot_val(slot).v_exact)
    if not out.is_empty() or attr.startswith("_"):
        return out
    for st in by_id[msid].stmts:
        out = out.union(_star_export_bits(mod_qual, by_id[msid], st, attr, by_qual, sym_index, intern, pt_view))
    return out
def _bind_super_fn(fn: AtomId, recv: AtomId, intern: SessionInternTable) -> AtomId:
    fd = intern.get_atom(fn)
    if fd.kind is AtomKind.FUNCTION and intern.get_atom(recv).kind is AtomKind.INSTANCE:
        return intern.intern_atom(AtomDescriptor(AtomKind.BOUND_METHOD, fd.qualname, receiver_atom=recv))
    return fn
def mro_super_member_bits(
    mro: Sequence[AtomId], proxy_desc: AtomDescriptor, attr: str, sym_index: SymbolIndexView, intern: SessionInternTable
) -> AdaptiveBitSet:
    recv = proxy_desc.receiver_atom
    idx = next((i for i, c in enumerate(mro) if proxy_desc.qualname == f"$super:{c}:{mro[0]}"), len(mro))
    for base in (mro[idx + 1 :] if recv is not None else ()):
        if recv is not None and (fn := sym_index.resolve_qualname(f"{intern.get_atom(base).qualname}.{attr}")) is not None:
            return bitset_from_ints((_bind_super_fn(fn, recv, intern),))
    return _EMPTY_BITS
def _method_header(
    by_id: Mapping[ScopeId, _Scope], sym_index: SymbolIndexView, scope: _Scope, name: str
) -> tuple[_Scope, ir.IRFuncDef, AtomId] | None:
    owner = by_id.get(scope.parent_scope_id) if scope.parent_scope_id is not None else None
    pos = (*scope.param_sig.posonly_params, *scope.param_sig.pos_or_kw_params) if scope.param_sig else ()
    if owner is None or owner.kind is not ir.ScopeKind.CLASS or not pos or pos[0] != name:
        return None
    fdef = next((s for s in owner.stmts if isinstance(s, ir.IRFuncDef) and s.child_scope_id == scope.scope_id), None)
    cls_atom = sym_index.resolve_qualname(owner.qualname)
    return (owner, fdef, cls_atom) if fdef is not None and cls_atom is not None else None
def _param_is_open(intern: SessionInternTable, pt_view: PointsToGraphView, sid: ScopeId, name: str) -> bool:
    pslot = intern._slot_map.get(SlotDescriptor(SlotKind.PARAM, sid, name))
    return pslot is not None and not pt_view.get_slot_val(pslot).omega_open.is_empty()
def _is_class_hook(owner: _Scope, fdef: ir.IRFuncDef) -> bool:
    copies = {s.target for s in owner.stmts if isinstance(s, ir.IRCopyVar) and s.source == "classmethod"}
    return fdef.target_var in _CLS_HOOKS or "classmethod" in fdef.decorator_vars or not copies.isdisjoint(fdef.decorator_vars)
def method_receiver_bits(
    by_id: Mapping[ScopeId, _Scope],
    subclasses: Mapping[AtomId, Sequence[AtomId]],
    sym_index: SymbolIndexView,
    intern: SessionInternTable,
    pt_view: PointsToGraphView,
    scope: _Scope,
    name: str,
) -> AdaptiveBitSet:
    if not _param_is_open(intern, pt_view, scope.scope_id, name) or (hdr := _method_header(by_id, sym_index, scope, name)) is None:
        return _EMPTY_BITS
    owner, fdef, cls_atom = hdr
    subs = subclasses.get(cls_atom, ())
    if _is_class_hook(owner, fdef):
        return bitset_from_ints((cls_atom, *subs) if len(subs) <= 8 else (cls_atom,))
    if fdef.decorator_vars:
        return _EMPTY_BITS
    site, chosen = StmtId(-2 - owner.scope_id), ((cls_atom, *subs) if len(subs) <= 4 else (cls_atom,))
    return bitset_from_ints(intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, intern.get_atom(c).qualname, site, intern.get_atom(c).qualname)) for c in chosen)
def merge_protocol_exact_summary(
    cur: _Val, coarse: _Val, bits: AdaptiveBitSet, strict_closed: bool, summary: SliceRefinementSummary, site: StmtId, intern: SessionInternTable
) -> SliceRefinementSummary | None:
    if bits.is_empty():
        return None
    if not cur.v_exact.is_empty() and cur.is_closed_exact():
        return replace(summary, target_slot_val=_Val(v_exact=bits), used_heuristic_or_open=False) if strict_closed and bits.issubset(cur.v_exact) and len(bits) < len(cur.v_exact) else None
    if strict_closed and not summary.hit_state_watchdog:
        return replace(summary, target_slot_val=_Val(v_exact=bits), used_heuristic_or_open=False)
    if bits.issubset(base_exact := cur.v_exact.union(coarse.v_exact)):
        return None
    ports = cur.omega_open.union(coarse.omega_open) or bitset_from_ints((intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, site)),))
    return replace(summary, target_slot_val=_Val(v_exact=base_exact.union(bits), omega_open=ports), used_heuristic_or_open=True)
def make_additive_patch_query(
    query: QuerySpec, upstream: tuple[SlotId, _Val], intern: SessionInternTable
) -> tuple[QuerySpec, BackwardSlice, SliceRefinementSummary]:
    uslot, patch = upstream
    ports = patch.omega_open or bitset_from_ints((intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, query.stmt_id)),))
    uval = _Val(v_exact=patch.v_exact, omega_open=ports)
    q = QuerySpec(query.stmt_id, query.scope_id, uslot, query.obs_kind, target_kind=QueryTargetKind.VALUE)
    return q, BackwardSlice(query.stmt_id, query.scope_id, (query.scope_id,), (), True, (), 1), SliceRefinementSummary(uval, frozenset(), ImmutableMap.empty(), (), False, True)
def settle_additive_backfills(solver: IncrementalPointsToSolver) -> int:
    if solver.settled_publication() is not None:
        return 0
    return solver.propagate_incremental_delta() if solver._budget_exhausted else solver.solve_to_fixpoint()
def _additive_delta(target_exact: AdaptiveBitSet, current_exact: AdaptiveBitSet, intern: SessionInternTable) -> AdaptiveBitSet:
    return bitset_from_ints(a for a in target_exact.difference(current_exact) if intern.get_atom(AtomId(a)).kind is not AtomKind.BUILTIN_FUNC)
def _is_immut_builtin_val(bval: _Val, intern: SessionInternTable) -> bool:
    if bval.v_exact.is_empty() or not bval.is_closed_exact(): return False
    return all((d := intern.get_atom(AtomId(a))).kind is AtomKind.INSTANCE and (d.class_qualname or d.qualname) in _IMMUT_BUILTINS for a in bval.v_exact)
def _scope_mod_sid(unit: _Scope, solver: IncrementalPointsToSolver) -> ScopeId:
    return next((u.scope_id for u in solver._scopes.values() if u.kind is ir.ScopeKind.MODULE and u.module_qualname == unit.module_qualname), unit.scope_id)
def _closed_builtin_load(anchor: SlotId, sid: ScopeId, stmt_id: StmtId, solver: IncrementalPointsToSolver, intern: SessionInternTable) -> _Val | None:
    unit, coarse = solver._scopes.get(sid), solver.get_slot_val(anchor)
    if unit is None or unit.kind is not ir.ScopeKind.FUNCTION or (coarse.v_exact.is_empty(), coarse.v_heur.is_empty(), coarse.omega_open.is_empty()) != (False, True, False): return None
    st = next((s for s in unit.stmts if s.stmt_id == stmt_id), None)
    bslot = intern._slot_map.get(lexical_slot_desc(unit, _scope_mod_sid(unit, solver), st.base_var)) if isinstance(st, ir.IRLoadAttr) else None
    return _Val(v_exact=coarse.v_exact) if bslot is not None and _is_immut_builtin_val(solver.get_slot_val(bslot), intern) else None
def _is_sealable_fn(sid: ScopeId, unit: _Scope, solver: IncrementalPointsToSolver, intern: SessionInternTable) -> bool:
    if unit.kind is not ir.ScopeKind.FUNCTION or _is_module_unsealed(solver._tamper_indexer, unit.module_qualname): return False
    return solver._caller_closure.is_scope_callers_closed(sid) and (1 <= len(solver.callers_of_scope(sid)) <= 6) and _params_lack_entry_ports(unit, solver, intern)
def _scan_sealable_queries(symbols: SymbolIndexView, solver: IncrementalPointsToSolver, intern: SessionInternTable) -> list[QuerySpec]:
    extra: list[QuerySpec] = []
    for sid in symbols.scope_ids_in_project():
        unit = symbols.get_scope_unit(sid)
        for st in (unit.stmts if _is_sealable_fn(sid, unit, solver, intern) else ()):
            anc = intern._slot_map.get(make_anchor_slot_desc(st.stmt_id)) if isinstance(st, ir.IRLoadAttr) else None
            if anc is not None and _closed_builtin_load(anc, sid, st.stmt_id, solver, intern) is not None:
                extra.append(QuerySpec(st.stmt_id, sid, anc, QueryObsKind.RUNTIME_TYPE, target_kind=QueryTargetKind.VALUE))
                if len(extra) >= 8: return extra
    return extra
def prioritize_sealable_queries(
    symbols: SymbolIndexView, view: PointsToGraphView, intern: SessionInternTable, max_queries: int,
    collect_fn: Callable[[SymbolIndexView, PointsToGraphView, SessionInternTable, int], tuple[QuerySpec, ...]],
) -> tuple[QuerySpec, ...]:
    base = collect_fn(symbols, view, intern, max_queries)
    if max_queries < 50 or not isinstance(view, IncrementalPointsToSolver) or view._budget_exhausted or view.settled_publication() is None: return base
    extra = _scan_sealable_queries(symbols, view, intern)
    return (*extra, *(q for q in base if q not in set(extra)))[:max_queries] if extra else base
def _redirect_candidate(root_anchor: SlotId, slice_obj: BackwardSlice, summary: SliceRefinementSummary, solver: IncrementalPointsToSolver, intern: SessionInternTable) -> _Val | None:
    t = summary.target_slot_val
    if not summary.used_heuristic_or_open and t.is_closed_exact() and not t.v_exact.is_empty(): return t
    return _closed_builtin_load(root_anchor, slice_obj.root_scope_id, slice_obj.root_query_stmt, solver, intern)
class DualModeBackfillBridge:
    def apply_refinement(
        self, root_anchor: SlotId, slice_obj: BackwardSlice, summary: SliceRefinementSummary, seal_certs: Sequence[ModuleSealCertificate],
        dep_fp: DependencyFingerprint, solver: IncrementalPointsToSolver, intern: SessionInternTable, current_tamper_epoch: int,
    ) -> BackfillRecord | None:
        inventory, target = summary.source_inventory, summary.target_slot_val
        if (inventory and inventory != dict(dep_fp.ast_hashes).keys()) or not target.v_heur.is_empty(): return None
        if verify_four_closure_conditions(slice_obj, seal_certs, summary, dep_fp, current_tamper_epoch).can_eliminate_open_port:
            cand = _redirect_candidate(root_anchor, slice_obj, summary, solver, intern)
            if cand is not None and (redirect := _try_redirect(root_anchor, slice_obj, cand, dep_fp, solver, intern, seal_certs)) is not None:
                return replace(redirect, source_inventory=inventory) if inventory else redirect
        if dep_fp.tamper_epoch != current_tamper_epoch or (delta := _additive_delta(target.v_exact, solver.get_slot_val(root_anchor).v_exact, intern)).is_empty(): return None
        cert = intern.alloc_cert_id()
        solver.add_base_fact(root_anchor, _Val(v_exact=delta), cert)
        return BackfillRecord(cert, BackfillMode.ADDITIVE_EXPAND, root_anchor, (), dep_fp, inventory)
    def revalidate_or_revoke_records(
        self, records: Sequence[BackfillRecord], current: DependencyFingerprint | Mapping[str, str | None], solver: IncrementalPointsToSolver
    ) -> tuple[BackfillRecord, ...]:
        invalid = {record.cert_id for record in records if not _record_matches(record, current)}
        for cert_id in sorted(invalid): solver.invalidate_certificate(cert_id)
        return tuple(record for record in records if record.cert_id not in invalid)
