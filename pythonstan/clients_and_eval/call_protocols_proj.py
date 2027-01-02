from __future__ import annotations
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Final, Literal, TypeAlias
from pythonstan.clients_and_eval import call_reachability_proj as _crp, local_refinement_proj as _lrp
from pythonstan.clients_and_eval.type_inference_client import accepts_call_refinement as accepts_call_refinement, call_target_projection, mode_a_call_targets, native_dispatch_open, witnessed_bound_targets
from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.lattice import intern_table as ids
AtomKind = ids.AtomKind
from pythonstan.tcb_core.protocols import RawCallEdgeDTO
from pythonstan.tcb_core.backfill.sealed_call_overlays import _Idx as _SigIdx, _build_sig_index, scope_skip_pep570, cell_wrapper_callees
from pythonstan.tcb_core.smt_seal.hop_heap_causality import encode_pep570_binding
if TYPE_CHECKING: from pythonstan.clients_and_eval.call_graph_client import _Calls
NormalizedCallEdge: TypeAlias = RawCallEdgeDTO
_Provenance: TypeAlias = Literal['Exact', 'HeuristicSeed']
_Candidate: TypeAlias = tuple[ids.AtomDescriptor, _Provenance]
_Origins: TypeAlias = dict[tuple[str, str, StmtId], tuple[str, str] | None]
_DIRECT_ATOMS: Final = frozenset((AtomKind.FUNCTION, AtomKind.BOUND_METHOD, AtomKind.BUILTIN_FUNC, AtomKind.CLASS))
_NONCALLABLE_LITS: Final = frozenset((AtomKind.CONST_NONE, AtomKind.CONST_BOOL, AtomKind.CONST_INT, AtomKind.CONST_FLOAT, AtomKind.CONST_STR, AtomKind.CONST_BYTES))
_BUILTIN_DELATTR: Final = ids.AtomDescriptor(AtomKind.BUILTIN_FUNC, 'builtins.delattr')
_OBJ_INIT_SIG: Final = ir.ParamSigSpec(('self',), (), None, (), None, ())
_ContextStmt: TypeAlias = ops.IRWithEnter | ops.IRWithExit
_ITER_OPS: Final = (ops.UnaryOpKind.ITER_INIT, ops.UnaryOpKind.ITER_NEXT)
_PROTOCOL_STEPS: Final = ('enter', 'exit', 'iter', 'next', 'aenter', 'aexit', 'aiter', 'anext')
_CONTAINER_BASES: Final = frozenset({'builtins.dict', 'dict', 'builtins.list', 'list', 'builtins.set', 'set', 'builtins.tuple', 'tuple', 'builtins.frozenset', 'frozenset', 'builtins.str', 'str'})
_CONTAINER_PREFIXES: Final = ('builtins.dict.', 'builtins.list.', 'builtins.set.', 'builtins.tuple.', 'builtins.frozenset.', 'builtins.str.')
_STRICT_CONTAINERS: Final = frozenset({'builtins.dict', 'dict', 'builtins.list', 'list', 'builtins.set', 'set', 'builtins.tuple', 'tuple'})
_CODE_ATTRS: Final = frozenset({'*', '__code__', '__defaults__', '__kwdefaults__'})
_S2Meta: TypeAlias = tuple[set[str], set[ScopeId], dict[ScopeId, tuple[ir.IRScopeUnit, ir.IRFuncDef]], dict[tuple[ScopeId, StmtId], ir.IRStmt], _SigIdx]
def _dot(name: str) -> str: return name.replace(':', '.').removesuffix('.<module>')
def _class_name(atom: ids.AtomDescriptor) -> str | None: return atom.class_qualname or atom.qualname if atom.kind is AtomKind.CLASS else atom.class_qualname
def _stage2_active(calls: _Calls) -> bool: return bool((o := calls.output).refined_queries or o.call_target_refinements or o.mode_a_overlays or o.activation_counters.local_slices_executed)
def _protocol_call(function: str) -> str | None:
    name = function.rsplit('.', 1)[-1].lstrip('$')
    if name.startswith('__') and name.endswith('__') and (name[2:-2] in _PROTOCOL_STEPS): return name
    return f'__{name}__' if name in ('iter', 'next', 'aiter', 'anext') else None
def _typed_protocol(stmt: ir.IRStmt) -> tuple[str, str] | None:
    if isinstance(stmt, ir.IRCallStmt) and stmt.subscript_delete is not None: return (stmt.subscript_delete.receiver_var, '__delitem__')
    if isinstance(stmt, _ContextStmt):
        action = 'enter' if isinstance(stmt, ops.IRWithEnter) else 'exit'
        return (stmt.ctx_var, f'__a{action}__' if stmt.is_async else f'__{action}__')
    if isinstance(stmt, ops.IRUnaryOp) and stmt.op in _ITER_OPS:
        action = 'iter' if stmt.op is ops.UnaryOpKind.ITER_INIT else 'next'
        return (stmt.operand_var, f'__a{action}__' if stmt.is_async_iteration else f'__{action}__')
    return None
def _is_protocol_receiver(atom: ids.AtomDescriptor, tag: _Provenance, deletion: bool) -> bool: return atom.kind is AtomKind.INSTANCE and (not deletion or (tag == 'Exact' and atom.alloc_stmt_id is not None and (atom.alloc_stmt_id >= 0)))
def _dunders(stmt: ir.IRStmt, receiver: ids.AtomDescriptor) -> tuple[str, ...]:
    if (typed := _typed_protocol(stmt)) is not None: return (typed[1],)
    if isinstance(stmt, ir.IRCallStmt):
        if (special := _protocol_call(stmt.func_var)) is not None: return (special,)
        return ('__new__', '__init__') if receiver.kind is AtomKind.CLASS else ('__call__',) if receiver.kind in (AtomKind.INSTANCE, AtomKind.CLASS_REP) else ()
    if isinstance(stmt, (ir.IRLoadAttr, ir.IRStoreAttr)): return ('__get__', '__getattr__') if isinstance(stmt, ir.IRLoadAttr) else ('__set__', '__setattr__')
    return (('__getitem__',) if isinstance(stmt, ir.IRLoadSubscr) else ('__setitem__',)) if isinstance(stmt, ir.IRLoadSubscr | ir.IRStoreSubscr) else ()
