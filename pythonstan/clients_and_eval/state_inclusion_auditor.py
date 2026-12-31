"""Audit concrete-in-abstract state inclusion, Stage-2 hotspot narrowing, and 2A/2B/2C gate funnels."""

from __future__ import annotations

import builtins
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

from pythonstan.clients_and_eval.call_graph_client import NormalizedCallEdge, canonical_call_pair
from pythonstan.clients_and_eval.dypybench_runner import fold_constructor_companions
from pythonstan.clients_and_eval.runtime_identity import RuntimeIdentity
from pythonstan.clients_and_eval.type_inference_client import NormalizedTypeRecord, canonical_runtime_type_name
from pythonstan.graph.cfg_model import ControlFlowGraph, EdgeChannel
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.orchestrator import SessionOutput

_Coord = tuple[str, str, str]
_TRIVIAL: Final = frozenset(("", "Any", "typing.Any", "typing_extensions.Any", "Unknown", "nothing", "object", "builtins.object", "Top"))
_ITERATORS: Final = frozenset((
    "builtins.generator", "builtins.async_generator", "collections.abc.Iterator", "builtins.list_iterator",
    "builtins.list_reverseiterator", "builtins.tuple_iterator", "builtins.set_iterator", "builtins.str_iterator",
    "builtins.bytes_iterator", "builtins.bytearray_iterator", "builtins.dict_keyiterator", "builtins.dict_valueiterator",
    "builtins.dict_itemiterator", "builtins.range_iterator", "builtins.longrange_iterator", "builtins.enumerate",
    "builtins.zip", "builtins.map", "builtins.filter", "builtins.reversed",
))
_VIEWS: Final = frozenset(("builtins.dict_keys", "builtins.dict_values", "builtins.dict_items", "collections.abc.MappingView"))
_ITERABLES: Final = _ITERATORS | _VIEWS | frozenset((
    "builtins.list", "builtins.tuple", "builtins.set", "builtins.frozenset", "builtins.dict", "builtins.str",
    "builtins.bytes", "builtins.bytearray", "builtins.memoryview", "builtins.range", "collections.abc.Iterable",
    "collections.deque", "collections.OrderedDict", "collections.defaultdict", "collections.Counter",
))
_CALLABLES: Final = frozenset((
    "typing.Callable", "builtins.function", "builtins.method", "builtins.builtin_function_or_method",
    "builtins.type", "functools.partial", "operator.methodcaller", "operator.attrgetter", "operator.itemgetter",
))
_ABSTRACT_SUPERS: Final = MappingProxyType({
    "builtins.int": frozenset(("builtins.int", "builtins.bool")),
    "builtins.float": frozenset(("builtins.float", "builtins.int", "builtins.bool")),
    "builtins.bytes": frozenset(("builtins.bytes", "builtins.bytearray", "builtins.memoryview")),
    "builtins.dict": frozenset(("builtins.dict", "collections.OrderedDict", "collections.defaultdict", "collections.Counter", "builtins.mappingproxy")),
    "collections.abc.MappingView": _VIEWS, "collections.abc.Iterator": _ITERATORS,
    "collections.abc.Iterable": _ITERABLES, "typing.Callable": _CALLABLES,
    "typing.AnyStr": frozenset(("builtins.str", "builtins.bytes")),
})

@dataclass(frozen=True, slots=True)
class StateInclusionReport:
    """Concrete-in-abstract soundness audit across covered and certified-closed sites."""
    source_label: str; total_sites: int; covered_sites: int
    certified_closed_sites: int; certified_closed_violations: int
    covered_inclusion_hits: int; covered_inclusion_rate: float; sound_or_open_rate: float
    normal_exit_checked_funcs: int; normal_exit_dead_violations: int
    mean_type_width: float; violation_samples: tuple[str, ...]

@dataclass(frozen=True, slots=True)
class HotspotNarrowingReport:
    """Callsite narrowing comparison on Stage-2 refined or polymorphic hotspot callsites."""
    hotspot_site_count: int; base_monomorphic_rate: float; refined_monomorphic_rate: float
    base_mean_fanout: float; refined_mean_fanout: float; eliminated_spurious_edges: int
    base_hotspot_truth_hits: int; refined_hotspot_truth_hits: int; lost_truth_edges: int

@dataclass(frozen=True, slots=True)
class TwoLevelGateFunnel:
    """Stage-2A/2B/2C gate acceptance and rejection funnel counters (DIAG-03)."""
    s2a_raw_proposals: int; s2a_level1_symbol_rejected: int; s2a_level1_open_admitted: int
    s2a_level2_filtered_unused: int; s2a_level2_materialized_edges: int
    s2b_preflight_filtered: int; s2b_checked_loops: int; s2b_initiation_rejected: int
    s2b_consecution_rejected: int; s2b_safety_or_other_rejected: int; s2b_certified_loops: int
    s2c_partitions_applied: int; s2c_no_gain_merged: int; s2c_net_effective_partitions: int

