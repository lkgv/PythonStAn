"""Replay local loop steps under trusted CFG and transfer evidence."""
from __future__ import annotations
import json; from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace; from functools import partial
from types import MappingProxyType; from typing import Any, Final, Protocol, TypeGuard
from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops, protocols
from pythonstan.tcb_core.lattice import intern_table as ids, product_lattice as lattice
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.local_refine import certified_loop_narrowing as fn_loop, local_state as ls
from pythonstan.utils.immutable_map import ImmutableSet
IRScopeUnit, IRStmt, _CannotReplay = ir.IRScopeUnit, ir.IRStmt, cfg.LoopReplayUnavailable
_State, _Norm, _Val = ls.LocalExecState, lattice.ConstantQuotientNormalizer, lattice.ProductLatticeVal
_loop_members, _BinOp, _Atom, _FKey = cfg.natural_loop_members, ops.BinOpKind, ids.AtomKind, ls.FieldSlotKey
_Outcome = tuple[bool, _State | None, tuple[protocols.LeakageSlotDiff, ...], str]
LoopVerifier = Callable[[IRScopeUnit, cfg.BlockId, _State, _State, protocols.RelInvProposal], _Outcome]
_TRUTH_LITERALS: Final = frozenset((_Atom.CONST_NONE, _Atom.CONST_BOOL, _Atom.CONST_INT, _Atom.CONST_STR, _Atom.CONST_BYTES))
_SAFE_TRUTH_ATOMS, _STR_ATOMS = _TRUTH_LITERALS | frozenset((_Atom.INT_TOP, _Atom.STR_TOP, _Atom.CONST_FLOAT)), frozenset((_Atom.CONST_STR, _Atom.STR_TOP))
_STR_TO_STR_01, _STR_TO_BOOL_0 = frozenset({"strip", "lstrip", "rstrip", "lower", "upper", "title", "capitalize", "casefold"}), frozenset({"isalnum", "isalpha", "isascii", "isdecimal", "isdigit", "isidentifier", "islower", "isnumeric", "isspace", "istitle", "isupper"})
_IDENTITY_GUARDS, _SAFE_OPAQUE_CALLS = frozenset({"is", "is_not", "is_none", "is_not_none"}), frozenset({"$opaque_unpack", "$opaque_FormattedValue", "$opaque_JoinedStr"})
_NATIVE_DICTS, _NATIVE_LISTS, _NATIVE_SETS = frozenset({"dict", "builtins.dict"}), frozenset({"list", "builtins.list"}), frozenset({"set", "builtins.set"})
_MUTABLE_CONTAINERS, _NATIVE_CONTAINERS = _NATIVE_DICTS | _NATIVE_LISTS | _NATIVE_SETS, _NATIVE_DICTS | _NATIVE_LISTS | _NATIVE_SETS | frozenset({"tuple", "builtins.tuple", "frozenset", "builtins.frozenset", "str", "builtins.str"})
_MUT_SPECS: Final = MappingProxyType({("append", 1): (_NATIVE_LISTS, 0), ("insert", 2): (_NATIVE_LISTS, 1), ("add", 1): (_NATIVE_SETS, 0), ("extend", 1): (_NATIVE_LISTS, -1), ("update", 0): (_NATIVE_SETS | _NATIVE_DICTS, -1), ("update", 1): (_NATIVE_SETS | _NATIVE_DICTS, -1), ("setdefault", 1): (_NATIVE_DICTS, -2), ("setdefault", 2): (_NATIVE_DICTS, 1), ("pop", 0): (_NATIVE_LISTS | _NATIVE_SETS, -1), ("pop", 1): (_NATIVE_LISTS | _NATIVE_DICTS, -1), ("pop", 2): (_NATIVE_DICTS, -1)})
_BOOL_VAL, _STR_TOP_VAL = _Val(bitset_from_ints((ids.TRUE_ATOM_ID, ids.FALSE_ATOM_ID))), _Val.from_exact_atom(ids.STR_TOP_ID)
_INTEGER_COMPARISONS, _INTEGER_DIVISOR_OPS = frozenset((_BinOp.EQ, _BinOp.NE, _BinOp.LT, _BinOp.LE, _BinOp.GT, _BinOp.GE)), frozenset((_BinOp.FLOORDIV, _BinOp.MOD))
_CHECKED_INTEGER_OPS: Final = _INTEGER_COMPARISONS | _INTEGER_DIVISOR_OPS | frozenset((_BinOp.ADD, _BinOp.SUB, _BinOp.MUL, _BinOp.BIT_AND, _BinOp.BIT_OR, _BinOp.BIT_XOR))
_INT_PAYLOAD, _CANDIDATE_TOP_K, _UNMODELED_STMTS = MappingProxyType({_Atom.CONST_INT: int, _Atom.INT_TOP: type(None)}), 30, (ir.IRRaiseStmt, ir.IRImportStmt, ir.IRFuncDef, ir.IRClassDef)
_EXEC_BARRIERS, _CONTAINER_MUTATORS = frozenset({"exec", "eval", "compile", "__import__"}), frozenset({"append", "extend", "add", "insert", "update", "setdefault", "pop"})
class _ProofOutcome(Protocol):
    accepted: bool
    certified_post_state: _State | None
    leakage_diffs: tuple[protocols.LeakageSlotDiff, ...]
    feedback_json: str
ProposalCheck = Callable[[protocols.RelInvProposal, IRScopeUnit, Sequence[IRStmt], _State, _State, frozenset[ids.AtomId], Callable[[_State], tuple[_State, _State]], protocols.SymbolIndexView, ids.SessionInternTable, _Norm], _ProofOutcome]
ReplayStatement = Callable[[_State, IRScopeUnit, IRStmt, protocols.SymbolIndexView, _Norm], _State | None]
def _te() -> Any:
    import pythonstan.tcb_core.local_refine.transfer_engine as te; return te
def _bind_local(state: _State, sid: cfg.ScopeId, name: str, val: _Val) -> _State:
    return replace(state, env_map=state.env_map.put((sid, name), val), scalar_map=state.scalar_map.remove((sid, name)))
def _scope_nonlocals(scope: IRScopeUnit) -> frozenset[str]:
    return scope.cell_vars | scope.free_vars | (frozenset() if scope.kind is ir.ScopeKind.MODULE else scope.global_vars)
def _is_unshadowed_builtin(scope: IRScopeUnit, symbols: protocols.SymbolIndexView, name: str) -> bool:
    return name not in scope.local_vars and symbols.resolve_qualname(f"{scope.module_qualname}.{name}") is None