def expand_implicit_dunder_edges(stmt: ir.IRStmt, caller_mod: str, caller_scope: str, receiver_atoms: Sequence[_Candidate], class_method_lookup: Callable[[str, str], str | None]) -> tuple[NormalizedCallEdge, ...]:
    edges = {RawCallEdgeDTO(caller_mod, caller_scope, stmt.span.start_line, target, provenance) for atom, provenance in receiver_atoms if (cls_name := _class_name(atom)) is not None for method in _dunders(stmt, atom) if (target := class_method_lookup(cls_name, method)) is not None}
    return tuple(sorted(edges, key=lambda edge: (edge.callee_qualname, edge.provenance)))
def _c3_head(active: Sequence[list[str]]) -> str | None: return next((seq[0] for seq in active if seq[0] not in {x for s in active for x in s[1:]}), None)
def _merge_c3(sequences: list[list[str]]) -> tuple[str, ...] | None:
    active, order = (list(filter(None, sequences)), list[str]())
    while active:
        if (head := _c3_head(active)) is None: return None
        order.append(head)
        active = list(filter(None, ([x for i, x in enumerate(seq) if i or x != head] for seq in active)))
    return tuple(order)
def _is_unshadowed_object(calls: _Calls, parent: ir.IRScopeUnit, base_var: str) -> bool: return base_var == 'object' and 'object' not in parent.local_vars and ('object' not in getattr(calls.names.get(parent.module_qualname), 'local_vars', ()))
def _closed_base_name(calls: _Calls, parent: ir.IRScopeUnit, base_var: str) -> str | None:
    vals = calls._values((parent.scope_id, base_var))
    cands = () if vals else calls.candidates(parent, base_var)
    atom = calls._closed_atom(vals) if vals else cands[0][0] if len(cands) == 1 and cands[0][1] == 'Exact' else None
    if atom is None: return 'builtins.object' if _is_unshadowed_object(calls, parent, base_var) else None
    return _dot(name) if atom.kind is AtomKind.CLASS and (name := _class_name(atom)) is not None else None
def _direct_closed_bases(calls: _Calls, key: str) -> list[str] | None:
    if (info := calls.class_defs.get(key)) is None or (info[1].metaclass_var, info[1].keyword_vars, info[1].decorator_vars) != (None, (), ()): return None
    bases = [b for v in info[1].base_vars if (b := _closed_base_name(calls, info[0], v)) is not None]
    return bases or ['builtins.object'] if len(bases) == len(info[1].base_vars) else None
def _closed_mro(calls: _Calls, class_name: str, visiting: frozenset[str]=frozenset()) -> tuple[str, ...] | None:
    key = _dot(class_name)
    if key == 'builtins.object': return (key,)
    if key in calls.mro_cache or key in visiting: return calls.mro_cache.get(key)
    bases = _direct_closed_bases(calls, key)
    subs = [m for b in bases or () if (m := _closed_mro(calls, b, visiting | {key})) is not None]
    merged = _merge_c3([*map(list, subs), list(bases)]) if bases is not None and len(subs) == len(bases) else None
    calls.mro_cache[key] = (key, *merged) if merged is not None else None
    return calls.mro_cache[key]
def _lineage(calls: _Calls, class_name: str) -> Iterable[str]:
    if (mro := _closed_mro(calls, class_name)) is not None:
        yield from (item for item in mro if item != 'builtins.object')
        return
    pending, seen = ([_dot(class_name)], set[str]())
    while pending:
        if (item := pending.pop()) not in seen:
            yield item
            seen.add(item)
            pending.extend(reversed(calls.bases.get(item, ())))
def _module_tampered(calls: _Calls, mod: str, *, include_pep562: bool=False) -> bool:
    tamper = calls.output.tamper_indexer
    if include_pep562 and tamper.has_pep562_hook(mod): return True
    return tamper.has_escaped_globals(mod) or tamper.has_sys_modules_write(mod) or bool(tamper.get_dyn_attr_write_sites(mod))
def _is_real_del(calls: _Calls, s: ir.IRCallStmt) -> bool:
    if s.func_var == '$opaque_Delete' and s.subscript_delete is None: return bool(s.pos_args or s.kw_args)
    return s.func_var == 'delattr' or any((a == _BUILTIN_DELATTR for a, _ in calls._candidates(calls._values(s.stmt_id))))
def _is_nonmeta_self(calls: _Calls, sc: ir.IRScopeUnit, b_var: str) -> bool:
    p = calls.by_id.get(sc.parent_scope_id) if sc.parent_scope_id is not None else None
    pos = (*sc.param_sig.posonly_params, *sc.param_sig.pos_or_kw_params) if sc.param_sig else ()
    if p is None or p.kind is not ir.ScopeKind.CLASS or pos[:1] != (b_var,) or (b_var != 'self'): return False
    return (mro := _closed_mro(calls, p.qualname)) is not None and 'builtins.type' not in mro
def _is_ext_noncls_local(calls: _Calls, sc: ir.IRScopeUnit, b_var: str, stmts: dict[tuple[ScopeId, StmtId], ir.IRStmt]) -> bool:
    s = sc.param_sig
    if s is not None and b_var in (*s.posonly_params, *s.pos_or_kw_params, *s.kwonly_params, s.vararg_name, s.kwarg_name): return False
    ws = stmts.get((sc.scope_id, wid)) if (wid := calls.single_local_writers.get((sc.scope_id, b_var))) is not None else None
    return isinstance(ws, ir.IRCallStmt) and ws.func_var not in ('type', 'getattr', '__import__', 'globals', 'locals', 'vars')
def _is_cls_setattr(calls: _Calls, sc: ir.IRScopeUnit, s: ir.IRCallStmt, stmts: dict[tuple[ScopeId, StmtId], ir.IRStmt]) -> bool:
    if not (s.func_var == 'setattr' or any((a.qualname == 'builtins.setattr' for a, _ in calls._candidates(calls._values(s.stmt_id))))): return False
    if not (b_var := (s.pos_args[0][0] if s.pos_args else '')): return True
    cands = calls.candidates(sc, b_var)
    if any((a.kind in (AtomKind.CLASS, AtomKind.MODULE) for a, _ in cands)): return True
    if cands or _is_nonmeta_self(calls, sc, b_var) or calls.constructed.get((sc.scope_id, b_var)): return False
    return calls.is_open(sc, b_var) and (not _is_ext_noncls_local(calls, sc, b_var, stmts))
