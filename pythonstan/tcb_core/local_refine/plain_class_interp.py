"""Cross-module plain class materialization, __init__ construction, and builtin len transfer."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Final, TypeAlias

from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as _Val
from pythonstan.tcb_core.local_refine import (
    interproc_slice_runner as interproc,
    local_state as ls,
)
from pythonstan.tcb_core.local_refine.local_meta_ai import LocalMetaInterpreter
from pythonstan.tcb_core.local_refine.transfer_async_gen import _Raised, _Raises
from pythonstan.tcb_core.options import InterprocSliceMode

if TYPE_CHECKING:
    from pythonstan.tcb_core.local_refine.transfer_engine import _Transfer


_State: TypeAlias = ls.LocalExecState
_Scope: TypeAlias = ir.IRScopeUnit
_Guards: TypeAlias = tuple[tuple[ir.IRJumpCond, bool], ...]
_SIZED_CONTAINERS: Final = frozenset(
    {"builtins.list", "builtins.tuple", "builtins.dict", "builtins.set", "builtins.range"}
)
_PURE_INIT_STMTS: Final = (
    ir.IRAssignConst,
    ir.IRCopyVar,
    ir.IRLoadAttr,
    ir.IRStoreAttr,
    ir.IRLoadSubscr,
    ir.IRAllocObj,
    ops.IRBinOp,
    ops.IRUnaryOp,
)


def _project_modules_for_bindings(machine: _Transfer) -> tuple[_Scope, ...]:
    symbols = machine.symbols
    if symbols is None or not machine.initialized_functions:
        return ()
    mod_names = {mod for mod, _ in machine.initialized_functions}
    out: list[_Scope] = []
    for sid in symbols.scope_ids_in_project():
        unit = symbols.get_scope_unit(sid)
        if unit.kind is ir.ScopeKind.MODULE and unit.qualname in mod_names:
            out.append(unit)
    return tuple(out)


def _seed_imported_class_aliases(machine: _Transfer, state: _State, module: _Scope) -> _State:
    local_defs = {s.target_var for s in module.stmts if isinstance(s, ir.IRClassDef)}
    for (mod_qual, var_name), atom in machine.initialized_functions.items():
        if mod_qual != module.qualname or var_name in local_defs:
            continue
        if machine.intern.get_atom(atom).kind is not ids.AtomKind.CLASS:
            continue
        if (module.scope_id, var_name) not in state.env_map:
            state = machine.write(state, module, var_name, _Val.from_exact_atom(atom))
    return state


def _materialize_one_class(
    machine: _Transfer, state: _State, module: _Scope, stmt: ir.IRClassDef, cls_atom: ids.AtomId
) -> _State:
    if cls_atom in state.alloc_counts:
        if (module.scope_id, stmt.target_var) not in state.env_map:
            state = machine.write(state, module, stmt.target_var, _Val.from_exact_atom(cls_atom))
        return state
    for base_name in stmt.base_vars:
        if (module.scope_id, base_name) not in state.env_map:
            return state
    state = LocalMetaInterpreter().materialize_metaclass_effects(
        cls_atom,
        stmt,
        state,
        machine.symbols,
        machine.intern,
        machine.norm,
        namespace_metadata_complete=True,
    )
    state = ls.record_allocation(state, cls_atom)
    return machine.write(state, module, stmt.target_var, _Val.from_exact_atom(cls_atom))


def _iter_state_values(state: _State) -> Iterable[_Val]:
    for _, val in state.env_map.items():
        yield val
    for _, (val, _) in state.heap_ver_map.items():
        yield val
    for _, dshape in state.dict_map.items():
        for _, entry in dshape.entries.items():
            yield entry.value


def _sync_live_instance_classes(
    machine: _Transfer, state: _State, known_cls: Mapping[str, ids.AtomId]
) -> _State:
    live = state.live_class_map
    for val in _iter_state_values(state):
        for raw_aid in val.v_exact:
            aid = ids.AtomId(raw_aid)
            desc = machine.intern.get_atom(aid)
            cls_atom = known_cls.get(desc.class_qualname or "") if desc.kind is ids.AtomKind.INSTANCE else None
            if cls_atom is not None and aid not in live:
                live = live.put(aid, bitset_from_ints((cls_atom,)))
    return state if live is state.live_class_map else replace(state, live_class_map=live)


def _materialize_module_pass(
    machine: _Transfer,
    state: _State,
    module: _Scope,
    known_cls: dict[str, ids.AtomId],
) -> tuple[_State, bool]:
    state = _seed_imported_class_aliases(machine, state, module)
    progressed = False
    for stmt in module.stmts:
        if isinstance(stmt, ir.IRCopyVar):
            src_v = state.env_map.get((module.scope_id, stmt.source))
            if src_v is not None:
                state = machine.write(state, module, stmt.target, src_v)
        elif isinstance(stmt, ir.IRClassDef):
            cls_atom = machine.initialized_functions.get((module.qualname, stmt.target_var))
            if cls_atom is not None and machine.intern.get_atom(cls_atom).kind is ids.AtomKind.CLASS:
                known_cls[f"{module.qualname}.{stmt.target_var}"] = cls_atom
                was_ready = cls_atom in state.alloc_counts
                state = _materialize_one_class(machine, state, module, stmt, cls_atom)
                if not was_ready and cls_atom in state.alloc_counts:
                    progressed = True
    return state, progressed


def ensure_plain_project_classes(machine: _Transfer, state: _State) -> _State:
    """Materialize plain classes across all untampered modules in base-before-subclass passes."""
    modules = _project_modules_for_bindings(machine)
    if not modules:
        return state
    known_cls: dict[str, ids.AtomId] = {}
    for _ in range(2):
        any_new = False
        for module in modules:
            state, new_here = _materialize_module_pass(machine, state, module, known_cls)
            any_new = any_new or new_here
        if not any_new:
            break
    return _sync_live_instance_classes(machine, state, known_cls) if known_cls else state


def find_plain_func_scope(machine: _Transfer, qualname: str) -> _Scope | None:
    """Resolve a non-closure, non-generator function or method scope by exact qualname."""
    if machine.symbols is None:
        return None
    for sid in machine.symbols.scope_ids_in_project():
        unit = machine.symbols.get_scope_unit(sid)
        if unit.kind is ir.ScopeKind.FUNCTION and unit.qualname == qualname:
            if unit.cell_vars | unit.free_vars:
                return None
            if any(isinstance(s, (ir.IRYieldStmt, ops.IRYieldFromStmt)) for s in unit.stmts):
                return None
            return unit
    return None


def resolve_cross_module_function(machine: _Transfer, target: ids.AtomId) -> _Scope | None:
    """Look up an imported untampered plain function scope not in root's local call_scopes."""
    if machine.options.interprocedural_slice_mode is InterprocSliceMode.ROOT_SCOPE_ONLY:
        return None
    if target not in machine.initialized_functions.values():
        return None
    desc = machine.intern.get_atom(target)
    return find_plain_func_scope(machine, desc.qualname) if desc.kind is ids.AtomKind.FUNCTION else None


