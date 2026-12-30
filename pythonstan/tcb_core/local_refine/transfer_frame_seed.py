"""Seed scoped local frames and revalidate their native initialization."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from itertools import chain
from typing import TYPE_CHECKING, TypeAlias

from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import ir_nodes as ir, protocols as contracts
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as _Val
from pythonstan.tcb_core.local_refine import (
    interproc_slice_runner as interproc,
    local_state as ls,
)
from pythonstan.tcb_core.local_refine.domains import dict_view_domain as dictionaries
from pythonstan.tcb_core.options import TracePartitionMode
from pythonstan.utils.immutable_map import (
    ImmutableMap,
    ImmutableSet,
    MapBackendKind,
    immutable_map_from_pairs,
)

if TYPE_CHECKING:
    from pythonstan.tcb_core.local_refine.transfer_engine import _Flow, _Transfer


_State: TypeAlias = ls.LocalExecState
_Scope: TypeAlias = ir.IRScopeUnit
_Stmt: TypeAlias = ir.IRStmt
_PathHistory: TypeAlias = tuple[cfg.StmtId | cfg.EdgeGuardSpec, ...]
_DICT_SEAL: str = "$dict_closed"


def _port(intern: ids.SessionInternTable, kind: ids.OpenPortKind, site: cfg.StmtId) -> _Val:
    return _Val.from_open_port(intern.intern_port(ids.OpenBoundaryPort(kind, site)))


def _guard_stmt_ids(history: _PathHistory) -> tuple[cfg.StmtId, ...]:
    return tuple(
        entry.jump_stmt_id if isinstance(entry, cfg.EdgeGuardSpec) else entry for entry in history
    )


def _has_signed_history(state: _State) -> bool:
    return bool(state.path_guards) and isinstance(state.path_guards[-1], cfg.EdgeGuardSpec)


def _trace_only_guards(state: _State) -> _State:
    if not _has_signed_history(state):
        return state
    return replace(state, path_guards=_guard_stmt_ids(state.path_guards))


def _statement_block(graph: cfg.ControlFlowGraph, site: cfg.StmtId) -> cfg.BasicBlock | None:
    block = graph.block_index.get(cfg.BlockId(site))
    return block if block is not None and block.stmts == (site,) else None


def _parameter_names(scope: _Scope) -> frozenset[str]:
    signature = scope.param_sig
    if signature is None:
        return frozenset()
    names = (
        *signature.posonly_params,
        *signature.pos_or_kw_params,
        *signature.kwonly_params,
        signature.vararg_name,
        signature.kwarg_name,
    )
    return frozenset(name for name in names if name is not None)


def _entry_parameters(scope: _Scope) -> frozenset[tuple[cfg.ScopeId, str]]:
    rebound = {name for stmt in scope.stmts for name in ir.stmt_write_vars(stmt)}
    captured = {name for name, _ in (*scope.cell_bindings, *scope.free_bindings)}
    unstable = rebound | captured | scope.cell_vars | scope.free_vars | scope.global_vars
    return frozenset((scope.scope_id, name) for name in _parameter_names(scope) - unstable)


_ENTRY_FRAME_DISCARD = interproc.discard_scope_frame
_ENTRY_FRAME_PUT = ImmutableMap.put
_ENTRY_FRAME_REMOVE = ImmutableMap.remove


def _native_frame_names(scope: _Scope, site: cfg.StmtId) -> bool:
    return (
        type(scope) is _Scope
        and type(scope.scope_id) is int
        and type(site) is int
        and type(scope.local_vars) is frozenset
        and type(scope.global_vars) is frozenset
        and all(type(name) is str for name in chain(scope.local_vars, scope.global_vars))
    )


def _native_entry_frame(
    flow: _Flow, blank: _State, native_entry_methods: Callable[[_Transfer], bool]
) -> _State | None:
    """Batch-initialize the invocation's fresh frame under its actual native producers."""
    scope, machine, site = flow.scope, flow.machine, flow.query.root_query_stmt
    if (
        not native_entry_methods(machine)
        or interproc.discard_scope_frame is not _ENTRY_FRAME_DISCARD
        or ImmutableMap.put is not _ENTRY_FRAME_PUT
        or ImmutableMap.remove is not _ENTRY_FRAME_REMOVE
        or any((len(blank.env_map), len(blank.scalar_map), blank.path_guards))
        or not _native_frame_names(scope, site)
    ):
        return None
    unbound = _port(machine.intern, ids.OpenPortKind.UNBOUND_LOCAL, site)
    names = sorted(scope.local_vars - scope.global_vars)
    if not names:
        return blank
    entries = (((scope.scope_id, name), unbound) for name in names)
    hamt = blank.env_map.backend_kind() is MapBackendKind.C_HAMT
    return replace(blank, env_map=immutable_map_from_pairs(entries, prefer_c_hamt=hamt))