def _add_del_attr(s: ir.IRCallStmt, consts: dict[str, str], real_del: set[str]) -> None: real_del.add(consts.get(s.pos_args[1][0], '*') if (len(s.pos_args) == 2 and not s.kw_args and not (s.pos_args[0][1] or s.pos_args[1][1])) else '*')
def _record_s2_scope(calls: _Calls, sc: ir.IRScopeUnit, real_del: set[str], cls_setattr: set[ScopeId], fdefs: dict[ScopeId, tuple[ir.IRScopeUnit, ir.IRFuncDef]], stmts: dict[tuple[ScopeId, StmtId], ir.IRStmt]) -> None:
    wcounts, consts = (Counter((w for s in sc.stmts for w in ir.stmt_write_vars(s))), dict[str, str]())
    for s in sc.stmts:
        stmts[sc.scope_id, s.stmt_id] = s
        if isinstance(s, ir.IRAssignConst) and isinstance(s.lit_val, str) and (wcounts[s.target] == 1): consts[s.target] = s.lit_val
        elif isinstance(s, ir.IRFuncDef): fdefs[s.child_scope_id] = (sc, s)
        elif isinstance(s, ir.IRCallStmt):
            if _is_real_del(calls, s): _add_del_attr(s, consts, real_del)
            if _is_cls_setattr(calls, sc, s, stmts): cls_setattr.add(sc.scope_id)
def _s2_meta(calls: _Calls) -> _S2Meta:
    if (cached := getattr(calls, '_s2_meta_cache', None)) is None:
        real_del, cls_setattr, fdefs, stmts = (set[str](), set[ScopeId](), dict[ScopeId, tuple[ir.IRScopeUnit, ir.IRFuncDef]](), dict[tuple[ScopeId, StmtId], ir.IRStmt]())
        for sc in calls.scopes: _record_s2_scope(calls, sc, real_del, cls_setattr, fdefs, stmts)
        setattr(calls, '_s2_meta_cache', (cached := (real_del, cls_setattr, fdefs, stmts, _build_sig_index(calls.scopes, calls.output.sym_index, calls.output.pt_solver, calls.output.intern, calls.output.tamper_indexer))))
    return cached
def _is_unshadowed_wrap(calls: _Calls, cls_name: str, attr: str) -> bool: return (dec := calls.wrapped_methods.get((cls_name, attr))) is not None and not any(dec in calls.names[c].local_vars for c in (_closed_mro(calls, cls_name) or ()) if c in calls.names)
def _is_definite_member(calls: _Calls, scope: ir.IRScopeUnit, cls_name: str, attr: str) -> bool:
    if (getter := calls.properties.get((cls_name, attr))) is not None: return (g_scope := calls.names.get(_dot(getter))) is not None and (not any((isinstance(s, ir.IRRaiseStmt) for s in g_scope.stmts)))
    if _is_unshadowed_wrap(calls, cls_name, attr): return True
    vals = calls._values((scope.scope_id, attr))
    return bool(vals) and all((v.is_closed_exact() and bool(v.v_exact) for v in vals)) and all((calls.method(_class_name(a) or '', '__get__') is None for a, _ in calls._candidates(vals)))
def _definite_members(calls: _Calls, cls_name: str) -> frozenset[str]:
    if cls_name not in calls.member_cache:
        scope = calls.names.get(cls_name)
        if scope is None or any((isinstance(s, (ir.IRGoto, ir.IRJumpCond)) for s in scope.stmts)): calls.member_cache[cls_name] = frozenset()
        else:
            written = {n for s in scope.stmts for n in ir.stmt_write_vars(s) if n.isidentifier()} - calls.rebound_class_attrs
            calls.member_cache[cls_name] = frozenset((a for a in written if _is_definite_member(calls, scope, cls_name, a)))
    return calls.member_cache[cls_name]
def _class_untampered(calls: _Calls, item: str) -> bool:
    owner, tamper = (calls.names.get(item), calls.output.tamper_indexer)
    if owner is None: return False
    if _stage2_active(calls): bad = tamper.has_escaped_globals(owner.module_qualname) or tamper.has_sys_modules_write(owner.module_qualname) or any((calls.by_id[s].module_qualname == owner.module_qualname for s in _s2_meta(calls)[1])) or ('__getattribute__' in calls.rebound_class_attrs)
    else: bad = _module_tampered(calls, owner.module_qualname) or '__getattribute__' in tamper.get_class_custom_dunders(item)
    return not bad and (not any(('__getattribute__' in ir.stmt_write_vars(s) for s in owner.stmts)))
def _mro_untampered(calls: _Calls, classes: Sequence[str]) -> bool: return all((_class_untampered(calls, item) for item in classes))
def _suppresses_getattr(calls: _Calls, atom: ids.AtomDescriptor, attr_name: str) -> bool:
    deleted = _s2_meta(calls)[0] if _stage2_active(calls) else calls.deleted_attrs
    if calls.deletion_hook_mutated or {'*', attr_name} & deleted: return False
    mro = _closed_mro(calls, cls_name) if (cls_name := _class_name(atom)) is not None else None
    if mro is None or atom.kind is AtomKind.CLASS: return mro is not None
    classes = tuple((c for c in mro if c != 'builtins.object'))
    return atom.kind in (AtomKind.INSTANCE, AtomKind.CLASS_REP) and _mro_untampered(calls, classes) and any((attr_name in _definite_members(calls, c) for c in classes))
def _receiver_dispatch(stmt: ir.IRStmt) -> tuple[str | None, bool]:
    if isinstance(stmt, ir.IRCallStmt):
        explicit = _protocol_call(stmt.func_var) is None
        return (stmt.pos_args[0][0] if not explicit and stmt.pos_args else stmt.func_var, explicit)
    return (stmt.base_var, False) if isinstance(stmt, (ir.IRLoadAttr, ir.IRStoreAttr, ir.IRLoadSubscr, ir.IRStoreSubscr)) else (None, False)
def _dispatch_stmts(scope: ir.IRScopeUnit, live: set[StmtId] | None=None) -> Iterable[ir.IRStmt]: return (stmt for stmt in scope.stmts if stmt.stmt_id not in scope.compiler_only_dispatch_ids and (live is None or stmt.stmt_id in live))
def _statement_origins(calls: _Calls) -> _Origins:
    result: _Origins = {}
    for scope in calls.scopes:
        host = calls.host(scope)
        if host is not scope or scope.compiler_only_dispatch_ids:
            for stmt in scope.stmts:
                if stmt.stmt_id in scope.compiler_only_dispatch_ids: result[scope.module_qualname, scope.qualname, stmt.stmt_id] = None
                elif host is not scope: result[scope.module_qualname, scope.qualname, stmt.stmt_id] = (host.module_qualname, host.qualname)
    return result
