"""Sound consumer-site projection helpers for closed-exact Stage-2 local refinements."""
from __future__ import annotations
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, TypeAlias
from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.backfill.producer_backfill import ModeACallOverlay
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.intern_table import AtomDescriptor, AtomId, AtomKind, SlotDescriptor, SlotId, SlotKind
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.orchestrator import SessionOutput
from pythonstan.tcb_core.protocols import TamperIndexView
_Candidate: TypeAlias = tuple[AtomDescriptor, str]
_MethodLookup: TypeAlias = Callable[[str, str], str | None]
_COARSE_CALL_KINDS: Final = frozenset({AtomKind.FUNCTION, AtomKind.BOUND_METHOD, AtomKind.CLASS, AtomKind.INSTANCE})
_INTERCEPT_DUNDERS: Final = frozenset({"__getattr__", "__getattribute__"})
_HOOK_ATTRS: Final = frozenset({"__delitem__", "__bases__", "__class__"})
@dataclass(slots=True)
class _SessionProjCache:
    output: SessionOutput
    epoch: int
    scopes_by_name: dict[str, ir.IRScopeUnit]
    has_hook_changes: bool
    stmt_by_id: dict[StmtId, tuple[ir.IRScopeUnit, ir.IRStmt]]
    class_defs: dict[str, tuple[ir.IRScopeUnit, ir.IRClassDef]]
    mro_memo: dict[str, tuple[str, ...] | None]
    untampered_memo: dict[tuple[str, str | None], bool]
    single_writers: dict[ScopeId, dict[str, ir.IRStmt]]
    clean_attr_memo: dict[tuple[ScopeId, str], bool]
class _ProjCacheRing:
    slots: tuple[_SessionProjCache, ...] = ()
def _dot(name: str) -> str:
    return name.replace(":", ".")
def _is_hook_delete_call(stmt: ir.IRStmt, literals: set[str]) -> bool:
    if not isinstance(stmt, ir.IRCallStmt):
        return False
    if (stmt.func_var, stmt.subscript_delete, stmt.target, stmt.kw_args) != ("$opaque_Delete", None, None, ()):
        return False
    if len(stmt.pos_args) != 2 or stmt.pos_args[0][1] or stmt.pos_args[1][1]:
        return False
    key = stmt.pos_args[1][0]
    return key.startswith("$ir_") and key in literals
def has_deletion_hook_changes(scope: ir.IRScopeUnit) -> bool:
    """Detect explicit writes or deletes targeting structural dispatch hooks."""
    lits = {s.target for s in scope.stmts if isinstance(s, ir.IRAssignConst) and s.lit_val in _HOOK_ATTRS}
    for stmt in scope.stmts:
        if (isinstance(stmt, ir.IRStoreAttr) and stmt.attr_name in _HOOK_ATTRS) or _is_hook_delete_call(stmt, lits):
            return True
    return False
def _build_session_cache(output: SessionOutput, epoch: int) -> _SessionProjCache:
    scopes_by_name: dict[str, ir.IRScopeUnit] = {}
    stmt_by_id: dict[StmtId, tuple[ir.IRScopeUnit, ir.IRStmt]] = {}
    class_defs: dict[str, tuple[ir.IRScopeUnit, ir.IRClassDef]] = {}
    hook_mutated = False
    for sid in output.sym_index.scope_ids_in_project():
        sc = output.sym_index.get_scope_unit(sid)
        scopes_by_name[_dot(sc.qualname)] = sc
        if not hook_mutated and has_deletion_hook_changes(sc):
            hook_mutated = True
        for stmt in sc.stmts:
            stmt_by_id[stmt.stmt_id] = (sc, stmt)
            if isinstance(stmt, ir.IRClassDef):
                child = output.sym_index.get_scope_unit(stmt.child_scope_id)
                class_defs[_dot(child.qualname)] = (sc, stmt)
    return _SessionProjCache(
        output, epoch, scopes_by_name, hook_mutated, stmt_by_id, class_defs,
        {"builtins.object": ("builtins.object",)}, {}, {}, {},
    )
def _session_cache(output: SessionOutput) -> _SessionProjCache:
    epoch = output.tamper_indexer.current_epoch()
    for entry in _ProjCacheRing.slots:
        if entry.output is output and entry.epoch == epoch:
            return entry
    built = _build_session_cache(output, epoch)
    _ProjCacheRing.slots = (built, *_ProjCacheRing.slots[:1])
    return built