def _only_unresolved_param_ports(value: _Val, intern: ids.SessionInternTable) -> bool:
    if not value.v_exact or value.v_heur:
        return False
    return all(
        intern.get_port(ids.PortId(p)).kind is ids.OpenPortKind.UNRESOLVED_PARAM
        for p in value.omega_open
    )


def _params_only_unresolved(
    scope: _Scope, intern: ids.SessionInternTable, view: contracts.PointsToGraphView
) -> bool:
    for name in _parameter_names(scope):
        slot = intern._slot_map.get(ids.SlotDescriptor(ids.SlotKind.PARAM, scope.scope_id, name))
        if slot is None or not _only_unresolved_param_ports(view.get_slot_val(slot), intern):
            return False
    return True


def _sole_script_closed_callers(
    scope: _Scope, machine: _Transfer, view: contracts.PointsToGraphView
) -> bool:
    symbols, parent = machine.symbols, scope.parent_scope_id
    if symbols is None or parent is None or scope.kind is not ir.ScopeKind.FUNCTION:
        return False
    callers = view.callers_of_scope(scope.scope_id)
    if not callers or any(cid != parent for cid, _ in callers):
        return False
    mods = [
        s for s in symbols.scope_ids_in_project()
        if symbols.get_scope_unit(s).kind is ir.ScopeKind.MODULE
    ]
    has_cls = any(isinstance(s, ir.IRClassDef) for s in symbols.get_scope_unit(parent).stmts)
    return mods == [parent] and has_cls and _params_only_unresolved(scope, machine.intern, view)


def _is_fine_partition_mode(machine: _Transfer) -> bool:
    return machine.options.trace_partition_mode in (
        TracePartitionMode.GALOIS_STRAT_GUIDED,
        TracePartitionMode.UNIFORM_FULL,
    )


def _collect_seedable_param_vals(
    scope: _Scope, params: Sequence[str], machine: _Transfer, view: contracts.PointsToGraphView
) -> list[_Val] | None:
    vals: list[_Val] = []
    for name in params:
        slot = machine.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.PARAM, scope.scope_id, name))
        val = view.get_slot_val(slot)
        seedable = val.is_closed_exact() or _only_unresolved_param_ports(val, machine.intern)
        if val.v_exact.is_empty() or not seedable:
            return None
        vals.append(val)
    return vals


def _is_monomorphic_singleton_vals(vals: Sequence[_Val]) -> bool:
    return all(v.is_closed_exact() and len(v.v_exact) == 1 for v in vals)


def _closed_internal_params(
    scope: _Scope, machine: _Transfer, view: contracts.PointsToGraphView
) -> bool:
    mode = machine.options.trace_partition_mode
    if mode is TracePartitionMode.HEURISTIC_FIXED:
        return False
    params = _parameter_names(scope)
    if not params or scope.kind is not ir.ScopeKind.FUNCTION:
        return False
    callers = view.callers_of_scope(scope.scope_id)
    vals = _collect_seedable_param_vals(scope, params, machine, view) if callers else None
    if vals is None:
        return False
    if mode is TracePartitionMode.UNPARTITIONED:
        return len(callers) == 1 and _is_monomorphic_singleton_vals(vals)
    return all(v.is_closed_exact() for v in vals) or any(len(v.v_exact) >= 2 for v in vals)