def _noncallable_arg0(calls: _Calls, scope: ir.IRScopeUnit, call: ir.IRCallStmt, p0: str | None) -> bool:
    if any((k is None or k == p0 for k, _ in call.kw_args)): return False
    if not call.pos_args: return True
    if call.pos_args[0][1] or calls.is_open(scope, call.pos_args[0][0]): return False
    cands = calls.candidates(scope, call.pos_args[0][0])
    return bool(cands) and all((t == 'Exact' and a.kind in _NONCALLABLE_LITS for a, t in cands))
def _exact_fn_scopes(calls: _Calls, cands: Sequence[_Candidate]) -> list[ir.IRScopeUnit] | None:
    if not cands: return None
    out = [sc for a, t in cands if t == 'Exact' and a.kind in (AtomKind.FUNCTION, AtomKind.BOUND_METHOD) and ((sc := calls.names.get(_dot(a.qualname))) is not None)]
    return out if len(out) == len(cands) else None
def _writer_call(calls: _Calls, scope: ir.IRScopeUnit, var: str) -> ir.IRCallStmt | None: return ws if (wid := calls.single_local_writers.get((scope.scope_id, var))) is not None and isinstance(ws := _s2_meta(calls)[3].get((scope.scope_id, wid)), ir.IRCallStmt) else None
def _ret_is_dec_fn(calls: _Calls, f_sc: ir.IRScopeUnit, ret: ir.IRReturnStmt, fdefs: set[str], has_guard: bool, depth: int) -> bool:
    if ret.value_var in fdefs: return True
    if (ws := _writer_call(calls, f_sc, ret.value_var or '')) is None: return False
    if has_guard and ws.func_var in fdefs and (len(ws.pos_args) == 1): return True
    targets = _factory_targets(calls, f_sc, ws)
    return targets is not None and all((_is_dual_mode_dec(calls, c, not ws.pos_args, depth + 1) for c in targets))
def _dec_header_ok(calls: _Calls, f_sc: ir.IRScopeUnit, empty_pos: bool, depth: int) -> bool:
    sig, mod = (f_sc.param_sig, calls.names.get(f_sc.module_qualname))
    if depth > 2 or sig is None or _module_tampered(calls, f_sc.module_qualname, include_pep562=True): return False
    if 'callable' in f_sc.local_vars or (mod is not None and 'callable' in mod.local_vars): return False
    is_cls = (p := calls.by_id.get(f_sc.parent_scope_id)) is not None and p.kind is ir.ScopeKind.CLASS
    pos = (*sig.posonly_params, *sig.pos_or_kw_params)[int(is_cls):]
    return not (empty_pos and pos and (dict(sig.default_init_vars).get(pos[0]) is None))
def _is_dual_mode_dec(calls: _Calls, f_sc: ir.IRScopeUnit, empty_pos: bool, depth: int=0) -> bool:
    if not _dec_header_ok(calls, f_sc, empty_pos, depth): return False
    fdefs = {s.target_var for s in f_sc.stmts if isinstance(s, ir.IRFuncDef) and (f_sc.scope_id, s.target_var) in calls.single_local_writers}
    has_guard, rets = (any((isinstance(s, ir.IRCallStmt) and s.func_var == 'callable' for s in f_sc.stmts)), [s for s in f_sc.stmts if isinstance(s, ir.IRReturnStmt)])
    return bool(rets) and all((_ret_is_dec_fn(calls, f_sc, r, fdefs, has_guard, depth) for r in rets))
def _load_factory_scopes(calls: _Calls, scope: ir.IRScopeUnit, wl: ir.IRLoadAttr) -> list[ir.IRScopeUnit] | None:
    recvs = () if calls.is_open(scope, wl.base_var) else _narrowed_receivers(calls, scope, wl, wl.base_var)
    if not recvs: return None
    out = [sc for a, t in recvs if t == 'Exact' and a.kind is AtomKind.INSTANCE and ((sc := calls.names.get(_dot(calls.method(_class_name(a) or '', wl.attr_name) or ''))) is not None)]
    return out if len(out) == len(recvs) else None
def _factory_targets(calls: _Calls, scope: ir.IRScopeUnit, wstmt: ir.IRCallStmt) -> list[ir.IRScopeUnit] | None:
    wvals = calls._values(wstmt.stmt_id)
    if wvals and all((v.v_exact and v.is_closed_exact() for v in wvals)) and (direct := _exact_fn_scopes(calls, calls._candidates(wvals))): return direct
    if (wl := next((s for s in scope.stmts if isinstance(s, ir.IRLoadAttr) and s.target == wstmt.func_var), None)) is not None: return _load_factory_scopes(calls, scope, wl)
    return None if calls.is_open(scope, wstmt.func_var) else _exact_fn_scopes(calls, calls.candidates(scope, wstmt.func_var))
def _check_factory_call(calls: _Calls, scope: ir.IRScopeUnit, wstmt: ir.IRCallStmt, f_sc: ir.IRScopeUnit) -> bool:
    sig, is_cls = (f_sc.param_sig, (p := calls.by_id.get(f_sc.parent_scope_id)) is not None and p.kind is ir.ScopeKind.CLASS)
    pos = (*sig.posonly_params, *sig.pos_or_kw_params)[int(is_cls):] if sig is not None else ()
    return _noncallable_arg0(calls, scope, wstmt, pos[0] if pos else None) and _is_dual_mode_dec(calls, f_sc, not wstmt.pos_args)
def _is_mixed_fn_inst(calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRStmt, name: str, cands: Sequence[_Candidate]) -> bool:
    if not (_stage2_active(calls) and isinstance(stmt, ir.IRCallStmt) and (stmt.func_var == name)) or {a.kind for a, _ in cands} != {AtomKind.FUNCTION, AtomKind.INSTANCE}: return False
    ws = _writer_call(calls, scope, name)
    return not calls.is_open(scope, name) or (ws is not None and bool((wv := calls._values(ws.stmt_id))) and all((v.v_exact and v.is_closed_exact() for v in wv)))
def _decorator_only_functions(calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRStmt, name: str, cands: tuple[_Candidate, ...]) -> tuple[_Candidate, ...] | None:
    if not _is_mixed_fn_inst(calls, scope, stmt, name, cands) or (wstmt := _writer_call(calls, scope, name)) is None or not (fs := _factory_targets(calls, scope, wstmt)): return None
    return tuple(c for c in cands if c[0].kind is AtomKind.FUNCTION) if all(_check_factory_call(calls, scope, wstmt, f) for f in fs) else None
