"""Three-valued unreachability certification, TargetLocal-5Signal baseline, and cascade recovery."""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import PurePosixPath
from typing import Final

from pythonstan.clients_and_eval import call_graph_client as cgc, call_reachability_proj as crp
from pythonstan.clients_and_eval.call_graph_client import NormalizedCallEdge, canonical_call_pair
from pythonstan.clients_and_eval.withdraw_v31 import (
    external_callers,
    uncertain_targets,
    withhold_receiver_methods,
)
from pythonstan.frontend import (
    entry_discovery as ed,
    pytest_protocol_discovery as ppd,
    symbol_index as sym_idx,
)
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.options import EntryPointDiscoveryMode
from pythonstan.tcb_core.orchestrator import SessionOutput
from pythonstan.tcb_core.smt_seal.module_sealer import SealStatus, StratifiedModuleSealer

_NON_LIB_SEGS: Final = frozenset(("tests", "test", "conftest", "docs", "setup")); _HOOK_PREFIXES: Final = ("validate_", "on_", "handle_", "do_", "render_", "visit_", "process_")
_REFLECT_TAILS: Final = frozenset(("getattr", "methodcaller", "attrgetter")); _DYN_IMP_TAILS: Final = frozenset(("import_module", "__import__", "eval", "exec"))
_SAFE_PRIM_CALLS: Final = frozenset(("object.__setattr__", "object.__getattribute__", "isinstance", "issubclass", "len", "id", "repr", "ord", "chr", "hasattr", "setattr")); _IMPLICIT_DUNDERS: Final = frozenset(("__call__", "__init__", "__new__", "__init_subclass__", "__getattr__", "__getattribute__", "__setattr__", "__delattr__", "__get__", "__set__", "__set_name__", "__getitem__", "__setitem__", "__delitem__", "__missing__", "__class_getitem__", "__iter__", "__next__", "__aiter__", "__anext__", "__enter__", "__exit__", "__aenter__", "__aexit__", "__add__", "__radd__", "__or__", "__ror__", "__eq__", "__bool__"))
class ReachabilityVerdict(Enum):
    """Three-valued static reachability judgment under explicit open escape cones."""
    REACHABLE = "REACHABLE"; CERTIFIED_UNREACHABLE = "CERTIFIED_UNREACHABLE"; OPEN_GUARDED_UNKNOWN = "OPEN_GUARDED_UNKNOWN"
@dataclass(frozen=True, slots=True)
class ReachabilityEvalReport:
    """Soundness (False Silence) and Selectivity metrics for one reachability analyzer."""
    tool_label: str; total_eval_funcs: int; executed_funcs: int; reachable_count: int; certified_unreachable_count: int
    open_unknown_count: int; false_silence_count: int; false_silence_rate: float; certified_unreachable_selectivity: float; false_silence_samples: tuple[str, ...]
@dataclass(frozen=True, slots=True)
class CascadeBottleneckSite:
    """One root dynamic dispatch site and its unlocked transitive executed-function count."""
    stage_transition: str; caller_scope: str; callsite_line: int; unlocked_callees: tuple[str, ...]; downstream_executed_gain: int
@dataclass(frozen=True, slots=True)
class CascadeRecoveryProfile:
    """Multi-hop transitive executed-function recovery from Target-0 -> 1B -> Full."""
    executed_funcs_total: int; t0_exec_reached: int; t1b_exec_reached: int; tfull_exec_reached: int
    t0_to_1b_bridge_sites: int; t0_to_1b_amplification: float; t1b_to_full_bridge_sites: int; t1b_to_full_amplification: float; top_bottlenecks: tuple[CascadeBottleneckSite, ...]
@dataclass(frozen=True, slots=True)
class _ConeState:
    mod_cone: frozenset[str]; dyn_imp: bool; open_sc: frozenset[str]; ind_sc: frozenset[str]; all_attrs: frozenset[str]
    op_attrs: frozenset[str]; active_cls: frozenset[str]; ga_cls: frozenset[str]; ga_mods: frozenset[str]; has_mod_ga: bool; opq_mods: frozenset[str]
@dataclass(frozen=True, slots=True)
class _ProjectFacts:
    eval_funcs: frozenset[str]; scope_mod: Mapping[str, str]; func_owner_cls: Mapping[str, str | None]
    cls_companions: Mapping[str, tuple[str, ...]]; subclasses: Mapping[str, frozenset[str]]; ancestors: Mapping[str, frozenset[str]]
    cls_meta: Mapping[str, str]; cls_by_short: Mapping[str, tuple[str, ...]]; structural_edges: tuple[tuple[str, str], ...]
    mod_imports: Mapping[str, frozenset[str]]; sealed_mods: frozenset[str]; value_escaped_funcs: frozenset[str]; five_signal_funcs: frozenset[str]
    scope_all_attrs: Mapping[str, frozenset[str]]; scope_open_attrs: Mapping[str, frozenset[str]]; open_dispatch_scopes: frozenset[str]
    indirect_open_scopes: frozenset[str]; self_ga_scopes: frozenset[str]; obj_ga_scopes: frozenset[str]
    mod_getattr_scopes: frozenset[str]; dyn_import_scopes: frozenset[str]; opaque_expr_scopes: frozenset[str]