def index_project_scopes(output: SessionOutput) -> dict[str, ir.IRScopeUnit]:
    """Map dotted scope qualnames to their project IRScopeUnit definitions."""
    return dict(_session_cache(output).scopes_by_name)
def _locate_stmt(output: SessionOutput, site: StmtId) -> tuple[ir.IRScopeUnit, ir.IRStmt] | None:
    return _session_cache(output).stmt_by_id.get(site)
def _local_var_slot_val(output: SessionOutput, scope: ir.IRScopeUnit, var_name: str) -> ProductLatticeVal:
    descs = (ids.make_var_slot_desc(scope.scope_id, var_name), SlotDescriptor(SlotKind.PARAM, scope.scope_id, var_name))
    for desc in descs:
        slot = output.intern._slot_map.get(desc)
        if slot is not None and (val := output.pt_solver.get_slot_val(slot)) != ProductLatticeVal.bottom():
            return val
    return ProductLatticeVal.bottom()
def _atom_is_safe_setattr_recv(desc: AtomDescriptor, protected_cls: str | None) -> bool:
    if desc.kind is not AtomKind.INSTANCE:
        return False
    return protected_cls is None or _dot(desc.class_qualname or "") != _dot(protected_cls)
def _is_benign_instance_setattr(output: SessionOutput, site_id: StmtId, protected_cls: str | None) -> bool:
    found = _locate_stmt(output, site_id)
    if found is None or not isinstance(found[1], ir.IRCallStmt):
        return False
    scope, call = found
    if not call.pos_args or call.pos_args[0][1]:
        return False
    bval = _local_var_slot_val(output, scope, call.pos_args[0][0])
    if not (bval.v_exact and bval.is_closed_exact()):
        return False
    return all(_atom_is_safe_setattr_recv(output.intern.get_atom(AtomId(a)), protected_cls) for a in bval.v_exact)
def _compute_module_untampered(tamper: TamperIndexView, module: str, output: SessionOutput | None, protected_cls: str | None) -> bool:
    if tamper.has_pep562_hook(module) or tamper.has_escaped_globals(module) or tamper.has_sys_modules_write(module):
        return False
    dyn_sites = tamper.get_dyn_attr_write_sites(module)
    if not dyn_sites:
        return True
    return output is not None and all(_is_benign_instance_setattr(output, site, protected_cls) for site in dyn_sites)
def is_module_untampered(tamper: TamperIndexView, module: str, *, output: SessionOutput | None = None, protected_cls: str | None = None) -> bool:
    """Verify module absence of PEP 562, globals escape, sys.modules, or class setattr tamper."""
    if output is not None and tamper is output.tamper_indexer:
        cache = _session_cache(output)
        key = (module, _dot(protected_cls) if protected_cls is not None else None)
        if key not in cache.untampered_memo:
            cache.untampered_memo[key] = _compute_module_untampered(tamper, module, output, protected_cls)
        return cache.untampered_memo[key]
    return _compute_module_untampered(tamper, module, output, protected_cls)
def is_publication_valid(output: SessionOutput) -> bool:
    """Confirm live solver publication and tamper epoch match the captured session."""
    pub = output._publication
    if pub is not None:
        return (
            pub.solver is output.pt_solver and pub.revision is not None
            and output.pt_solver.settled_publication() is pub.revision
            and output.tamper_indexer.current_epoch() == pub.tamper_epoch
        )
    return hasattr(output.pt_solver, "settled_publication") and output.pt_solver.settled_publication() is not None
def _merge_c3(sequences: list[list[str]]) -> tuple[str, ...] | None:
    order: list[str] = []
    active = [seq for seq in sequences if seq]
    while active:
        head = next((s[0] for s in active if all(s[0] not in o[1:] for o in active)), None)
        if head is None:
            return None
        order.append(head)
        active = [rem for seq in active if (rem := [x for x in seq if x != head])]
    return tuple(order)