def _find_mro_init_scope(machine: _Transfer, state: _State, cls_atom: ids.AtomId) -> _Scope | None:
    mro = LocalMetaInterpreter().linearize_class_mro(cls_atom, state, machine.symbols, machine.intern)
    if not mro.is_exact_closed:
        return None
    for mro_cls in mro.mro_classes:
        qname = machine.intern.get_atom(mro_cls).qualname
        if qname != "builtins.object":
            scope = find_plain_func_scope(machine, f"{qname}.__init__")
            if scope is not None:
                return scope
    return None


def _is_trusted_plain_class(machine: _Transfer, target: ids.AtomId, qual: str) -> bool:
    if qual.startswith("builtins."):
        return False
    cls_mod, _, cshort = qual.rpartition(".")
    return bool(cls_mod) and machine.initialized_functions.get((cls_mod, cshort)) == target


def _pure_init_self_param(machine: _Transfer, init_scope: _Scope) -> str | None:
    if machine.options.interprocedural_slice_mode is InterprocSliceMode.ROOT_SCOPE_ONLY:
        return None
    sig = init_scope.param_sig
    if init_scope.cell_vars or init_scope.free_vars or sig is None:
        return None
    pos = (*sig.posonly_params, *sig.pos_or_kw_params)
    if not pos or not (1 <= len(init_scope.stmts) <= 16):
        return None
    return pos[0]