def _unmutated_init_attrs(symbols: contracts.SymbolIndexView) -> frozenset[str]:
    init_attrs, mutated_outside = set[str](), set[str]()
    for sid in symbols.scope_ids_in_project():
        unit = symbols.get_scope_unit(sid)
        in_init = unit.kind is ir.ScopeKind.FUNCTION and unit.qualname.endswith(".__init__")
        for stmt in unit.stmts:
            if isinstance(stmt, ir.IRStoreAttr):
                (init_attrs if in_init else mutated_outside).add(stmt.attr_name)
    return frozenset(init_attrs - mutated_outside)


def _has_any_subscript_stores(symbols: contracts.SymbolIndexView) -> bool:
    for sid in symbols.scope_ids_in_project():
        if any(isinstance(s, ir.IRStoreSubscr) for s in symbols.get_scope_unit(sid).stmts):
            return True
    return False


def _locate_dict_alloc(
    scopes: Sequence[_Scope], site: cfg.StmtId | None
) -> tuple[_Scope, ir.IRAllocObj] | None:
    if site is None or site < 0:
        return None
    for unit in scopes:
        for stmt in unit.stmts:
            if stmt.stmt_id == site and isinstance(stmt, ir.IRAllocObj):
                return unit, stmt
    return None


def _dict_literal_pairs(
    alloc_scope: _Scope, stmt: ir.IRAllocObj, machine: _Transfer, view: contracts.PointsToGraphView
) -> list[tuple[_Val, _Val]] | None:
    if len(stmt.key_vars) != len(stmt.elem_vars):
        return None
    pairs: list[tuple[_Val, _Val]] = []
    for kvar, evar in zip(stmt.key_vars, stmt.elem_vars, strict=True):
        kv = view.get_slot_val(machine.intern.intern_slot(ids.make_var_slot_desc(alloc_scope.scope_id, kvar)))
        ev = view.get_slot_val(machine.intern.intern_slot(ids.make_var_slot_desc(alloc_scope.scope_id, evar)))
        if not (kv.is_closed_exact() and kv.v_exact and ev.is_closed_exact() and ev.v_exact):
            return None
        pairs.append((kv, ev))
    return pairs


def _seed_immutable_dict_atom(
    state: _State, dict_atom: ids.AtomId, allowed_scopes: Sequence[_Scope],
    machine: _Transfer, view: contracts.PointsToGraphView,
) -> _State:
    found = _locate_dict_alloc(allowed_scopes, machine.intern.get_atom(dict_atom).alloc_stmt_id)
    if found is None or dict_atom in state.dict_map:
        return state
    wild = view.get_slot_val(machine.intern.intern_slot(ids.make_field_slot_desc(dict_atom, None)))
    if wild != _Val.bottom():
        return state
    pairs = _dict_literal_pairs(found[0], found[1], machine, view)
    if pairs is None:
        return state
    shape = dictionaries.DictMapVal.from_literal_pairs(pairs, machine.options, machine.norm, machine.intern)
    if shape is None or shape.unknown_key_val != _Val.bottom():
        return state
    empty_ev: ImmutableSet[ls.WriteEventId] = ImmutableSet.empty()
    heap = state.heap_ver_map.put(ls.FieldSlotKey(dict_atom, "tuple_idx", _DICT_SEAL), (_Val.bottom(), empty_ev))
    for sig, entry in shape.entries.items():
        if entry.presence & dictionaries.Presence.PRESENT:
            heap = heap.put(ls.FieldSlotKey(dict_atom, "const_key", repr(sig.payload)), (entry.value, empty_ev))
    return replace(state, dict_map=state.dict_map.put(dict_atom, shape), heap_ver_map=heap)