def _async_or_call_barrier(stmt: IRStmt) -> str:
    if isinstance(stmt, ops.IRUnaryOp): return "async_barrier" if (stmt.op is ops.UnaryOpKind.AWAIT or stmt.is_async_iteration) else ""
    if isinstance(stmt, (ops.IRWithEnter, ops.IRWithExit)): return "async_barrier" if stmt.is_async else "with_protocol_barrier"
    return "opaque_or_exec_barrier" if (isinstance(stmt, ir.IRCallStmt) and ((stmt.func_var.startswith("$opaque_") and stmt.func_var not in _SAFE_OPAQUE_CALLS) or stmt.func_var in _EXEC_BARRIERS)) else ""
def _loop_barrier_reason(stmt: IRStmt) -> str:
    if isinstance(stmt, (ir.IRYieldStmt, ops.IRYieldFromStmt)): return "yield_or_await_barrier"
    return "loop_allocation_barrier" if isinstance(stmt, ir.IRAllocObj) else ("unmodeled_control_or_def_barrier" if isinstance(stmt, _UNMODELED_STMTS) else _async_or_call_barrier(stmt))
def _collect_loop_mutations(loop_stmts: Sequence[IRStmt]) -> tuple[set[str], set[str]]:
    heap_bases, user_writes, mutator_loads, origins = set[str](), set[str](), dict[str, str](), dict[str, str]()
    for stmt in loop_stmts:
        if isinstance(stmt, ir.IRCopyVar): origins[stmt.target] = origins.get(stmt.source, stmt.source)
        elif isinstance(stmt, ir.IRLoadAttr):
            origins[stmt.target] = origins.get(stmt.base_var, stmt.base_var)
            if stmt.attr_name in _CONTAINER_MUTATORS: mutator_loads[stmt.target] = origins[stmt.target]
        elif isinstance(stmt, (ir.IRStoreAttr, ir.IRStoreSubscr)): heap_bases.update((stmt.base_var, origins.get(stmt.base_var, stmt.base_var)))
        elif isinstance(stmt, ir.IRCallStmt) and stmt.func_var in mutator_loads: heap_bases.add(mutator_loads[stmt.func_var])
        user_writes.update(n for n in ir.stmt_write_vars(stmt) if not n.startswith("$") and n.isidentifier())
    return heap_bases, user_writes
def _has_downstream_connection(scope: IRScopeUnit, loop_stmts: Sequence[IRStmt], heap_bases: set[str], user_writes: set[str]) -> bool:
    loop_ids, sig = {s.stmt_id for s in loop_stmts}, scope.param_sig
    if not (outside := [s for s in scope.stmts if s.stmt_id not in loop_ids]): return True
    reads_and_shared = {r for s in outside for r in ir.stmt_read_vars(s)} | set(scope.global_vars) | {n for n, _ in scope.cell_bindings}
    params = set() if sig is None else ({*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params, sig.vararg_name, sig.kwarg_name} - {None})
    return bool(heap_bases & (reads_and_shared | params)) if heap_bases else bool(user_writes & reads_and_shared)
def _has_bound_heap_target(scope: IRScopeUnit, entry_state: _State, heap_bases: set[str], user_writes: set[str]) -> bool:
    return True if (not heap_bases or not entry_state.env_map or user_writes) else any((entry_state.env_map.get((scope.scope_id, b)) or _Val.bottom()) != _Val.bottom() for b in heap_bases)
def is_loop_eligible_for_certsynth(scope: IRScopeUnit, loop_stmts: Sequence[IRStmt], entry_state: _State) -> tuple[bool, str]:
    if not loop_stmts or (reason := next((r for s in loop_stmts if (r := _loop_barrier_reason(s))), "")): return False, ("empty_loop_body" if not loop_stmts else reason)
    heap_bases, user_writes = _collect_loop_mutations(loop_stmts)
    if not heap_bases and not user_writes: return False, "no_state_mutation"
    return (False, "no_downstream_consumed_mutation") if not _has_downstream_connection(scope, loop_stmts, heap_bases, user_writes) else ((True, "") if _has_bound_heap_target(scope, entry_state, heap_bases, user_writes) else (False, "unbound_heap_target"))
def _is_iter_next(stmt: IRStmt | None) -> TypeGuard[ops.IRUnaryOp]:
    return isinstance(stmt, ops.IRUnaryOp) and stmt.op is ops.UnaryOpKind.ITER_NEXT
def _exception_checked_blocks(scope: IRScopeUnit, graph: cfg.ControlFlowGraph) -> frozenset[cfg.BlockId]:
    checked = {s.stmt_id for s in scope.stmts if isinstance(s, ir.IRLoadSubscr | ir.IRStoreSubscr | ir.IRJumpCond) or _is_iter_next(s) or (isinstance(s, ir.IRCopyVar) and s.may_read_unbound) or (isinstance(s, ops.IRBinOp) and s.op in _CHECKED_INTEGER_OPS)}
    return frozenset(b.block_id for b in graph.blocks if b.stmts and b.stmts[-1] in checked)
def _extract_loop_body(scope: IRScopeUnit, graph: cfg.ControlFlowGraph, header: cfg.BlockId) -> tuple[frozenset[cfg.BlockId], tuple[IRStmt, ...]]:
    checked = _exception_checked_blocks(scope, graph)
    members = _loop_members(graph, header, checked)
    try: loop_stmts = ir.loop_replay_body(scope, graph, header, members)
    except _CannotReplay as error:
        if not str(error).startswith("unreplayed_loop_exit:"): raise
        members = cfg.replay_lexical_exit_members(graph, header, members, checked, {s.stmt_id: s.span for s in scope.stmts})
        loop_stmts = ir.loop_replay_body(scope, graph, header, members)
    if any(isinstance(stmt, ir.IRAllocObj) for stmt in loop_stmts): raise _CannotReplay("loop_allocation_not_supported")
    return members, tuple(loop_stmts)
def _bound_val(state: _State, sid: cfg.ScopeId, name: str, intern: ids.SessionInternTable) -> _Val | None:
    val = state.env_map.get((sid, name))
    return None if (val is None or val == _Val.bottom() or any(intern.get_port(ids.PortId(p)).kind is ids.OpenPortKind.UNBOUND_LOCAL for p in val.omega_open)) else val
def _only_lookup_ports(val: _Val, intern: ids.SessionInternTable) -> bool:
    return not val.omega_open.is_empty() and all(intern.get_port(ids.PortId(p)).kind is ids.OpenPortKind.OPEN_CONTAINER_LOOKUP for p in val.omega_open)
