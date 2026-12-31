"""Optional withdrawal of closed-program negatives at a library boundary.

The caller explicitly supplies this extra threat to a negative conclusion. A possible
external use never becomes an observed root or a positive reachability result.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from pythonstan.clients_and_eval.call_graph_client import (
    CallGraphClient,
    NormalizedCallEdge,
    canonical_call_pair,
)
from pythonstan.clients_and_eval.three_valued_reachability_client import (
    ReachabilityVerdict as Verdict,
    classify_three_valued_reachability,
    discover_unified_entry_roots,
)
from pythonstan.graph.cfg_model import ScopeId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.orchestrator import SessionOutput
from pythonstan.tcb_core.protocols import SymbolIndexView


def visible(name: str) -> bool:
    """Public convention for the narrower comparison. Leading underscores are not access control."""
    return not name.startswith("_") or (name.startswith("__") and name.endswith("__"))


def exposure(units: Mapping[ScopeId, ir.IRScopeUnit], scope: ir.IRScopeUnit) -> tuple[str, ...]:
    """Reject nested function-local definitions and uncertain lexical chains."""
    chain = [scope.qualname.rsplit(".", 1)[-1]]
    parent = scope.parent_scope_id
    seen = set()
    while parent is not None and parent in units and parent not in seen:
        seen.add(parent)
        owner = units[parent]
        if owner.kind is ir.ScopeKind.MODULE:
            return tuple(reversed(chain)) if all(n.isidentifier() for n in chain) else ()
        if owner.kind is not ir.ScopeKind.CLASS:
            break
        chain.append(owner.qualname.rsplit(".", 1)[-1])
        parent = owner.parent_scope_id
    return ()


def callable_surfaces(symbols: SymbolIndexView) -> tuple[frozenset[str], frozenset[str]]:
    """Both sets are determined by lexical scope, without reaching a label store."""
    units = {sid: symbols.get_scope_unit(sid) for sid in symbols.scope_ids_in_project()}
    public = set()
    named = set()
    for fn in units.values():
        if fn.kind is not ir.ScopeKind.FUNCTION:
            continue
        names = exposure(units, fn)
        if names:
            q = canonical_call_pair("", fn.qualname)[1]
            named.add(q)
            if all(map(visible, names)):
                public.add(q)
    return frozenset(public), frozenset(named)


def retreat(original: Mapping[str, Verdict], expanded: Mapping[str, Verdict]) -> dict[str, Verdict]:
    """The only admissible change is a negative becoming unknown."""
    if original.keys() != expanded.keys():
        raise ValueError("Mismatched scope universes")
    restricted = {}
    for key, old in original.items():
        discharge = old is Verdict.CERTIFIED_UNREACHABLE and expanded[key] is not old
        restricted[key] = Verdict.OPEN_GUARDED_UNKNOWN if discharge else old
    return restricted


def library_views(
    output: SessionOutput, edges: Iterable[NormalizedCallEdge]
) -> tuple[dict[str, Mapping[str, Verdict]], dict[str, frozenset[str]]]:
    """Three conservative views of one publication with fixed original positive reach."""
    baseline = discover_unified_entry_roots(output)
    public, named = callable_surfaces(output.sym_index)
    inputs = tuple(edges)

    def classify(extra: frozenset[str]) -> Mapping[str, Verdict]:
        return classify_three_valued_reachability(output, inputs, baseline | extra, frozenset())[1]

    normal = classify(frozenset())
    convention = retreat(normal, classify(public))
    # Keep every earlier withdrawal even if a larger root set changes provider behavior.
    inclusive = retreat(convention, classify(named))
    return dict(closed=normal, convention=convention, inclusive=inclusive), dict(
        roots=baseline, public=public, named=named
    )


@dataclass(frozen=True, slots=True)
class LibraryAssessment:
    """Conditional on ordinary entry discovery plus all lexically named callables.

    The only negative conclusions left are those that survive both expansions.
    Verdicts do not cover arbitrary Python reflection, dynamically injected names,
    escaped local functions or unmodeled bytecode. The recorded reason identifies
    the first withdrawal, which can be transitive through the caller graph.
    """

    verdicts: Mapping[str, Verdict]
    withdrawn: Mapping[str, str]
    original_roots: frozenset[str]
    additional_roots: frozenset[str]


def assess_library(output: SessionOutput) -> LibraryAssessment:
    """Assess a settled session without relying on a complete set of test drivers.

    The discovery and call graph come from the same publication. This operation
    consumes no execution labels and cannot add a reachable or unreachable fact.
    """
    publication = output.pt_solver.settled_publication()
    if publication is None:
        raise ValueError("Library analysis requires a settled publication")
    edges = CallGraphClient().extract_call_graph(output, current=True)
    views, sources = library_views(output, edges)
    if output.pt_solver.settled_publication() is not publication:
        raise ValueError("The publication changed during library analysis")
    reasons = {}
    final = views["inclusive"]
    for q, v in views["closed"].items():
        if final[q] is v:
            continue
        if v is not Verdict.CERTIFIED_UNREACHABLE or final[q] is not Verdict.OPEN_GUARDED_UNKNOWN:
            raise ValueError("Only negative withdrawals are permitted")
        reasons[q] = "named" if views["convention"][q] is v else "public"
    return LibraryAssessment(
        MappingProxyType(dict(final)),
        MappingProxyType(reasons),
        sources["roots"],
        sources["named"] - sources["roots"],
    )