def _resolve_base_class(output: SessionOutput, scopes: Mapping[str, ir.IRScopeUnit], parent: ir.IRScopeUnit, base_var: str) -> str | None:
    mod_scope = scopes.get(parent.module_qualname)
    for sc in (parent, mod_scope):
        if sc is not None:
            val = _local_var_slot_val(output, sc, base_var)
            if val.v_exact and val.is_closed_exact() and len(val.v_exact) == 1:
                atom = output.intern.get_atom(AtomId(next(iter(val.v_exact))))
                return _dot(atom.qualname) if atom.kind is AtomKind.CLASS else None
    mod_locals = mod_scope.local_vars if mod_scope is not None else frozenset()
    if base_var == "object" and "object" not in parent.local_vars and "object" not in mod_locals:
        return "builtins.object"
    return None
def _direct_mro_bases(output: SessionOutput, scopes: Mapping[str, ir.IRScopeUnit], info: tuple[ir.IRScopeUnit, ir.IRClassDef] | None) -> list[str] | None:
    if info is None or (info[1].metaclass_var, info[1].keyword_vars, info[1].decorator_vars) != (None, (), ()):
        return None
    resolved = [b for v in info[1].base_vars if (b := _resolve_base_class(output, scopes, info[0], v))]
    return (resolved or ["builtins.object"]) if len(resolved) == len(info[1].base_vars) else None
def resolve_owner_mro(output: SessionOutput, scopes: Mapping[str, ir.IRScopeUnit], owner_qualname: str) -> tuple[str, ...] | None:
    """Compute closed C3 MRO for a project class without metaclasses or class decorators."""
    cache = _session_cache(output)
    cdefs, memo = cache.class_defs, cache.mro_memo
    def visit(cls_key: str, active: frozenset[str]) -> tuple[str, ...] | None:
        if cls_key in memo or cls_key in active:
            return memo.get(cls_key)
        if (bases := _direct_mro_bases(output, scopes, cdefs.get(cls_key))) is None:
            memo[cls_key] = None
            return None
        subs = [m for b in bases if (m := visit(b, active | {cls_key})) is not None]
        merged = _merge_c3([*map(list, subs), list(bases)]) if len(subs) == len(bases) else None
        memo[cls_key] = (cls_key, *merged) if merged is not None else None
        return memo[cls_key]
    return visit(_dot(owner_qualname), frozenset())
def _matches_unadorned_member(writers: list[ir.IRStmt], cls_sc: ir.IRScopeUnit, member: ir.IRScopeUnit) -> bool:
    if len(writers) != 1 or not isinstance(writers[0], ir.IRFuncDef):
        return False
    fdef = writers[0]
    return not fdef.decorator_vars and fdef.child_scope_id == member.scope_id and cls_sc.scope_id == member.parent_scope_id
def _check_mro_chain_member(output: SessionOutput, scopes: Mapping[str, ir.IRScopeUnit], mro: Sequence[str], member: ir.IRScopeUnit) -> bool:
    short = member.qualname.rsplit(".", 1)[-1]
    for cls_name in mro:
        if cls_name == "builtins.object":
            continue
        cls_sc = scopes.get(cls_name)
        if cls_sc is None or not is_module_untampered(output.tamper_indexer, cls_sc.module_qualname, output=output, protected_cls=cls_name):
            return False
        if writers := [s for s in cls_sc.stmts if short in ir.stmt_write_vars(s)]:
            return _matches_unadorned_member(writers, cls_sc, member)
    return False
def is_valid_mro_member(output: SessionOutput, scopes: Mapping[str, ir.IRScopeUnit], owner: ir.IRScopeUnit, member: ir.IRScopeUnit) -> bool:
    """Accept direct methods or unshadowed inherited methods along a closed untampered MRO."""
    if member.parent_scope_id == owner.scope_id:
        return True
    if _session_cache(output).has_hook_changes:
        return False
    mro = resolve_owner_mro(output, scopes, owner.qualname)
    return mro is not None and _check_mro_chain_member(output, scopes, mro, member)
def _closed_singleton_class_call(output: SessionOutput, site: StmtId, owner_qual: str) -> bool:
    target_slot = output.intern._slot_map.get(ids.make_call_target_slot_desc(site))
    if target_slot is None:
        return False
    classes = output.pt_solver.get_slot_val(target_slot)
    if not (classes.is_closed_exact() and len(classes.v_exact) == 1):
        return False
    desc = output.intern.get_atom(AtomId(next(iter(classes.v_exact))))
    return desc.kind is AtomKind.CLASS and _dot(desc.qualname) == _dot(owner_qual)