def _is_identity_bool_var(scope: IRScopeUnit, name: str) -> bool:
    defs = [] if name in _scope_nonlocals(scope) else [s for s in scope.stmts if name in ir.stmt_write_vars(s)]
    return bool(defs) and all((isinstance(s, ops.IRBinOp) and s.op in (_BinOp.IS, _BinOp.IS_NOT)) or (isinstance(s, ir.IRAssignConst) and s.lit_kind is ir.LiteralKind.BOOL) for s in defs)
def _finalizer_free(atoms: Sequence[ids.AtomDescriptor], symbols: protocols.SymbolIndexView) -> bool:
    for a in atoms:
        if a.kind in _SAFE_TRUTH_ATOMS or a.kind in (_Atom.CLASS, _Atom.FUNCTION, _Atom.MODULE): continue
        if a.kind not in (_Atom.INSTANCE, _Atom.CLASS_REP) or not (cn := a.class_qualname) or (cn not in _NATIVE_CONTAINERS and (symbols.resolve_qualname(cn) is None or symbols.resolve_qualname(f"{cn}.__del__") is not None)): return False
    return bool(atoms)
def _mutator_value(method: str, cnames: set[str], args: Sequence[_Val], open_val: _Val) -> _Val | None:
    spec = _MUT_SPECS.get((method, len(args)))
    return None if (spec is None or not (cnames <= spec[0])) else (args[spec[1]] if spec[1] >= 0 else (_Val.from_exact_atom(ids.NONE_ATOM_ID) if spec[1] == -2 else open_val))
def _prior_seq_elems(state: _State, owner: ids.AtomId, norm: _Norm) -> _Val:
    acc, shape = _Val.bottom(), state.tuple_map.get(owner)
    for e in (() if shape is None else (*(e for alt in shape.exact_alts for e in alt.elems), *((() if shape.summary is None else (*shape.summary.prefix, shape.summary.rest))))): acc = acc.join(e, norm)
    return acc
def _single_writers(stmts: Sequence[IRStmt]) -> dict[str, IRStmt]:
    counts = Counter(w for s in stmts for w in ir.stmt_write_vars(s))
    return {w: s for s in stmts for w in ir.stmt_write_vars(s) if counts[w] == 1}
def _kwarg_touches(s: IRStmt, kw: str) -> bool:
    return True if kw in ir.stmt_write_vars(s) else ((s.base_var == kw) if isinstance(s, (ir.IRStoreAttr, ir.IRStoreSubscr)) else (isinstance(s, ir.IRLoadAttr) and s.base_var == kw and s.attr_name in _CONTAINER_MUTATORS))
def _unwrap_sorted_src(scope: IRScopeUnit, symbols: protocols.SymbolIndexView, sw: dict[str, IRStmt], src: IRStmt | None) -> IRStmt | None:
    return (sw.get(src.pos_args[0][0]) if _is_unshadowed_builtin(scope, symbols, "sorted") else None) if (isinstance(src, ir.IRCallStmt) and (src.func_var, len(src.pos_args), bool(src.kw_args)) == ("sorted", 1, False)) else src
def _items_call_base(scope: IRScopeUnit, symbols: protocols.SymbolIndexView, sw: dict[str, IRStmt], base_var: str) -> str | None:
    nxt = sw.get(unp.pos_args[0][0]) if isinstance(unp := sw.get(base_var), ir.IRCallStmt) and (unp.func_var, len(unp.pos_args)) == ("$opaque_unpack", 1) else None
    ini = sw.get(nxt.operand_var) if _is_iter_next(nxt) else None
    src = _unwrap_sorted_src(scope, symbols, sw, sw.get(ini.operand_var) if isinstance(ini, ops.IRUnaryOp) and ini.op is ops.UnaryOpKind.ITER_INIT else None)
    ld = sw.get(src.func_var) if isinstance(src, ir.IRCallStmt) and not (*src.pos_args, *src.kw_args) else None
    return ld.base_var if isinstance(ld, ir.IRLoadAttr) and ld.attr_name == "items" else None
def _is_kwarg_items_unpack(scope: IRScopeUnit, symbols: protocols.SymbolIndexView, base_var: str) -> bool:
    kw = scope.param_sig.kwarg_name if scope.param_sig is not None else None
    return kw is not None and not any(_kwarg_touches(s, kw) for s in scope.stmts) and _items_call_base(scope, symbols, _single_writers(scope.stmts), base_var) == kw
def _stmt_escapes_var(s: IRStmt, var: str) -> bool:
    if isinstance(s, ir.IRCallStmt): return var in {a for a, _ in s.pos_args} | {v for _, v in s.kw_args}
    return (s.value_var == var) if isinstance(s, (ir.IRStoreAttr, ir.IRStoreSubscr)) else ((var in (*s.elem_vars, *s.key_vars)) if isinstance(s, ir.IRAllocObj) else (isinstance(s, ir.IRCopyVar) and s.source == var and not s.target.startswith("$ir_")))
def _prefix_through_loop(stmts: Sequence[IRStmt], body_ids: set[cfg.StmtId]) -> list[IRStmt]:
    out, seen = list[IRStmt](), False
    for s in stmts:
        if s.stmt_id in body_ids: seen = True
        elif seen: break
        out.append(s)
    return out
def _is_pure_acyclic_unit(unit: IRScopeUnit, cgraph: cfg.ControlFlowGraph, arity: int) -> bool:
    sig = unit.param_sig
    if sig is None or unit.cell_vars or unit.free_vars or any(b.is_loop_header for b in cgraph.blocks) or (sig.posonly_params, sig.kwonly_params, sig.vararg_name, sig.kwarg_name, sig.default_init_vars) != ((), (), None, None, ()): return False
    return len(sig.pos_or_kw_params) == arity and not any(isinstance(s, (ir.IRStoreAttr, ir.IRStoreSubscr, ir.IRAllocObj)) or _loop_barrier_reason(s) for s in unit.stmts)
def _plain_helper_scope(scope: IRScopeUnit, symbols: protocols.SymbolIndexView, intern: ids.SessionInternTable, fn_name: str, arity: int) -> IRScopeUnit | None:
    aid = symbols.resolve_qualname(f"{scope.module_qualname}.{fn_name}") if fn_name.isidentifier() and fn_name not in scope.local_vars else None
    if aid is None or intern.get_atom(aid).kind is not _Atom.FUNCTION: return None
    callees = [u for sid in symbols.scope_ids_in_project() if (u := symbols.get_scope_unit(sid)).qualname == intern.get_atom(aid).qualname and sid != scope.scope_id]
    return callees[0] if len(callees) == 1 and _is_pure_acyclic_unit(callees[0], symbols.get_cfg(callees[0].scope_id), arity) else None