def _base_head(name: str) -> str:
    return canonical_runtime_type_name(name.strip()).partition("[")[0].removeprefix("src.")

def _clean_types(labels: Iterable[str]) -> tuple[str, ...]:
    out = {_base_head(s) for s in labels if s.strip() and s.strip() not in _TRIVIAL}
    return tuple(sorted(t for t in out if t and t not in _TRIVIAL))

def _scan_scope_bases(output: SessionOutput, sc: ir.IRScopeUnit, parents: dict[str, list[str]], by_short: dict[str, list[str]]) -> None:
    aliases: dict[str, str] = {}
    for st in sc.stmts:
        if isinstance(st, ir.IRImportStmt) and st.target_var:
            sym = f"{st.module_qualname}.{st.imported_symbol}".strip(".") if st.imported_symbol else st.module_qualname
            aliases[st.target_var] = sym.removeprefix("src.")
        elif isinstance(st, ir.IRCopyVar):
            aliases[st.target] = aliases.get(st.source, st.source)
        elif isinstance(st, ir.IRLoadAttr):
            aliases[st.target] = f"{aliases.get(st.base_var, st.base_var)}.{st.attr_name}".removeprefix("src.")
        elif isinstance(st, ir.IRClassDef):
            cq = output.sym_index.get_scope_unit(st.child_scope_id).qualname.replace(":", ".").removeprefix("src.")
            parents[cq] = [aliases.get(b, b).replace(":", ".").removeprefix("src.") for b in st.base_vars]
            by_short.setdefault(cq.rsplit(".", 1)[-1], []).append(cq)

def build_project_mro_map(output: SessionOutput | None) -> dict[str, frozenset[str]]:
    """Extract reflexive-transitive base class closure across cross-module imports and re-exports."""
    if output is None: return {}
    parents, by_short = dict[str, list[str]](), dict[str, list[str]]()
    for sid in output.sym_index.scope_ids_in_project():
        _scan_scope_bases(output, output.sym_index.get_scope_unit(sid), parents, by_short)
    mro: dict[str, frozenset[str]] = {}
    for cls in parents:
        seen, stack = {cls}, list(parents[cls])
        while stack:
            cur = stack.pop()
            sh = cur.rsplit(".", 1)[-1]
            cands = (cur, f"{cls.rpartition('.')[0]}.{cur}", *(by_short[sh] if len(by_short.get(sh, ())) == 1 else ()))
            for cand in cands:
                if cand in parents and cand not in seen:
                    seen.add(cand); stack.extend(parents[cand])
        mro[cls] = frozenset(seen)
    return mro

def _builtin_issubclass(c_base: str, a_base: str) -> bool:
    if not (c_base.startswith("builtins.") and a_base.startswith("builtins.")): return False
    cb, ab = getattr(builtins, c_base.removeprefix("builtins."), None), getattr(builtins, a_base.removeprefix("builtins."), None)
    return isinstance(cb, type) and isinstance(ab, type) and issubclass(cb, ab)

def issubtype_or_concretizes(
    concrete_t: str, abstract_t: str, mro_map: Mapping[str, frozenset[str]] = MappingProxyType({}), *, bidirectional_declared: bool = False,
) -> bool:
    """Return True iff `concrete_t` is an instance/subtype of `abstract_t` (or vice versa for PEP-484)."""
    cb, ab = _base_head(concrete_t), _base_head(abstract_t)
    direct = (
        cb == ab or ab in _TRIVIAL or cb in _ABSTRACT_SUPERS.get(ab, frozenset())
        or ab in mro_map.get(cb, frozenset()) or _builtin_issubclass(cb, ab)
    )
    return direct if (direct or not bidirectional_declared) else issubtype_or_concretizes(abstract_t, concrete_t, mro_map, bidirectional_declared=False)

def _index_records(records: Sequence[NormalizedTypeRecord]) -> dict[_Coord, tuple[tuple[str, ...], bool]]:
    types_by, open_by = dict[_Coord, set[str]](), dict[_Coord, bool]()
    for rec in records:
        cleaned = _clean_types(rec.inferred_types)
        coords = [(rec.module, rec.lexical_scope, rec.var_location)]
        if rec.var_location.startswith(("self.", "cls.")) and "." in rec.lexical_scope:
            coords.append((rec.module, rec.lexical_scope.rpartition(".")[0], rec.var_location.partition(".")[2]))
        for key in coords:
            types_by.setdefault(key, set()).update(cleaned)
            open_by[key] = open_by.get(key, False) or rec.has_open_boundary
    return {k: (tuple(sorted(v)), open_by.get(k, True)) for k, v in types_by.items()}