def _closed_producer_contains(output: SessionOutput, site: StmtId, atom: AtomId) -> bool:
    prod_slot = output.intern._slot_map.get(ids.make_anchor_slot_desc(site))
    if prod_slot is None:
        return False
    prod_val = output.pt_solver.get_slot_val(prod_slot)
    if prod_val.is_closed_exact() and prod_val.v_exact.contains(atom):
        return True
    cls_q = _dot(output.intern.get_atom(atom).class_qualname or "")
    has_site_inst = any((d := output.intern.get_atom(AtomId(a))).alloc_stmt_id == site and _dot(d.class_qualname or "") == cls_q for a in prod_val.v_exact)
    return bool(prod_val.v_exact and has_site_inst and _closed_singleton_class_call(output, site, cls_q))
def verify_solver_allocation(output: SessionOutput, atom: AtomId, site: StmtId, owner: ir.IRScopeUnit) -> bool:
    """Validate an unqueried monomorphic allocation site directly against settled Stage-1 slots."""
    found = _locate_stmt(output, site) if site >= 0 and is_publication_valid(output) else None
    if found is None or not _closed_producer_contains(output, site, atom):
        return False
    alloc_scope, alloc_stmt = found
    for mod in (alloc_scope.module_qualname, owner.module_qualname):
        if not is_module_untampered(output.tamper_indexer, mod, output=output, protected_cls=owner.qualname):
            return False
    if isinstance(alloc_stmt, ir.IRAllocObj):
        return _dot(output.intern.get_atom(atom).class_qualname or "") == _dot(owner.qualname)
    return isinstance(alloc_stmt, ir.IRCallStmt) and _closed_singleton_class_call(output, site, owner.qualname)
def _recorded_query_allocation(output: SessionOutput, atom: AtomId, site: StmtId, owner: ir.IRScopeUnit, witness_scope: ir.IRScopeUnit | None) -> bool:
    value = output.refined_queries.get(site)
    if value is None or not value.v_exact.contains(atom):
        return False
    if witness_scope is None:
        return value.is_closed_exact()
    found = _locate_stmt(output, site)
    has_call = found is not None and found[0].scope_id == witness_scope.scope_id and isinstance(found[1], ir.IRCallStmt)
    return has_call and _closed_singleton_class_call(output, site, owner.qualname)
def _resolve_method_scopes(output: SessionOutput, scopes: Mapping[str, ir.IRScopeUnit], method: AtomDescriptor) -> tuple[AtomId, AtomDescriptor, ir.IRScopeUnit, ir.IRScopeUnit] | None:
    rid = method.receiver_atom
    if rid is None or not 0 <= rid < output.intern.atom_count():
        return None
    recv = output.intern.get_atom(rid)
    if recv.kind is not AtomKind.INSTANCE or recv.alloc_stmt_id is None:
        return None
    owner, member = scopes.get(_dot(recv.class_qualname or "")), scopes.get(_dot(method.qualname))
    if owner is None or member is None or (owner.kind, member.kind) != (ir.ScopeKind.CLASS, ir.ScopeKind.FUNCTION):
        return None
    return rid, recv, owner, member
def has_verified_bound_receiver(output: SessionOutput, scopes: Mapping[str, ir.IRScopeUnit], method: AtomDescriptor, *, witness_scope: ir.IRScopeUnit | None = None, allow_synthetic: bool = False) -> bool:
    """Verify exact or untampered-MRO receiver allocation behind a bound method target."""
    if (resolved := _resolve_method_scopes(output, scopes, method)) is None:
        return False
    rid, recv, owner, member = resolved
    site = recv.alloc_stmt_id
    assert site is not None
    if witness_scope is not None:
        return member.parent_scope_id == owner.scope_id and _recorded_query_allocation(output, rid, site, owner, witness_scope)
    if not is_valid_mro_member(output, scopes, owner, member):
        return False
    if site in output.refined_queries and _recorded_query_allocation(output, rid, site, owner, None):
        return True
    if site >= 0:
        return verify_solver_allocation(output, rid, site, owner)
    return allow_synthetic and site <= -2 and is_module_untampered(output.tamper_indexer, owner.module_qualname, output=output, protected_cls=owner.qualname)