def _init_helper_state(callee: IRScopeUnit, args: Sequence[_Val], base_state: _State) -> _State:
    empty = base_state.env_map.__class__.empty()
    cstate, sig = _State(empty, empty, empty, empty, empty, empty), callee.param_sig
    for p, v in zip(() if sig is None else sig.pos_or_kw_params, args, strict=True): cstate = _bind_local(cstate, callee.scope_id, p, v)
    return cstate
def _propagate_succs(cgraph: cfg.ControlFlowGraph, bid: cfg.BlockId, cur: _State, bstates: dict[cfg.BlockId, _State], norm: _Norm) -> None:
    for e in cgraph.succs(bid):
        if e.channel is not cfg.EdgeChannel.EXCEPTION: bstates[e.dst] = cur if (prev := bstates.get(e.dst)) is None else (ls.join_local_states(prev, cur, norm) or cur)
def _str_method_result(method: str, arity: int) -> _Val | None:
    return _STR_TOP_VAL if ((method in _STR_TO_STR_01 and arity <= 1) or (method == "replace" and arity in (2, 3))) else (_BOOL_VAL if ((method in ("startswith", "endswith") and arity == 1) or (method in _STR_TO_BOOL_0 and arity == 0)) else None)
def _is_trivial_stop_stmt(st: IRStmt) -> bool:
    return isinstance(st, (ir.IRCatchExc, ir.IRGoto)) or (isinstance(st, ir.IRAssignConst) and st.target.startswith("$block_"))
_IMMUT_ITER: Final = frozenset({"builtins.tuple", "builtins.range", "builtins.tuple_iterator", "builtins.range_iterator"})
def _tracked_owners(state: _State, intern: ids.SessionInternTable) -> set[ids.AtomId]:
    return {a for a in (*state.tuple_map.keys(), *state.dict_map.keys(), *(fk.owner_atom for fk, _ in state.heap_ver_map.items())) if intern.get_atom(a).class_qualname not in _IMMUT_ITER}
def _add_stop(res: tuple[tuple[cfg.CFGEdge, _State], ...], stop: cfg.CFGEdge | None, st: _State, mem: frozenset[cfg.BlockId]) -> tuple[tuple[cfg.CFGEdge, _State], ...]:
    return (*res, (stop, st)) if (stop is not None and stop.dst not in mem and all(e.dst in mem for e, _ in res)) else res