def _slice_allowed_scopes(
    symbols: contracts.SymbolIndexView, included: Sequence[cfg.ScopeId]
) -> tuple[_Scope, ...]:
    seen, out = set[cfg.ScopeId](), list[_Scope]()
    for sid in included:
        if sid not in seen:
            seen.add(sid)
            unit = symbols.get_scope_unit(sid)
            out.append(unit)
            if unit.parent_scope_id is not None and unit.parent_scope_id not in seen:
                seen.add(unit.parent_scope_id)
                out.append(symbols.get_scope_unit(unit.parent_scope_id))
    return tuple(out)


def _seed_one_instance_attrs(
    aid: ids.AtomId, ro_attrs: frozenset[str], machine: _Transfer, view: contracts.PointsToGraphView,
    heap: ImmutableMap[ls.FieldSlotKey, tuple[_Val, ImmutableSet[ls.WriteEventId]]], dict_atoms: set[ids.AtomId],
) -> ImmutableMap[ls.FieldSlotKey, tuple[_Val, ImmutableSet[ls.WriteEventId]]]:
    wild = view.get_slot_val(machine.intern.intern_slot(ids.make_field_slot_desc(aid, None)))
    if wild != _Val.bottom():
        return heap
    empty_ev: ImmutableSet[ls.WriteEventId] = ImmutableSet.empty()
    for attr in ro_attrs:
        fval = view.get_slot_val(machine.intern.intern_slot(ids.make_field_slot_desc(aid, attr)))
        if fval != _Val.bottom() and fval.is_closed_exact():
            heap = heap.put(ls.FieldSlotKey(aid, "attr", attr), (fval, empty_ev))
            for fa in fval.v_exact:
                fa_id = ids.AtomId(fa)
                if machine.intern.get_atom(fa_id).class_qualname == "builtins.dict":
                    dict_atoms.add(fa_id)
    return heap


def _collect_module_dicts(allowed_scopes: Sequence[_Scope], intern: ids.SessionInternTable) -> set[ids.AtomId]:
    out: set[ids.AtomId] = set()
    for unit in allowed_scopes:
        if unit.kind is ir.ScopeKind.MODULE:
            for stmt in unit.stmts:
                if isinstance(stmt, ir.IRAllocObj) and stmt.alloc_kind == "dict":
                    out.add(
                        intern.intern_atom(
                            ids.AtomDescriptor(ids.AtomKind.INSTANCE, "builtins.dict", stmt.stmt_id, "builtins.dict")
                        )
                    )
    return out


def _param_exact_atoms(state: _State) -> tuple[ids.AtomId, ...]:
    found: set[ids.AtomId] = set()
    for _, val in state.env_map.items():
        if val.v_heur.is_empty():
            for raw in val.v_exact:
                found.add(ids.AtomId(raw))
    return tuple(sorted(found))


def _seed_param_instances(
    state: _State, ro_attrs: frozenset[str], machine: _Transfer,
    view: contracts.PointsToGraphView, dict_atoms: set[ids.AtomId],
) -> _State:
    heap, live = state.heap_ver_map, state.live_class_map
    for aid in _param_exact_atoms(state):
        desc = machine.intern.get_atom(aid)
        if desc.kind is not ids.AtomKind.INSTANCE or not desc.class_qualname:
            continue
        if desc.class_qualname == "builtins.dict":
            dict_atoms.add(aid)
            continue
        if not desc.class_qualname.startswith("builtins."):
            cls_atom = machine.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, desc.class_qualname))
            live = live.put(aid, bitset_from_ints((cls_atom,)))
        heap = _seed_one_instance_attrs(aid, ro_attrs, machine, view, heap, dict_atoms)
    return replace(state, heap_ver_map=heap, live_class_map=live)


def _seed_readonly_heap_facts(
    state: _State, included_scopes: Sequence[cfg.ScopeId],
    machine: _Transfer, view: contracts.PointsToGraphView,
) -> _State:
    symbols = machine.symbols
    if symbols is None:
        return state
    allowed_scopes = _slice_allowed_scopes(symbols, included_scopes)
    dict_atoms = _collect_module_dicts(allowed_scopes, machine.intern)
    state = _seed_param_instances(state, _unmutated_init_attrs(symbols), machine, view, dict_atoms)
    if dict_atoms and not _has_any_subscript_stores(symbols):
        for da in sorted(dict_atoms):
            state = _seed_immutable_dict_atom(state, da, allowed_scopes, machine, view)
    return state