def _cfg_reaches_normal_exit(graph: ControlFlowGraph) -> bool:
    queue, seen = [graph.entry_block], {graph.entry_block}
    while queue:
        if (bid := queue.pop()) == graph.normal_exit_block: return True
        for ch in EdgeChannel:
            for edge in graph.succs(bid, ch):
                if edge.dst not in seen: seen.add(edge.dst); queue.append(edge.dst)
    return False

def _audit_normal_exits(output: SessionOutput | None, truth: Mapping[_Coord, frozenset[str]], indexed: Mapping[_Coord, tuple[tuple[str, ...], bool]], skip: bool = False) -> tuple[int, int]:
    if skip or output is None: return 0, 0
    scopes = {
        (sc.module_qualname, sc.qualname.removeprefix(f"{sc.module_qualname}.")): sc
        for sid in output.sym_index.scope_ids_in_project() if (sc := output.sym_index.get_scope_unit(sid)).kind is ir.ScopeKind.FUNCTION
    }
    checked = dead = 0
    for (mod, lex, var), raw_t in truth.items():
        if var == "<return>" and raw_t and (sc := scopes.get((mod, lex))) is not None:
            checked += 1
            pred, is_open = indexed.get((mod, lex, "<return>"), ((), True))
            if not _cfg_reaches_normal_exit(output.sym_index.get_cfg(sc.scope_id)) or (not pred and not is_open): dead += 1
    return checked, dead

IdentityIndex = Mapping[tuple[_Coord, str], frozenset[RuntimeIdentity]]


def _full_predictions(records: Sequence[NormalizedTypeRecord]) -> dict[_Coord, set[str]]:
    """Preserve the argument in type[T] until the live identity check."""
    result: dict[_Coord, set[str]] = {}
    for r in records:
        key = r.module, r.lexical_scope, r.var_location
        result.setdefault(key, set()).update(r.inferred_types)
    return result


def witnessed_inclusion(
    observed: str, predicted: Iterable[str], mro_map: Mapping[str, frozenset[str]],
    events: frozenset[RuntimeIdentity] = frozenset(), *, declared: bool = False,
) -> bool:
    """Require coverage of all live witnesses, even if two share a label."""
    types = tuple(predicted)
    direct = any(issubtype_or_concretizes(
        observed, p, mro_map, bidirectional_declared=declared
    ) for p in types if _base_head(p) != "builtins.type" or not events)
    if not events or direct:
        return direct
    return all(
        any(e.match_class(p) for p in types) if e.is_class else (
            bool(e.file_label) and any(_base_head(p) == _base_head(e.file_label) for p in types)
        ) for e in events
    )


def audit_state_inclusion(
    records: Sequence[NormalizedTypeRecord], truth: Mapping[_Coord, frozenset[str]],
    *, source_label: str = "tdyn", output: SessionOutput | None = None, declared_pep484: bool = False,
    identities: IdentityIndex = MappingProxyType({}),
) -> StateInclusionReport:
    """Verify concrete-in-abstract state inclusion T_dyn <= gamma(v_hat) or b_open."""
    mro_map, indexed = build_project_mro_map(output), _index_records(records)
    full = _full_predictions(records) if identities else {}
    cov = closed = closed_viol = cov_hits = width_sum = 0
    samples: list[str] = []
    for coord, raw_truth in sorted(truth.items()):
        t_clean, (pred, is_open) = _clean_types(raw_truth), indexed.get(coord, ((), True))
        if not (t_clean and pred): continue
        cov, width_sum = cov + 1, width_sum + len(pred)
        ok = all(witnessed_inclusion(
            t, full.get(coord, pred), mro_map, identities.get((coord, t), frozenset()),
            declared=declared_pep484,
        ) for t in t_clean)
        cov_hits += int(ok)
        if not is_open:
            closed += 1
            if not ok:
                closed_viol += 1
                if len(samples) < 5: samples.append(f"{coord}: truth={t_clean} vs closed_pred={pred}")
    n_sites = len(truth)
    checked_exits, dead_exits = _audit_normal_exits(output, truth, indexed, declared_pep484)
    return StateInclusionReport(
        source_label, n_sites, cov, closed, closed_viol, cov_hits, (cov_hits / cov if cov else 1.0),
        ((n_sites - closed_viol) / n_sites if n_sites else 1.0), checked_exits, dead_exits, (width_sum / cov if cov else 0.0), tuple(samples),
    )