@dataclass(frozen=True, slots=True)
class _Replay:
    scope: IRScopeUnit
    graph: cfg.ControlFlowGraph
    header: cfg.BlockId
    members: frozenset[cfg.BlockId]
    symbols: protocols.SymbolIndexView
    norm: _Norm
    intern: ids.SessionInternTable
    step: ReplayStatement | None = None
    helper_depth: int = 0
    def _open_lookup_val(self, site: cfg.StmtId, exact: _Val | None = None) -> _Val:
        base = _Val(omega_open=bitset_from_ints((self.intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.OPEN_CONTAINER_LOOKUP, site)),)))
        return base if exact is None else base.join(_Val(v_exact=exact.v_exact), self.norm)
    def _check_truth(self, state: _State, stmt: ir.IRJumpCond) -> None:
        if stmt.raw_pred_kind in _IDENTITY_GUARDS or stmt.pred_kind_name in _IDENTITY_GUARDS: return
        if stmt.raw_pred_kind != "truth" or stmt.pred_operands != (stmt.cond_var,): raise _CannotReplay(f"unsupported_guard:{stmt.stmt_id}")
        if not ((_bound_val(state, self.scope.scope_id, stmt.cond_var, self.intern) is not None and _is_identity_bool_var(self.scope, stmt.cond_var)) or self._closed_operands(state, stmt.cond_var, literals=True, safe_truth=True)): raise _CannotReplay(f"unproved_guard_truth:{stmt.stmt_id}")
    def _closed_operands(self, state: _State, name: str, *, literals: bool = False, safe_truth: bool = False) -> tuple[ids.AtomDescriptor, ...]:
        value = state.env_map.get((self.scope.scope_id, name))
        if value is None or not value.is_closed_exact() or (literals and value.v_heur): return ()
        atoms, allowed = tuple(self.intern.get_atom(ids.AtomId(a)) for a in value.v_exact), (_SAFE_TRUTH_ATOMS if safe_truth else _TRUTH_LITERALS)
        return atoms if (atoms and (not literals or allowed.issuperset(a.kind for a in atoms))) else ()
    def _has_closed_kinds(self, state: _State, name: str, kinds: frozenset[ids.AtomKind]) -> bool:
        return bool(atoms := self._closed_operands(state, name)) and {a.kind for a in atoms} <= kinds
    def _is_entry_dom_local(self, name: str) -> bool:
        dom, cur, seen = set[cfg.StmtId](), self.graph.entry_block, set[cfg.BlockId]()
        while cur != self.header and cur not in seen:
            seen.add(cur)
            dom.update(self.graph.get_block(cur).stmts)
            if len(nxt := [e.dst for e in self.graph.succs(cur) if e.channel is not cfg.EdgeChannel.EXCEPTION]) != 1: break
            cur = nxt[0]
        return any(s.stmt_id in dom and name in ir.stmt_write_vars(s) for s in self.scope.stmts)
    def _check_capture(self, state: _State, stmt: ir.IRCopyVar) -> None:
        if stmt.target.startswith("$ir_"):
            if (self.scope.scope_id, stmt.source) in _te()._entry_parameters(self.scope) and _finalizer_free(self._closed_operands(state, stmt.source), self.symbols): return
            has_del, val = any(isinstance(s, ir.IRCallStmt) and s.func_var == "$opaque_Delete" for s in self.scope.stmts), state.env_map.get((self.scope.scope_id, stmt.source))
            if stmt.source in (self.scope.local_vars - _scope_nonlocals(self.scope)) and not has_del and val is not None and (_only_lookup_ports(val, self.intern) or (_bound_val(state, self.scope.scope_id, stmt.source, self.intern) is not None and self._is_entry_dom_local(stmt.source))): return
        raise _CannotReplay(f"unproved_local_capture:{stmt.stmt_id}")
    def _check_integer_effect(self, state: _State, stmt: ops.IRBinOp) -> None:
        left, right = self._closed_operands(state, stmt.left_var), self._closed_operands(state, stmt.right_var)
        if not left or not right or any(type(a.const_val) is not _INT_PAYLOAD.get(a.kind) for a in left + right): raise _CannotReplay(f"unproved_integer_effect:{stmt.stmt_id}")
        if stmt.op in _INTEGER_DIVISOR_OPS and any(type(a.const_val) is not int or a.const_val == 0 for a in right): raise _CannotReplay(f"unproved_integer_divisor:{stmt.stmt_id}")
    def _check_integer_result(self, state: _State, stmt: ops.IRBinOp) -> None:
        atoms, kinds = self._closed_operands(state, stmt.target), ({_Atom.CONST_BOOL: bool} if stmt.op in _INTEGER_COMPARISONS else _INT_PAYLOAD)
        if not atoms or any(type(atom.const_val) is not kinds.get(atom.kind) for atom in atoms): raise _CannotReplay(f"unproved_integer_result:{stmt.stmt_id}")
    def _body_stmts(self) -> list[IRStmt]:
        m_ids = {st for b in self.members for st in self.graph.get_block(b).stmts}
        return [s for s in self.scope.stmts if s.stmt_id in m_ids]
    def _loop_attr_load(self, func_var: str, allowed: frozenset[str] | None = None) -> tuple[str, str] | None:
        body = self._body_stmts()
        wcounts, copies, loads = Counter(w for s in body for w in ir.stmt_write_vars(s)), dict[str, str](), dict[str, tuple[str, str]]()
        for s in body:
            if wcounts.get(next(iter(ir.stmt_write_vars(s)), ""), 0) != 1: continue
            if isinstance(s, ir.IRCopyVar):
                copies[s.target] = copies.get(s.source, s.source)
                if s.source in loads: loads[s.target] = loads[s.source]
            elif isinstance(s, ir.IRLoadAttr) and (allowed is None or s.attr_name in allowed): loads[s.target] = (copies.get(s.base_var, s.base_var), s.attr_name)
        return loads.get(func_var)
    def _weak_mutate_owners(self, state: _State, recv: _Val, elem: _Val, site: cfg.StmtId, pop_only: bool) -> _State:
        ev, out = ImmutableSet.singleton(ls.WriteEventId(site)), state
        for aid in recv.v_exact:
            owner, prior = ids.AtomId(aid), _prior_seq_elems(out, ids.AtomId(aid), self.norm)
            out = replace(out, dict_map=out.dict_map.remove(owner), tuple_map=out.tuple_map.remove(owner))
            cur = out.heap_ver_map.get(_FKey(owner, "any_key", "*"))
            wval = (cur[0].join(prior, self.norm) if cur is not None else (prior or elem)) if pop_only else prior.join(elem, self.norm)
            out = ls.write_weak_heap_entry(out, _FKey(owner, "any_key", "*"), (wval, ev), self.norm)
            for fk, _ in (() if pop_only else out.heap_ver_map.items()):
                if (fk.owner_atom, fk.key_kind) == (owner, "const_key"): out = ls.write_weak_heap_entry(out, fk, (elem, ev), self.norm)
        return out
    def _fallback_mutator_call(self, state: _State, stmt: ir.IRCallStmt, args: Sequence[_Val]) -> _State | None:
        if (m_info := self._loop_attr_load(stmt.func_var, _CONTAINER_MUTATORS)) is None: return None
        b_atoms, open_v = self._closed_operands(state, m_info[0]), self._open_lookup_val(stmt.stmt_id)
        cnames = {a.class_qualname or "" for a in b_atoms}
        elem = _mutator_value(m_info[1], cnames, args, open_v) if b_atoms and cnames <= _MUTABLE_CONTAINERS else None
        if elem is None or (recv := state.env_map.get((self.scope.scope_id, m_info[0]))) is None: return None
        out = self._weak_mutate_owners(state, recv, elem, stmt.stmt_id, m_info[1] == "pop")
        return out if stmt.target is None else _bind_local(out, self.scope.scope_id, stmt.target, open_v)
    def _fallback_str_call(self, state: _State, stmt: ir.IRCallStmt, args: Sequence[_Val]) -> _State | None:
        if stmt.target is None or stmt.target in _scope_nonlocals(self.scope): return None
        if (stmt.func_var, len(args)) == ("str", 1) and _is_unshadowed_builtin(self.scope, self.symbols, "str"):
            return _bind_local(state, self.scope.scope_id, stmt.target, _STR_TOP_VAL) if self._has_closed_kinds(state, stmt.pos_args[0][0], _SAFE_TRUTH_ATOMS) else None
        m_info = self._loop_attr_load(stmt.func_var)
        res = None if m_info is None or not self._has_closed_kinds(state, m_info[0], _STR_ATOMS) else _str_method_result(m_info[1], len(args))
        return _bind_local(state, self.scope.scope_id, stmt.target, res) if (res is not None and all(self._has_closed_kinds(state, n, _STR_ATOMS) for n, _ in stmt.pos_args)) else None
    def _step_helper_block(self, blk: cfg.BasicBlock, cur: _State, smap: dict[cfg.StmtId, IRStmt]) -> tuple[_State, _Val | None]:
        ret_val = _Val.bottom()
        for sid in blk.stmts:
            st = smap[sid]
            if isinstance(st, ir.IRReturnStmt):
                if (rv := (_Val.from_exact_atom(ids.NONE_ATOM_ID) if st.value_var is None else _bound_val(cur, self.scope.scope_id, st.value_var, self.intern))) is None: return cur, None
                ret_val = ret_val.join(rv, self.norm)
            else: cur = self._replay_statement(cur, st, False)
        return cur, ret_val
    def _fallback_helper_call(self, state: _State, stmt: ir.IRCallStmt, args: Sequence[_Val]) -> _State | None:
        if self.helper_depth > 0 or stmt.target is None or stmt.target in _scope_nonlocals(self.scope) or (callee := _plain_helper_scope(self.scope, self.symbols, self.intern, stmt.func_var, len(args))) is None: return None
        cgraph, cstate = self.symbols.get_cfg(callee.scope_id), _init_helper_state(callee, args, state)
        sub = _Replay(callee, cgraph, cgraph.entry_block, frozenset(b.block_id for b in cgraph.blocks), self.symbols, self.norm, self.intern, self.step, 1)
        smap, bstates, ret_val = {s.stmt_id: s for s in callee.stmts}, {cgraph.entry_block: cstate}, _Val.bottom()
        for blk in cgraph.blocks:
            if (cur := bstates.get(blk.block_id)) is None: continue
            cur, brv = sub._step_helper_block(blk, cur, smap)
            if brv is None: return None
            ret_val = ret_val.join(brv, self.norm)
            _propagate_succs(cgraph, blk.block_id, cur, bstates, self.norm)
        return None if ret_val == _Val.bottom() else _bind_local(state, self.scope.scope_id, stmt.target, ret_val)
    def _fresh_container_owner(self, state: _State, sw: dict[str, IRStmt], body_ids: set[cfg.StmtId], prefix: Sequence[IRStmt], var: str) -> ids.AtomId | None:
        astmt, bval = sw.get(var), state.env_map.get((self.scope.scope_id, var))
        ok_alloc = isinstance(astmt, ir.IRAllocObj) and astmt.stmt_id not in body_ids and astmt.alloc_kind in ("list", "dict", "set") and not (*astmt.elem_vars, *astmt.key_vars)
        return None if (not ok_alloc or bval is None or not bval.is_closed_exact() or len(bval.v_exact) != 1 or any(_stmt_escapes_var(s, var) for s in prefix)) else ids.AtomId(next(iter(bval.v_exact)))
    def _isolated_local_containers(self, state: _State) -> set[ids.AtomId] | None:
        body = self._body_stmts()
        hb, _ = _collect_loop_mutations(body)
        if not hb or (hb & _scope_nonlocals(self.scope)) or state.cell_map: return None
        body_ids, sw = {s.stmt_id for s in body}, _single_writers(self.scope.stmts)
        prefix = _prefix_through_loop(self.scope.stmts, body_ids)
        oset = {o for b in hb if (o := self._fresh_container_owner(state, sw, body_ids, prefix, b)) is not None}
        return oset if len(oset) == len(hb) and _tracked_owners(state, self.intern) <= oset else None
    def _fallback_isolated_call(self, state: _State, stmt: ir.IRCallStmt) -> _State | None:
        if self.helper_depth > 0 or stmt.target is None or stmt.target in _scope_nonlocals(self.scope) or not stmt.func_var.isidentifier() or stmt.func_var in _EXEC_BARRIERS or self._isolated_local_containers(state) is None: return None
        return _bind_local(state, self.scope.scope_id, stmt.target, _Val.from_open_port(self.intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, stmt.stmt_id))))
    def _pos_call_args(self, state: _State, stmt: ir.IRCallStmt) -> tuple[_Val, ...] | None:
        if stmt.kw_args or any(star for _, star in stmt.pos_args): return None
        args = tuple(filter(None, (_bound_val(state, self.scope.scope_id, n, self.intern) for n, _ in stmt.pos_args)))
        return args if len(args) == len(stmt.pos_args) else None
    def _fallback_call(self, state: _State, stmt: ir.IRCallStmt) -> _State | None:
        if (args := self._pos_call_args(state, stmt)) is None: return None
        sid = self.scope.scope_id
        if (stmt.func_var, len(args)) == ("$opaque_unpack", 1) and stmt.target is not None: return _bind_local(state, sid, stmt.target, self._open_lookup_val(stmt.stmt_id))
        if stmt.func_var in ("$opaque_FormattedValue", "$opaque_JoinedStr"): return state if stmt.target is None else _bind_local(state, sid, stmt.target, _STR_TOP_VAL)
        for fn in (self._fallback_mutator_call, self._fallback_str_call, self._fallback_helper_call):
            if (res := fn(state, stmt, args)) is not None: return res
        return self._fallback_isolated_call(state, stmt)
    def _fallback_load_attr(self, state: _State, stmt: ir.IRLoadAttr) -> _State | None:
        sid = self.scope.scope_id
        if stmt.target in _scope_nonlocals(self.scope) or (bval := _bound_val(state, sid, stmt.base_var, self.intern)) is None: return None
        if len(self._closed_operands(state, stmt.base_var)) == 1:
            owner = ids.AtomId(next(iter(bval.v_exact)))
            slot, wild = state.heap_ver_map.get(_FKey(owner, "attr", stmt.attr_name)), state.heap_ver_map.get(_FKey(owner, "any_key", "*"))
            if slot is not None and slot[0] != _Val.bottom(): return _bind_local(state, sid, stmt.target, slot[0] if wild is None else slot[0].join(wild[0], self.norm))
        return _bind_local(state, sid, stmt.target, self._open_lookup_val(stmt.stmt_id))
    def _fallback_aug_assign(self, state: _State, stmt: ops.IRAugAssign) -> _State | None:
        sid, nonlocals = self.scope.scope_id, _scope_nonlocals(self.scope)
        bval, rval = _bound_val(state, sid, stmt.base_var, self.intern), _bound_val(state, sid, stmt.rhs_var, self.intern)
        if ({stmt.base_var, stmt.rhs_var, stmt.target} & nonlocals) or bval is None or rval is None: return None
        oval, inst = self._open_lookup_val(stmt.stmt_id), bitset_from_ints(aid for aid in bval.v_exact if self.intern.get_atom(ids.AtomId(aid)).kind is _Atom.INSTANCE)
        out = state if inst.is_empty() else self._weak_mutate_owners(state, _Val(inst), oval, stmt.stmt_id, False)
        return _bind_local(out, sid, stmt.target, oval if inst.is_empty() else oval.join(_Val(inst), self.norm))
    def _fallback_unary_or_aug(self, state: _State, stmt: ops.IRAugAssign | ops.IRUnaryOp) -> _State | None:
        if isinstance(stmt, ops.IRAugAssign): return self._fallback_aug_assign(state, stmt)
        ok = stmt.op is ops.UnaryOpKind.NOT and stmt.target not in _scope_nonlocals(self.scope) and _bound_val(state, self.scope.scope_id, stmt.operand_var, self.intern) is not None
        return _bind_local(state, self.scope.scope_id, stmt.target, _BOOL_VAL) if ok else None
    def _fallback_binop_or_copy(self, state: _State, stmt: ir.IRCopyVar | ops.IRBinOp) -> _State | None:
        sid, nonlocals = self.scope.scope_id, _scope_nonlocals(self.scope)
        if isinstance(stmt, ir.IRCopyVar):
            return None if (({stmt.source, stmt.target} & nonlocals) or (val := _bound_val(state, sid, stmt.source, self.intern)) is None) else _bind_local(state, sid, stmt.target, val)
        if None in (_bound_val(state, sid, stmt.left_var, self.intern), _bound_val(state, sid, stmt.right_var, self.intern)): return None
        if stmt.op in (_BinOp.IS, _BinOp.IS_NOT): return _bind_local(state, sid, stmt.target, _BOOL_VAL)
        ra = self._closed_operands(state, stmt.right_var)
        return _bind_local(state, sid, stmt.target, _BOOL_VAL) if (stmt.op in (_BinOp.IN, _BinOp.NOT_IN) and ra and {a.class_qualname for a in ra} <= _NATIVE_CONTAINERS) else None
    def _fallback_unpack_subscr(self, state: _State, stmt: ir.IRLoadSubscr) -> _State | None:
        idx = self._closed_operands(state, stmt.index_var)
        if _bound_val(state, self.scope.scope_id, stmt.base_var, self.intern) is None or not idx or not ({a.kind for a in idx} <= {_Atom.CONST_INT}): return None
        if not any(isinstance(s, ir.IRCallStmt) and (s.func_var, s.target) == ("$opaque_unpack", stmt.base_var) for s in self.scope.stmts): return None
        val = _STR_TOP_VAL if {a.const_val for a in idx} == {0} and _is_kwarg_items_unpack(self.scope, self.symbols, stmt.base_var) else self._open_lookup_val(stmt.stmt_id)
        return _bind_local(state, self.scope.scope_id, stmt.target, val)
    def _fallback_dict_store(self, state: _State, stmt: ir.IRStoreSubscr) -> _State | None:
        sid, ra = self.scope.scope_id, self._closed_operands(state, stmt.base_var)
        kv, vv = _bound_val(state, sid, stmt.index_var, self.intern), _bound_val(state, sid, stmt.value_var, self.intern)
        if not ra or kv is None or vv is None or not ({a.class_qualname for a in ra} <= _NATIVE_DICTS) or not (kv.is_closed_exact() or _only_lookup_ports(kv, self.intern)): return None
        return None if (recv := state.env_map.get((sid, stmt.base_var))) is None else self._weak_mutate_owners(state, recv, vv, stmt.stmt_id, False)
    def _fallback_stmt(self, state: _State, stmt: IRStmt) -> _State | None:
        if isinstance(stmt, ir.IRCallStmt): return self._fallback_call(state, stmt)
        if isinstance(stmt, ir.IRLoadAttr): return self._fallback_load_attr(state, stmt)
        if isinstance(stmt, (ops.IRUnaryOp, ops.IRAugAssign)): return self._fallback_unary_or_aug(state, stmt)
        if isinstance(stmt, ir.IRStoreSubscr): return self._fallback_dict_store(state, stmt)
        return self._fallback_binop_or_copy(state, stmt) if isinstance(stmt, (ir.IRCopyVar, ops.IRBinOp)) else (self._fallback_unpack_subscr(state, stmt) if isinstance(stmt, ir.IRLoadSubscr) else None)
    def _step_or_fallback(self, state: _State, stmt: IRStmt) -> _State:
        step = _te().replay_local_stmt if self.step is None else self.step
        if (out := (step(state, self.scope, stmt, self.symbols, self.norm) or self._fallback_stmt(state, stmt))) is None: raise _CannotReplay(f"unsupported_statement:{stmt.stmt_id}")
        return out
    def _replay_statement(self, state: _State, stmt: IRStmt, check_exception: bool) -> _State:
        if isinstance(stmt, (ir.IRJumpCond, ir.IRGoto)):
            if isinstance(stmt, ir.IRJumpCond): self._check_truth(state, stmt)
            return state
        integer = stmt if (check_exception and isinstance(stmt, ops.IRBinOp) and stmt.op in _CHECKED_INTEGER_OPS) else None
        if integer is not None: self._check_integer_effect(state, integer)
        if isinstance(stmt, ir.IRCopyVar) and stmt.may_read_unbound:
            self._check_capture(state, stmt)
            stmt = replace(stmt, may_read_unbound=False)
        outcome = self._step_or_fallback(state, stmt)
        if integer is not None: self._check_integer_result(outcome, integer)
        return outcome
    def _open_iter_elem(self, state: _State, stmt: ops.IRUnaryOp) -> _Val:
        it_val, elem_exact = state.env_map.get((self.scope.scope_id, stmt.operand_var)), None
        for aid in (() if it_val is None else it_val.v_exact):
            if (slot := state.heap_ver_map.get(_FKey(ids.AtomId(aid), "any_key", "*"))) is not None and not slot[0].v_exact.is_empty():
                elem_exact = slot[0] if elem_exact is None else elem_exact.join(_Val(v_exact=slot[0].v_exact), self.norm)
        return self._open_lookup_val(stmt.stmt_id, elem_exact)
    def _nested_stop_edge(self, block: cfg.BlockId, stmt: ops.IRUnaryOp) -> cfg.CFGEdge | None:
        if len(fails := self.graph.succs(block, cfg.EdgeChannel.EXCEPTION)) != 2: return None
        c, u = (fails[1], fails[0]) if fails[0].caught_exc_names == () else (fails[0], fails[1])
        if (c.caught_exc_names, u.caught_exc_names) != (("builtins.StopIteration",), ()) or u.dst in self.members: return None
        orig = ops.iteration_exit_origin(self.graph, c.dst, frozenset({block}))
        return c if orig is not None and orig.stmts[-1:] == (stmt.stmt_id,) and _te()._is_stop_iteration_handler(self.scope, c.dst, stmt.span) else None
    def _resolve_stop_exit(self, block: cfg.BlockId, stmt: ops.IRUnaryOp) -> cfg.CFGEdge | None:
        stop, smap = _te()._compiler_range_stop_edge(self.graph, block, self.scope, stmt) or self._nested_stop_edge(block, stmt), {s.stmt_id: s for s in self.scope.stmts}
        for _ in range(3):
            if stop is None or stop.dst not in self.members: return stop
            succs, ok = self.graph.succs(stop.dst), all(_is_trivial_stop_stmt(smap[x]) for x in self.graph.get_block(stop.dst).stmts)
            stop = succs[0] if ok and len(succs) == 1 and succs[0].channel is cfg.EdgeChannel.NORMAL else None
        return None
    def _replay_open_iter(self, state: _State, block: cfg.BlockId, stmt: ops.IRUnaryOp, edges: Sequence[cfg.CFGEdge]) -> tuple[tuple[cfg.CFGEdge, _State], ...]:
        te, stop = _te(), self._resolve_stop_exit(block, stmt)
        try: return _add_stop(te.replay_local_range_edges(state, self.scope, stmt, self.norm, self.graph, block, self.members), stop, state, self.members)
        except _CannotReplay as exc:
            if stmt.is_async_iteration or not str(exc).startswith(("unproved_range_iterator:", "unproved_range_exhaustion_exit")): raise
            if (stop := self._resolve_stop_exit(block, stmt)) is None or stop.dst in self.members: raise _CannotReplay("unproved_range_exhaustion_exit") from None
            step = te.replay_local_range_next(state, self.scope, stmt, self.norm)
            normal, exh = (_bind_local(state, self.scope.scope_id, stmt.target, self._open_iter_elem(state, stmt)), state) if step is None else step
            out = [*((e, normal) for e in edges if normal is not None and e.channel is not cfg.EdgeChannel.EXCEPTION)]
            return (*out, (stop, exh)) if exh is not None else tuple(out)
    def _transfer_block(self, block: cfg.BlockId, state: _State, stmts: dict[cfg.StmtId, IRStmt]) -> Iterable[tuple[cfg.CFGEdge, _State]]:
        sites, edges = self.graph.get_block(block).stmts, self.graph.succs(block)
        exceptional = any(e.channel is cfg.EdgeChannel.EXCEPTION for e in edges)
        for site in sites:
            if _is_iter_next(stmt := stmts[site]):
                if site != sites[-1]: raise _CannotReplay("range_next_not_block_terminal")
                return self._replay_open_iter(state, block, stmt, edges)
            state = self._replay_statement(state, stmt, exceptional and site == sites[-1])
        return ((e, state) for e in edges if e.channel is not cfg.EdgeChannel.EXCEPTION)
    def run(self, invariant: _State) -> tuple[_State, _State]:
        stmts = {stmt.stmt_id: stmt for stmt in self.scope.stmts}
        return cfg.replay_loop_edge_states(self.graph, self.header, self.members, invariant, partial(self._transfer_block, stmts=stmts), partial(ls.join_local_states, norm=self.norm))