def _canon(name: str) -> str: return canonical_call_pair("", name)[1]
def _qual_in(mod: str, name: str) -> str: return _canon(name) if "." in name else f"{mod}.{name}"
def _is_non_lib(sc: ir.IRScopeUnit) -> bool: return any(p in _NON_LIB_SEGS or p.startswith("test_") or p.endswith("_test") for p in (*sc.module_qualname.split("."), PurePosixPath(sc.file_path).stem))
def _is_test_driver(sc: ir.IRScopeUnit) -> bool: return sc.kind is ir.ScopeKind.MODULE or (_is_non_lib(sc) and ((s := sc.qualname.rsplit(".", 1)[-1]).startswith("test_") or s in ("setUp", "tearDown")))
def _include_entry_root(reason: str, sc: ir.IRScopeUnit | None, has_tests: bool) -> bool: return False if sc is None else ((not has_tests) or reason in ("module_main", "test_case") or _is_non_lib(sc))
def _collect_pytest_roots(output: SessionOutput, units: Mapping[int, ir.IRScopeUnit]) -> set[str]:
    roots: set[str] = set(); bindings, rows = ppd.discover_pytest_bindings(output.sym_index)
    for b in bindings: roots.update(_canon(units[int(s)].qualname) for s in (b.consumer_scope, *b.fixture_scopes) if int(s) in units)
    roots.update(_canon(units[int(r.consumer_scope)].qualname) for r in rows if int(r.consumer_scope) in units)
    return roots
def discover_unified_entry_roots(output: SessionOutput, explicit_roots: Iterable[str] | None = None) -> frozenset[str]:
    """Build unified test-driven entry roots shared by PythonStAn, external CGs, and InferCG."""
    if explicit_roots is not None: return frozenset(_canon(r) for r in explicit_roots if r)
    sym = output.sym_index; units = {int(sid): sym.get_scope_unit(sid) for sid in sym.scope_ids_in_project()}
    has_tests, roots = any(_is_non_lib(sc) and "docs" not in sc.module_qualname.split(".") for sc in units.values()), _collect_pytest_roots(output, units)
    roots.update(_canon(units[int(er.target_scope_id)].qualname) for er in ed.discover_entry_roots(EntryPointDiscoveryMode.FRAMEWORK_AWARE_ROOTS, sym, output.intern) if _include_entry_root(er.reason, units.get(int(er.target_scope_id)), has_tests))
    roots.update(_canon(sc.qualname) for sc in units.values() if _is_test_driver(sc))
    return frozenset(roots)
def _resolve_import_target(sc: ir.IRScopeUnit, st: ir.IRImportStmt, all_mods: frozenset[str]) -> set[str]:
    is_pkg = PurePosixPath(sc.file_path).name == "__init__.py"
    base = sym_idx.resolve_relative_qualname(sc.module_qualname, is_pkg, st.module_qualname or None, st.relative_level) or st.module_qualname
    cands = {base, f"src.{base}"} | ({f"{base}.{st.imported_symbol}", f"src.{base}.{st.imported_symbol}"} if st.imported_symbol and st.imported_symbol != "*" else set())
    return {m for c in cands for m in all_mods if m == c or c.startswith(f"{m}.")}
def _record_fdef_signals(sc: ir.IRScopeUnit, st: ir.IRFuncDef, units: Mapping[int, ir.IRScopeUnit], local_defs: dict[str, str], escaped: set[str], sig5: set[str]) -> None:
    if (child := units.get(int(st.child_scope_id))) is not None:
        fq, short = _canon(child.qualname), st.target_var; local_defs[short] = fq
        if st.decorator_vars or (short.startswith("__") and short.endswith("__")) or short.startswith(_HOOK_PREFIXES): sig5.add(fq)
        if st.decorator_vars: escaped.add(fq)
def _record_cdef_5sig(st: ir.IRClassDef, units: Mapping[int, ir.IRScopeUnit], sig5: set[str]) -> None:
    if st.metaclass_var and (c_sc := units.get(int(st.child_scope_id))) is not None: sig5.update(_canon(units[int(cs.child_scope_id)].qualname) for cs in c_sc.stmts if isinstance(cs, ir.IRFuncDef) and int(cs.child_scope_id) in units)
