"""Read and write local dictionary and sequence-backed heap cells."""

from __future__ import annotations

from dataclasses import replace
from functools import partial
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, TypeAlias

from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as _Val
from pythonstan.tcb_core.local_refine import local_state as ls
from pythonstan.tcb_core.local_refine.domains import (
    dict_view_domain as dictionaries,
    tuple_seq_domain as sequence,
)
from pythonstan.tcb_core.local_refine.transfer_async_gen import _Raised, _Raises
from pythonstan.utils.immutable_map import ImmutableMap, ImmutableSet

if TYPE_CHECKING:
    from pythonstan.tcb_core.local_refine.transfer_engine import _Transfer


_State: TypeAlias = ls.LocalExecState
_Scope: TypeAlias = ir.IRScopeUnit
_Stmt: TypeAlias = ir.IRStmt
_DICT_SEAL: str = "$dict_closed"
_SCALAR_CLASS_REP_ATOMS: Final = MappingProxyType(
    {
        "int": (int(ids.INT_TOP_ID),),
        "builtins.int": (int(ids.INT_TOP_ID),),
        "str": (int(ids.STR_TOP_ID),),
        "builtins.str": (int(ids.STR_TOP_ID),),
        "bool": (int(ids.TRUE_ATOM_ID), int(ids.FALSE_ATOM_ID)),
        "builtins.bool": (int(ids.TRUE_ATOM_ID), int(ids.FALSE_ATOM_ID)),
        "None": (int(ids.NONE_ATOM_ID),),
        "NoneType": (int(ids.NONE_ATOM_ID),),
        "builtins.NoneType": (int(ids.NONE_ATOM_ID),),
        "types.NoneType": (int(ids.NONE_ATOM_ID),),
    }
)


def _promote_scalar_class_reps(machine: _Transfer, val: _Val | None) -> _Val | None:
    if val is None or not val.is_closed_exact() or val.v_exact.is_empty():
        return val
    atoms: list[int] = []
    changed = False
    for raw in val.v_exact:
        desc = machine.intern.get_atom(ids.AtomId(raw))
        key = desc.class_qualname or desc.qualname
        mapped = _SCALAR_CLASS_REP_ATOMS.get(key) if desc.kind is ids.AtomKind.CLASS_REP else None
        if mapped is not None:
            atoms.extend(mapped)
            changed = True
        else:
            atoms.append(raw)
    return _Val(v_exact=machine.norm.normalize_atoms(bitset_from_ints(atoms))) if changed else val


def exec_record_list_extension(
    machine: _Transfer, state: _State, owner: ids.AtomId, site: cfg.StmtId,
    before: sequence.TupleDisjVal, added: sequence.TupleDisjVal,
) -> _State:
    if before.summary is added.summary is None and len(before.exact_alts) == len(added.exact_alts) == 1:
        start = len(before.exact_alts[0].elems)
        for index, value in enumerate(added.exact_alts[0].elems, start):
            state = machine._record_list_write(state, owner, site, value, index)
        return state
    payload = added.element_support(machine.norm)
    return state if payload == _Val.bottom() else machine._record_list_write(state, owner, site, payload, None)


def exec_record_list_write(
    machine: _Transfer, state: _State, owner: ids.AtomId, site: cfg.StmtId, value: _Val, index: int | None
) -> _State:
    event = ls.WriteEventId(site)
    machine.writes[event] = machine.writes.get(event, _Val.bottom()).join(value, machine.norm)
    entry = value, ImmutableSet.singleton(event)
    if index is None:
        return ls.write_weak_heap_entry(state, ls.FieldSlotKey(owner, "any_key", "*"), entry, machine.norm)
    return replace(state, heap_ver_map=state.heap_ver_map.put(ls.FieldSlotKey(owner, "const_key", str(index)), entry))


def _has_user_plain_classes(machine: _Transfer) -> bool:
    for atom in machine.initialized_functions.values():
        desc = machine.intern.get_atom(atom)
        if desc.kind is ids.AtomKind.CLASS and not desc.qualname.startswith("builtins."):
            return True
    return False


