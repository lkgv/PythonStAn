"""InferCG (Xiang et al., ACM TOSEM 2026) AST-candidate + online LLM call-edge pruning adapter."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pythonstan.clients_and_eval.call_graph_client import NormalizedCallEdge, canonical_call_pair, compute_cg_observed_recall
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.orchestrator import SessionOutput
from pythonstan.tcb_core.protocols import RawCallEdgeDTO
from pythonstan.untrusted_llm.budget_and_cache import (
    LLMProviderClient, LLMRequest, LLMResponse, SQLiteResponseCache, compute_prompt_cache_key,
)

_INFERCG_SYSTEM: Final = (
    "You are InferCG, a static call-graph pruner for Python. Given a callsite snippet and "
    "permissive AST candidate callees, prune impossible targets and return ONLY feasible runtime "
    'callees from candidate_callees as JSON {"candidates":["module.qualname"]}.'
)
_MAX_CANDS_PER_SITE: Final = 12
_MAX_OUTPUT_TOKENS: Final = 256

@dataclass(frozen=True, slots=True)
class _CallableSym:
    qualname: str
    module: str
    short_name: str
    is_method: bool
    min_pos: int
    max_pos: int
    has_var_kw: bool

@dataclass(frozen=True, slots=True)
class InferCGRunResult:
    """Complete empirical receipts comparing InferCG AST ceiling vs LLM-pruned edges."""
    ast_candidate_edges: frozenset[NormalizedCallEdge]
    pruned_edges: frozenset[NormalizedCallEdge]
    ast_ceiling_recall: float
    pruned_recall: float
    truth_edges_missed_by_ast: int
    truth_edges_deleted_by_llm: int
    ambiguous_sites_total: int
    llm_sites_queried: int
    live_api_calls: int
    cache_hits: int
    all_from_real_api: bool
    cold_api_sec: float
    prompt_tokens: int
    completion_tokens: int

def _arity_bounds(sc: ir.IRScopeUnit, is_method: bool) -> tuple[int, int, bool]:
    sig = sc.param_sig
    if sig is None:
        return 0, 999, True
    pos_params = (*sig.posonly_params, *sig.pos_or_kw_params)
    defaulted = {p for p, _ in sig.default_init_vars}
    pos_defaults = sum(p in defaulted for p in pos_params)
    adj_pos = max(0, len(pos_params) - int(is_method))
    req_pos = max(0, adj_pos - pos_defaults)
    max_pos = 999 if sig.vararg_name is not None else adj_pos
    has_kw = sig.kwarg_name is not None or bool(sig.kwonly_params) or bool(pos_params)
    return req_pos, max_pos, has_kw

def _collect_project_callables(output: SessionOutput) -> tuple[dict[str, list[_CallableSym]], dict[str, _CallableSym]]:
    sym = output.sym_index
    units = {int(sid): sym.get_scope_unit(sid) for sid in sym.scope_ids_in_project()}
    by_short, by_qual = dict[str, list[_CallableSym]](), dict[str, _CallableSym]()
    for sc in units.values():
        p = units.get(int(sc.parent_scope_id)) if sc.parent_scope_id is not None else None
        qual = canonical_call_pair("", sc.qualname)[1]
        short = qual.rsplit(".", 1)[-1]
        if short.startswith("<"):
            continue
        if sc.kind is ir.ScopeKind.FUNCTION:
            is_m = bool(p is not None and p.kind is ir.ScopeKind.CLASS and short != "__staticmethod__")
            mn, mx, hkw = _arity_bounds(sc, is_m)
            cs = _CallableSym(qual, sc.module_qualname, short, is_m, mn, mx, hkw)
            by_short.setdefault(short, []).append(cs)
            by_qual[qual] = cs
        elif sc.kind is ir.ScopeKind.CLASS:
            init_q = f"{qual}.__init__"
            init_sc = next((u for u in units.values() if canonical_call_pair("", u.qualname)[1] == init_q), None)
            mn, mx, hkw = _arity_bounds(init_sc, True) if init_sc is not None else (0, 999, True)
            cs = _CallableSym(qual, sc.module_qualname, short, False, mn, mx, hkw)
            by_short.setdefault(short, []).append(cs)
            by_qual[qual] = cs
    return by_short, by_qual

def _arity_compatible(cs: _CallableSym, stmt: ir.IRCallStmt) -> bool:
    has_star = any(star for _, star in stmt.pos_args) or any(k is None for k, _ in stmt.kw_args)
    if has_star:
        return True
    n_pos = len(stmt.pos_args)
    if not stmt.kw_args:
        return cs.min_pos <= n_pos <= cs.max_pos
    return n_pos <= cs.max_pos and cs.has_var_kw

def _rank_candidates(cands: Sequence[_CallableSym], caller_mod: str, imported_mods: frozenset[str]) -> tuple[_CallableSym, ...]:
    scored = sorted(cands, key=lambda c: (c.module != caller_mod, c.module not in imported_mods, c.qualname))
    return tuple(scored[:_MAX_CANDS_PER_SITE])

def _scope_imports_and_attrs(scope: ir.IRScopeUnit) -> tuple[frozenset[str], dict[str, str]]:
    imp_mods: set[str] = {scope.module_qualname}
    attr_map: dict[str, str] = {}
    for st in scope.stmts:
        if isinstance(st, ir.IRImportStmt) and st.module_qualname:
            imp_mods.update((st.module_qualname, f"src.{st.module_qualname}"))
        elif isinstance(st, ir.IRLoadAttr):
            attr_map[st.target] = st.attr_name
        elif isinstance(st, ir.IRCopyVar) and st.source in attr_map:
            attr_map[st.target] = attr_map[st.source]
    return frozenset(imp_mods), attr_map

def _candidates_for_call(
    scope: ir.IRScopeUnit, stmt: ir.IRCallStmt, attr_map: Mapping[str, str],
    imp_mods: frozenset[str], by_short: Mapping[str, Sequence[_CallableSym]],
) -> tuple[_CallableSym, ...]:
    attr = attr_map.get(stmt.func_var)
    if attr is not None:
        raw = [c for c in by_short.get(attr, ()) if _arity_compatible(c, stmt)]
        return _rank_candidates(raw, scope.module_qualname, imp_mods)
    name = stmt.func_var.rsplit(".", 1)[-1]
    if not name.isidentifier() or name.startswith("$"):
        return ()
    raw = [c for c in by_short.get(name, ()) if not c.is_method and _arity_compatible(c, stmt)]
    return _rank_candidates(raw, scope.module_qualname, imp_mods)

def _read_snippet(file_path: str, line_no: int) -> str:
    path = Path(file_path)
    if not file_path or not path.is_file():
        return ""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    lo, hi = max(0, line_no - 3), min(len(lines), line_no + 2)
    return "\n".join(f"{idx + 1}: {lines[idx]}" for idx in range(lo, hi))[:600]

def _query_infercg_llm(
    caller: str, line_no: int, snippet: str, cand_names: tuple[str, ...],
    client: LLMProviderClient, cache: SQLiteResponseCache, model_id: str,
) -> tuple[tuple[str, ...], LLMResponse, bool]:
    payload = {"caller_scope": caller, "callsite_line": line_no, "snippet": snippet, "candidate_callees": list(cand_names)}
    req = LLMRequest("OpenSeed", _INFERCG_SYSTEM, json.dumps(payload, ensure_ascii=False, separators=(",", ":")), _MAX_OUTPUT_TOKENS, 0.0)
    key = compute_prompt_cache_key(model_id, req)
    cached = cache.get(key)
    if cached is not None:
        return _parse_kept(cached.raw_text, cand_names), cached, True
    resp = client.complete(req)
    cache.put(key, resp)
    stored = cache.get(key) or resp
    return _parse_kept(stored.raw_text, cand_names), stored, False

def _parse_kept(raw_text: str, allowed: tuple[str, ...]) -> tuple[str, ...]:
    allowed_set = frozenset(allowed)
    try:
        obj = json.loads(raw_text) if raw_text.strip().startswith("{") else {}
    except ValueError:
        obj = {}
    cands = obj.get("candidates") if isinstance(obj, dict) else None
    if not isinstance(cands, list):
        return ()
    return tuple(c.replace(":", ".") for c in cands if isinstance(c, str) and c.replace(":", ".") in allowed_set)

def _prioritize_ambiguous(
    sites: Sequence[tuple[str, str, str, int, tuple[_CallableSym, ...]]]
) -> list[tuple[str, str, str, int, tuple[_CallableSym, ...]]]:
    return sorted(sites, key=lambda row: ("tests" in row[1].split("."), -len(row[4]), row[1], row[3]))

def run_infercg_on_project(
    output: SessionOutput, client: LLMProviderClient, cache_path: str, model_id: str = "gemini-3.8-flash",
    truth_edges: frozenset[tuple[str, str]] = frozenset(), *, max_llm_sites: int = 45,
) -> InferCGRunResult:
    """Execute InferCG permissive AST candidate generation + online LLM pruning with SQLite caching."""
    by_short, _ = _collect_project_callables(output)
    ast_edges, pruned_edges = set[NormalizedCallEdge](), set[NormalizedCallEdge]()
    ambiguous: list[tuple[str, str, str, int, tuple[_CallableSym, ...]]] = []
    for sid in output.sym_index.scope_ids_in_project():
        sc = output.sym_index.get_scope_unit(sid)
        cmod, caller = sc.module_qualname, canonical_call_pair(sc.qualname, "")[0]
        imp_mods, attr_map = _scope_imports_and_attrs(sc)
        for st in sc.stmts:
            if not isinstance(st, ir.IRCallStmt):
                continue
            cands, ln = _candidates_for_call(sc, st, attr_map, imp_mods, by_short), int(st.span.start_line)
            for c in cands:
                ast_edges.add(RawCallEdgeDTO(cmod, caller, ln, c.qualname, "HeuristicSeed"))
            if len(cands) == 1:
                pruned_edges.add(RawCallEdgeDTO(cmod, caller, ln, cands[0].qualname, "HeuristicSeed"))
            elif len(cands) >= 2:
                ambiguous.append((cmod, caller, sc.file_path, ln, cands))
    ordered = _prioritize_ambiguous(ambiguous)
    resps: list[LLMResponse] = []
    live_calls = hits = 0
    cache = SQLiteResponseCache(cache_path)
    try:
        for idx, (cmod, caller, fpath, ln, cands) in enumerate(ordered):
            cnames = tuple(c.qualname for c in cands)
            if idx < max_llm_sites:
                kept, resp, was_hit = _query_infercg_llm(caller, ln, _read_snippet(fpath, ln), cnames, client, cache, model_id)
                resps.append(resp)
                hits, live_calls = hits + int(was_hit), live_calls + int(not was_hit)
            else:
                kept = cnames[:1]
            for kq in kept:
                pruned_edges.add(RawCallEdgeDTO(cmod, caller, ln, kq, "HeuristicSeed"))
    finally:
        cache.close()
    return _summarize_infercg(frozenset(ast_edges), frozenset(pruned_edges), truth_edges, len(ambiguous), min(len(ordered), max_llm_sites), live_calls, hits, resps)

def _summarize_infercg(
    ast_edges: frozenset[NormalizedCallEdge], pruned_edges: frozenset[NormalizedCallEdge],
    truth_edges: frozenset[tuple[str, str]], ambig_total: int, queried: int,
    live_calls: int, hits: int, resps: Sequence[LLMResponse],
) -> InferCGRunResult:
    norm_truth = {canonical_call_pair(a, b) for a, b in truth_edges}
    ast_pairs = {canonical_call_pair(e.caller_scope, e.callee_qualname) for e in ast_edges}
    pruned_pairs = {canonical_call_pair(e.caller_scope, e.callee_qualname) for e in pruned_edges}
    real_ok = (not resps) or all(r.from_real_api for r in resps)
    return InferCGRunResult(
        ast_edges, pruned_edges,
        compute_cg_observed_recall(ast_edges, truth_edges), compute_cg_observed_recall(pruned_edges, truth_edges),
        len(norm_truth - ast_pairs), len((norm_truth & ast_pairs) - pruned_pairs),
        ambig_total, queried, live_calls, hits, real_ok,
        sum(r.cold_latency_ms for r in resps) / 1000.0,
        sum(r.prompt_tokens for r in resps), sum(r.completion_tokens for r in resps),
    )