def _coarse_atom_targets(atom: AtomDescriptor, canonical: Callable[[str], str], method_lookup: _MethodLookup | None) -> set[str]:
    if atom.kind in (AtomKind.FUNCTION, AtomKind.BOUND_METHOD):
        return {canonical(atom.qualname)}
    cls_name = _dot(atom.qualname if atom.kind is AtomKind.CLASS else (atom.class_qualname or ""))
    if atom.kind is AtomKind.CLASS:
        hooks = {m for h in ("__new__", "__init__") if method_lookup and (m := method_lookup(cls_name, h))}
        return {canonical(atom.qualname), *hooks}
    call_m = method_lookup(cls_name, "__call__") if method_lookup is not None else None
    return {call_m} if call_m is not None else set()
def _is_verified_project_fn(output: SessionOutput, scopes: Mapping[str, ir.IRScopeUnit], scope: ir.IRScopeUnit | None, refined: Sequence[_Candidate]) -> bool:
    if scope is None or not is_module_untampered(output.tamper_indexer, scope.module_qualname, output=output):
        return False
    return all((sc := scopes.get(_dot(a.qualname))) is not None and sc.kind is ir.ScopeKind.FUNCTION for a, _ in refined)
def _valid_refined_candidates(refined: Sequence[_Candidate], coarse: Sequence[_Candidate], project_ok: bool) -> bool:
    allowed = (AtomKind.FUNCTION, AtomKind.BOUND_METHOD)
    ok_ref = all(tag == "Exact" and atom.kind in allowed for atom, tag in refined)
    return ok_ref and (project_ok or all(atom.kind in _COARSE_CALL_KINDS for atom, _ in coarse))
def _can_allow_synthetic(output: SessionOutput, scope: ir.IRScopeUnit | None, refined: Sequence[_Candidate], coarse: Sequence[_Candidate]) -> bool:
    if scope is None or not is_module_untampered(output.tamper_indexer, scope.module_qualname, output=output):
        return False
    return {a for a, _ in refined} <= {a for a, _ in coarse}
def project_call_targets(output: SessionOutput, scopes: Mapping[str, ir.IRScopeUnit], value: ProductLatticeVal, refined: Sequence[_Candidate], coarse: Sequence[_Candidate], canonical: Callable[[str], str], *, consumer_scope: ir.IRScopeUnit | None = None, method_lookup: _MethodLookup | None = None) -> tuple[frozenset[str], frozenset[str]] | None:
    """Project closed-exact call targets across mixed FUNCTION/BOUND_METHOD/CLASS/INSTANCE sets."""
    proj_ok = _is_verified_project_fn(output, scopes, consumer_scope, refined)
    if not (value.v_exact and value.is_closed_exact() and refined) or not _valid_refined_candidates(refined, coarse, proj_ok):
        return None
    allow_syn = _can_allow_synthetic(output, consumer_scope, refined, coarse)
    for atom, _ in refined:
        if atom.kind is AtomKind.BOUND_METHOD and not has_verified_bound_receiver(output, scopes, atom, allow_synthetic=allow_syn):
            return None
    selected = frozenset(canonical(atom.qualname) for atom, _ in refined)
    coarse_all = frozenset().union(*(_coarse_atom_targets(a, canonical, method_lookup) for a, _ in coarse))
    return (selected, coarse_all - selected) if (selected <= coarse_all or proj_ok) else None
def _overlay_receivers(output: SessionOutput, ov: ModeACallOverlay) -> tuple[_Candidate, ...] | None:
    if not (ov.allocations and ov.raw.is_closed_exact()):
        return None
    return tuple((output.intern.get_atom(aid), "Exact") for _, aid, _, _ in ov.allocations)
def _cval_receivers(output: SessionOutput, cval: ProductLatticeVal | None) -> tuple[_Candidate, ...] | None:
    if cval is None or not (cval.v_exact and cval.is_closed_exact()):
        return None
    exact = tuple(cval.v_exact)
    rids = [r for a in exact if (r := output.intern.get_atom(AtomId(a)).receiver_atom) is not None]
    return tuple((output.intern.get_atom(r), "Exact") for r in rids) if len(rids) == len(exact) else None
def load_call_receivers(output: SessionOutput, site: StmtId | None, has_refined_callees: bool, fallback_cval: ProductLatticeVal | None = None) -> tuple[_Candidate, ...] | None:
    """Project verified bound-method receiver atoms onto an immediately preceding IRLoadAttr."""
    if site is None or not has_refined_callees:
        return None
    ov = output.mode_a_overlays.get(site)
    if ov is not None and (not ov.raw.is_closed_exact() or ov.allocations):
        return _overlay_receivers(output, ov)
    return _cval_receivers(output, output.call_target_refinements.get(site)) or _cval_receivers(output, fallback_cval)