def _is_closed_ref(calls: cgc._Calls, sid: int) -> bool: return (ref := calls.output.call_target_refinements.get(sid)) is not None and bool(ref.v_exact) and ref.is_closed_exact()
def _reflect_closed_by_consumer(calls: cgc._Calls, sc: ir.IRScopeUnit, target: str | None) -> bool:
    cur = target
    for _ in range(2 if cur else 0):
        readers = [s for s in sc.stmts if cur in ir.stmt_read_vars(s)]
        if len(readers) != 1 or not isinstance(r := readers[0], ir.IRCallStmt) or r.func_var != cur: return False
        if _is_closed_ref(calls, r.stmt_id): return True
        if not r.target: return False
        cur = r.target
    return False
def _ga_value_only_data_read(sc: ir.IRScopeUnit, target: str | None) -> bool:
    if not target: return True
    vset = {target}; [vset.add(s.target) for s in sc.stmts if isinstance(s, ir.IRCopyVar) and s.source in vset]
    return all(isinstance(r, (ops.IRBinOp, ops.IRUnaryOp, ir.IRJumpCond)) for r in sc.stmts if not isinstance(r, ir.IRCopyVar) and not vset.isdisjoint(ir.stmt_read_vars(r)))
def _ga_kind(tail: str, sc: ir.IRScopeUnit, st: ir.IRCallStmt, mod_vars: set[str], aliases: Mapping[str, str], has_self: bool) -> int:
    if tail == "getattr" and _ga_value_only_data_read(sc, st.target): return 0
    if tail != "getattr" or not st.pos_args: return 2
    b = aliases.get(st.pos_args[0][0], st.pos_args[0][0])
    if st.pos_args[0][0] in mod_vars or b.startswith("sys.modules"): return 3
    return 1 if (has_self and b in ("self", "cls", "self.__class__")) else 2
def _inspect_call_reflection(calls: cgc._Calls, sc: ir.IRScopeUnit, st: ir.IRCallStmt, aliases: Mapping[str, str], consts: Mapping[str, str], mod_vars: set[str], has_self: bool, all_attrs: set[str], open_attrs: set[str]) -> tuple[str | None, int, bool, bool]:
    tail = aliases.get(st.func_var, st.func_var).rsplit(".", 1)[-1]; all_attrs.add(tail); has_di = tail in _DYN_IMP_TAILS
    if has_di and st.target: mod_vars.add(st.target)
    if tail not in _REFLECT_TAILS: return (tail if st.func_var in aliases else None), 0, has_di, False
    if _reflect_closed_by_consumer(calls, sc, st.target): return None, 0, has_di, True
    idx = 1 if tail == "getattr" else 0
    arg_var = st.pos_args[idx][0] if len(st.pos_args) > idx else ""
    if arg_var in consts:
        all_attrs.add(consts[arg_var]); open_attrs.add(consts[arg_var]); return consts[arg_var], 0, has_di, False
    gk = _ga_kind(tail, sc, st, mod_vars, aliases, has_self)
    if gk == 3 and st.target: mod_vars.add(st.target)
    return None, gk, has_di, (gk == 0)
def _is_call_open(calls: cgc._Calls, sc: ir.IRScopeUnit, st: ir.IRCallStmt, full_callee: str, closed_refl: bool) -> bool:
    if closed_refl or full_callee in _SAFE_PRIM_CALLS or _is_closed_ref(calls, st.stmt_id): return False
    return False if _reflect_closed_by_consumer(calls, sc, st.target) else bool(cgc._site_is_open(calls, sc, st, rank=True))
def _merge_call_flags(flags: list[bool], is_open: bool, call_attr: str | None, gk: int, di: bool) -> None:
    flags[0], flags[1], flags[5] = flags[0] or is_open or gk > 0, flags[1] or gk > 0 or (is_open and not call_attr), flags[5] or di
    if gk > 0: flags[1 + gk] = True
def _handle_call_signal(calls: cgc._Calls, sc: ir.IRScopeUnit, st: ir.IRCallStmt, aliases: Mapping[str, str], consts: Mapping[str, str], mod_vars: set[str], has_self: bool, all_attrs: set[str], open_attrs: set[str], flags: list[bool]) -> None:
    if st.func_var.startswith("$opaque_"): flags[0], flags[1], flags[6] = (True, True, True) if st.func_var == "$opaque_GeneratorExp" else (flags[0], flags[1], flags[6]); return
    call_attr, gk, di, closed_refl = _inspect_call_reflection(calls, sc, st, aliases, consts, mod_vars, has_self, all_attrs, open_attrs)
    is_open = _is_call_open(calls, sc, st, aliases.get(st.func_var, st.func_var), closed_refl)
    if call_attr and is_open: open_attrs.add(call_attr)
    _merge_call_flags(flags, is_open, call_attr, gk, di)
def _check_escaped_reads(st: ir.IRStmt, local_defs: Mapping[str, str], escaped: set[str]) -> None:
    pos = {a for a, _ in st.pos_args} if isinstance(st, ir.IRCallStmt) else set()
    escaped.update(local_defs[rv] for rv in ir.stmt_read_vars(st) if rv in local_defs and not (isinstance(st, ir.IRCallStmt) and st.func_var == rv and rv not in pos))