def _cls_no_new_clean(calls: _Calls, c: ir.IRScopeUnit | None) -> bool:
    if c is None or _module_tampered(calls, c.module_qualname, include_pep562=True): return False
    cdef = calls.class_defs.get(c.qualname)
    return cdef is not None and (not cdef[1].is_dataclass) and (not cdef[1].is_enum) and (not any(('__new__' in ir.stmt_write_vars(s) or isinstance(s, (ir.IRGoto, ir.IRJumpCond)) for s in c.stmts)))
def _cls_direct_init_sig(calls: _Calls, c: ir.IRScopeUnit) -> tuple[ir.ParamSigSpec | None, bool]:
    if not (inits := [s for s in c.stmts if '__init__' in ir.stmt_write_vars(s)]): return (None, False)
    fdef = inits[0] if len(inits) == 1 and isinstance(inits[0], ir.IRFuncDef) and (not inits[0].decorator_vars) else None
    isc = calls.by_id.get(fdef.child_scope_id) if fdef is not None else None
    return (isc.param_sig if isc is not None else None, True)
def _clean_cls_init_ok(calls: _Calls, stmt: ir.IRCallStmt, cls_scope: ir.IRScopeUnit) -> bool:
    if {'__new__', '__init__'} & calls.rebound_class_attrs or (mro := _closed_mro(calls, cls_scope.qualname)) is None: return True
    classes = [calls.names.get(c) for c in mro if c != 'builtins.object']
    if not all((_cls_no_new_clean(calls, c) for c in classes)): return True
    for c in classes:
        assert c is not None
        sig, found = _cls_direct_init_sig(calls, c)
        if found: return True if sig is None else encode_pep570_binding(stmt, sig, True, None, None)[0]
    return encode_pep570_binding(stmt, _OBJ_INIT_SIG, True, None, None)[0]
def _is_inst_only_load(calls: _Calls, scope: ir.IRScopeUnit, load: ir.IRLoadAttr, callee: str) -> bool:
    if calls.is_open(scope, load.base_var): return False
    recvs = [a for a, _ in _narrowed_receivers(calls, scope, load, load.base_var) if calls.method(_class_name(a) or '', load.attr_name) == callee]
    return bool(recvs) and all((a.kind is AtomKind.INSTANCE for a in recvs))
def _callee_bind_modes(calls: _Calls, scope: ir.IRScopeUnit, load: ir.IRLoadAttr | None, callee: str, owner: ir.IRScopeUnit, fdef: ir.IRFuncDef) -> tuple[bool, ...]:
    if fdef.target_var in ('__init__', '__call__') and (load is None or load.attr_name != fdef.target_var): return (True,)
    if owner.kind is not ir.ScopeKind.CLASS: return (True, False) if load is not None else (False,)
    return (True,) if load is not None and fdef.target_var != '__new__' and _is_inst_only_load(calls, scope, load, callee) else (True, False)
def _clean_inst_mro(calls: _Calls, atom: ids.AtomDescriptor) -> tuple[str, ...]:
    rid = atom.receiver_atom
    if atom.kind is not AtomKind.BOUND_METHOD or rid is None or (not 0 <= rid < calls.output.intern.atom_count()): return ()
    recv = calls.output.intern.get_atom(rid)
    mro = _closed_mro(calls, recv.class_qualname or '') if recv.kind is AtomKind.INSTANCE else None
    classes = tuple((c for c in mro or () if c != 'builtins.object'))
    return classes if _mro_untampered(calls, classes) else ()
def _bound_atom_shadowed(calls: _Calls, atom: ids.AtomDescriptor, callee: str) -> bool:
    classes, attr = (_clean_inst_mro(calls, atom), callee.rpartition('.')[2].rpartition(':')[2])
    if not classes or {'*', attr} & _s2_meta(calls)[0] or attr in calls.rebound_class_attrs: return False
    win = calls.method(classes[0], attr)
    return win is not None and win != callee and (attr in _definite_members(calls, _dot(win).rpartition('.')[0]))
def _callee_mro_shadowed(calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRCallStmt, load: ir.IRLoadAttr | None, callee: str) -> bool:
    if load is not None and any((a.qualname.startswith('$super:') for a, _ in calls.candidates(scope, load.base_var))): return False
    if load is not None and any((calls.method(_class_name(a) or '', load.attr_name) == callee for a, _ in _narrowed_receivers(calls, scope, load, load.base_var))): return False
    matching = [a for a, _ in calls._candidates(calls._values(stmt.stmt_id)) if calls.canonical_target(a.qualname) == callee]
    return bool(matching) and all((_bound_atom_shadowed(calls, a, callee) for a in matching))
def _exact_inst_receivers(calls: _Calls, scope: ir.IRScopeUnit, load: ir.IRLoadAttr | None) -> tuple[_Candidate, ...]:
    if load is None or calls.is_open(scope, load.base_var): return ()
    recvs = _narrowed_receivers(calls, scope, load, load.base_var)
    return recvs if all((t == 'Exact' and a.kind is AtomKind.INSTANCE for a, t in recvs)) else ()
def _is_noncontainer_inst(calls: _Calls, atom: ids.AtomDescriptor) -> bool: return (mro := _closed_mro(calls, _class_name(atom) or '')) is not None and _CONTAINER_BASES.isdisjoint(mro)
def _recv_container_incompatible(calls: _Calls, scope: ir.IRScopeUnit, load: ir.IRLoadAttr | None, callee: str) -> bool:
    if not (recvs := _exact_inst_receivers(calls, scope, load)): return False
    if all(((_class_name(a) or '') in _STRICT_CONTAINERS for a, _ in recvs)): return not callee.startswith('builtins.')
    return callee.startswith(_CONTAINER_PREFIXES) and all((_is_noncontainer_inst(calls, a) for a, _ in recvs))
def _fn_sig_unbindable(calls: _Calls, tscope: ir.IRScopeUnit, finfo: tuple[ir.IRScopeUnit, ir.IRFuncDef] | None) -> bool:
    if tscope.param_sig is None or finfo is None or finfo[1].decorator_vars: return True
    if _CODE_ATTRS & (_s2_meta(calls)[0] | calls.rebound_class_attrs): return True
    return finfo[0].kind is ir.ScopeKind.CLASS and (_module_tampered(calls, tscope.module_qualname) or finfo[1].target_var in calls.rebound_class_attrs)