def _trace_single_writer(var_name: str, shared: frozenset[str], writers: Mapping[str, Sequence[ir.IRStmt]]) -> ir.IRStmt | None:
    cur, seen = var_name, set[str]()
    while cur not in seen and cur not in shared:
        seen.add(cur)
        ws = writers.get(cur, ())
        if len(ws) != 1:
            return None
        if not isinstance(ws[0], ir.IRCopyVar):
            return ws[0]
        if ws[0].may_read_unbound:
            return None
        cur = ws[0].source
    return None
def _build_scope_single_writers(scope: ir.IRScopeUnit) -> dict[str, ir.IRStmt]:
    shared = frozenset(scope.global_vars | scope.cell_vars | scope.free_vars)
    writers: dict[str, list[ir.IRStmt]] = {}
    for st in scope.stmts:
        for w in ir.stmt_write_vars(st):
            writers.setdefault(w, []).append(st)
    return {v: st for v in writers if (st := _trace_single_writer(v, shared, writers)) is not None}
def _cached_single_writer(cache: _SessionProjCache, scope: ir.IRScopeUnit, var_name: str) -> ir.IRStmt | None:
    if scope.scope_id not in cache.single_writers:
        cache.single_writers[scope.scope_id] = _build_scope_single_writers(scope)
    return cache.single_writers[scope.scope_id].get(var_name)
def _single_writer_query(cache: _SessionProjCache, output: SessionOutput, scope: ir.IRScopeUnit, var_name: str) -> ProductLatticeVal | None:
    if not output.refined_queries:
        return None
    writer = _cached_single_writer(cache, scope, var_name)
    rq = output.refined_queries.get(writer.stmt_id) if writer is not None else None
    return rq if rq is not None and rq.v_exact and rq.is_closed_exact() else None
def resolve_refined_local_var(output: SessionOutput, scope: ir.IRScopeUnit, var_name: str, coarse_vals: Sequence[ProductLatticeVal]) -> ProductLatticeVal | None:
    """Unwrap single-writer IRCopyVar chains to recover closed-exact local refinements."""
    if not output.refined_queries:
        return None
    cache = _session_cache(output)
    if not is_module_untampered(output.tamper_indexer, scope.module_qualname, output=output):
        return None
    rq = _single_writer_query(cache, output, scope, var_name)
    if rq is None:
        return None
    known = {a for v in coarse_vals for a in v.all_known_atoms()}
    return rq if set(rq.v_exact).issubset(known) else None
def _fallback_site_callable_query(output: SessionOutput, site: StmtId) -> ProductLatticeVal | None:
    ct = output.call_target_refinements.get(site)
    if ct is not None and ct.v_exact and ct.is_closed_exact():
        return ct
    rq = output.refined_queries.get(site)
    if rq is None or not (rq.v_exact and rq.is_closed_exact()):
        return None
    if not all(output.intern.get_atom(AtomId(a)).kind in _COARSE_CALL_KINDS for a in rq.v_exact):
        return None
    anc = output.intern._slot_map.get(ids.make_call_target_slot_desc(site))
    if anc is None:
        return rq
    coarse_known = set(output.pt_solver.get_slot_val(anc).all_known_atoms())
    return rq if set(rq.v_exact).issubset(coarse_known) else None
def resolve_consumer_call_value(output: SessionOutput, scope: ir.IRScopeUnit, site: StmtId) -> ProductLatticeVal | None:
    """Recover closed-exact callable refinement on a callsite's func_var when untampered."""
    if not (output.refined_queries or output.call_target_refinements):
        return None
    cache = _session_cache(output)
    if cache.has_hook_changes or not is_module_untampered(output.tamper_indexer, scope.module_qualname, output=output):
        return None
    found = cache.stmt_by_id.get(site)
    if found is None or found[0].scope_id != scope.scope_id or not isinstance(found[1], ir.IRCallStmt):
        return None
    return _single_writer_query(cache, output, scope, found[1].func_var) or _fallback_site_callable_query(output, site)