def _scan_decl_or_attr(sc: ir.IRScopeUnit, st: ir.IRStmt, units: Mapping[int, ir.IRScopeUnit], all_mods: frozenset[str], imps: set[str], aliases: dict[str, str], mod_vars: set[str], local_defs: dict[str, str], escaped: set[str], sig5: set[str], all_attrs: set[str]) -> bool:
    if isinstance(st, ir.IRImportStmt):
        imps |= _resolve_import_target(sc, st, all_mods)
        if st.target_var:
            aliases[st.target_var] = st.imported_symbol or st.module_qualname
            if not st.imported_symbol or f"{st.module_qualname}.{st.imported_symbol}" in all_mods: mod_vars.add(st.target_var)
        return True
    if isinstance(st, ir.IRCopyVar):
        aliases[st.target] = aliases.get(st.source, st.source)
        if st.source in mod_vars: mod_vars.add(st.target)
        return True
    if isinstance(st, ir.IRFuncDef): _record_fdef_signals(sc, st, units, local_defs, escaped, sig5); return True
    if isinstance(st, ir.IRClassDef): _record_cdef_5sig(st, units, sig5); return True
    if isinstance(st, ir.IRLoadAttr): all_attrs.add(st.attr_name); aliases[st.target] = f"{aliases.get(st.base_var, st.base_var)}.{st.attr_name}"; return True
    return False
def _scan_scope_signals(calls: cgc._Calls, sc: ir.IRScopeUnit, units: Mapping[int, ir.IRScopeUnit], all_mods: frozenset[str], has_self: bool, escaped: set[str], sig5: set[str], all_attrs: set[str], open_attrs: set[str]) -> tuple[set[str], list[bool]]:
    imps, flags, local_defs, aliases, mod_vars = set[str](), [False] * 7, dict[str, str](), dict[str, str](), set[str]()
    live = crp.reachable_scope_stmt_ids(calls, sc, True)
    consts = {s.target: s.lit_val for s in sc.stmts if isinstance(s, ir.IRAssignConst) and isinstance(s.lit_val, str)}
    for st in sc.stmts:
        if st.stmt_id in live:
            if not _scan_decl_or_attr(sc, st, units, all_mods, imps, aliases, mod_vars, local_defs, escaped, sig5, all_attrs):
                if isinstance(st, ir.IRCallStmt): _handle_call_signal(calls, sc, st, aliases, consts, mod_vars, has_self, all_attrs, open_attrs, flags)
                elif cgc._site_is_open(calls, sc, st, rank=True): flags[0] = True
            _check_escaped_reads(st, local_defs, escaped)
    return imps, flags
def _class_init_names(csc: ir.IRScopeUnit, units: Mapping[int, ir.IRScopeUnit]) -> tuple[str, ...]:
    return tuple(_canon(u.qualname) for cs in csc.stmts if isinstance(cs, ir.IRFuncDef) and cs.target_var in ("__init__", "__new__") and (u := units.get(int(cs.child_scope_id))) is not None)
def _collect_scope_cdefs(sc: ir.IRScopeUnit, units: Mapping[int, ir.IRScopeUnit], companions: dict[str, tuple[str, ...]], parents: dict[str, list[str]], metas: dict[str, str], by_short: dict[str, list[str]], struct_e: list[tuple[str, str]]) -> None:
    sq, aliases = _canon(sc.qualname), dict[str, str]()
    for st in sc.stmts:
        if isinstance(st, ir.IRCopyVar): aliases[st.target] = aliases.get(st.source, st.source)
        elif isinstance(st, ir.IRLoadAttr): aliases[st.target] = f"{aliases.get(st.base_var, st.base_var)}.{st.attr_name}"
        elif isinstance(st, ir.IRClassDef) and (csc := units.get(int(st.child_scope_id))) is not None:
            cq = _canon(csc.qualname); struct_e.append((sq, cq)); by_short.setdefault(cq.rsplit(".", 1)[-1], []).append(cq)
            parents[cq] = [_qual_in(sc.module_qualname, aliases.get(b, b)) for b in st.base_vars]
            if st.metaclass_var: metas[cq] = _qual_in(sc.module_qualname, aliases.get(st.metaclass_var, st.metaclass_var))
            if inits := _class_init_names(csc, units): companions[cq] = inits
def _close_hierarchy(parents: Mapping[str, Sequence[str]], by_short: Mapping[str, Sequence[str]]) -> tuple[dict[str, frozenset[str]], dict[str, frozenset[str]]]:
    subs, ancs = {c: {c} for c in parents}, dict[str, frozenset[str]]()
    for c in parents:
        stack, seen = list(parents[c]), {c}
        while stack:
            raw = stack.pop(); sh = raw.rsplit(".", 1)[-1]
            for par in (raw, *(by_short[sh] if len(by_short.get(sh, ())) == 1 else ())):
                if par in parents and par not in seen: seen.add(par); subs.setdefault(par, {par}).add(c); stack.extend(parents.get(par, ()))
        ancs[c] = frozenset(seen)
    return {k: frozenset(v) for k, v in subs.items()}, ancs
