"""R10 safety refinement. Incomplete negative evidence permits only a downgrade to unknown."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING

from pythonstan.clients_and_eval import computed_read_v31, function_reads_v31
from pythonstan.clients_and_eval.call_graph_client import canonical_call_pair

if TYPE_CHECKING:
    from pythonstan.clients_and_eval.three_valued_reachability_client import _ProjectFacts
    from pythonstan.tcb_core.orchestrator import SessionOutput

_RECEIVER_METHOD = "alternative receiver has a referenced method"

# Python can enter these through a protocol even when the IR has no call with that spelling.
PROTOCOLS = frozenset(
    [
        "__str__",
        "__bytes__",
        "__format__",
        "__repr__",
        "__len__",
        "__length_hint__",
        "__reversed__",
        "__contains__",
        "__iter__",
        "__next__",
        "__getstate__",
        "__setstate__",
        "__reduce__",
        "__reduce_ex__",
        "__getnewargs__",
        "__getnewargs_ex__",
        "__copy__",
        "__deepcopy__",
        "__iadd__",
        "__isub__",
        "__imul__",
        "__imatmul__",
        "__itruediv__",
        "__ifloordiv__",
        "__imod__",
        "__ipow__",
        "__ilshift__",
        "__irshift__",
        "__iand__",
        "__ixor__",
        "__ior__",
        "__index__",
        "__float__",
        "__int__",
        "__round__",
        "__complex__",
        "__hash__",
        "__lt__",
        "__le__",
        "__ne__",
        "__gt__",
        "__ge__",
        "__del__",
        "__instancecheck__",
        "__subclasscheck__",
        "__class_getitem__",
        "__await__",
        "__missing__",
        "__fspath__",
    ]
)


def initial_hazards(units, owners, universe):
    """Use all statically loaded code. Unresolved names can also escape from nested scopes."""
    reads, selected, referenced = function_reads_v31.hazards(tuple(units))
    hazards = {}
    for q in sorted(universe):
        name = q.rsplit(".", 1)[-1]
        cls = owners.get(q)
        if cls and name in PROTOCOLS:
            hazards[q] = "implicit Python protocol"
        elif not cls and q in reads:
            hazards[q] = "function value read"
        elif cls and name in selected and cls.rsplit(".", 1)[-1] in referenced:
            hazards[q] = _RECEIVER_METHOD
    return hazards


def withdraw(
    universe: Iterable[str],
    hazards: Mapping[str, str],
    epairs: Iterable[tuple[str, str]],
    structural: Iterable[tuple[str, str]],
    companions: Mapping[str, Iterable[str]],
) -> dict[str, str]:
    """Close over all consequences including intermediates outside the scored universe."""
    outgoing: dict[str, set[str]] = defaultdict(set)
    for group in (epairs, structural):
        for u, v in group:
            outgoing[u].add(v)
    for cls, methods in companions.items():
        outgoing[cls].update(methods)
    why = dict(hazards)
    todo = deque(sorted(why))
    while todo:
        src = todo.popleft()
        for dst in sorted(outgoing.get(src, ())):
            if dst not in why:
                why[dst] = "possible predecessor " + src
                todo.append(dst)
    return {q: why[q] for q in sorted(universe) if q in why}


def external_callers(output) -> frozenset[str]:
    """No synthetic entry is published for a possibly callable library member."""
    scopes = getattr(getattr(output, "pt_solver", None), "open_library_scopes", ())
    return frozenset(
        canonical_call_pair("", output.sym_index.get_scope_unit(uid).qualname)[1] for uid in scopes
    )


def uncertain_targets(output, facts, epairs, negative):
    if not negative:
        return {}
    sym = output.sym_index
    units = tuple(sym.get_scope_unit(sid) for sid in sym.scope_ids_in_project())
    hazard = initial_hazards(units, facts.func_owner_cls, facts.func_owner_cls)
    return withdraw(negative, hazard, epairs, facts.structural_edges, facts.cls_companions)


def withhold_receiver_methods(
    output: SessionOutput,
    facts: _ProjectFacts,
    epairs: Iterable[tuple[str, str]],
    negative: frozenset[str],
    reasons: dict[str, str],
) -> None:
    """Leave all prior direct, transitive and external withdrawal reasons intact."""
    pending = negative.difference(reasons)
    if not pending:
        return
    sym = output.sym_index
    references = getattr(sym, "receiver_references", ())
    # A referenced method outside the scored universe can still call a pending target.
    hazards = {
        canonical_call_pair("", sym.get_scope_unit(ref.target).qualname)[1]: _RECEIVER_METHOD
        for ref in references
    }
    edges = tuple(epairs)
    reasons.update(withdraw(pending, hazards, edges, facts.structural_edges, facts.cls_companions))
    remaining = pending.difference(reasons)
    if remaining:
        units = (sym.get_scope_unit(sid) for sid in sym.scope_ids_in_project())
        partial = computed_read_v31.hazards(units, facts.func_owner_cls, facts.subclasses)
        reasons.update(
            withdraw(remaining, partial, edges, facts.structural_edges, facts.cls_companions)
        )