def _callee_pep570_ok(calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRCallStmt, load: ir.IRLoadAttr | None, callee: str, skip_arity: bool=False) -> bool:
    if _callee_mro_shadowed(calls, scope, stmt, load, callee) or _recv_container_incompatible(calls, scope, load, callee): return False
    if skip_arity or (tscope := calls.names.get(_dot(callee))) is None or calls.output.tamper_indexer.has_sys_modules_write(tscope.module_qualname): return True
    if tscope.kind is ir.ScopeKind.CLASS: return _clean_cls_init_ok(calls, stmt, tscope)
    finfo = _s2_meta(calls)[2].get(tscope.scope_id)
    if _fn_sig_unbindable(calls, tscope, finfo) or tscope.param_sig is None or finfo is None: return True
    return any((encode_pep570_binding(stmt, tscope.param_sig, b, None, None)[0] for b in _callee_bind_modes(calls, scope, load, callee, finfo[0], finfo[1])))
def _hooks_of_classes(calls: _Calls, cands: Iterable[str]) -> set[str]: return {m for c in cands if (sc := calls.names.get(_dot(c))) is not None and sc.kind is ir.ScopeKind.CLASS for h in ('__new__', '__init__') if (m := calls.method(sc.qualname, h)) is not None}
def _prune_cell_edges(calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRCallStmt, site_edges: set[NormalizedCallEdge]) -> set[NormalizedCallEdge]:
    return ({e for e in site_edges if e.callee_qualname in {calls.canonical_target(t) for t in wc}} or site_edges) if (wc := cell_wrapper_callees(scope, stmt, _s2_meta(calls)[4])) is not None else site_edges
def _prune_dual_dec_inst_edges(calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRCallStmt, site_edges: set[NormalizedCallEdge]) -> set[NormalizedCallEdge]:
    site_edges = _prune_cell_edges(calls, scope, stmt, site_edges)
    raw_cands = calls.candidates(scope, stmt.func_var)
    if (fn_only := _decorator_only_functions(calls, scope, stmt, stmt.func_var, raw_cands)) is None: return site_edges
    keep_fn = {calls.canonical_target(a.qualname) for a, _ in fn_only}
    drop = {m for a, _ in raw_cands if a.kind is AtomKind.INSTANCE and (m := calls.method(_class_name(a) or '', '__call__')) is not None} - keep_fn
    return {e for e in site_edges if e.callee_qualname not in drop} or site_edges
def _filter_site_pep570(calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRCallStmt, load: ir.IRLoadAttr | None, skip_arity: bool, site_edges: set[NormalizedCallEdge]) -> set[NormalizedCallEdge]:
    site_edges = _crp.filter_heuristic_site_edges(calls, scope, stmt, load, _callee_pep570_ok, _prune_dual_dec_inst_edges(calls, scope, stmt, site_edges))
    distinct = {e.callee_qualname for e in site_edges if not e.callee_qualname.startswith('$opaque_')}
    if len(distinct) < 2: return site_edges
    compat = {c for c in distinct if _callee_pep570_ok(calls, scope, stmt, load, c, skip_arity)}
    if not 0 < len(compat) < len(distinct): return site_edges
    kept = compat - (_hooks_of_classes(calls, distinct - compat) - _hooks_of_classes(calls, compat)) or compat
    return {e for e in site_edges if e.callee_qualname in kept}
def _merge_supplemental(edges: set[NormalizedCallEdge], supplemental: set[NormalizedCallEdge]) -> None:
    if supplemental:
        coordinates, preferred = ({replace(e, provenance='Exact') for e in edges}, {replace(e, provenance='Exact'): e for e in sorted(supplemental, key=lambda item: item.provenance, reverse=True)})
        edges.update(map(preferred.__getitem__, preferred.keys() - coordinates))
def _populate_scope_edges(calls: _Calls, scope: ir.IRScopeUnit, s2: bool, live: set[StmtId] | None, by_stmt: dict[StmtId, set[NormalizedCallEdge]], supplemental: set[NormalizedCallEdge]) -> None:
    loads = {stmt.target: stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadAttr)}
    skip = scope_skip_pep570(scope, loads, _s2_meta(calls)[4]) if s2 else set()
    for stmt in _dispatch_stmts(scope, live):
        if (typed := _typed_protocol(stmt)) is not None:
            supplemental.update(calls.with_entry_support(scope, _protocol_edges(calls, scope, stmt, typed[0])))
            continue
        bucket = by_stmt.setdefault(stmt.stmt_id, set())
        bucket.update(calls.with_entry_support(scope, _at_site(calls, scope, stmt, loads, supplemental)))
        if s2 and isinstance(stmt, ir.IRCallStmt) and (_protocol_call(stmt.func_var) is None) and (_refined_callees(calls, stmt.stmt_id) is None): by_stmt[stmt.stmt_id] = _filter_site_pep570(calls, scope, stmt, loads.get(stmt.func_var), stmt.stmt_id in skip, bucket)
def _extract_edges(calls: _Calls) -> frozenset[NormalizedCallEdge]:
    by_stmt, supplemental, s2 = (dict[StmtId, set[NormalizedCallEdge]](), set[NormalizedCallEdge](), _stage2_active(calls))
    closed_main = s2 and bool(_crp.explicit_main_exports(calls.names.get('main')))
    live = {sid for sc in calls.scopes for sid in _crp.reachable_scope_stmt_ids(calls, sc, s2)} if closed_main else None
    edges = set(_raw_edges(calls, _statement_origins(calls), by_stmt))
    for scope in calls.scopes: _populate_scope_edges(calls, scope, s2, live, by_stmt, supplemental)
    for sid, bucket in by_stmt.items():
        if live is None or sid in live: edges.update(bucket)
    _merge_supplemental(edges, supplemental)
    return _crp.prune_closed_entry_edges(calls, s2, (edge for edge in edges if not edge.callee_qualname.startswith('$opaque_')))
def _protocol_evidence(calls: _Calls, site: StmtId) -> tuple[dict[str, _Provenance], bool]:
    values = calls._values(site)
    closed, targets = (bool(values) and all((value.v_exact and value.is_closed_exact() for value in values)), dict[str, _Provenance]())
    for atom, tag in calls._candidates(values):
        if atom.kind in _DIRECT_ATOMS and atom.qualname and (not atom.qualname.startswith('$opaque_')):
            target = calls.canonical_target(atom.qualname)
            if tag == 'Exact' or target not in targets: targets[target] = tag
        else: closed = False
    return (targets, closed and bool(targets))