@dataclass(slots=True)
class _ProjectLoopSelector:
    symbols: protocols.SymbolIndexView | None = None
    admitted: set[tuple[cfg.ScopeId, cfg.BlockId]] = field(default_factory=set)
    def allows(self, scope_id: cfg.ScopeId, header: cfg.BlockId) -> bool:
        if (scope_id, header) not in self.admitted and len(self.admitted) >= _CANDIDATE_TOP_K: return False
        self.admitted.add((scope_id, header))
        return True
def _stabilize_widened(replay: _Replay, widened: _State, norm: _Norm) -> _State:
    cur = widened
    for idx in range(1, 9):
        try: back, _ = replay.run(cur)
        except _CannotReplay: break
        if (nxt := ls.widen_local_states(cur, back, idx, norm, widening_delay=2)) == cur: break
        cur = nxt
    return cur
def _probe_open_mod_replay(replay: _Replay, entry: _State, widened: _State, loop_stmts: Sequence[IRStmt]) -> bool:
    sid, env, touched = replay.scope.scope_id, widened.env_map, False
    for name in set[str]().union(*(ir.stmt_write_vars(s) for s in loop_stmts)):
        if (cur := (widened.env_map.get((sid, name)) or entry.env_map.get((sid, name)))) is not None and not cur.omega_open.is_empty():
            touched, env = True, env.put((sid, name), _Val(v_exact=cur.v_exact) if not cur.v_exact.is_empty() else _Val.from_exact_atom(ids.INT_TOP_ID))
    if not touched: return False
    try: return bool(replay.run(replace(widened, env_map=env)))
    except _CannotReplay as err: return str(err).startswith(("unproved_integer_effect:", "unproved_guard_truth:"))
