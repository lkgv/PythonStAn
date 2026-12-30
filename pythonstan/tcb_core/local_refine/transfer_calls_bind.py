"""Bind lexical and method calls and apply their existing local summaries."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, TypeAlias

from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as _Val
from pythonstan.tcb_core.local_refine import (
    interproc_slice_runner as interproc,
    lexical_class_bindings as lex_bind,
    local_state as ls,
    plain_class_interp as plain_cls,
    transfer_pep570_bind as pep570,
    transfer_stdlib_protocols as std_proto,
)
from pythonstan.tcb_core.local_refine.local_meta_ai import LocalMetaInterpreter
from pythonstan.tcb_core.local_refine.transfer_async_gen import _Raised, _Raises
from pythonstan.tcb_core.options import InterprocSliceMode
from pythonstan.utils.immutable_map import ImmutableSet

if TYPE_CHECKING:
    from pythonstan.tcb_core.local_refine.transfer_engine import _Transfer


_State: TypeAlias = ls.LocalExecState
_Scope: TypeAlias = ir.IRScopeUnit
_Stmt: TypeAlias = ir.IRStmt
_PURE_LEAF_STMTS = (
    ir.IRAssignConst,
    ir.IRCopyVar,
    ir.IRLoadAttr,
    ir.IRLoadSubscr,
    ir.IRAllocObj,
    ops.IRBinOp,
    ops.IRUnaryOp,
)
_BOOL_PREDICATES: Final = frozenset({
    "builtins.isinstance", "builtins.issubclass", "builtins.hasattr", "builtins.callable",
})

_ATOM_BUILTIN_MRO: Final = MappingProxyType(
    {
        ids.AtomKind.CONST_BOOL: ("builtins.bool", "builtins.int", "builtins.object"),
        ids.AtomKind.CONST_INT: ("builtins.int", "builtins.object"),
        ids.AtomKind.INT_TOP: ("builtins.int", "builtins.object"),
        ids.AtomKind.CONST_FLOAT: ("builtins.float", "builtins.object"),
        ids.AtomKind.FLOAT_TOP: ("builtins.float", "builtins.object"),
        ids.AtomKind.CONST_STR: ("builtins.str", "builtins.object"),
        ids.AtomKind.STR_TOP: ("builtins.str", "builtins.object"),
        ids.AtomKind.CONST_BYTES: ("builtins.bytes", "builtins.object"),
        ids.AtomKind.CONST_NONE: ("NoneType", "builtins.object"),
    }
)


def _scope_param_set(sig: ir.ParamSigSpec | None) -> frozenset[str]:
    if sig is None:
        return frozenset()
    raw = (
        *sig.posonly_params,
        *sig.pos_or_kw_params,
        *sig.kwonly_params,
        sig.vararg_name,
        sig.kwarg_name,
    )
    return frozenset(name for name in raw if name is not None)


def _decode_guard_item(
    item: object, jumps: Mapping[cfg.StmtId, ir.IRJumpCond], blocked: frozenset[str]
) -> tuple[ir.IRJumpCond, bool] | None:
    if isinstance(item, cfg.EdgeGuardSpec):
        jmp = jumps.get(item.jump_stmt_id)
        if jmp is not None and blocked.isdisjoint(jmp.pred_operands or (jmp.cond_var,)):
            return jmp, item.polarity
        return None
    if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], ir.IRJumpCond):
        return (item[0], item[1]) if isinstance(item[1], bool) else None
    return None


def _call_guard_preds(
    state: _State, caller: _Scope
) -> tuple[tuple[ir.IRJumpCond, bool], ...]:
    if not state.path_guards:
        return ()
    jumps = {s.stmt_id: s for s in caller.stmts if isinstance(s, ir.IRJumpCond)}
    written = {name for s in caller.stmts for name in ir.stmt_write_vars(s)}
    outer = {name for (sc, name), _ in state.env_map.items() if sc != caller.scope_id}
    blocked = frozenset((_scope_param_set(caller.param_sig) & written) | outer)
    pairs = (_decode_guard_item(item, jumps, blocked) for item in state.path_guards)
    return tuple(pair for pair in pairs if pair is not None)


def _call_parameters(
    stmt: ir.IRCallStmt, sig: ir.ParamSigSpec | None, bound: bool
) -> tuple[str, ...] | None:
    if sig is None or sig.vararg_name is not None or sig.kwarg_name is not None:
        return None
    positional = (*sig.posonly_params, *sig.pos_or_kw_params)
    if stmt.kw_args or sig.kwonly_params or len(stmt.pos_args) + bound != len(positional):
        return None
    return None if any(starred for _, starred in stmt.pos_args) else positional


def _is_pure_leaf_body(machine: _Transfer, callee: _Scope) -> bool:
    if machine.options.interprocedural_slice_mode is InterprocSliceMode.ROOT_SCOPE_ONLY:
        return False
    if callee.cell_vars or callee.free_vars:
        return False
    stmts = callee.stmts
    if not (1 <= len(stmts) <= 16) or not isinstance(stmts[-1], ir.IRReturnStmt):
        return False
    if any(w in callee.global_vars for s in stmts for w in ir.stmt_write_vars(s)):
        return False
    return all(isinstance(s, _PURE_LEAF_STMTS) for s in stmts[:-1])


def _eval_pure_leaf_method(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt, callee: _Scope, bound: _State
) -> tuple[_State, _Raises] | None:
    if not _is_pure_leaf_body(machine, callee):
        return None
    em, cur, stmts = replace(machine, incomplete=False, writes={}), bound, callee.stmts
    for s in stmts[:-1]:
        cur, eff = em.transfer(cur, callee, s)
        if eff or em.incomplete:
            return None
    last = stmts[-1]
    assert isinstance(last, ir.IRReturnStmt)
    ret = em.read(cur, callee, last.value_var, last.stmt_id) if last.value_var else _Val.from_exact_atom(ids.NONE_ATOM_ID)
    if em.incomplete or not ret.is_closed_exact():
        return None
    normal = interproc.project_call_exit(cur, callee.scope_id, state)
    return (machine.write(normal, caller, stmt.target, ret) if stmt.target else normal), False


def _finish_bound_hop(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt,
    callee: _Scope, bound: _State, receiver: ids.AtomId, resolve: interproc.ResolveSliceCall,
) -> tuple[_State, _Raises]:
    hop = interproc.ResolvedSliceCall(caller.scope_id, stmt, callee, receiver, guard_preds=_call_guard_preds(state, caller))
    out = resolve(hop, bound)
    if out.summary is None and out.disposition is interproc.SliceCallDisposition.OUTSIDE_SLICE:
        if (leaf := _eval_pure_leaf_method(machine, state, caller, stmt, callee, bound)) is not None:
            return leaf
    if out.summary is None or out.summary.suspended_yield is not None:
        return machine._open_effect(state, caller, stmt)
    return machine._apply_call(state, caller, stmt, callee.scope_id, out.summary)


def _invoke_plain_bound_method(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt,
    desc: ids.AtomDescriptor, resolve: interproc.ResolveSliceCall,
) -> tuple[_State, _Raises] | None:
    receiver = desc.receiver_atom
    if receiver is None or not plain_cls.is_trusted_receiver_instance(machine, receiver):
        return None
    mshort = desc.qualname.rsplit(".", 1)[-1]
    any_slot = ls.FieldSlotKey(receiver, "any_key", "*")
    attr_slot = ls.FieldSlotKey(receiver, "attr", mshort)
    if any_slot in state.heap_ver_map or attr_slot in state.heap_ver_map:
        return None
    callee = plain_cls.find_plain_func_scope(machine, desc.qualname)
    bound = machine._bind_call(state, caller, stmt, callee, receiver=receiver) if callee is not None else None
    return None if callee is None or bound is None else _finish_bound_hop(machine, state, caller, stmt, callee, bound, receiver, resolve)


def _extract_tuple_class_targets(machine: _Transfer, state: _State, aid: ids.AtomId) -> tuple[str, ...] | None:
    shape = state.tuple_map.get(aid)
    if shape is None or shape.summary is not None or len(shape.exact_alts) != 1:
        return None
    out: list[str] = []
    for elem in shape.exact_alts[0].elems:
        sub = _extract_class_targets(machine, state, elem)
        if sub is None:
            return None
        out.extend(sub)
    return tuple(out)


def _has_external_virtual_base(machine: _Transfer, cls_qual: str) -> bool:
    if machine.symbols is None:
        return True
    for sid in machine.symbols.scope_ids_in_project():
        sc = machine.symbols.get_scope_unit(sid)
        for st in sc.stmts:
            if isinstance(st, ir.IRClassDef) and machine.symbols.get_scope_unit(st.child_scope_id).qualname == cls_qual.replace(":", "."):
                if st.decorator_vars or st.metaclass_var is not None:
                    return True
                for bv in st.base_vars:
                    if bv != "object" and machine.symbols.resolve_qualname(f"{sc.module_qualname}.{bv}") is None:
                        return True
    return False


def _extract_class_targets(machine: _Transfer, state: _State, cls_val: _Val) -> tuple[str, ...] | None:
    aid = ls._unique_exact(cls_val) if cls_val.is_closed_exact() else None
    if aid is None:
        return None
    desc = machine.intern.get_atom(aid)
    if desc.kind is ids.AtomKind.CLASS:
        if not desc.qualname.startswith("builtins.") and (_has_external_virtual_base(machine, desc.qualname) or not LocalMetaInterpreter().linearize_class_mro(aid, state, machine.symbols, machine.intern).is_exact_closed):
            return None
        return (desc.qualname,)
    return _extract_tuple_class_targets(machine, state, aid) if desc.class_qualname == "builtins.tuple" else None


def _atom_lineage(machine: _Transfer, state: _State, aid: ids.AtomId) -> tuple[str, ...] | None:
    desc = machine.intern.get_atom(aid)
    if (builtin_mro := _ATOM_BUILTIN_MRO.get(desc.kind)) is not None:
        return builtin_mro
    if desc.kind is not ids.AtomKind.INSTANCE or not desc.class_qualname:
        return None
    if desc.class_qualname.startswith("builtins."):
        return (desc.class_qualname, "builtins.object")
    cls_atom = machine.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, desc.class_qualname))
    mro = LocalMetaInterpreter().linearize_class_mro(cls_atom, state, machine.symbols, machine.intern)
    return tuple(machine.intern.get_atom(c).qualname for c in mro.mro_classes) if mro.is_exact_closed else None


def _isinstance_for_atom(
    machine: _Transfer, state: _State, aid: ids.AtomId, tset: frozenset[str]
) -> _Val | None:
    lineage = _atom_lineage(machine, state, aid)
    if lineage is None:
        return None
    matched = bool(tset & set(lineage))
    res = _Val.from_exact_atom(ids.TRUE_ATOM_ID if matched else ids.FALSE_ATOM_ID)
    if machine.intern.get_atom(aid).kind is ids.AtomKind.INT_TOP and "builtins.bool" in tset and not matched:
        res = res.join(_Val.from_exact_atom(ids.TRUE_ATOM_ID), machine.norm)
    return res


def _eval_builtin_isinstance(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt
) -> tuple[_State, _Raises] | None:
    if stmt.kw_args or len(stmt.pos_args) != 2 or any(star for _, star in stmt.pos_args):
        return None
    obj_val = machine.read(state, caller, stmt.pos_args[0][0], stmt.stmt_id)
    targets = _extract_class_targets(machine, state, machine.read(state, caller, stmt.pos_args[1][0], stmt.stmt_id))
    if targets is None or not obj_val.is_closed_exact() or not obj_val.v_exact:
        return None
    tset, res = frozenset(targets), _Val.bottom()
    for raw_aid in obj_val.v_exact:
        part = _isinstance_for_atom(machine, state, ids.AtomId(raw_aid), tset)
        if part is None:
            return None
        res = res.join(part, machine.norm)
    return machine._bind_optional_result(state, caller, stmt.target, res), False


def _eval_builtin_range(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt
) -> tuple[_State, _Raises] | None:
    args = machine._range_arguments(state, caller, stmt)
    if args is None:
        return None
    start, stop, step = args
    if step == 0:
        return machine._create_range(state, caller, stmt)
    try:
        length = len(range(start, stop, step))
    except OverflowError:
        return None
    owner = machine._instance_atom("builtins.range", stmt.stmt_id)
    if length <= machine.options.range_enum_window:
        state = machine._write_range_layout(state, owner, machine._literal(length), (start, step), stmt.stmt_id)
    else:
        top_int = _Val.from_exact_atom(ids.INT_TOP_ID)
        ev = ImmutableSet.singleton(ls.WriteEventId(stmt.stmt_id))
        heap = state.heap_ver_map.put(ls.FieldSlotKey(owner, "iterator", "stop"), (top_int, ev))
        state = replace(state, heap_ver_map=heap.put(ls.FieldSlotKey(owner, "any_key", "*"), (top_int, ev)))
    state = ls.record_allocation(state, owner)
    return machine._bind_optional_result(state, caller, stmt.target, _Val.from_exact_atom(owner)), False


def _dispatch_builtin_func(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt, desc: ids.AtomDescriptor
) -> tuple[_State, _Raises] | None:
    q = desc.qualname
    if q in _BOOL_PREDICATES:
        return std_proto.eval_closed_bool_predicate(machine, state, caller, stmt, q, _eval_builtin_isinstance)
    if q == "builtins.range":
        return _eval_builtin_range(machine, state, caller, stmt)
    if q == "builtins.len":
        return plain_cls.eval_builtin_len(machine, state, caller, stmt)
    if q == "functools.partial":
        return pep570.construct_local_partial(machine, state, caller, stmt)
    if q in ("operator.methodcaller", "operator.attrgetter"):
        return std_proto.construct_methodcaller_or_attrgetter(machine, state, caller, stmt, q == "operator.methodcaller")
    if q in ("builtins.setattr", "builtins.object.__setattr__"):
        return std_proto.eval_object_or_builtin_setattr(machine, state, caller, stmt)
    if q in ("builtins.getattr", "builtins.object.__getattribute__"):
        return std_proto.eval_object_or_builtin_getattr(machine, state, caller, stmt, q.endswith("__getattribute__"))
    if q.startswith("contextvars.ContextVar."):
        return std_proto.eval_contextvar_method(machine, state, caller, stmt, desc)
    return None


def _dispatch_special_target(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt,
    target: ids.AtomId, resolve: interproc.ResolveSliceCall,
) -> tuple[_State, _Raises] | None:
    desc = machine.intern.get_atom(target)
    if desc.kind is ids.AtomKind.CLASS:
        guards = _call_guard_preds(state, caller)
        return plain_cls.construct_plain_class(machine, state, caller, stmt, target, desc.qualname, guards, resolve)
    if desc.kind is ids.AtomKind.BOUND_METHOD:
        return _invoke_plain_bound_method(machine, state, caller, stmt, desc, resolve)
    if desc.kind is ids.AtomKind.PARTIAL_CALLABLE:
        exp = pep570.expand_call_operands(machine, state, caller, stmt.pos_args, stmt.kw_args, stmt.stmt_id)
        return None if exp is None else pep570.invoke_callable_with_values(machine, state, caller, stmt, target, exp[0], exp[1], resolve)
    if desc.kind is ids.AtomKind.INSTANCE and desc.class_qualname in ("operator.methodcaller", "operator.attrgetter"):
        return std_proto.invoke_operator_functor(machine, state, caller, stmt, target, desc.class_qualname, resolve)
    if desc.kind is ids.AtomKind.BUILTIN_FUNC:
        return _dispatch_builtin_func(machine, state, caller, stmt, desc)
    return None


def exec_call_lexical(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt,
    target: ids.AtomId, resolve: interproc.ResolveSliceCall,
) -> tuple[_State, _Raises]:
    state = plain_cls.ensure_plain_project_classes(machine, state)
    special = _dispatch_special_target(machine, state, caller, stmt, target, resolve)
    if special is not None:
        return special
    generator = machine.generator_scopes.get(target)
    callee = generator or machine.call_scopes.get(target) or plain_cls.resolve_cross_module_function(machine, target)
    if callee is None or machine._code_may_change(state, target):
        return machine._open_effect(state, caller, stmt)
    bound = machine._bind_call(state, caller, stmt, callee)
    if bound is None:
        return machine._open_effect(state, caller, stmt)
    if generator is not None:
        return machine._create_generator(state, caller, stmt, generator, bound), False
    return machine._ordinary_call(state, caller, stmt, callee, bound, resolve)


def exec_call_bound_method(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt,
    target: ids.AtomDescriptor, resolve: interproc.ResolveSliceCall,
) -> tuple[_State, _Raises] | None:
    callee, receiver = machine._verified_bound_method(state, target), target.receiver_atom
    if callee is None or receiver is None:
        return None
    bound = machine._bind_call(state, caller, stmt, callee, receiver=receiver)
    if bound is None:
        return None
    return machine._ordinary_call(state, caller, stmt, callee, bound, resolve, receiver=receiver)


def exec_ordinary_call(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt,
    callee: _Scope, bound: _State, resolve: interproc.ResolveSliceCall, *,
    receiver: ids.AtomId | None = None,
) -> tuple[_State, _Raises]:
    guards = _call_guard_preds(state, caller)
    hop = interproc.ResolvedSliceCall(caller.scope_id, stmt, callee, receiver, guard_preds=guards)
    out = resolve(hop, bound)
    has_splat = any(s for _, s in stmt.pos_args) or any(k is None for k, _ in stmt.kw_args)
    if not has_splat and receiver is None and out.summary is None and out.disposition is interproc.SliceCallDisposition.OUTSIDE_SLICE:
        if (leaf := _eval_pure_leaf_method(machine, state, caller, stmt, callee, bound)) is not None:
            return leaf
    if out.summary is None or out.summary.suspended_yield is not None:
        return machine._open_effect(state, caller, stmt)
    return machine._apply_call(state, caller, stmt, callee.scope_id, out.summary)


def _ensure_lexical_table(machine: _Transfer, scope: _Scope) -> dict[tuple[str, str], ids.AtomId]:
    table, mod = machine.initialized_functions, scope.module_qualname
    if not machine.strict_frame and machine.symbols is not None and not any(m == mod for m, _ in table):
        extra = lex_bind.initialized_lexical_function_bindings(
            scope.scope_id, machine.symbols, machine.intern
        )
        if extra:
            table.update(extra)
    return table


def _seed_callee_lexical_globals(machine: _Transfer, bound: _State, callee: _Scope) -> _State:
    if machine.strict_frame:
        return bound
    missing = sorted(callee.global_vars - callee.local_vars)
    if not missing:
        return bound
    table, mod = _ensure_lexical_table(machine, callee), callee.module_qualname
    for g in missing:
        atom = table.get((mod, g))
        if atom is not None and (callee.scope_id, g) not in bound.env_map:
            bound = machine.write(bound, callee, g, _Val.from_exact_atom(atom))
    return bound


def exec_bind_call(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt,
    callee: _Scope, *, receiver: ids.AtomId | None = None,
) -> _State | None:
    if any(s for _, s in stmt.pos_args) and (callee.param_sig is None or callee.param_sig.vararg_name is None):
        return None
    positional = _call_parameters(stmt, callee.param_sig, receiver is not None)
    if positional is None:
        exp = pep570.expand_call_operands(machine, state, caller, stmt.pos_args, stmt.kw_args, stmt.stmt_id)
        if exp is None:
            return None
        bound_ext = pep570.bind_pep570_values(machine, state, callee, exp[0], exp[1], stmt.stmt_id, receiver=receiver)
        return None if bound_ext is None else _seed_callee_lexical_globals(machine, bound_ext, callee)
    bound = machine.fresh_frame(state, callee, stmt.stmt_id)
    if receiver is not None:
        bound = machine.write(bound, callee, positional[0], _Val.from_exact_atom(receiver))
        positional = positional[1:]
    for name, (arg, _) in zip(positional, stmt.pos_args, strict=True):
        bound = machine.write(bound, callee, name, machine.read(state, caller, arg, stmt.stmt_id))
    return _seed_callee_lexical_globals(machine, bound, callee)


def exec_apply_call(
    machine: _Transfer, state: _State, caller: _Scope, stmt: ir.IRCallStmt,
    callee: cfg.ScopeId, summary: interproc.FunctionTransferSummary,
) -> tuple[_State, _Raises]:
    for event, value in summary.write_event_sources.items():
        machine.writes[event] = machine.writes.get(event, _Val.bottom()).join(value, machine.norm)
    normal = state
    if summary.normal is not None:
        normal = interproc.project_call_exit(summary.normal, callee, state)
        if stmt.target is not None:
            normal = machine.write(normal, caller, stmt.target, summary.return_value)
    if summary.exception is not None and summary.exception_value is not None:
        committed = interproc.project_call_exit(summary.exception, callee, state)
        return normal, _Raised(summary.exception_value, summary.normal is not None, committed)
    return normal, False