def _sync_fresh_dict_heap(state: _State, atom: ids.AtomId, shape: dictionaries.DictMapVal) -> _State:
    if shape.unknown_key_val != _Val.bottom() or ls.FieldSlotKey(atom, "any_key", "*") in state.heap_ver_map:
        return state
    empty_ev: ImmutableSet[ls.WriteEventId] = ImmutableSet.empty()
    heap = state.heap_ver_map.put(ls.FieldSlotKey(atom, "tuple_idx", _DICT_SEAL), (_Val.bottom(), empty_ev))
    for sig, entry in shape.entries.items():
        if entry.presence & dictionaries.Presence.PRESENT:
            heap = heap.put(ls.FieldSlotKey(atom, "const_key", repr(sig.payload)), (entry.value, empty_ev))
    return replace(state, heap_ver_map=heap)


def exec_allocate_dict(
    machine: _Transfer, state: _State, scope: _Scope, stmt: ir.IRAllocObj
) -> tuple[_State, _Raises]:
    read = partial(machine.read, state, scope, site=stmt.stmt_id)
    if len(stmt.key_vars) != len(stmt.elem_vars):
        return machine._open_effect(state, scope, stmt)
    pairs = ((read(k), read(v)) for k, v in zip(stmt.key_vars, stmt.elem_vars, strict=True))
    shape = dictionaries.DictMapVal.from_literal_pairs(pairs, machine.options, machine.norm, machine.intern)
    if shape is None:
        return machine._open_effect(state, scope, stmt)
    atom = machine._instance_atom("builtins.dict", stmt.stmt_id)
    previous = state.dict_map.get(atom)
    new = state.alloc_counts.get(atom, ls.AllocCount.ZERO) is ls.AllocCount.ZERO
    if new or previous is not None:
        shape = shape if previous is None else previous.join(shape, machine.options, machine.norm)
        state = replace(state, dict_map=state.dict_map.put(atom, shape))
    if new and len(shape.entries) > 0 and _has_user_plain_classes(machine):
        state = _sync_fresh_dict_heap(state, atom, shape)
    return machine.write(ls.record_allocation(state, atom), scope, stmt.target, _Val.from_exact_atom(atom)), False


def _finite_builtin_keys(
    value: _Val, intern: ids.SessionInternTable, max_keys: int = 32
) -> tuple[dictionaries.KeySig, ...] | None:
    if not value.is_closed_exact() or value.v_exact.is_empty() or len(value.v_exact) > max_keys:
        return None
    sigs: list[dictionaries.KeySig] = []
    for aid in value.v_exact:
        atom_id = ids.AtomId(aid)
        if intern.get_atom(atom_id).kind not in (ids.AtomKind.CONST_BOOL, ids.AtomKind.CONST_INT, ids.AtomKind.CONST_STR):
            return None
        ks = dictionaries.KeySig.from_atom(atom_id, intern)
        if ks is None:
            return None
        sigs.append(ks)
    return tuple(sigs)


def _resolve_dict_keys(machine: _Transfer, key: _Val) -> tuple[dictionaries.KeySig, ...] | None:
    if getattr(machine, "allow_multikey_dict", False):
        return _finite_builtin_keys(key, machine.intern)
    single = dictionaries.KeySig.from_builtin_value(key, machine.intern)
    return (single,) if single is not None else None


def exec_dict_subscript(
    machine: _Transfer, state: _State, scope: _Scope, stmt: ir.IRLoadSubscr,
    shape: dictionaries.DictMapVal, index: _Val,
) -> tuple[_State, _Raises]:
    sigs = _resolve_dict_keys(machine, index)
    if sigs is None:
        return machine._open_effect(state, scope, stmt)
    if len(sigs) == 1:
        value, presence = shape.lookup_getitem(sigs[0], machine.norm)
    else:
        value, presence = _Val.bottom(), dictionaries.Presence.BOT
        for sig in sigs:
            v, p = shape.lookup_getitem(sig, machine.norm)
            if p & dictionaries.Presence.PRESENT:
                value = value.join(v, machine.norm)
            presence = presence.join(p)
    normal = _promote_scalar_class_reps(machine, value) if presence & dictionaries.Presence.PRESENT else None
    errors = frozenset({"KeyError"}) if presence & dictionaries.Presence.ABSENT else frozenset()
    return machine._bind_outcome(state, scope, stmt, normal, errors)


