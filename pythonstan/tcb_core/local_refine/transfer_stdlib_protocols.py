"""Stage-2 transfer for boolean predicates, methodcaller/attrgetter, reflection, and ContextVar."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Final, TypeAlias

from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import ir_nodes as ir, protocols as contracts
from pythonstan.tcb_core.lattice import intern_table as ids, product_lattice as lattice
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as _Val
from pythonstan.tcb_core.local_refine import (
    interproc_slice_runner as interproc,
    local_state as ls,
    plain_class_interp as plain_cls,
    transfer_pep570_bind as pep570,
)
from pythonstan.tcb_core.local_refine.domains import scalar_domains as scalars
from pythonstan.tcb_core.local_refine.local_meta_ai import LocalMetaInterpreter
from pythonstan.tcb_core.local_refine.transfer_async_gen import _Raises
from pythonstan.tcb_core.options import AbstractInterpOptions
from pythonstan.utils.immutable_map import ImmutableSet

if TYPE_CHECKING:
    from pythonstan.tcb_core.local_refine.transfer_engine import _Transfer

_State: TypeAlias = ls.LocalExecState
_Scope: TypeAlias = ir.IRScopeUnit
_CLOSED_BOOL: Final = _Val(bitset_from_ints((ids.TRUE_ATOM_ID, ids.FALSE_ATOM_ID)))
_CALLABLE_KINDS: Final = frozenset({
    ids.AtomKind.FUNCTION, ids.AtomKind.BOUND_METHOD, ids.AtomKind.BUILTIN_FUNC,
    ids.AtomKind.CLASS, ids.AtomKind.PARTIAL_CALLABLE,
})

def _enum_strings_from_exact(machine: _Transfer, val: _Val) -> tuple[str, ...] | None:
    if not val.is_closed_exact() or val.v_exact.is_empty():
        return None
    out: list[str] = []
    for raw in val.v_exact:
        desc = machine.intern.get_atom(ids.AtomId(raw))
        if desc.kind is not ids.AtomKind.CONST_STR or not isinstance(desc.const_val, str):
            return None
        out.append(desc.const_val)
    return tuple(out)

def _enum_strings(machine: _Transfer, val: _Val) -> tuple[str, ...] | None:
    op_fn = getattr(scalars, "scalar_operand", None)
    if callable(op_fn):
        facts = op_fn(val, machine.intern, machine.options)
        if facts is not None and not facts.str_val.is_bot:
            consts = facts.str_val.enumerable_consts(machine.options.reflective_name_window)
            if consts:
                return consts
    return _enum_strings_from_exact(machine, val)

def _write_heap_attr(
    machine: _Transfer, state: _State, owner: ids.AtomId, attr: str, val: _Val, site: cfg.StmtId, *, force_weak: bool = False
) -> _State:
    ev = ImmutableSet.singleton(ls.WriteEventId(site))
    key = ls.FieldSlotKey(owner, "attr", attr)
    can_strong = (not force_weak) and machine.options.enable_strong_updates
    if can_strong and state.alloc_counts.get(owner) is ls.AllocCount.ONE:
        return replace(state, heap_ver_map=state.heap_ver_map.put(key, (val, ev)))
    return ls.write_weak_heap_entry(state, key, (val, ev), machine.norm)

def _read_special_atom_attr(machine: _Transfer, state: _State, aid: ids.AtomId, attr: str) -> _Val | None:
    direct = state.heap_ver_map.get(ls.FieldSlotKey(aid, "attr", attr))
    if direct is not None and direct[0] != _Val.bottom():
        return direct[0]
    desc = machine.intern.get_atom(aid)
    if desc.kind is ids.AtomKind.MODULE and machine.symbols is not None:
        sym = machine.symbols.resolve_qualname(f"{desc.qualname}.{attr}")
        return _Val.from_exact_atom(sym) if sym is not None else None
    if desc.kind is ids.AtomKind.FUNCTION and attr == "__wrapped__" and machine.graph is not None:
        fslot = machine.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.FIELD_CONST, aid, "__wrapped__"))
        wval = machine.graph.get_slot_val(fslot)
        return wval if wval != _Val.bottom() else None
    return None

def _read_attr_single(machine: _Transfer, state: _State, recv: _Val, attr: str) -> _Val | None:
    aid = ls._unique_exact(recv) if recv.is_closed_exact() else None
    if aid is not None and (special := _read_special_atom_attr(machine, state, aid, attr)) is not None:
        return special
    if machine.symbols is None:
        return None
    val, err = LocalMetaInterpreter().resolve_attribute_read(recv, attr, state, machine.symbols, machine.intern, machine.norm)
    return val if (not err and val != _Val.bottom() and val.is_closed_exact()) else None

def _fixed_pos_only(stmt: ir.IRCallStmt, min_n: int, max_n: int) -> bool:
    if stmt.kw_args or not (min_n <= len(stmt.pos_args) <= max_n):
        return False
    return not any(star for _, star in stmt.pos_args)

def eval_object_or_builtin_setattr(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt
) -> tuple[_State, _Raises] | None:
    """Handle `setattr(obj, name, val)` and `object.__setattr__(obj, name, val)` respecting strong updates."""
    if not _fixed_pos_only(stmt, 3, 3):
        return None
    recv = machine.read(state, caller, stmt.pos_args[0][0], stmt.stmt_id)
    names = _enum_strings(machine, machine.read(state, caller, stmt.pos_args[1][0], stmt.stmt_id))
    if names is None or not recv.is_closed_exact() or recv.v_exact.is_empty():
        return None
    val = machine.read(state, caller, stmt.pos_args[2][0], stmt.stmt_id)
    owners = [ids.AtomId(a) for a in recv.v_exact]
    force_weak = len(owners) > 1 or len(names) > 1
    for owner in owners:
        for attr in names:
            state = _write_heap_attr(machine, state, owner, attr, val, stmt.stmt_id, force_weak=force_weak)
    return machine._bind_optional_result(state, caller, stmt.target, _Val.from_exact_atom(ids.NONE_ATOM_ID)), False

def _read_attr_or_default(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt, single: _Val, attr: str
) -> _Val | None:
    part = _read_attr_single(machine, state, single, attr)
    if part is not None:
        return part
    return machine.read(state, caller, stmt.pos_args[2][0], stmt.stmt_id) if len(stmt.pos_args) == 3 else None

def eval_object_or_builtin_getattr(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt, is_obj_dunder: bool
) -> tuple[_State, _Raises] | None:
    """Handle `getattr(obj, name[, default])` and `object.__getattribute__(obj, name)`."""
    if not _fixed_pos_only(stmt, 2, 2 if is_obj_dunder else 3):
        return None
    recv = machine.read(state, caller, stmt.pos_args[0][0], stmt.stmt_id)
    names = _enum_strings(machine, machine.read(state, caller, stmt.pos_args[1][0], stmt.stmt_id))
    if names is None or not recv.is_closed_exact() or recv.v_exact.is_empty():
        return None
    acc = _Val.bottom()
    for raw in recv.v_exact:
        single = _Val.from_exact_atom(ids.AtomId(raw))
        for attr in names:
            part = _read_attr_or_default(machine, state, caller, stmt, single, attr)
            if part is None:
                return None
            acc = acc.join(part, machine.norm)
    return machine._bind_optional_result(state, caller, stmt.target, acc), False

def eval_closed_bool_predicate(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt, qualname: str,
    exact_isinstance: Callable[[_Transfer, _State, _Scope, ir.IRCallStmt], tuple[_State, _Raises] | None],
) -> tuple[_State, _Raises] | None:
    """Return exact bool when provable, otherwise closed `{True, False}` to unlock SMT branch pruning."""
    if qualname == "builtins.isinstance":
        exact = exact_isinstance(machine, state, caller, stmt)
        return exact if exact is not None else (machine._bind_optional_result(state, caller, stmt.target, _CLOSED_BOOL), False)
    dispatch = {
        "builtins.issubclass": _eval_exact_issubclass,
        "builtins.hasattr": _eval_exact_hasattr,
        "builtins.callable": _eval_exact_callable,
    }
    fn = dispatch.get(qualname)
    if fn is None:
        return None
    res = fn(machine, state, caller, stmt)
    return machine._bind_optional_result(state, caller, stmt.target, res or _CLOSED_BOOL), False

def _class_targets_list(machine: _Transfer, state: _State, val: _Val) -> tuple[str, ...] | None:
    aid = ls._unique_exact(val) if val.is_closed_exact() else None
    if aid is None:
        return None
    desc = machine.intern.get_atom(aid)
    if desc.kind is ids.AtomKind.CLASS:
        return (desc.qualname,)
    tshape = state.tuple_map.get(aid) if desc.class_qualname == "builtins.tuple" else None
    if tshape is None or tshape.summary is not None or len(tshape.exact_alts) != 1:
        return None
    out: list[str] = []
    for elem in tshape.exact_alts[0].elems:
        sub = _class_targets_list(machine, state, elem)
        if sub is None:
            return None
        out.extend(sub)
    return tuple(out)

def _single_class_issubclass(machine: _Transfer, state: _State, cid: ids.AtomId, tset: frozenset[str]) -> _Val | None:
    if machine.symbols is None or machine.intern.get_atom(cid).kind is not ids.AtomKind.CLASS:
        return None
    mro = LocalMetaInterpreter().linearize_class_mro(cid, state, machine.symbols, machine.intern)
    if not mro.is_exact_closed:
        return None
    hit = bool(tset & {machine.intern.get_atom(m).qualname for m in mro.mro_classes})
    return _Val.from_exact_atom(ids.TRUE_ATOM_ID if hit else ids.FALSE_ATOM_ID)

def _eval_exact_issubclass(machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt) -> _Val | None:
    if not _fixed_pos_only(stmt, 2, 2):
        return None
    cval = machine.read(state, caller, stmt.pos_args[0][0], stmt.stmt_id)
    targets = _class_targets_list(machine, state, machine.read(state, caller, stmt.pos_args[1][0], stmt.stmt_id))
    if targets is None or not cval.is_closed_exact() or cval.v_exact.is_empty():
        return None
    tset, acc = frozenset(targets), _Val.bottom()
    for raw in cval.v_exact:
        verdict = _single_class_issubclass(machine, state, ids.AtomId(raw), tset)
        if verdict is None:
            return None
        acc = acc.join(verdict, machine.norm)
    return acc

def _eval_exact_hasattr(machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt) -> _Val | None:
    if not _fixed_pos_only(stmt, 2, 2):
        return None
    recv = machine.read(state, caller, stmt.pos_args[0][0], stmt.stmt_id)
    names = _enum_strings(machine, machine.read(state, caller, stmt.pos_args[1][0], stmt.stmt_id))
    if names is None or not recv.is_closed_exact() or recv.v_exact.is_empty():
        return None
    acc = _Val.bottom()
    for raw in recv.v_exact:
        single = _Val.from_exact_atom(ids.AtomId(raw))
        for attr in names:
            found = _read_attr_single(machine, state, single, attr) is not None
            acc = acc.join(_Val.from_exact_atom(ids.TRUE_ATOM_ID if found else ids.FALSE_ATOM_ID), machine.norm)
    return acc

def _atom_is_callable(machine: _Transfer, state: _State, aid: ids.AtomId) -> bool:
    desc = machine.intern.get_atom(aid)
    if desc.kind in _CALLABLE_KINDS:
        return True
    if desc.kind is ids.AtomKind.INSTANCE:
        return _read_attr_single(machine, state, _Val.from_exact_atom(aid), "__call__") is not None
    return False

def _eval_exact_callable(machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt) -> _Val | None:
    if not _fixed_pos_only(stmt, 1, 1):
        return None
    val = machine.read(state, caller, stmt.pos_args[0][0], stmt.stmt_id)
    if not val.is_closed_exact() or val.v_exact.is_empty():
        return None
    acc = _Val.bottom()
    for raw in val.v_exact:
        ok = _atom_is_callable(machine, state, ids.AtomId(raw))
        acc = acc.join(_Val.from_exact_atom(ids.TRUE_ATOM_ID if ok else ids.FALSE_ATOM_ID), machine.norm)
    return acc

def _store_mc_args(
    machine: _Transfer, heap: ls.HeapMap, atom: ids.AtomId, pos_rest: Sequence[_Val],
    kw_map: dict[str, _Val], ev: ImmutableSet[ls.WriteEventId],
) -> ls.HeapMap:
    heap = heap.put(ls.FieldSlotKey(atom, "attr", "$mc_argc"), (machine._literal(len(pos_rest)), ev))
    for i, pv in enumerate(pos_rest):
        heap = heap.put(ls.FieldSlotKey(atom, "tuple_idx", f"mc#{i}"), (pv, ev))
    for k, kv in kw_map.items():
        heap = heap.put(ls.FieldSlotKey(atom, "const_key", k), (kv, ev))
    return heap

def construct_methodcaller_or_attrgetter(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt, is_methodcaller: bool
) -> tuple[_State, _Raises] | None:
    """Construct a local `operator.methodcaller` or `operator.attrgetter` functor atom."""
    expanded = pep570.expand_call_operands(machine, state, caller, stmt.pos_args, stmt.kw_args, stmt.stmt_id)
    if expanded is None or not expanded[0]:
        return None
    if not is_methodcaller and (len(expanded[0]) != 1 or bool(expanded[1])):
        return None
    names = _enum_strings(machine, expanded[0][0])
    if names is None or len(names) != 1:
        return None
    cls_q = "operator.methodcaller" if is_methodcaller else "operator.attrgetter"
    atom = machine._instance_atom(cls_q, stmt.stmt_id)
    ev = ImmutableSet.singleton(ls.WriteEventId(stmt.stmt_id))
    heap = state.heap_ver_map.put(ls.FieldSlotKey(atom, "attr", "$op_name"), (machine._literal(names[0]), ev))
    if is_methodcaller:
        heap = _store_mc_args(machine, heap, atom, expanded[0][1:], expanded[1], ev)
    state = ls.record_allocation(replace(state, heap_ver_map=heap), atom)
    return machine._bind_optional_result(state, caller, stmt.target, _Val.from_exact_atom(atom)), False

def _read_heap_const_val(machine: _Transfer, state: _State, owner: ids.AtomId, attr: str) -> object | None:
    entry = state.heap_ver_map.get(ls.FieldSlotKey(owner, "attr", attr))
    aid = ls._unique_exact(entry[0]) if entry is not None else None
    return machine.intern.get_atom(aid).const_val if aid is not None else None

def _eval_dotted_attrgetter(machine: _Transfer, state: _State, cur: _Val, path: str) -> _Val | None:
    for seg in path.split("."):
        nxt = _read_attr_single(machine, state, cur, seg)
        if nxt is None:
            return None
        cur = nxt
    return cur

def _read_mc_keywords(state: _State, target: ids.AtomId) -> dict[str, _Val]:
    out: dict[str, _Val] = {}
    for fk, (fv, _) in state.heap_ver_map.items():
        if fk.owner_atom == target and fk.key_kind == "const_key":
            out[fk.key_label] = fv
    return out

def _invoke_methodcaller(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt,
    target: ids.AtomId, cur: _Val, op_name: str, resolve: interproc.ResolveSliceCall,
) -> tuple[_State, _Raises] | None:
    mval = _read_attr_single(machine, state, cur, op_name)
    m_aid = ls._unique_exact(mval) if mval is not None and mval.is_closed_exact() else None
    cnt = _read_heap_const_val(machine, state, target, "$mc_argc")
    if m_aid is None or not isinstance(cnt, int):
        return None
    pos = [state.heap_ver_map[ls.FieldSlotKey(target, "tuple_idx", f"mc#{i}")][0] for i in range(cnt)]
    return pep570.invoke_callable_with_values(machine, state, caller, stmt, m_aid, pos, _read_mc_keywords(state, target), resolve)

def invoke_operator_functor(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt,
    target: ids.AtomId, cls_q: str, resolve: interproc.ResolveSliceCall,
) -> tuple[_State, _Raises] | None:
    """Invoke a constructed `operator.methodcaller` or `operator.attrgetter` instance."""
    if not _fixed_pos_only(stmt, 1, 1):
        return None
    op_name = _read_heap_const_val(machine, state, target, "$op_name")
    if not isinstance(op_name, str):
        return None
    cur = machine.read(state, caller, stmt.pos_args[0][0], stmt.stmt_id)
    if cls_q == "operator.attrgetter":
        res = _eval_dotted_attrgetter(machine, state, cur, op_name)
        return (machine._bind_optional_result(state, caller, stmt.target, res), False) if res is not None else None
    return _invoke_methodcaller(machine, state, caller, stmt, target, cur, op_name, resolve)

def _cvar_set(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt, cvar: ids.AtomId
) -> tuple[_State, _Raises] | None:
    if len(stmt.pos_args) != 1:
        return None
    new_v = machine.read(state, caller, stmt.pos_args[0][0], stmt.stmt_id)
    prev_e = state.heap_ver_map.get(ls.FieldSlotKey(cvar, "attr", "$cvar_active"))
    prev_v = prev_e[0] if prev_e is not None else _Val.bottom()
    tok = machine._instance_atom("contextvars.Token", stmt.stmt_id)
    state = _write_heap_attr(machine, ls.record_allocation(state, tok), tok, "$tok_prev", prev_v, stmt.stmt_id)
    if cvar not in state.alloc_counts:
        cnt = ls.AllocCount.ONE if machine.options.enable_strong_updates else ls.AllocCount.OMEGA
        state = replace(state, alloc_counts=state.alloc_counts.put(cvar, cnt))
    state = _write_heap_attr(machine, state, cvar, "$cvar_active", new_v, stmt.stmt_id)
    return machine._bind_optional_result(state, caller, stmt.target, _Val.from_exact_atom(tok)), False

def _cvar_get(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt, cvar: ids.AtomId
) -> tuple[_State, _Raises] | None:
    if len(stmt.pos_args) > 1:
        return None
    cur_e = state.heap_ver_map.get(ls.FieldSlotKey(cvar, "attr", "$cvar_active"))
    val = cur_e[0] if (cur_e is not None and cur_e[0] != _Val.bottom()) else None
    if val is None and len(stmt.pos_args) == 1:
        val = machine.read(state, caller, stmt.pos_args[0][0], stmt.stmt_id)
    return (machine._bind_optional_result(state, caller, stmt.target, val), False) if val is not None else None

def _cvar_reset(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt, cvar: ids.AtomId
) -> tuple[_State, _Raises] | None:
    if len(stmt.pos_args) != 1:
        return None
    tok_aid = ls._unique_exact(machine.read(state, caller, stmt.pos_args[0][0], stmt.stmt_id))
    prev_e = state.heap_ver_map.get(ls.FieldSlotKey(tok_aid, "attr", "$tok_prev")) if tok_aid is not None else None
    if prev_e is None or prev_e[0] == _Val.bottom():
        return None
    state = _write_heap_attr(machine, state, cvar, "$cvar_active", prev_e[0], stmt.stmt_id)
    return machine._bind_optional_result(state, caller, stmt.target, _Val.from_exact_atom(ids.NONE_ATOM_ID)), False

def eval_contextvar_method(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt, desc: ids.AtomDescriptor
) -> tuple[_State, _Raises] | None:
    """Model `ContextVar.set`, `ContextVar.get`, and `ContextVar.reset` with LIFO Token restoration."""
    cvar = desc.receiver_atom
    if cvar is None or not _fixed_pos_only(stmt, 0, 1):
        return None
    fn = {"set": _cvar_set, "get": _cvar_get, "reset": _cvar_reset}.get(desc.qualname.rsplit(".", 1)[-1])
    return fn(machine, state, caller, stmt, cvar) if fn is not None else None

def _unwrap_ok_state(out: tuple[_State, _Raises] | None) -> _State | None:
    return out[0] if out is not None and not out[1] else None

def _loop_builtin_call(machine: _Transfer, state: _State, scope: _Scope, stmt: ir.IRCallStmt) -> _State | None:
    fname = stmt.func_var
    if fname in scope.local_vars:
        return None
    if fname == "len":
        return _unwrap_ok_state(plain_cls.eval_builtin_len(machine, state, scope, stmt))
    if fname == "setattr":
        return _unwrap_ok_state(eval_object_or_builtin_setattr(machine, state, scope, stmt))
    if fname == "isinstance":
        from pythonstan.tcb_core.local_refine.transfer_calls_bind import _eval_builtin_isinstance

        return _unwrap_ok_state(_eval_builtin_isinstance(machine, state, scope, stmt))
    return None

def _resolve_loop_callee_atom(
    state: _State, scope: _Scope, fname: str, symbols: contracts.SymbolIndexView
) -> ids.AtomId | None:
    fval = state.env_map.get((scope.scope_id, fname))
    if fval is not None and fval.is_closed_exact():
        return ls._unique_exact(fval)
    return symbols.resolve_qualname(f"{scope.module_qualname}.{fname}")

def _loop_call_fallback(
    state: _State, scope: _Scope, stmt: ir.IRCallStmt,
    symbols: contracts.SymbolIndexView, norm: lattice.ConstantQuotientNormalizer, opts: AbstractInterpOptions,
) -> _State | None:
    import pythonstan.tcb_core.local_refine.transfer_engine as te

    machine = te._Transfer(norm._intern, norm, symbols, options=opts)
    state = plain_cls.ensure_plain_project_classes(machine, state)
    builtin_res = _loop_builtin_call(machine, state, scope, stmt)
    if builtin_res is not None:
        return builtin_res
    faid = _resolve_loop_callee_atom(state, scope, stmt.func_var, symbols)
    if faid is None:
        return None
    fdesc = norm._intern.get_atom(faid)
    if fdesc.qualname == "functools.partial":
        return _unwrap_ok_state(pep570.construct_local_partial(machine, state, scope, stmt))
    if fdesc.kind is ids.AtomKind.CLASS and not stmt.pos_args and not stmt.kw_args:
        inst = machine._instance_atom(fdesc.qualname, stmt.stmt_id)
        state = ls.record_allocation(state, inst)
        state = replace(state, live_class_map=state.live_class_map.put(inst, bitset_from_ints((faid,))))
        return machine._bind_optional_result(state, scope, stmt.target, _Val.from_exact_atom(inst))
    return None

def make_loop_step_replayer(
    base_step: Callable[..., _State | None], ai_opts: AbstractInterpOptions | None
) -> interproc.ReplayStatement:
    """Wrap `replay_local_stmt` with pure local transfer for `partial`, `setattr`, `len`, and `Cls()`."""
    opts = ai_opts or AbstractInterpOptions()

    def step(
        state: _State, scope: _Scope, stmt: ir.IRStmt,
        symbols: contracts.SymbolIndexView, norm: lattice.ConstantQuotientNormalizer,
    ) -> _State | None:
        direct = base_step(state, scope, stmt, symbols, norm, options=opts)
        if direct is not None:
            return direct
        return _loop_call_fallback(state, scope, stmt, symbols, norm, opts) if isinstance(stmt, ir.IRCallStmt) else None

    return step