def _class_lacks_attr_interceptor(cache: _SessionProjCache, cls_sc: ir.IRScopeUnit | None, attr_name: str) -> bool:
    if cls_sc is None:
        return False
    key = (cls_sc.scope_id, attr_name)
    if key not in cache.clean_attr_memo:
        written = {w for s in cls_sc.stmts for w in ir.stmt_write_vars(s)}
        cache.clean_attr_memo[key] = written.isdisjoint(_INTERCEPT_DUNDERS) and not any(
            isinstance(s, ir.IRFuncDef) and s.target_var == attr_name and s.decorator_vars for s in cls_sc.stmts
        )
    return cache.clean_attr_memo[key]
def _receiver_classes_clean_for_attr(output: SessionOutput, scopes: Mapping[str, ir.IRScopeUnit], atoms: Sequence[AtomId], attr_name: str) -> bool:
    cache = _session_cache(output)
    for aid in atoms:
        desc = output.intern.get_atom(aid)
        mro = resolve_owner_mro(output, scopes, desc.class_qualname) if desc.kind is AtomKind.INSTANCE and desc.class_qualname else None
        if mro is None or not all(_class_lacks_attr_interceptor(cache, scopes.get(c), attr_name) for c in mro if c != "builtins.object"):
            return False
    return True
def _field_atom_pool(
    output: SessionOutput, scope: ir.IRScopeUnit, stmt: ir.IRLoadAttr, atoms: Sequence[AtomId],
    fields: Mapping[AtomId, Mapping[str, Sequence[SlotId]]], coarse: ProductLatticeVal,
    combine_fn: Callable[[Iterable[ProductLatticeVal]], ProductLatticeVal], value_fn: Callable[[Iterable[SlotId]], ProductLatticeVal],
) -> set[int]:
    wild = combine_fn(value_fn(fields.get(a, {}).get("*", ())) for a in atoms)
    tgt_val = _local_var_slot_val(output, scope, stmt.target)
    return set(coarse.all_known_atoms()) | set(wild.all_known_atoms()) | set(tgt_val.all_known_atoms())
def _exact_recv_field_ok(
    recv: ProductLatticeVal, refined: ProductLatticeVal, atoms: Sequence[AtomId],
    fields: Mapping[AtomId, Mapping[str, Sequence[SlotId]]], coarse: ProductLatticeVal,
    value_fn: Callable[[Iterable[SlotId]], ProductLatticeVal],
) -> bool | None:
    if not (recv.v_exact and recv.is_closed_exact()):
        return None
    if not all(value_fn(fields.get(a, {}).get("*", ())).is_closed_exact() for a in atoms):
        return None
    return refined.v_exact.issubset(coarse.v_exact)
def _valid_closed_field_query(output: SessionOutput, stmt: ir.IRStmt) -> ProductLatticeVal | None:
    rq = output.refined_queries.get(stmt.stmt_id) if isinstance(stmt, ir.IRLoadAttr) else None
    return rq if rq is not None and rq.v_exact and rq.is_closed_exact() else None
def resolve_refined_field_load(
    output: SessionOutput, scope: ir.IRScopeUnit, stmt: ir.IRStmt, recv: ProductLatticeVal,
    fields: Mapping[AtomId, Mapping[str, Sequence[SlotId]]], combine_fn: Callable[[Iterable[ProductLatticeVal]], ProductLatticeVal],
    value_fn: Callable[[Iterable[SlotId]], ProductLatticeVal], scopes: Mapping[str, ir.IRScopeUnit],
) -> ProductLatticeVal | None:
    """Project closed-exact IRLoadAttr refinements across exact or consumer-closed receivers."""
    if not output.refined_queries:
        return None
    refined, atoms = _valid_closed_field_query(output, stmt), tuple(map(AtomId, recv.all_known_atoms()))
    if refined is None or not atoms:
        return None
    assert isinstance(stmt, ir.IRLoadAttr)
    coarse = combine_fn(value_fn(fields.get(a, {}).get(stmt.attr_name, ())) for a in atoms)
    if (fast := _exact_recv_field_ok(recv, refined, atoms, fields, coarse, value_fn)) is not None:
        return refined if fast else None
    if not is_module_untampered(output.tamper_indexer, scope.module_qualname, output=output):
        return None
    if not _receiver_classes_clean_for_attr(output, scopes, atoms, stmt.attr_name):
        return None
    pool = _field_atom_pool(output, scope, stmt, atoms, fields, coarse, combine_fn, value_fn)
    return refined if set(refined.v_exact).issubset(pool) else None