def _key_sig_atom(sig: dictionaries.KeySig, intern: ids.SessionInternTable) -> ids.AtomId | None:
    if sig.kind == "str" and isinstance(sig.payload, str):
        return intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_STR, repr(sig.payload), const_val=sig.payload))
    if sig.kind == "int" and isinstance(sig.payload, int):
        return intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_INT, repr(sig.payload), const_val=sig.payload))
    return None


def _store_multikey_dict(
    machine: _Transfer, state: _State, owner: _Val, atom: ids.AtomId,
    old: dictionaries.DictMapVal, sigs: tuple[dictionaries.KeySig, ...], incoming: _Val, site: cfg.StmtId,
) -> tuple[_State, _Raises]:
    updated = old
    stored = replace(state, heap_ver_map=state.heap_ver_map.remove(ls.FieldSlotKey(atom, "tuple_idx", _DICT_SEAL)))
    for sig in sigs:
        ka = _key_sig_atom(sig, machine.intern)
        if ka is None:
            continue
        kv = _Val.from_exact_atom(ka)
        updated = updated.store(sig, kv, incoming, machine.options, machine.norm, strong=False)
        stored, _ = machine.store(stored, owner, None, kv, incoming, site)
    return replace(stored, dict_map=stored.dict_map.put(atom, updated)), False


def exec_store_subscript(
    machine: _Transfer, state: _State, scope: _Scope, stmt: ir.IRStoreSubscr
) -> tuple[_State, _Raises]:
    read = partial(machine.read, state, scope, site=stmt.stmt_id)
    owner, key, incoming = read(stmt.base_var), read(stmt.index_var), read(stmt.value_var)
    atom = ls._unique_exact(owner)
    if atom is not None and machine._native_sequence_atom(atom, "builtins.list"):
        return machine._store_native_list(state, stmt, owner, atom, key, incoming)
    old = state.dict_map.get(atom) if atom is not None else None
    sigs = _resolve_dict_keys(machine, key) if old is not None else None
    if atom is None or old is None or sigs is None:
        return machine.store(replace(state, dict_map=ImmutableMap.empty()), owner, None, key, incoming, stmt.stmt_id)
    if len(sigs) == 1:
        strong = ls.can_strong_update(state, owner, None, key, False, machine.intern) is not None
        updated = old.store(sigs[0], key, incoming, machine.options, machine.norm, strong=strong)
        stored, _ = machine.store(state, owner, None, key, incoming, stmt.stmt_id)
        return replace(stored, dict_map=stored.dict_map.put(atom, updated)), False
    return _store_multikey_dict(machine, state, owner, atom, old, sigs, incoming, stmt.stmt_id)


def exec_store_native_list(
    machine: _Transfer, state: _State, stmt: ir.IRStoreSubscr,
    receiver: _Val, owner: ids.AtomId, key: _Val, incoming: _Val,
) -> tuple[_State, _Raises]:
    shape, index = machine._list_shape(state, owner), machine._exact_list_index(key)
    if shape is not None and index is not None and incoming.is_closed_exact() and incoming.v_exact:
        result = machine._store_list_index(state, stmt.stmt_id, owner, shape, index, incoming)
        if result is not None:
            return result
    return machine.store(replace(state, dict_map=ImmutableMap.empty()), receiver, None, None, incoming, stmt.stmt_id)


def exec_exact_list_index(machine: _Transfer, key: _Val) -> int | None:
    key_atom = ls._unique_exact(key)
    value = machine.intern.get_atom(key_atom).const_val if key_atom is not None else None
    return int(value) if isinstance(value, int) else None


