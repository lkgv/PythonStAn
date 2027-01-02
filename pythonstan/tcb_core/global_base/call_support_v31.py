"""Compute statement-local call support from a single live solver revision.

An activation may need a weak frame even where another frame has the
same exact edge. Keep both derivations for propagation and invalidation.
Only the settled public view may discard duplicate support.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.global_base.builtin_protocols_v31 import PROTOCOLS
from pythonstan.tcb_core.lattice.intern_table import make_call_target_slot_desc
from pythonstan.tcb_core.protocols import RawCallEdgeDTO

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver

_SiteEdges = dict[StmtId, set[RawCallEdgeDTO]]
_Row = tuple[StmtId, RawCallEdgeDTO]


def closed_target(s: IncrementalPointsToSolver, site: StmtId) -> bool:
    """A closed anchor requires both successful invocation and a populated operand."""
    if s.settled_publication() is None:
        return False
    owner = s._statement_scopes.get(site)
    if owner is None:
        return False
    evidence = s._call_evidence.get((owner, site))
    if evidence is None or not evidence.callee_closed or evidence.binding_errors:
        return False
    slot = s._intern._slot_map.get(make_call_target_slot_desc(site))
    if slot is None:
        return False
    anchor = s.get_slot_val(slot)
    return bool(anchor.v_exact) and anchor.is_closed_exact()


def duplicate_support(s: IncrementalPointsToSolver) -> frozenset[_Row]:
    """Only identical ordinary invocations may shadow their weak derivation."""
    duplicates: set[_Row] = set()
    for site, group in s._calls_by_stmt.items():
        if len(group) < 2:
            continue
        matches = [
            e
            for e in group
            if e.provenance == "HeuristicSeed" and replace(e, provenance="Exact") in group
        ]
        if matches and closed_target(s, site):
            duplicates.update((site, edge) for edge in matches)
    return frozenset(duplicates)


def _groups(s: IncrementalPointsToSolver, *, raw: bool, primary: bool) -> _SiteEdges:
    """Compare support within a single role and copy any groups we modify."""
    indexed: _SiteEdges = s._calls_by_stmt
    conditional = s._settled_property_calls()
    duplicates = frozenset() if raw else duplicate_support(s)
    effects = frozenset(nested_effects(s)) if primary else frozenset()
    if duplicates or conditional:
        indexed = indexed.copy()
        for site, edge in duplicates:
            indexed[site] = indexed[site] - {edge}
        for site, edges in conditional.items():
            # A direct call or independent descriptor may share a projection
            # with a nested effect. Preserve those independent derivations.
            ordinary = s._property_calls.get(site, set())
            indexed[site] = indexed.get(site, set()) | {
                e for e in edges if (site, e) not in effects or e in ordinary
            }
    return indexed


def aggregate(s: IncrementalPointsToSolver) -> tuple[RawCallEdgeDTO, ...]:
    """Fold only after same-statement dominance, independent of the statement API."""
    groups = _groups(s, raw=False, primary=False)
    return tuple(sorted({edge for group in groups.values() for edge in group}, key=repr))


def by_statement(
    s: IncrementalPointsToSolver, *, raw: bool = False, primary: bool = False
) -> tuple[_Row, ...]:
    """Return deterministic pairs for every visible statement."""
    indexed = _groups(s, raw=raw, primary=primary)
    return tuple(
        (site, edge) for site in sorted(indexed) for edge in sorted(indexed[site], key=repr)
    )


def _builtin(operation: str, outer: str) -> bool:
    if not outer.startswith("builtins."):
        return False
    name = outer.removeprefix("builtins.")
    if name in ("getattr", "hasattr"):
        return operation in {
            "producer_implicit_" + name + "_property",
            "producer_implicit_" + name + "_fallback",
        }
    return any(
        operation == "producer_implicit_builtin_" + method.strip("_")
        for method in PROTOCOLS.get(name, ())
    )


def _inside(s, site, edge, operation):
    native = s._calls_by_stmt.get(site, ())
    targets = {e.callee_qualname for e in native}
    return (
        len(targets) == 1
        and edge.callee_qualname not in targets
        and any(
            e.provenance == "Exact"
            and _builtin(operation, e.callee_qualname)
            and (e.caller_module, e.caller_scope, e.callsite_line)
            == (edge.caller_module, edge.caller_scope, edge.callsite_line)
            for e in native
        )
    )


def nested_effects(s: IncrementalPointsToSolver) -> tuple[_Row, ...]:
    """Identify independently validated dispatch *inside* a known builtin.

    A nomination or a bare operation label cannot separate an effect from
    the primary candidate set. Require a current witness, the closed
    operand and the sole native exact outer builtin on this statement.
    """
    current = s.contracts.current_calls(s)
    if current is None or current.revision is not s.settled_publication():
        return ()
    effects: set[_Row] = set()
    ordinary: set[_Row] = set()
    for event, row in zip(current.proof, current.edges, strict=True):
        site, edge = row
        if event.operation == "reflected_property":
            effects.add(row)
            continue
        if (
            event.operation.startswith("producer_implicit_")
            and closed_target(s, site)
            and _inside(s, site, edge, event.operation)
        ):
            effects.add(row)
            continue
        ordinary.add(row)
    return tuple(sorted(effects - ordinary, key=repr))