def _index_hierarchy(units: Mapping[int, ir.IRScopeUnit]) -> tuple[dict[str, tuple[str, ...]], dict[str, frozenset[str]], dict[str, frozenset[str]], dict[str, str | None], dict[str, str], dict[str, tuple[str, ...]], list[tuple[str, str]]]:
    companions, parents, owner_cls = dict[str, tuple[str, ...]](), dict[str, list[str]](), dict[str, str | None]()
    metas, by_short, struct_e = dict[str, str](), dict[str, list[str]](), list[tuple[str, str]]()
    for sc in units.values():
        sq = _canon(sc.qualname); struct_e.append((sq, sc.module_qualname))
        p = units.get(int(sc.parent_scope_id)) if sc.parent_scope_id is not None else None
        if sc.is_comprehension and p is not None: struct_e.append((_canon(p.qualname), sq))
        if sc.kind is ir.ScopeKind.FUNCTION: owner_cls[sq] = _canon(p.qualname) if (p is not None and p.kind is ir.ScopeKind.CLASS) else None
        _collect_scope_cdefs(sc, units, companions, parents, metas, by_short, struct_e)
    subs, ancs = _close_hierarchy(parents, by_short)
    return companions, subs, ancs, owner_cls, metas, {k: tuple(v) for k, v in by_short.items()}, struct_e
def _should_eval_fn(sc: ir.IRScopeUnit, sq: str, eval_only_lib: bool) -> bool: return not sq.rsplit(".", 1)[-1].startswith("<") and (not eval_only_lib or not _is_non_lib(sc))
def _extract_project_facts(output: SessionOutput, eval_only_lib: bool) -> _ProjectFacts:
    sym, sealer, calls = output.sym_index, StratifiedModuleSealer(), cgc._Calls(output)
    units = {int(sid): sym.get_scope_unit(sid) for sid in sym.scope_ids_in_project()}; all_mods = frozenset(sym.all_module_qualnames())
    sealed = frozenset(m for m in all_mods if sealer.evaluate_module(m, output.tamper_indexer, frozenset(), frozenset()).status is SealStatus.SEALED)
    companions, subs, ancs, owner_cls, metas, by_short, struct_e = _index_hierarchy(units)
    eval_fns, sc_mod, mod_imps = set[str](), dict[str, str](), dict[str, set[str]]()
    s_all, s_open, escaped, sig5 = dict[str, frozenset[str]](), dict[str, frozenset[str]](), set[str](), set[str]()
    flag_sets = (set[str](), set[str](), set[str](), set[str](), set[str](), set[str](), set[str]())
    for sc in units.values():
        sq, a_all, a_open = _canon(sc.qualname), set[str](), set[str](); sc_mod[sq] = sc.module_qualname
        if sc.kind is ir.ScopeKind.FUNCTION and _should_eval_fn(sc, sq, eval_only_lib): eval_fns.add(sq)
        imps, flags = _scan_scope_signals(calls, sc, units, all_mods, owner_cls.get(sq) is not None, escaped, sig5, a_all, a_open)
        mod_imps.setdefault(sc.module_qualname, set()).update(imps | {sc.module_qualname}); struct_e.extend((sc.module_qualname, m) for m in imps)
        s_all[sq], s_open[sq] = frozenset(a_all), frozenset(a_open); [flag_sets[i].add(sq) for i, fl in enumerate(flags) if fl]
    return _ProjectFacts(frozenset(eval_fns), sc_mod, owner_cls, companions, subs, ancs, metas, by_short, tuple(struct_e), {m: frozenset(v) for m, v in mod_imps.items()}, sealed, frozenset(escaped), frozenset(sig5), s_all, s_open, *(frozenset(fs) for fs in flag_sets))
def compute_transitive_reachable(entry_roots: frozenset[str], edge_pairs: Iterable[tuple[str, str]], companions: Mapping[str, Sequence[str]], structural_edges: Iterable[tuple[str, str]] = ()) -> frozenset[str]:
    """Compute R+(E_entry) expanding constructor companions, static module imports, and class/comp bodies."""
    adj: dict[str, set[str]] = {}
    for raw_u, raw_v in (*edge_pairs, *structural_edges): u, v = canonical_call_pair(raw_u, raw_v); adj.setdefault(u, set()).update((v, *companions.get(v, ())))
    seen, q = set(entry_roots), list(entry_roots)
    while q: [(seen.add(n), q.append(n)) for n in adj.get(q.pop(), ()) if n not in seen]
    return frozenset(seen)
def _trans_mods(seeds: Iterable[str], mod_imports: Mapping[str, frozenset[str]]) -> frozenset[str]:
    seen = set(seeds); q = list(seen)
    while q: [(seen.add(n), q.append(n)) for n in mod_imports.get(q.pop(), ()) if n not in seen]
    return frozenset(seen)