def exec_store_list_index(
    machine: _Transfer, state: _State, site: cfg.StmtId, owner: ids.AtomId,
    shape: sequence.TupleDisjVal, index: int, incoming: _Val,
) -> tuple[_State, _Raises] | None:
    if shape.summary is not None:
        if shape.summary.prefix or shape.summary.max_tail != 0:
            return None
        return state, machine._list_index_error(site, has_normal=False)
    rows, positions = list[sequence.TupleExact](), set[int]()
    for alternative in shape.exact_alts:
        elems = alternative.elems
        offset = index if index >= 0 else len(elems) + index
        if not 0 <= offset < len(elems):
            continue
        if not machine._literal_support(elems[offset]):
            return None
        rows.append(sequence.TupleExact((*elems[:offset], incoming, *elems[offset + 1 :])))
        positions.add(offset)
    return machine._list_store_outcome(state, site, owner, incoming, shape, tuple(rows), positions)


def exec_list_index_error(machine: _Transfer, site: cfg.StmtId, *, has_normal: bool) -> _Raised:
    return _Raised(machine._error_value(frozenset({"IndexError"}), site), has_normal, builtin=True)


def exec_list_store_outcome(
    machine: _Transfer, state: _State, site: cfg.StmtId, owner: ids.AtomId, incoming: _Val,
    before: sequence.TupleDisjVal, rows: tuple[sequence.TupleExact, ...], positions: set[int],
) -> tuple[_State, _Raises]:
    effect = machine._list_index_error(site, has_normal=bool(rows)) if len(rows) < len(before.exact_alts) else False
    if not rows:
        return state, effect
    state = replace(state, tuple_map=state.tuple_map.put(owner, sequence.TupleDisjVal(rows)))
    index = next(iter(positions)) if len(positions) == 1 else None
    return machine._record_list_write(state, owner, site, incoming, index), effect


def exec_local_string_dict_field(
    machine: _Transfer, state: _State, scope: _Scope, stmt: ir.IRLoadSubscr | ir.IRStoreSubscr
) -> tuple[ls.FieldSlotKey, dictionaries.KeySig] | None:
    receiver = state.env_map.get((scope.scope_id, stmt.base_var))
    owner = ls._unique_exact(receiver) if receiver is not None else None
    if owner is None or state.alloc_counts.get(owner) is not ls.AllocCount.ONE:
        return None
    if not _is_native_dict_atom(machine, owner):
        return None
    if owner not in state.dict_map or ls.FieldSlotKey(owner, "any_key", "*") in state.heap_ver_map:
        return None
    operand = state.env_map.get((scope.scope_id, stmt.index_var))
    key = dictionaries.KeySig.from_builtin_value(operand, machine.intern) if operand is not None else None
    return (ls.FieldSlotKey(owner, "const_key", repr(key.payload)), key) if (key is not None and key.kind == "str") else None


def _is_native_dict_atom(machine: _Transfer, owner: ids.AtomId) -> bool:
    atom = machine.intern.get_atom(owner)
    return (atom.kind, atom.qualname, atom.class_qualname) == (ids.AtomKind.INSTANCE, "builtins.dict", "builtins.dict")


def _sealed_dict_lookup(
    machine: _Transfer, state: _State, owner: ids.AtomId, sigs: tuple[dictionaries.KeySig, ...]
) -> tuple[_Val | None, frozenset[str]] | None:
    val, present, absent = _Val.bottom(), False, (state.alloc_counts.get(owner) is not ls.AllocCount.ONE)
    for sig in sigs:
        ck = state.heap_ver_map.get(ls.FieldSlotKey(owner, "const_key", repr(sig.payload)))
        if ck is None or ck[0] == _Val.bottom():
            absent = True
        elif not ck[0].is_closed_exact():
            return None
        else:
            present, val = True, val.join(ck[0], machine.norm)
    return (_promote_scalar_class_reps(machine, val) if present else None), (frozenset({"KeyError"}) if absent else frozenset())


def _join_any_key_dict_slots(
    machine: _Transfer, state: _State, owner: ids.AtomId, sigs: tuple[dictionaries.KeySig, ...], val: _Val
) -> _Val | None:
    if not val.is_closed_exact() or val.v_exact.is_empty():
        return None
    for sig in sigs:
        ck = state.heap_ver_map.get(ls.FieldSlotKey(owner, "const_key", repr(sig.payload)))
        if ck is not None and ck[0] != _Val.bottom():
            if not ck[0].is_closed_exact():
                return None
            val = val.join(ck[0], machine.norm)
    return _promote_scalar_class_reps(machine, val)