def _group_callsites(edges: Iterable[NormalizedCallEdge]) -> dict[tuple[str, int], tuple[str, ...]]:
    raw: dict[tuple[str, int], list[str]] = {}
    for e in edges:
        caller, callee = canonical_call_pair(e.caller_scope, e.callee_qualname)
        raw.setdefault((caller, e.callsite_line), []).append(callee)
    return {k: fold_constructor_companions(v) for k, v in raw.items() if v}

def _select_hotspot_sites(
    b_sites: Mapping[tuple[str, int], tuple[str, ...]], r_sites: Mapping[tuple[str, int], tuple[str, ...]], hotspot_scopes: frozenset[str],
) -> list[tuple[str, int]]:
    common = [s for s in b_sites if s in r_sites]
    return [s for s in common if len(b_sites[s]) > 1 or len(r_sites[s]) != len(b_sites[s]) or s[0] in hotspot_scopes] or common

def evaluate_hotspot_narrowing(
    base_edges: Iterable[NormalizedCallEdge], refined_edges: Iterable[NormalizedCallEdge],
    dyn_truth_edges: frozenset[tuple[str, str]] = frozenset(), hotspot_scopes: frozenset[str] = frozenset(),
) -> HotspotNarrowingReport:
    """Measure monomorphic collapse, fanout drop, and dynamic truth preservation on hotspot sites."""
    b_sites, r_sites = _group_callsites(base_edges), _group_callsites(refined_edges)
    hot = _select_hotspot_sites(b_sites, r_sites, hotspot_scopes)
    if not hot: return HotspotNarrowingReport(0, 0.0, 0.0, 0.0, 0.0, 0, 0, 0, 0)
    truth, n = {canonical_call_pair(a, b) for a, b in dyn_truth_edges}, len(hot)
    elim = sum(max(0, len(b_sites[s]) - len(r_sites[s])) for s in hot)
    b_pairs = {(s[0], t) for s in hot for t in b_sites[s]} & truth
    r_pairs = {(s[0], t) for s in hot for t in r_sites[s]} & truth
    return HotspotNarrowingReport(
        n, sum(len(b_sites[s]) == 1 for s in hot) / n, sum(len(r_sites[s]) == 1 for s in hot) / n,
        sum(len(b_sites[s]) for s in hot) / n, sum(len(r_sites[s]) for s in hot) / n,
        elim, len(b_pairs), len(r_pairs), len(b_pairs - r_pairs),
    )

def _count_json_candidates(texts: Sequence[str]) -> int:
    total = 0
    for txt in texts:
        try: obj = json.loads(txt) if txt.strip().startswith("{") else None
        except ValueError: obj = None
        total += len(cands) if isinstance(obj, dict) and isinstance((cands := obj.get("candidates")), list) else 0
    return total

def extract_two_level_gate_funnel(
    activation: Mapping[str, int], edges: Iterable[NormalizedCallEdge],
    cert_diag: Mapping[str, object] | None = None, raw_openseed_texts: Sequence[str] = (),
) -> TwoLevelGateFunnel:
    """Reconcile Stage-2A two-level gate, Stage-2B Hoare-Tarski, and Stage-2C Galois funnel counts."""
    adm_2a = int(activation.get("open_seed_accepted", 0))
    raw_2a = max(_count_json_candidates(raw_openseed_texts), adm_2a)
    mat_2a = len({canonical_call_pair(e.caller_scope, e.callee_qualname) for e in edges if e.provenance == "HeuristicSeed"})
    cd = cert_diag or {}
    rmap = rej if isinstance(rej := cd.get("first_rejection_counts"), Mapping) else {}
    init_r = sum(int(v) for k, v in rmap.items() if "INIT" in str(k).upper())
    cons_r = sum(int(v) for k, v in rmap.items() if "CONSEC" in str(k).upper())
    chk_2b, acc_2b = int(activation.get("inductive_gate_checked", 0)), int(activation.get("inductive_gate_accepted", 0))
    p_2c, m_2c = int(activation.get("galois_partitions_applied", 0)), int(activation.get("sound_gate_merges", 0))
    return TwoLevelGateFunnel(
        raw_2a, raw_2a - adm_2a, adm_2a, max(0, adm_2a - mat_2a), mat_2a,
        int(cd.get("preflight_filtered", 0)), chk_2b, init_r, cons_r, max(0, chk_2b - acc_2b - init_r - cons_r), acc_2b,
        p_2c, m_2c, max(0, p_2c - m_2c),
    )