def _imported_module_cone(may: frozenset[str], facts: _ProjectFacts) -> tuple[frozenset[str], bool]:
    dyn_imp = not facts.dyn_import_scopes.isdisjoint(may) or "importlib.import_module" in may or "builtins.__import__" in may
    return (frozenset(facts.mod_imports) if dyn_imp else _trans_mods({m for m in facts.mod_imports if any(s == m or s.startswith(f"{m}.") for s in may)}, facts.mod_imports)), dyn_imp
def _in_scope_set(s: str, target: frozenset[str]) -> bool: return s in target or (".<locals>.<" in s and s.partition(".<locals>.")[0] in target)
def _active_classes(may: frozenset[str], called_cls: frozenset[str], all_attrs: frozenset[str], mod_cone: frozenset[str], facts: _ProjectFacts) -> frozenset[str]:
    active = {c for c in facts.subclasses if c in called_cls or any(r.startswith(f"{c}.") for r in may)}
    active.update(cq for a in all_attrs for cq in facts.cls_by_short.get(a, ()) if cq.rpartition(".")[0] in mod_cone)
    active.update(mc for cq in tuple(active) if (mc := facts.cls_meta.get(cq)) and mc in facts.subclasses)
    return frozenset(active)
def _scoped_ga_domains(may: frozenset[str], dyn_imp: bool, facts: _ProjectFacts) -> tuple[frozenset[str], frozenset[str], bool, frozenset[str]]:
    ga_cls: set[str] = set()
    for s in may & facts.self_ga_scopes:
        if oc := facts.func_owner_cls.get(s):
            for sub in facts.subclasses.get(oc, (oc,)): ga_cls.update(facts.ancestors.get(sub, (sub,)))
    obj_mods = frozenset(m for s in (may & facts.obj_ga_scopes) for m in facts.mod_imports.get(facts.scope_mod.get(s, ""), ()))
    opq_mods = _trans_mods((facts.scope_mod[s] for s in (may & facts.opaque_expr_scopes) if s in facts.scope_mod), facts.mod_imports)
    has_mod_ga = not facts.mod_getattr_scopes.isdisjoint(may) or (dyn_imp and bool(may & (facts.obj_ga_scopes | facts.self_ga_scopes)))
    return frozenset(ga_cls), (frozenset(facts.mod_imports) if has_mod_ga else obj_mods), has_mod_ga, opq_mods
def _derive_cone_state(may: frozenset[str], called_cls: frozenset[str], facts: _ProjectFacts) -> _ConeState:
    mod_cone, dyn_imp = _imported_module_cone(may, facts)
    open_sc, ind_sc = frozenset(s for s in may if _in_scope_set(s, facts.open_dispatch_scopes)), frozenset(s for s in may if _in_scope_set(s, facts.indirect_open_scopes))
    all_attrs, op_attrs = frozenset(a for s in may for a in facts.scope_all_attrs.get(s, ())), frozenset(a for s in may for a in facts.scope_open_attrs.get(s, ()))
    return _ConeState(mod_cone, dyn_imp, open_sc, ind_sc, all_attrs, op_attrs, _active_classes(may, called_cls, all_attrs, mod_cone, facts), *_scoped_ga_domains(may, dyn_imp, facts))
def _in_ga_dom(mod: str, cls: str, short: str, st: _ConeState) -> bool:
    return st.has_mod_ga or ((cls in st.ga_cls or mod in st.ga_mods) and not (short.startswith("__") and short.endswith("__")))
def _method_in_open_step(fn: str, mod: str, cls: str, short: str, st: _ConeState, facts: _ProjectFacts) -> bool:
    if facts.subclasses.get(cls, frozenset((cls,))).isdisjoint(st.active_cls): return st.has_mod_ga
    has_op = bool(st.open_sc)
    if (short in _IMPLICIT_DUNDERS and has_op) or short in st.op_attrs: return True
    return (fn in facts.value_escaped_funcs and (short in st.all_attrs or bool(st.ind_sc))) or (_in_ga_dom(mod, cls, short, st) and has_op)
def _module_fn_in_open(fn: str, mod: str, short: str, st: _ConeState, facts: _ProjectFacts) -> bool:
    if short in st.op_attrs or st.has_mod_ga or mod in st.opq_mods or (st.dyn_imp and short == "__getattr__"): return True
    return (bool(st.ind_sc) or mod in st.ga_mods) and fn in facts.value_escaped_funcs
def _fn_in_open_step(fn: str, st: _ConeState, may: frozenset[str], facts: _ProjectFacts) -> bool:
    if (mod := facts.scope_mod.get(fn, "")) not in st.mod_cone: return False
    if mod not in facts.sealed_mods: return True
    if "<locals>" in fn: return (o := fn.partition(".<locals>.")[0]) in st.open_sc or (fn in facts.value_escaped_funcs and o in may)
    cls, short = facts.func_owner_cls.get(fn), fn.rsplit(".", 1)[-1]
    return _module_fn_in_open(fn, mod, short, st, facts) if cls is None else _method_in_open_step(fn, mod, cls, short, st, facts)