def _heap_dict_subscript(
    machine: _Transfer, state: _State, scope: _Scope, stmt: ir.IRLoadSubscr, owner: ids.AtomId, index: _Val
) -> tuple[_State, _Raises] | None:
    sigs = _finite_builtin_keys(index, machine.intern) if _is_native_dict_atom(machine, owner) else None
    if sigs is None:
        return None
    any_entry = state.heap_ver_map.get(ls.FieldSlotKey(owner, "any_key", "*"))
    if any_entry is not None and any_entry[0] != _Val.bottom():
        joined = _join_any_key_dict_slots(machine, state, owner, sigs, any_entry[0])
        return None if joined is None else machine._bind_outcome(state, scope, stmt, joined, frozenset({"KeyError"}))
    is_sealed = any_entry is not None or ls.FieldSlotKey(owner, "tuple_idx", _DICT_SEAL) in state.heap_ver_map
    sealed = _sealed_dict_lookup(machine, state, owner, sigs) if is_sealed else None
    return None if sealed is None else machine._bind_outcome(state, scope, stmt, *sealed)


def _heap_list_subscript(
    machine: _Transfer, state: _State, scope: _Scope, stmt: ir.IRLoadSubscr, owner: ids.AtomId, index: _Val
) -> tuple[_State, _Raises] | None:
    if not (index.is_closed_exact() and not index.v_exact.is_empty() and machine._plain_integer(index)):
        return None
    any_entry = state.heap_ver_map.get(ls.FieldSlotKey(owner, "any_key", "*"))
    if any_entry is None or not any_entry[0].is_closed_exact() or any_entry[0].v_exact.is_empty():
        return None
    val = any_entry[0]
    for fkey, (fval, _) in state.heap_ver_map.items():
        if fkey.owner_atom == owner and fkey.key_kind == "const_key":
            if not fval.is_closed_exact():
                return None
            val = val.join(fval, machine.norm)
    return machine._bind_outcome(state, scope, stmt, _promote_scalar_class_reps(machine, val), frozenset({"IndexError"}))


def _resolve_seq_shape_or_heap(
    machine: _Transfer, state: _State, scope: _Scope, stmt: ir.IRLoadSubscr,
    receiver: _Val, owner: ids.AtomId | None, index: _Val,
) -> sequence.TupleDisjVal | tuple[_State, _Raises] | None:
    if owner is not None and machine._native_sequence_atom(owner, "builtins.list"):
        shape = machine._list_shape(state, owner)
        return shape if shape is not None else _heap_list_subscript(machine, state, scope, stmt, owner, index)
    return machine._tuple_shape(state, receiver)


def exec_subscript(
    machine: _Transfer, state: _State, scope: _Scope, stmt: ir.IRLoadSubscr
) -> tuple[_State, _Raises]:
    receiver = machine.read(state, scope, stmt.base_var, stmt.stmt_id)
    index = machine.read(state, scope, stmt.index_var, stmt.stmt_id)
    owner = ls._unique_exact(receiver)
    mapping = state.dict_map.get(owner) if owner is not None else None
    if mapping is not None:
        return machine._dict_subscript(state, scope, stmt, mapping, index)
    hd = _heap_dict_subscript(machine, state, scope, stmt, owner, index) if owner is not None else None
    if hd is not None:
        return hd
    resolved = _resolve_seq_shape_or_heap(machine, state, scope, stmt, receiver, owner, index)
    if resolved is None:
        return machine._open_effect(state, scope, stmt)
    if not isinstance(resolved, sequence.TupleDisjVal):
        return resolved
    outcome = sequence.eval_tuple_product_subscript(resolved, index, machine.intern, machine.options, machine.norm)
    if outcome is None or outcome.needs_index_protocol or isinstance(outcome.normal, sequence.TupleDisjVal):
        return machine._open_effect(state, scope, stmt)
    return machine._bind_outcome(state, scope, stmt, _promote_scalar_class_reps(machine, outcome.normal), frozenset(e.__name__ for e in outcome.errors))