def _protocol_edges(calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRStmt, receiver: str) -> Iterable[NormalizedCallEdge]:
    deletion, host = (isinstance(stmt, ir.IRCallStmt), calls.host(scope))
    caller = (host.module_qualname, host.qualname)
    if not deletion and (targets := _protocol_evidence(calls, stmt.stmt_id)[0]): return (RawCallEdgeDTO(*caller, stmt.span.start_line, target, tag) for target, tag in targets.items())
    instances = [atom for atom, tag in calls._candidates(calls._values((scope.scope_id, receiver))) if _is_protocol_receiver(atom, tag, deletion)]
    if not instances: instances = calls.output.pt_solver.witnessed_delete_receivers(scope, stmt) if deletion else calls.constructed.get((scope.scope_id, receiver), [])
    return expand_implicit_dunder_edges(stmt, *caller, tuple(((atom, 'HeuristicSeed') for atom in instances)), calls._delete_method if deletion else calls.method)
def _is_closed_refined_site(calls: _Calls, site: StmtId) -> bool: return _refined_callees(calls, site) is not None and ((ov := calls.output.mode_a_overlays.get(site)) is None or ov.raw.is_closed_exact())
def _site_is_open(calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRStmt, *, rank: bool=False) -> bool | None:
    if (typed := _typed_protocol(stmt)) is not None: return True if isinstance(stmt, ir.IRCallStmt) else not _protocol_evidence(calls, stmt.stmt_id)[1] or calls.is_open(scope, typed[0])
    if isinstance(stmt, ops.IRBinOp) and stmt.op in (ops.BinOpKind.IS, ops.BinOpKind.IS_NOT): return None
    if isinstance(stmt, ops.IROpStmt): return native_dispatch_open(calls.output, calls.slots.get(stmt.stmt_id, ()))
    name, explicit = _receiver_dispatch(stmt)
    if rank and explicit and ((site := stmt.stmt_id) in calls.slots): return not _is_closed_refined_site(calls, site) and (not _protocol_evidence(calls, site)[1])
    return calls.is_open(scope, name) if name is not None else None
def _descriptor_tag(calls, stmt, receiver, descriptor, target, tag):
    """Classify this derived candidate only. Raw edges and other sources are independent."""
    if tag != 'Exact' or not isinstance(stmt, ir.IRLoadAttr):
        return tag
    solver = calls.output.pt_solver
    batch = getattr(getattr(solver, 'contracts', None), 'call_witnesses', None)
    conflicts = getattr(batch, 'descriptor_conflicts', ())
    if not conflicts or batch.revision is None or batch.revision is not solver.settled_publication():
        return tag
    atoms = calls.output.intern._atom_map
    key = stmt.stmt_id, atoms.get(receiver), atoms.get(descriptor), _dot(target)
    return 'HeuristicSeed' if key in conflicts else tag


def _accessor_targets(calls: _Calls, stmt: ir.IRLoadAttr | ir.IRStoreAttr, receivers: Sequence[_Candidate]) -> Iterable[tuple[str, _Provenance]]:
    protocol = '__get__' if isinstance(stmt, ir.IRLoadAttr) else '__set__'
    for atom, tag in receivers:
        for owner in calls.lineage(_class_name(atom) or ''):
            match (calls.properties.get((owner, stmt.attr_name)), protocol, atom.kind):
                case [str() as getter, '__get__', AtomKind.INSTANCE | AtomKind.CLASS_REP]: yield (getter, tag)
            for descriptor, member_tag in calls.candidates(ms, stmt.attr_name) if (ms := calls.names.get(owner)) is not None else ():
                if (target := calls.method(_class_name(descriptor) or '', protocol)) is not None:
                    candidate = tag if member_tag == 'Exact' else member_tag
                    yield (target, _descriptor_tag(calls, stmt, atom, descriptor, target, candidate))
def _class_targets(calls: _Calls, atoms: Sequence[_Candidate]) -> frozenset[str]:
    hooks = {m for atom, _ in atoms for hook in ('__new__', '__init__') if (m := calls.method(_class_name(atom) or '', hook)) is not None}
    return frozenset({*(calls.canonical_target(a.qualname) for a, _ in atoms), *hooks})
def _valid_class_candidate(calls: _Calls, atom: ids.AtomDescriptor, tag: str) -> bool:
    mro = _closed_mro(calls, _class_name(atom) or '') if atom.kind is AtomKind.CLASS and tag == 'Exact' else None
    return mro is not None and _mro_untampered(calls, tuple((c for c in mro if c != 'builtins.object')))
def _class_call_projection(calls: _Calls, site: StmtId, refined: Sequence[_Candidate], coarse: Sequence[_Candidate]) -> tuple[frozenset[str], frozenset[str]] | None:
    scope = calls.stmt_scopes.get(site)
    if scope is None or calls.deletion_hook_mutated or (not refined) or (not coarse): return None
    if _module_tampered(calls, scope.module_qualname, include_pep562=True) or not {a for a, _ in refined} <= {a for a, _ in coarse}: return None
    if not all((_valid_class_candidate(calls, a, t) for a, t in (*refined, *coarse))): return None
    selected = _class_targets(calls, refined)
    return (selected, excluded) if (excluded := (_class_targets(calls, coarse) - selected)) else None
def _site_call_value(calls: _Calls, site: StmtId, scope: ir.IRScopeUnit | None) -> ProductLatticeVal | None:
    val = calls.output.call_target_refinements.get(site)
    if val is not None and val.v_exact and val.is_closed_exact(): return val
    return _lrp.resolve_consumer_call_value(calls.output, scope, site) if scope is not None else None
def _refined_callees(calls: _Calls, site: StmtId) -> tuple[frozenset[str], frozenset[str]] | None:
    anchors, scope = (calls.slots.get(site, ()), calls.stmt_scopes.get(site))
    if (overlay := calls.output.mode_a_overlays.get(site)) is not None: return mode_a_call_targets(calls.output, site, anchors, overlay)
    if (value := _site_call_value(calls, site, scope)) is None: return None
    refined, coarse = (calls._candidates((value,)), calls._candidates(map(calls.output.pt_solver.get_slot_val, anchors)))
    proj = call_target_projection(calls.output, calls.names, value, refined, coarse, calls.canonical_target, consumer_scope=scope, method_lookup=calls.method)
    return proj if proj is not None else _class_call_projection(calls, site, refined, coarse)
def _index_raw_edges(calls: _Calls, origins: _Origins) -> tuple[tuple[StmtId, NormalizedCallEdge], ...]:
    solver, refining = (calls.output.pt_solver, bool(calls.output.call_target_refinements or calls.output.mode_a_overlays or calls.output.refined_queries))
    return solver.call_edges_by_statement() if (_stage2_active(calls) or refining or bool(origins)) and hasattr(solver, 'call_edges_by_statement') else ()