def _expand_may_edges(may: set[str], epairs: Sequence[tuple[str, str]], st: _ConeState, facts: _ProjectFacts) -> bool:
    before, _ = len(may), (may.update(st.mod_cone) if st.dyn_imp else None)
    may.update(compute_transitive_reachable(frozenset(may), epairs, facts.cls_companions, facts.structural_edges)); return len(may) > before
def _verdict_of(fn: str, r: frozenset[str], m: set[str]) -> ReachabilityVerdict: return ReachabilityVerdict.REACHABLE if fn in r else (ReachabilityVerdict.OPEN_GUARDED_UNKNOWN if fn in m else ReachabilityVerdict.CERTIFIED_UNREACHABLE)
def _compute_verdicts(universe: frozenset[str], reached: frozenset[str], epairs: Sequence[tuple[str, str]], facts: _ProjectFacts) -> dict[str, ReachabilityVerdict]:
    may, cand_set, changed = set(reached), sorted(set(facts.func_owner_cls) | set(universe)), True
    while changed:
        st = _derive_cone_state(frozenset(may), frozenset(v for u, v in epairs if u in may and v in facts.subclasses), facts)
        changed = _expand_may_edges(may, epairs, st, facts)
        for fn in cand_set:
            if fn not in may and _fn_in_open_step(fn, st, frozenset(may), facts): may.add(fn); may.update(facts.cls_companions.get(fn, ())); changed = True
    return {fn: _verdict_of(fn, reached, may) for fn in sorted(universe)}
def _withhold_library(output, negatives, reached, epairs, facts, reasons, external):
    # Run the may analysis again. Its enlarged positive set is not a proved root set.
    sources = external_callers(output) if external is None else external
    if not negatives or not (additional := sources - reached):
        return
    possible = compute_transitive_reachable(reached | additional, epairs, facts.cls_companions, facts.structural_edges)
    wider = _compute_verdicts(negatives, possible, epairs, facts)
    for fn in sorted(negatives):
        if wider[fn] is not ReachabilityVerdict.CERTIFIED_UNREACHABLE:
            reasons.setdefault(fn, "external library caller" if fn in additional else "possible library consequence")
def classify_three_valued_reachability(output: SessionOutput, edges: Iterable[NormalizedCallEdge], entry_roots: frozenset[str], executed_funcs: frozenset[str], *, eval_universe: frozenset[str] | None = None, tool_label: str = "PythonStAn-3Val", verify_negatives: bool = True, withdrawn: dict[str, str] | None = None, external: frozenset[str] | None = None) -> tuple[ReachabilityEvalReport, Mapping[str, ReachabilityVerdict]]:
    """Classify every target function into REACHABLE, CERTIFIED_UNREACHABLE, or OPEN_GUARDED_UNKNOWN."""
    facts, epairs = _extract_project_facts(output, eval_only_lib=(eval_universe is None)), [canonical_call_pair(e.caller_scope, e.callee_qualname) for e in edges]
    universe = eval_universe if eval_universe is not None else facts.eval_funcs
    reached = compute_transitive_reachable(entry_roots, epairs, facts.cls_companions, facts.structural_edges)
    verdicts = _compute_verdicts(universe, reached, epairs, facts)
    if verify_negatives:
        negatives = frozenset(k for k,v in verdicts.items() if v is ReachabilityVerdict.CERTIFIED_UNREACHABLE)
        reasons = uncertain_targets(output,facts,epairs,negatives)
        _withhold_library(output, negatives, reached, epairs, facts, reasons, external)
        withhold_receiver_methods(output, facts, epairs, negatives, reasons)
        if withdrawn is not None: withdrawn.update(reasons)
        for fn in reasons: verdicts[fn] = ReachabilityVerdict.OPEN_GUARDED_UNKNOWN
    return _summarize_verdicts(tool_label, universe, executed_funcs & universe, verdicts), verdicts
def evaluate_binary_or_5signal_baseline(output: SessionOutput, edge_pairs: Iterable[tuple[str, str]], entry_roots: frozenset[str], executed_funcs: frozenset[str], *, tool_label: str, use_5signal: bool = False, eval_universe: frozenset[str] | None = None) -> ReachabilityEvalReport:
    """Evaluate a binary call-graph baseline or the TargetLocal-5Signal heuristic downgrader."""
    facts = _extract_project_facts(output, eval_only_lib=(eval_universe is None))
    universe = eval_universe if eval_universe is not None else facts.eval_funcs
    reached = compute_transitive_reachable(entry_roots, edge_pairs, facts.cls_companions, facts.structural_edges)
    verdicts = {fn: (ReachabilityVerdict.REACHABLE if fn in reached else (ReachabilityVerdict.OPEN_GUARDED_UNKNOWN if (use_5signal and fn in facts.five_signal_funcs) else ReachabilityVerdict.CERTIFIED_UNREACHABLE)) for fn in sorted(universe)}
    return _summarize_verdicts(tool_label, universe, executed_funcs & universe, verdicts)
