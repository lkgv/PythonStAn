"""Full PEP-570 argument binding (*args, **kwargs, defaults, pos-only) and functools.partial transfer."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, TypeAlias

from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as _Val
from pythonstan.tcb_core.local_refine import (
    interproc_slice_runner as interproc,
    local_state as ls,
)
from pythonstan.tcb_core.local_refine.domains import (
    dict_view_domain as dictionaries,
    tuple_seq_domain as sequence,
)
from pythonstan.tcb_core.local_refine.transfer_async_gen import _Raises
from pythonstan.utils.immutable_map import ImmutableSet

if TYPE_CHECKING:
    from pythonstan.tcb_core.local_refine.transfer_engine import _Transfer

_State: TypeAlias = ls.LocalExecState
_Scope: TypeAlias = ir.IRScopeUnit


def _unpack_seq_arg(state: _State, val: _Val) -> list[_Val] | None:
    aid = ls._unique_exact(val) if val.is_closed_exact() else None
    tshape = state.tuple_map.get(aid) if aid is not None else None
    if tshape is None or tshape.summary is not None or len(tshape.exact_alts) != 1:
        return None
    return list(tshape.exact_alts[0].elems)


def _extract_dict_shape_entries(dshape: dictionaries.DictMapVal) -> list[tuple[str, _Val]] | None:
    out: list[tuple[str, _Val]] = []
    for sig, entry in dshape.entries.items():
        if not isinstance(sig.payload, str):
            return None
        if entry.presence is dictionaries.Presence.ABSENT:
            continue
        if entry.presence is not dictionaries.Presence.PRESENT:
            return None
        out.append((sig.payload, entry.value))
    return out


def _unpack_kw_arg(machine: _Transfer, state: _State, val: _Val) -> list[tuple[str, _Val]] | None:
    aid = ls._unique_exact(val) if val.is_closed_exact() else None
    if aid is None or machine.intern.get_atom(aid).class_qualname != "builtins.dict":
        return None
    dshape = state.dict_map.get(aid)
    if dshape is not None and dshape.unknown_key_val == _Val.bottom():
        return _extract_dict_shape_entries(dshape)
    return _unpack_heap_const_dict(state, aid)


def _unquote_const_key(label: str) -> str | None:
    if len(label) >= 2 and label[0] == label[-1] and label[0] in ("'", '"'):
        return label[1:-1]
    return None


def _unpack_heap_const_dict(state: _State, aid: ids.AtomId) -> list[tuple[str, _Val]] | None:
    if ls.FieldSlotKey(aid, "any_key", "*") in state.heap_ver_map:
        return None
    out: list[tuple[str, _Val]] = []
    for fk, (fval, _) in state.heap_ver_map.items():
        if fk.owner_atom == aid and fk.key_kind == "const_key":
            unquoted = _unquote_const_key(fk.key_label)
            if unquoted is not None:
                out.append((unquoted, fval))
    return out or None


def _expand_pos_operands(
    machine: _Transfer, state: _State, caller: _Scope,
    pos_args: Sequence[tuple[str, bool]], site: cfg.StmtId,
) -> list[_Val] | None:
    pos_out: list[_Val] = []
    for name, starred in pos_args:
        val = machine.read(state, caller, name, site)
        if not starred:
            pos_out.append(val)
            continue
        elems = _unpack_seq_arg(state, val)
        if elems is None:
            return None
        pos_out.extend(elems)
    return pos_out


def _expand_kw_operands(
    machine: _Transfer, state: _State, caller: _Scope,
    kw_args: Sequence[tuple[str | None, str]], site: cfg.StmtId,
) -> dict[str, _Val] | None:
    kw_out: dict[str, _Val] = {}
    for key, name in kw_args:
        val = machine.read(state, caller, name, site)
        if key is not None:
            if key in kw_out:
                return None
            kw_out[key] = val
            continue
        items = _unpack_kw_arg(machine, state, val)
        if items is None or any(k in kw_out for k, _ in items):
            return None
        kw_out.update(items)
    return kw_out


def expand_call_operands(
    machine: _Transfer, state: _State, caller: _Scope,
    pos_args: Sequence[tuple[str, bool]], kw_args: Sequence[tuple[str | None, str]], site: cfg.StmtId,
) -> tuple[list[_Val], dict[str, _Val]] | None:
    """Evaluate and unpack positional `*args` and keyword `**kwargs` in left-to-right order."""
    pos_out = _expand_pos_operands(machine, state, caller, pos_args, site)
    if pos_out is None:
        return None
    kw_out = _expand_kw_operands(machine, state, caller, kw_args, site)
    if kw_out is None:
        return None
    return pos_out, kw_out


def _resolve_default_val(
    machine: _Transfer, state: _State, callee: _Scope, def_var: str
) -> _Val | None:
    symbols, pid = machine.symbols, callee.parent_scope_id
    if symbols is None or pid is None:
        return None
    parent = symbols.get_scope_unit(pid)
    local = state.env_map.get((parent.scope_id, def_var))
    if local is not None and local.is_closed_exact():
        return local
    for st in parent.stmts:
        if isinstance(st, ir.IRAssignConst) and st.target == def_var:
            return machine._literal(st.lit_val)  # type: ignore[arg-type]
    if machine.graph is None:
        return None
    slot = machine.intern.intern_slot(ids.make_var_slot_desc(parent.scope_id, def_var))
    gval = machine.graph.get_slot_val(slot)
    return gval if gval != _Val.bottom() and gval.is_closed_exact() else None


def _alloc_vararg_tuple(
    machine: _Transfer, state: _State, callee: _Scope, name: str, tail: Sequence[_Val], site: cfg.StmtId
) -> _State:
    syn = cfg.StmtId(-600_000 - abs(int(site)) * 2)
    t_atom = machine._instance_atom("builtins.tuple", syn)
    t_shape = sequence.TupleDisjVal.from_elems(tuple(tail), machine.options, machine.norm)
    state = replace(state, tuple_map=state.tuple_map.put(t_atom, t_shape))
    state = ls.record_allocation(state, t_atom)
    return machine.write(state, callee, name, _Val.from_exact_atom(t_atom))


def _alloc_kwarg_dict(
    machine: _Transfer, state: _State, callee: _Scope, name: str, extras: Mapping[str, _Val], site: cfg.StmtId
) -> _State | None:
    syn = cfg.StmtId(-600_001 - abs(int(site)) * 2)
    d_atom = machine._instance_atom("builtins.dict", syn)
    pairs = [(machine._literal(k), v) for k, v in extras.items()]
    d_shape = dictionaries.DictMapVal.from_literal_pairs(pairs, machine.options, machine.norm, machine.intern)
    if d_shape is None:
        return None
    ev = ImmutableSet.singleton(ls.WriteEventId(syn))
    heap = state.heap_ver_map
    for k, v in extras.items():
        heap = heap.put(ls.FieldSlotKey(d_atom, "const_key", repr(k)), (v, ev))
    state = replace(state, dict_map=state.dict_map.put(d_atom, d_shape), heap_ver_map=heap)
    state = ls.record_allocation(state, d_atom)
    return machine.write(state, callee, name, _Val.from_exact_atom(d_atom))


def _fill_missing_defaults(
    machine: _Transfer, state: _State, callee: _Scope, sig: ir.ParamSigSpec, assigned: dict[str, _Val]
) -> bool:
    defs = dict(sig.default_init_vars)
    for p in (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params):
        if p not in assigned:
            dvar = defs.get(p)
            if dvar is None:
                return False
            dval = _resolve_default_val(machine, state, callee, dvar)
            if dval is None:
                return False
            assigned[p] = dval
    return True


def _apply_kw_and_defaults(
    machine: _Transfer, state: _State, callee: _Scope, sig: ir.ParamSigSpec,
    assigned: dict[str, _Val], kw_vals: Mapping[str, _Val],
) -> dict[str, _Val] | None:
    accepted = set((*sig.pos_or_kw_params, *sig.kwonly_params))
    extras: dict[str, _Val] = {}
    for k, v in kw_vals.items():
        if k in accepted:
            if k in assigned:
                return None
            assigned[k] = v
        elif sig.kwarg_name is not None:
            extras[k] = v
        else:
            return None
    if not _fill_missing_defaults(machine, state, callee, sig, assigned):
        return None
    return extras


def _seed_free_cells(machine: _Transfer, bound: _State, callee: _Scope) -> _State:
    if not callee.free_bindings or machine.graph is None:
        return bound
    cmap = bound.cell_map
    for _, cid in callee.free_bindings:
        if cid not in cmap:
            cslot = machine.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.CELL, cid, ""))
            cval = machine.graph.get_slot_val(cslot)
            if cval != _Val.bottom():
                cmap = cmap.put(cid, cval)
    return bound if cmap is bound.cell_map else replace(bound, cell_map=cmap)


def bind_pep570_values(
    machine: _Transfer, state: _State, callee: _Scope, pos_vals: Sequence[_Val],
    kw_vals: Mapping[str, _Val], site: cfg.StmtId, *, receiver: ids.AtomId | None = None,
) -> _State | None:
    """Bind evaluated positional and keyword values to `callee` following PEP 570."""
    sig = callee.param_sig
    if sig is None:
        return None
    full_pos = ([_Val.from_exact_atom(receiver), *pos_vals] if receiver is not None else list(pos_vals))
    pos_names = (*sig.posonly_params, *sig.pos_or_kw_params)
    if len(full_pos) > len(pos_names) and sig.vararg_name is None:
        return None
    assigned = dict(zip(pos_names, full_pos, strict=False))
    tail = full_pos[len(pos_names) :]
    extras = _apply_kw_and_defaults(machine, state, callee, sig, assigned, kw_vals)
    if extras is None:
        return None
    bound = machine.fresh_frame(state, callee, site)
    for p, v in assigned.items():
        bound = machine.write(bound, callee, p, v)
    if sig.vararg_name is not None:
        bound = _alloc_vararg_tuple(machine, bound, callee, sig.vararg_name, tail, site)
    if sig.kwarg_name is not None:
        kw_bound = _alloc_kwarg_dict(machine, bound, callee, sig.kwarg_name, extras, site)
        if kw_bound is None:
            return None
        bound = kw_bound
    return _seed_free_cells(machine, bound, callee)


def construct_local_partial(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt
) -> tuple[_State, _Raises] | None:
    """Allocate a local PARTIAL_CALLABLE atom storing target, positional, and keyword payloads."""
    expanded = expand_call_operands(machine, state, caller, stmt.pos_args, stmt.kw_args, stmt.stmt_id)
    if expanded is None or not expanded[0]:
        return None
    fn_val, pos_rest, kw_map = expanded[0][0], expanded[0][1:], expanded[1]
    fn_aid = ls._unique_exact(fn_val) if fn_val.is_closed_exact() else None
    if fn_aid is None:
        return None
    p_desc = ids.AtomDescriptor(
        ids.AtomKind.PARTIAL_CALLABLE, machine.intern.get_atom(fn_aid).qualname, stmt.stmt_id, receiver_atom=fn_aid
    )
    p_atom = machine.intern.intern_atom(p_desc)
    ev = ImmutableSet.singleton(ls.WriteEventId(stmt.stmt_id))
    heap = state.heap_ver_map.put(ls.FieldSlotKey(p_atom, "attr", "$partial_fn"), (fn_val, ev))
    heap = heap.put(ls.FieldSlotKey(p_atom, "attr", "$partial_argc"), (machine._literal(len(pos_rest)), ev))
    for idx_i, pval in enumerate(pos_rest):
        heap = heap.put(ls.FieldSlotKey(p_atom, "tuple_idx", f"p#{idx_i}"), (pval, ev))
    for k, kval in kw_map.items():
        heap = heap.put(ls.FieldSlotKey(p_atom, "const_key", k), (kval, ev))
    state = ls.record_allocation(replace(state, heap_ver_map=heap), p_atom)
    return machine._bind_optional_result(state, caller, stmt.target, _Val.from_exact_atom(p_atom)), False


def _read_heap_partial_pos(state: _State, p_atom: ids.AtomId, cnt: int) -> list[_Val] | None:
    heap = state.heap_ver_map
    pos: list[_Val] = []
    for idx_i in range(cnt):
        entry = heap.get(ls.FieldSlotKey(p_atom, "tuple_idx", f"p#{idx_i}"))
        if entry is None:
            return None
        pos.append(entry[0])
    return pos


def _read_heap_partial_kw(state: _State, p_atom: ids.AtomId) -> dict[str, _Val]:
    out: dict[str, _Val] = {}
    for fk, (fv, _) in state.heap_ver_map.items():
        if fk.owner_atom == p_atom and fk.key_kind == "const_key":
            out[fk.key_label] = fv
    return out


def _read_solver_partial_payload(
    machine: _Transfer, p_atom: ids.AtomId
) -> tuple[ids.AtomId, list[_Val], dict[str, _Val]] | None:
    partials = getattr(machine.graph, "_partials", None)
    rec = partials.get(p_atom) if isinstance(partials, dict) else None
    if rec is None:
        return None
    binding = rec[0] if isinstance(rec, tuple) else rec
    pos = [b.value for b in binding.positional]
    kws = {k: b.value for k, b in binding.keywords}
    return binding.target, pos, kws


def _read_local_partial_payload(
    machine: _Transfer, state: _State, p_atom: ids.AtomId
) -> tuple[ids.AtomId, list[_Val], dict[str, _Val]] | None:
    fn_entry = state.heap_ver_map.get(ls.FieldSlotKey(p_atom, "attr", "$partial_fn"))
    cnt_entry = state.heap_ver_map.get(ls.FieldSlotKey(p_atom, "attr", "$partial_argc"))
    if fn_entry is None or cnt_entry is None:
        return _read_solver_partial_payload(machine, p_atom)
    fn_aid = ls._unique_exact(fn_entry[0])
    cnt_aid = ls._unique_exact(cnt_entry[0])
    cnt = machine.intern.get_atom(cnt_aid).const_val if cnt_aid is not None else None
    if fn_aid is None or not isinstance(cnt, int):
        return None
    pos = _read_heap_partial_pos(state, p_atom, cnt)
    if pos is None:
        return None
    return fn_aid, pos, _read_heap_partial_kw(state, p_atom)


def unwrap_partial_chain(
    machine: _Transfer, state: _State, target: ids.AtomId, pos_vals: Sequence[_Val], kw_vals: Mapping[str, _Val]
) -> tuple[ids.AtomId, list[_Val], dict[str, _Val]] | None:
    """Recursively unwrap nested PARTIAL_CALLABLE targets and merge arguments."""
    cur_t, cur_pos, cur_kw = target, list(pos_vals), dict(kw_vals)
    seen: set[ids.AtomId] = set()
    while machine.intern.get_atom(cur_t).kind is ids.AtomKind.PARTIAL_CALLABLE:
        if cur_t in seen:
            return None
        seen.add(cur_t)
        payload = _read_local_partial_payload(machine, state, cur_t)
        if payload is None:
            return None
        nxt_t, p_pos, p_kw = payload
        merged_kw = dict(p_kw)
        merged_kw.update(cur_kw)
        cur_t, cur_pos, cur_kw = nxt_t, [*p_pos, *cur_pos], merged_kw
    return cur_t, cur_pos, cur_kw


def invoke_callable_with_values(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt,
    target: ids.AtomId, pos_vals: Sequence[_Val], kw_vals: Mapping[str, _Val],
    resolve: interproc.ResolveSliceCall,
) -> tuple[_State, _Raises] | None:
    """Invoke a resolved FUNCTION, BOUND_METHOD, or PARTIAL_CALLABLE with pre-evaluated values."""
    unwrapped = unwrap_partial_chain(machine, state, target, pos_vals, kw_vals)
    if unwrapped is None:
        return None
    fin_t, fin_pos, fin_kw = unwrapped
    desc = machine.intern.get_atom(fin_t)
    receiver = desc.receiver_atom if desc.kind is ids.AtomKind.BOUND_METHOD else None
    if desc.kind not in (ids.AtomKind.FUNCTION, ids.AtomKind.BOUND_METHOD):
        return None
    callee = find_any_project_func(machine, desc.qualname)
    if callee is None:
        return None
    bound = bind_pep570_values(machine, state, callee, fin_pos, fin_kw, stmt.stmt_id, receiver=receiver)
    if bound is None:
        return None
    return machine._ordinary_call(state, caller, stmt, callee, bound, resolve, receiver=receiver)


def find_any_project_func(machine: _Transfer, qualname: str) -> _Scope | None:
    """Find a non-generator project FUNCTION scope by qualname (including closures)."""
    if machine.symbols is None:
        return None
    norm_q = qualname.replace(":", ".")
    for sid in machine.symbols.scope_ids_in_project():
        unit = machine.symbols.get_scope_unit(sid)
        if unit.kind is ir.ScopeKind.FUNCTION and unit.qualname == norm_q:
            has_yield = any(isinstance(s, ir.IRYieldStmt) for s in unit.stmts)
            return None if has_yield else unit
    return None
