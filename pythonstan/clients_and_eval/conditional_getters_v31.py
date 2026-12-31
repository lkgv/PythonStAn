"""Conditional read-only projections for an externally supplied self receiver.

No dispatch is inserted into the solver. The property's registration and direct
attribute read are evidence for an alternative, never a proof of runtime identity.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from pythonstan.clients_and_eval.call_graph_client import (
    CallGraphClient,
    NormalizedCallEdge,
    _Calls,
    canonical_call_pair,
)
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.bound_v31 import _first, _plain
from pythonstan.tcb_core.orchestrator import SessionOutput


@dataclass(frozen=True, slots=True)
class Alternative:
    caller: str
    callee: str
    owner: str
    declaring: str
    line: int
    stmt: int
    member: str
    public: bool
    provenance: Literal["HeuristicSeed"] = "HeuristicSeed"


def exposed(label: str) -> bool:
    return not label.startswith("_") or (label.startswith("__") and label.endswith("__"))


def ordinary(calls: _Calls, scope: ir.IRScopeUnit, labels: Counter[str]) -> ir.IRScopeUnit | None:
    if scope.kind is not ir.ScopeKind.FUNCTION or scope.parent_scope_id is None:
        return None
    owner = calls.by_id.get(scope.parent_scope_id)
    if owner is None or not _plain(owner, scope, scope.qualname.rsplit(".", 1)[-1]):
        return None
    if labels[owner.qualname] != 1 or labels[scope.qualname] != 1:
        return None
    if _first(scope) != "self" or "self" in (scope.global_vars | scope.cell_vars | scope.free_vars):
        return None
    if any("self" in ir.stmt_write_vars(s) for s in scope.stmts):
        return None
    if not calls.is_open(scope, "self"):
        return None
    return owner


def choose(calls: _Calls, owner: str, label: str, labels: Counter[str]) -> tuple[str, str] | None:
    chain = tuple(calls.lineage(owner))
    declarations = [name for name in chain if (name, label) in calls.properties]
    if len(declarations) != 1:
        return None
    parent = declarations[0]
    for k in chain:
        unit = calls.names.get(k)
        if not unit or labels[k] != 1:
            return None
        if k != parent and any(label in ir.stmt_write_vars(r) for r in unit.stmts):
            return None
    return parent, calls.properties[parent, label]


def collect(
    calls: _Calls, scope: ir.IRScopeUnit, owner: ir.IRScopeUnit, labels: Counter[str]
) -> list[Alternative]:
    rows = []
    for st in scope.stmts:
        if not isinstance(st, ir.IRLoadAttr) or st.base_var != "self":
            continue
        pair = choose(calls, owner.qualname, st.attr_name, labels)
        if not pair:
            continue
        declaring, target = pair
        caller, callee = canonical_call_pair(scope.qualname, target)
        if caller == callee or not st.attr_name.isidentifier():
            continue
        names = (owner.qualname.rsplit(".", 1)[-1], caller.rsplit(".", 1)[-1], st.attr_name)
        rows.append(
            Alternative(
                caller,
                callee,
                owner.qualname,
                declaring,
                st.span.start_line,
                int(st.stmt_id),
                st.attr_name,
                all(map(exposed, names)),
            )
        )
    return rows


def propose(output: SessionOutput) -> tuple[Alternative, ...]:
    publication = output.pt_solver.settled_publication()
    if publication is None:
        raise ValueError("Expected a settled solver publication")
    calls = _Calls(output, allow_lexical_heuristics=False)
    labels = Counter(s.qualname for s in calls.scopes)
    result = []
    for scope in calls.scopes:
        owner = ordinary(calls, scope, labels)
        if owner is not None:
            result.extend(collect(calls, scope, owner, labels))
    if output.pt_solver.settled_publication() is not publication:
        raise ValueError("Publication changed during the conditional projection")
    return tuple(sorted(result, key=lambda x: x.stmt))


@dataclass(frozen=True, slots=True)
class GetterView:
    """An immutable comparison. The solver sees none of the additional edges."""

    original: frozenset[NormalizedCallEdge]
    added: frozenset[NormalizedCallEdge]
    reads: tuple[Alternative, ...]

    @property
    def edges(self) -> frozenset[NormalizedCallEdge]:
        return self.original | self.added


def _assemble(
    prior: frozenset[NormalizedCallEdge],
    reads: tuple[Alternative, ...],
    modules: Mapping[str, str],
) -> GetterView:
    known = {
        (*canonical_call_pair(e.caller_scope, e.callee_qualname), e.callsite_line) for e in prior
    }
    added = set()
    for read in reads:
        if read.provenance != "HeuristicSeed":
            raise ValueError("Conditional access cannot certify a call")
        key = (*canonical_call_pair(read.caller, read.callee), read.line)
        if key in known:
            continue
        added.add(
            NormalizedCallEdge(
                modules[read.caller], read.caller, read.line, read.callee, "HeuristicSeed"
            )
        )
    return GetterView(prior, frozenset(added), reads)


def conditional_getters(output: SessionOutput, *, public_only: bool = False) -> GetterView:
    """Show possible getter calls on open self receivers supplied by external users.

    This opt-in client retains every normal projection, including existing
    exact calls. An extra edge records a source-level possibility and cannot
    support an unreachability conclusion or a claim about a closed receiver.
    Setting public_only limits the view to names exposed by Python convention.
    """

    def examine(current: SessionOutput) -> GetterView:
        revision = current.pt_solver.settled_publication()
        if revision is None:
            raise ValueError("An active, settled solve is required")
        prior = CallGraphClient().extract_call_graph(current)
        reads = tuple(r for r in propose(current) if r.public or not public_only)
        symbols = current.sym_index
        scopes = (symbols.get_scope_unit(i) for i in symbols.scope_ids_in_project())
        modules = {canonical_call_pair(s.qualname, "")[0]: s.module_qualname for s in scopes}
        result = _assemble(prior, reads, modules)
        if current.pt_solver.settled_publication() is not revision:
            raise ValueError("A concurrent revision invalidated the graph view")
        return result

    return output.read_current(examine)