def _is_allowed_init_stmt(stmt: ir.IRStmt, self_var: str, globals_set: frozenset[str]) -> bool:
    if not isinstance(stmt, _PURE_INIT_STMTS):
        return False
    if isinstance(stmt, ir.IRStoreAttr) and stmt.base_var != self_var:
        return False
    return globals_set.isdisjoint(ir.stmt_write_vars(stmt))


def _split_init_body(stmts: tuple[ir.IRStmt, ...]) -> tuple[tuple[ir.IRStmt, ...], ir.IRReturnStmt | None]:
    if isinstance(stmts[-1], ir.IRReturnStmt):
        return stmts[:-1], stmts[-1]
    return stmts, None


def _is_pure_leaf_init(machine: _Transfer, init_scope: _Scope) -> bool:
    self_var = _pure_init_self_param(machine, init_scope)
    if self_var is None:
        return False
    body, _ = _split_init_body(init_scope.stmts)
    return all(_is_allowed_init_stmt(s, self_var, init_scope.global_vars) for s in body)


def _eval_pure_leaf_init(
    machine: _Transfer,
    state: _State,
    caller: _Scope,
    stmt: ir.IRCallStmt,
    init_scope: _Scope,
    instance: ids.AtomId,
    bound: _State,
) -> tuple[_State, _Raises] | None:
    if not _is_pure_leaf_init(machine, init_scope):
        return None
    em, cur = replace(machine, incomplete=False, writes={}), bound
    body, ret_stmt = _split_init_body(init_scope.stmts)
    for s in body:
        cur, eff = em.transfer(cur, init_scope, s)
        if eff or em.incomplete:
            return None
    none_val = _Val.from_exact_atom(ids.NONE_ATOM_ID)
    ret = em.read(cur, init_scope, ret_stmt.value_var, ret_stmt.stmt_id) if (ret_stmt and ret_stmt.value_var) else none_val
    if em.incomplete or not ret.is_closed_exact() or ret != none_val:
        return None
    for event, value in em.writes.items():
        machine.writes[event] = machine.writes.get(event, _Val.bottom()).join(value, machine.norm)
    normal = interproc.project_call_exit(cur, init_scope.scope_id, state)
    return machine._bind_optional_result(normal, caller, stmt.target, _Val.from_exact_atom(instance)), False


def _run_plain_init(
    machine: _Transfer,
    state: _State,
    caller: _Scope,
    stmt: ir.IRCallStmt,
    init_scope: _Scope,
    instance: ids.AtomId,
    guards: _Guards,
    resolve: interproc.ResolveSliceCall,
) -> tuple[_State, _Raises] | None:
    bound = machine._bind_call(state, caller, stmt, init_scope, receiver=instance)
    if bound is None:
        return None
    hop = interproc.ResolvedSliceCall(caller.scope_id, stmt, init_scope, instance, guard_preds=guards)
    out = resolve(hop, bound)
    if out.summary is None and out.disposition is interproc.SliceCallDisposition.OUTSIDE_SLICE:
        return _eval_pure_leaf_init(machine, state, caller, stmt, init_scope, instance, bound)
    summary = out.summary
    if summary is None or summary.suspended_yield is not None:
        return None
    for event, value in summary.write_event_sources.items():
        machine.writes[event] = machine.writes.get(event, _Val.bottom()).join(value, machine.norm)
    inst_val = _Val.from_exact_atom(instance)
    normal = state
    if summary.normal is not None:
        normal = interproc.project_call_exit(summary.normal, init_scope.scope_id, state)
        normal = machine._bind_optional_result(normal, caller, stmt.target, inst_val)
    if summary.exception is not None and summary.exception_value is not None:
        committed = interproc.project_call_exit(summary.exception, init_scope.scope_id, state)
        return normal, _Raised(summary.exception_value, summary.normal is not None, committed)
    return normal, False