def _write_seeded_params(
    seeded: _State, scope: _Scope, machine: _Transfer, view: contracts.PointsToGraphView, sole: bool
) -> _State:
    for name in sorted(_parameter_names(scope)):
        descriptor = ids.SlotDescriptor(ids.SlotKind.PARAM, scope.scope_id, name)
        value = view.get_slot_val(machine.intern.intern_slot(descriptor))
        if sole:
            value = _Val(v_exact=value.v_exact)
        if value != _Val.bottom():
            seeded = machine.write(seeded, scope, name, value)
    return seeded


def _can_seed_closed_heap(scope: _Scope, machine: _Transfer, closed: bool, internal: bool) -> bool:
    if internal:
        return True
    if not closed:
        return False
    if _is_fine_partition_mode(machine):
        return True
    if machine.options.trace_partition_mode is not TracePartitionMode.UNPARTITIONED:
        return False
    return bool(_parameter_names(scope))


def _seed_guarded_frame(
    flow: _Flow, view: contracts.PointsToGraphView, blank: _State,
    native_entry_frame: Callable[[_Flow, _State], _State | None],
) -> _State:
    scope, machine = flow.scope, flow.machine
    seeded = native_entry_frame(flow, blank) or machine.fresh_frame(blank, scope, flow.query.root_query_stmt)
    closed = view.is_all_callers_closed(scope.scope_id)
    sole = not closed and _sole_script_closed_callers(scope, machine, view)
    internal = not closed and not sole and _closed_internal_params(scope, machine, view)
    if not (closed or sole or internal):
        return seeded
    seeded = _write_seeded_params(seeded, scope, machine, view, sole)
    if _can_seed_closed_heap(scope, machine, closed, internal):
        return _seed_readonly_heap_facts(seeded, flow.query.included_scopes, machine, view)
    return seeded


def _seed_unsigned_locals(
    state: _State, flow: _Flow, view: contracts.PointsToGraphView
) -> _State:
    scope, machine = flow.scope, flow.machine
    sole = _sole_script_closed_callers(scope, machine, view)
    internal = not sole and _closed_internal_params(scope, machine, view)
    entry_params = {n for _, n in _entry_parameters(scope)} if (sole or internal) else set[str]()
    for name in sorted(scope.global_vars | scope.local_vars | entry_params):
        if name in entry_params:
            desc = ids.SlotDescriptor(ids.SlotKind.PARAM, scope.scope_id, name)
            raw = view.get_slot_val(machine.intern.intern_slot(desc))
            value = _Val(v_exact=raw.v_exact) if (sole and _only_unresolved_param_ports(raw, machine.intern)) else raw
        else:
            value = view.get_slot_val(machine.intern.intern_slot(ids.make_var_slot_desc(scope.scope_id, name)))
        if value != _Val.bottom():
            state = machine.write(state, scope, name, value)
    return _seed_readonly_heap_facts(state, flow.query.included_scopes, machine, view) if internal else state


def _seed_slice_state(
    flow: _Flow, view: contracts.PointsToGraphView,
    seed_guarded_frame: Callable[[_Flow, contracts.PointsToGraphView, _State], _State],
) -> _State:
    machine = flow.machine
    state = _State(*(ImmutableMap.empty(),) * 6)
    if flow.signed_guards or machine.context_factory is not None:
        state = seed_guarded_frame(flow, view, state)
    else:
        state = _seed_unsigned_locals(state, flow, view)
    atoms = (ids.AtomId(a) for _, value in state.env_map.items() for a in value.all_known_atoms())
    loop_sites: frozenset[cfg.StmtId] = frozenset()
    counts = (
        (atom, ls.initial_atom_alloc_count(machine.intern.get_atom(atom), loop_sites))
        for atom in atoms
    )
    return replace(state, alloc_counts=immutable_map_from_pairs(counts))