def _can_replay_once(replay: _Replay, entry: _State, widened: _State, loop_stmts: Sequence[IRStmt] = ()) -> tuple[bool, str]:
    try: return bool(replay.run(entry)), ""
    except _CannotReplay as first_err:
        err_str = str(first_err)
        if widened != entry:
            try: return bool(replay.run(widened)), ""
            except _CannotReplay as second_err:
                if str(second_err).startswith(("unproved_integer_effect:", "unproved_guard_truth:")): err_str = str(second_err)
        return (True, "") if (err_str.startswith(("unproved_integer_effect:", "unproved_guard_truth:")) and _probe_open_mod_replay(replay, entry, widened, loop_stmts)) else (False, str(first_err))
def _build_trusted_loop_verify_callback(symbols: protocols.SymbolIndexView, intern: ids.SessionInternTable, norm: _Norm, check_proposal: ProposalCheck, *, step_statement: ReplayStatement | None = None) -> LoopVerifier:
    selector = _ProjectLoopSelector(symbols)
    def preflight_loop(scope: IRScopeUnit, header: cfg.BlockId, entry: _State, widened: _State) -> tuple[bool, str]:
        graph = symbols.get_cfg(scope.scope_id)
        try: members, loop_stmts = _extract_loop_body(scope, graph, header)
        except _CannotReplay as exc: return False, str(exc)
        if not (elig := is_loop_eligible_for_certsynth(scope, loop_stmts, entry))[0]: return elig
        ok, err = _can_replay_once(_Replay(scope, graph, header, members, symbols, norm, intern, step_statement), entry, widened, loop_stmts)
        return (False, f"cannot_replay:{err}") if not ok else ((True, "") if selector.allows(scope.scope_id, header) else (False, "deprioritized_beyond_top30"))
    def verify(scope: IRScopeUnit, header: cfg.BlockId, entry: _State, widened: _State, proposal: protocols.RelInvProposal) -> _Outcome:
        graph = symbols.get_cfg(scope.scope_id)
        try:
            members, loop_stmts = _extract_loop_body(scope, graph, header)
            replay = _Replay(scope, graph, header, members, symbols, norm, intern, step_statement)
            outcome = check_proposal(proposal, scope, loop_stmts, entry, _stabilize_widened(replay, widened, norm), frozenset(), replay.run, symbols, intern, norm)
        except _CannotReplay as exc: return False, None, (), json.dumps({"abstain": str(exc)})
        if outcome.accepted and (cpost := outcome.certified_post_state) is not None: fn_loop.record_certified_loop_exit(intern, scope.scope_id, fn_loop.CertifiedLoopExit(header, members, entry, cpost, frozenset(_collect_loop_mutations(loop_stmts)[1]), frozenset(_collect_loop_mutations(loop_stmts)[0])))
        return outcome.accepted, outcome.certified_post_state, outcome.leakage_diffs, outcome.feedback_json
    setattr(verify, "preflight_loop", preflight_loop)
    return verify