def construct_plain_class(
    machine: _Transfer,
    state: _State,
    caller: _Scope,
    stmt: ir.IRCallStmt,
    target: ids.AtomId,
    qual: str,
    guards: _Guards,
    resolve: interproc.ResolveSliceCall,
) -> tuple[_State, _Raises] | None:
    """Allocate a plain class instance and execute its plain MRO __init__ if defined."""
    if stmt.kw_args or any(star for _, star in stmt.pos_args):
        return None
    if not _is_trusted_plain_class(machine, target, qual):
        return None
    instance = machine._instance_atom(qual, stmt.stmt_id)
    if machine.options.enable_strong_updates and instance not in state.alloc_counts:
        state = ls.record_allocation(state, instance)
    else:
        state = replace(state, alloc_counts=state.alloc_counts.put(instance, ls.AllocCount.OMEGA))
    state = replace(state, live_class_map=state.live_class_map.put(instance, bitset_from_ints((target,))))
    init_scope = _find_mro_init_scope(machine, state, target)
    if init_scope is None:
        if stmt.pos_args:
            return None
        return machine._bind_optional_result(state, caller, stmt.target, _Val.from_exact_atom(instance)), False
    return _run_plain_init(machine, state, caller, stmt, init_scope, instance, guards, resolve)


def is_trusted_receiver_instance(machine: _Transfer, receiver: ids.AtomId) -> bool:
    """Check whether receiver's class is a verified plain class in initialized_functions."""
    rdesc = machine.intern.get_atom(receiver)
    if rdesc.kind is not ids.AtomKind.INSTANCE or not rdesc.class_qualname:
        return False
    cls_mod, _, cshort = rdesc.class_qualname.rpartition(".")
    cls_atom = machine.initialized_functions.get((cls_mod, cshort)) if cls_mod else None
    return cls_atom is not None and machine.intern.get_atom(cls_atom).kind is ids.AtomKind.CLASS


def _const_int_val(machine: _Transfer, n: int) -> _Val:
    a = machine.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_INT, repr(n), const_val=n))
    return _Val.from_exact_atom(a)


def _len_for_atom(machine: _Transfer, state: _State, aid: ids.AtomId) -> _Val | None:
    desc = machine.intern.get_atom(aid)
    if desc.kind in (ids.AtomKind.CONST_STR, ids.AtomKind.CONST_BYTES) and isinstance(desc.const_val, (str, bytes)):
        return _const_int_val(machine, len(desc.const_val))
    if desc.kind is ids.AtomKind.STR_TOP:
        return _Val.from_exact_atom(ids.INT_TOP_ID)
    if desc.kind is not ids.AtomKind.INSTANCE or desc.class_qualname not in _SIZED_CONTAINERS:
        return None
    tshape = state.tuple_map.get(aid) if desc.class_qualname == "builtins.tuple" else None
    if tshape is not None and tshape.summary is None and len(tshape.exact_alts) == 1:
        return _const_int_val(machine, len(tshape.exact_alts[0].elems))
    return _Val.from_exact_atom(ids.INT_TOP_ID)


def eval_builtin_len(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt
) -> tuple[_State, _Raises] | None:
    """Evaluate builtins.len on closed-exact native strings, bytes, and containers."""
    if stmt.kw_args or len(stmt.pos_args) != 1 or stmt.pos_args[0][1]:
        return None
    arg_val = machine.read(state, caller, stmt.pos_args[0][0], stmt.stmt_id)
    if not arg_val.is_closed_exact() or arg_val.v_exact.is_empty():
        return None
    res = _Val.bottom()
    for raw_aid in arg_val.v_exact:
        part = _len_for_atom(machine, state, ids.AtomId(raw_aid))
        if part is None:
            return None
        res = res.join(part, machine.norm)
    return machine._bind_optional_result(state, caller, stmt.target, res), False