def _summarize_verdicts(label: str, universe: frozenset[str], exec_fns: frozenset[str], verdicts: Mapping[str, ReachabilityVerdict]) -> ReachabilityEvalReport:
    r_cnt, cu_cnt, unk_cnt = sum(v is ReachabilityVerdict.REACHABLE for v in verdicts.values()), sum(v is ReachabilityVerdict.CERTIFIED_UNREACHABLE for v in verdicts.values()), sum(v is ReachabilityVerdict.OPEN_GUARDED_UNKNOWN for v in verdicts.values())
    false_sil, unexec = sorted(fn for fn in exec_fns if verdicts.get(fn) is ReachabilityVerdict.CERTIFIED_UNREACHABLE), universe - exec_fns
    unexec_sil = sum(verdicts.get(fn) is ReachabilityVerdict.CERTIFIED_UNREACHABLE for fn in unexec)
    return ReachabilityEvalReport(label, len(universe), len(exec_fns), r_cnt, cu_cnt, unk_cnt, len(false_sil), (len(false_sil) / len(exec_fns) if exec_fns else 0.0), (unexec_sil / len(unexec) if unexec else 1.0), tuple(false_sil[:5]))
def _subtree_exec_gain(seeds: set[str], prev_r: frozenset[str], adj: Mapping[str, set[str]], exec_fns: frozenset[str]) -> int:
    seen = set(seeds); q = list(seen)
    while q: [(seen.add(n), q.append(n)) for n in adj.get(q.pop(), ()) if n not in seen and n not in prev_r]
    return len((seen & exec_fns) - prev_r)
def _transition_bottlenecks(stage_label: str, prev_r: frozenset[str], cur_edges: Iterable[NormalizedCallEdge], facts: _ProjectFacts, exec_fns: frozenset[str]) -> tuple[int, float, list[CascadeBottleneckSite]]:
    adj, by_site = dict[str, set[str]](), dict[tuple[str, int], set[str]]()
    for raw_u, raw_v in facts.structural_edges:
        u, v = canonical_call_pair(raw_u, raw_v); adj.setdefault(u, set()).update((v, *facts.cls_companions.get(v, ())))
    for e in cur_edges:
        u, v = canonical_call_pair(e.caller_scope, e.callee_qualname); targets = (v, *facts.cls_companions.get(v, ()))
        adj.setdefault(u, set()).update(targets)
        if u in prev_r and v not in prev_r: by_site.setdefault((u, e.callsite_line), set()).update(targets)
    sites = [CascadeBottleneckSite(stage_label, c, ln, tuple(sorted(sds))[:3], gain) for (c, ln), sds in by_site.items() if (gain := _subtree_exec_gain(sds, prev_r, adj, exec_fns)) > 0]
    sites.sort(key=lambda s: (-s.downstream_executed_gain, s.caller_scope, s.callsite_line))
    return len(sites), ((sum(s.downstream_executed_gain for s in sites) / len(sites)) if sites else 0.0), sites
def build_cascade_recovery_profile(output: SessionOutput, entry_roots: frozenset[str], executed_funcs: frozenset[str], t0_edges: Iterable[NormalizedCallEdge], t1b_edges: Iterable[NormalizedCallEdge], tfull_edges: Iterable[NormalizedCallEdge]) -> CascadeRecoveryProfile:
    """Profile multi-hop transitive executed-function amplification across Target-0 -> 1B -> Full."""
    facts = _extract_project_facts(output, eval_only_lib=True); exec_u = executed_funcs & facts.eval_funcs
    r0 = compute_transitive_reachable(entry_roots, [(e.caller_scope, e.callee_qualname) for e in t0_edges], facts.cls_companions, facts.structural_edges)
    r1 = compute_transitive_reachable(entry_roots, [(e.caller_scope, e.callee_qualname) for e in t1b_edges], facts.cls_companions, facts.structural_edges)
    rf = compute_transitive_reachable(entry_roots, [(e.caller_scope, e.callee_qualname) for e in tfull_edges], facts.cls_companions, facts.structural_edges)
    b01, a01, s01 = _transition_bottlenecks("Target-0->1B", r0, t1b_edges, facts, exec_u)
    b1f, a1f, s1f = _transition_bottlenecks("Target-1B->Full", r1, tfull_edges, facts, exec_u)
    return CascadeRecoveryProfile(len(exec_u), len(r0 & exec_u), len(r1 & exec_u), len(rf & exec_u), b01, a01, b1f, a1f, tuple(sorted((*s01, *s1f), key=lambda s: (-s.downstream_executed_gain, s.caller_scope))[:3]))