def _raw_edges(calls: _Calls, origins: _Origins, by_stmt: dict[StmtId, set[NormalizedCallEdge]]) -> Iterable[NormalizedCallEdge]:
    refining, seen = (bool(calls.output.call_target_refinements or calls.output.mode_a_overlays or calls.output.refined_queries), set[NormalizedCallEdge]())
    for site, edge in _index_raw_edges(calls, origins):
        seen.add(edge)
        caller = (edge.caller_module, edge.caller_scope)
        if (origin := origins.get((*caller, site), caller)) is not None:
            override, callee = (_refined_callees(calls, site) if refining else None, calls.canonical_target(edge.callee_qualname))
            if override is None or callee not in override[1]: by_stmt.setdefault(site, set()).add(replace(edge, caller_module=origin[0], caller_scope=origin[1], callee_qualname=callee))
    for edge in calls.output.pt_solver.call_edges():
        if edge not in seen: yield replace(edge, callee_qualname=calls.canonical_target(edge.callee_qualname))
def _load_call_receivers(calls: _Calls, stmt: ir.IRLoadAttr) -> tuple[_Candidate, ...] | None:
    site = calls.load_call_consumers.get(stmt.stmt_id)
    fb = _site_call_value(calls, site, calls.stmt_scopes.get(site)) if site is not None else None
    return _lrp.load_call_receivers(calls.output, site, site is not None and _refined_callees(calls, site) is not None, fb)
def _narrowed_receivers(calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRStmt, name: str) -> tuple[_Candidate, ...]:
    if isinstance(stmt, ir.IRLoadAttr) and (bound := _load_call_receivers(calls, stmt)) is not None: return bound
    if (rq := _lrp.resolve_refined_local_var(calls.output, scope, name, calls._values((scope.scope_id, name)))) is not None: return calls._candidates((rq,))
    cands = calls.candidates(scope, name)
    return fn_only if (fn_only := _decorator_only_functions(calls, scope, stmt, name, cands)) is not None else cands
def _load_targets(calls: _Calls, scope: ir.IRScopeUnit, load: ir.IRLoadAttr | None) -> Iterable[tuple[str, _Provenance]]:
    for atom, tag in _narrowed_receivers(calls, scope, load, load.base_var) if load is not None else ():
        if (name := _class_name(atom)) is not None and (target := calls.method(name, load.attr_name)) is not None: yield (target, tag)
def _project_implicit_dunders(calls: _Calls, stmt: ir.IRStmt, caller_mod: str, caller_scope: str, receiver_atoms: Sequence[_Candidate]) -> Iterable[NormalizedCallEdge]:
    for atom, provenance in receiver_atoms:
        if (class_name := _class_name(atom)) is not None:
            skip = isinstance(stmt, ir.IRLoadAttr) and _suppresses_getattr(calls, atom, stmt.attr_name)
            for method in _dunders(stmt, atom):
                if not (skip and method == '__getattr__') and (target := calls.method(class_name, method)) is not None: yield RawCallEdgeDTO(caller_mod, caller_scope, stmt.span.start_line, target, provenance)
def _explicit_call_edges(calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRCallStmt, loads: dict[str, ir.IRLoadAttr], supplemental: set[NormalizedCallEdge], edge: Callable[[str, _Provenance], NormalizedCallEdge]) -> Iterable[NormalizedCallEdge]:
    def seed(target: str) -> None: supplemental.add(edge(calls.canonical_target(target), 'HeuristicSeed'))
    s2 = _stage2_active(calls)
    for target in witnessed_bound_targets(calls.output, calls.names, scope, stmt.stmt_id): yield edge(calls.canonical_target(target), 'Exact')
    cands = _narrowed_receivers(calls, scope, stmt, stmt.func_var) if s2 else calls.candidates(scope, stmt.func_var, seed if scope.scope_id in calls.deferred_bodies else None)
    for atom, tag in cands:
        if atom.kind in _DIRECT_ATOMS: yield edge(calls.canonical_target(atom.qualname), tag)
    if s2 and scope.scope_id in calls.deferred_bodies: calls.candidates(scope, stmt.func_var, seed)
    for target, tag in _load_targets(calls, scope, loads.get(stmt.func_var)): yield edge(target, tag)
def _call_stmt_edges(calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRCallStmt, loads: dict[str, ir.IRLoadAttr], supplemental: set[NormalizedCallEdge], edge: Callable[[str, _Provenance], NormalizedCallEdge], refined: tuple[frozenset[str], frozenset[str]] | None) -> Iterable[NormalizedCallEdge]:
    if refined is None:
        yield from _explicit_call_edges(calls, scope, stmt, loads, supplemental, edge)
        return
    yield from (edge(target, 'Exact') for target in sorted(refined[0]))
    if _protocol_call(stmt.func_var) is None and _is_closed_refined_site(calls, stmt.stmt_id): return
    yield from (e for e in _explicit_call_edges(calls, scope, stmt, loads, supplemental, edge) if e.callee_qualname not in refined[1])
def _at_site(calls: _Calls, scope: ir.IRScopeUnit, stmt: ir.IRStmt, loads: dict[str, ir.IRLoadAttr], supplemental: set[NormalizedCallEdge]) -> Iterable[NormalizedCallEdge]:
    host = calls.host(scope)
    caller = (host.module_qualname, host.qualname)
    edge, refined = (partial(RawCallEdgeDTO, *caller, stmt.span.start_line), _refined_callees(calls, stmt.stmt_id) if isinstance(stmt, ir.IRCallStmt) else None)
    if isinstance(stmt, ir.IRCallStmt): yield from _call_stmt_edges(calls, scope, stmt, loads, supplemental, edge, refined)
    if _stage2_active(calls): yield from _crp.project_stage2_implicit_ops(calls, scope, stmt, caller, _narrowed_receivers)
    if (name := _receiver_dispatch(stmt)[0]) is not None:
        values = _narrowed_receivers(calls, scope, stmt, name)
        acc = [edge(t, p) for t, p in _accessor_targets(calls, stmt, values)] if isinstance(stmt, (ir.IRLoadAttr, ir.IRStoreAttr)) else []
        dund = [e for e in _project_implicit_dunders(calls, stmt, *caller, values) if refined is None or e.callee_qualname not in refined[1]]
        yield from _crp.filter_protocol_dunder_anomalies(calls, scope, stmt, (*acc, *dund), _narrowed_receivers)
