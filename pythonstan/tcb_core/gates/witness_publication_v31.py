"""Register statement-local, non-closing calls before client publication.

The proof relation belongs to a specific immutable solver revision. It is
consumed by the native call APIs. It cannot narrow slots, suppress a port,
turn a putative receiver into a concrete atom, or mark a body unreachable.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from time import process_time_ns

from pythonstan.tcb_core.gates import (
    witness_evidence_v31 as evidence,
    witness_registered_paths_v31 as registry,
)
from pythonstan.tcb_core.gates.proof_index_v31 import ProofIndex
from pythonstan.tcb_core.gates.witness_search_v31 import Question, Search
from pythonstan.tcb_core.gates.witness_world_v31 import World
from pythonstan.tcb_core.options import ContractKind
from pythonstan.tcb_core.protocols import RawCallEdgeDTO


@dataclass(frozen=True, slots=True)
class CallWitnesses:
    revision: object
    source: str
    proof: tuple
    metrics: tuple
    directions: tuple
    edges: tuple
    certificates: tuple = ()
    descriptor_conflicts: frozenset[tuple[int, int, int, str]] = frozenset()
    open_only: frozenset[tuple[int, int]] = frozenset()


def questions(plan):
    kind = {ContractKind.METHOD_EVENT: "method", ContractKind.ACCESS_EVENT: "access"}
    for q in plan.queries:
        if q.kind not in kind:
            continue
        parts = q.subject.split(".")
        if len(parts) != 4 or not all(v.isascii() and v.isdecimal() and len(v) <= 9 for v in parts):
            continue
        if q.members:
            yield Question(q.scope, tuple(map(int, parts)), q.members, kind[q.kind])


def materialize(world, event, authorization=None):
    unit, st = world.layout[event.site]
    if unit.scope_id != event.host:
        raise ValueError("Foreign source site")
    if event.exact and event.proof.request is not None:
        from pythonstan.tcb_core.gates.witness_authority_v31 import UseCertificate

        if (
            type(authorization) is not UseCertificate
            or not authorization.supports(event, world.lens.digest)
            or world.ctx is None
            or not authorization.current(world.ctx.s)
        ):
            raise ValueError("Unproved origin")
    callee = world.units[event.target]
    return RawCallEdgeDTO(
        unit.module_qualname,
        unit.qualname,
        st.span.start_line,
        callee.qualname,
        "Exact" if event.exact else "HeuristicSeed",
    )


def publishable(table, facts):
    """Suppress a redundant weak receipt only after all transfers finish.

    Keep distinct physical paths and all open hypotheses. Matching is at
    one statement and one actual target, never a host name or source line.
    A speculative argument keeps its original provenance downstream.
    """
    for _, event in sorted(table.events.items()):
        target = table.world.units[event.target].qualname
        if not event.exact and event.site in facts.closed and (event.site, target) in facts.exact:
            table.count["redundant_closed_events"] += 1
            continue
        yield event


def _discover(ctx, world, facts, plan):
    """No authority is granted to this private table of candidate paths."""
    s = ctx.s
    engine = Search(world, facts)
    table = engine.run(questions(plan), branches=True)
    if plan.demand_property_calls and not s._budget_exhausted:
        from pythonstan.tcb_core.gates import demand_native_v31

        started = process_time_ns()
        demand_native_v31.supplement(ctx, engine)
        table.count["demand_cpu_ns"] = process_time_ns() - started
    checkpoint = process_time_ns()
    registry.supplement(ctx, table)
    table.count["registered_paths_cpu_ns"] = process_time_ns() - checkpoint
    if plan.operator_checks and not s._budget_exhausted:
        from pythonstan.tcb_core.gates import witness_operator_v31 as operator

        operator.supplement(ctx, engine, plan)
    if plan.conditional_events and not s._budget_exhausted:
        from pythonstan.tcb_core.gates import witness_additions_v31 as additions

        additions.release(engine, plan)
        from pythonstan.tcb_core.gates import sketch_proof_v31

        sketch_proof_v31.release(engine, plan)
        from pythonstan.tcb_core.gates import witness_routes_v31

        witness_routes_v31.release(engine, plan)
        if plan.demand_property_calls:
            from pythonstan.tcb_core.gates import witness_directory_v31

            witness_directory_v31.release(engine)
        from pythonstan.tcb_core.gates import witness_constructor_paths_v31

        witness_constructor_paths_v31.release(engine)
    return engine


def _append_open(session, plan, snapshot, facts, table):
    """Run an isolated positive expansion after the primary proofs have settled.

    Only previously absent weak endpoints can cross this boundary. No
    assignment, authority, conflict, descriptor or query enters the original
    search. All repeated work is charged to this independent second pass.
    """
    if not plan.open_expansion:
        return frozenset()
    start = process_time_ns()
    s = session.pt_solver
    ctx = ProofIndex(s, session.module_trees, snapshot.hashes)
    ctx.residuals = frozenset(session.residual_ports)
    world = World(ctx.lens, s._scopes, ctx.tampered.union(ctx.residuals), ctx=ctx)
    if world.lens.digest != table.world.lens.digest:
        raise ValueError("Different source for supplemental search")
    extra = replace(plan, queries=plan.open_expansion, open_expansion=())
    other = _discover(ctx, world, facts, extra)
    if plan.contributed_descriptors and not s._budget_exhausted:
        from pythonstan.tcb_core.gates import witness_registered_descriptor_v31

        witness_registered_descriptor_v31.release(other)
    added = _weak_union(table, other.table, facts)
    for key, value in other.table.count.items():
        table.count["expanded_" + key] += value
    table.count["expanded_cpu_ns"] += process_time_ns() - start
    return added


def _weak_union(table, extra, facts):
    added = set()
    for event in publishable(extra, facts):
        key = event.site, event.target
        if event.exact or event.proof.anchor is not None or event.receiver.ident is not None:
            table.count["expansion_physical_skipped"] += 1
        elif key in table.events:
            table.count["expansion_already_known"] += 1
        else:
            table.events[key] = event
            added.add(key)
    table.count["expansion_new_open"] += len(added)
    return frozenset(added)


def _authorize(ctx, snapshot, plan, engine):
    s = ctx.s
    table = engine.table
    from pythonstan.tcb_core.gates.witness_authority_v31 import Admissions

    gate = Admissions(ctx, snapshot.hashes, table)
    if plan.demand_property_calls and not s._budget_exhausted:
        from pythonstan.tcb_core.gates import verified_reflection_v31

        verified_reflection_v31.release(gate, plan)
        from pythonstan.tcb_core.gates import verified_callable_v31

        verified_callable_v31.release(gate, plan)
        from pythonstan.tcb_core.gates import verified_initializer_v31

        verified_initializer_v31.release(gate, engine.transfers.auth, plan)
        from pythonstan.tcb_core.gates import verified_fresh_new_v31

        verified_fresh_new_v31.release(gate, engine.transfers.auth)
        from pythonstan.tcb_core.gates import verified_type_new_v31

        verified_type_new_v31.release(gate, engine.transfers.auth)
        from pythonstan.tcb_core.gates import verified_self_call_v31

        verified_self_call_v31.release(gate)
        from pythonstan.tcb_core.gates import verified_alias_v31

        verified_alias_v31.release(gate, engine.transfers.auth, plan)
    if plan.contributed_descriptors and not s._budget_exhausted:
        from pythonstan.tcb_core.gates import witness_registered_descriptor_v31

        witness_registered_descriptor_v31.release(engine)
    return gate


def supplement(session):
    s = session.pt_solver
    plan = s._plan
    if plan is None or not plan.positive_events:
        return
    if not plan.stage_one:
        return
    snapshot = session.contract_snapshot
    revision = s.settled_publication()
    if not revision or snapshot is None or session.module_trees is None:
        return
    if len(snapshot.paths) != len(snapshot.hashes):
        return
    start = process_time_ns()
    try:
        ctx = ProofIndex(s, session.module_trees, snapshot.hashes)
    except (ValueError, RecursionError):
        s.contracts.count("witness_snapshot_refused")
        return
    polluted = ctx.tampered.union(session.residual_ports)
    ctx.residuals = frozenset(session.residual_ports)
    world = World(ctx.lens, s._scopes, polluted, ctx=ctx)
    facts = evidence.read(s, s._scopes, polluted)
    engine = _discover(ctx, world, facts, plan)
    table = engine.table
    gate = _authorize(ctx, snapshot, plan, engine)
    if s.settled_publication() is not revision:
        return
    open_only = _append_open(session, plan, snapshot, facts, table)
    if s.settled_publication() is not revision:
        return
    records = tuple(publishable(table, facts))

    def authorization(r):
        return gate.certificates.get((r.site, r.target))

    edges = tuple((r.site, materialize(world, r, authorization(r))) for r in records)
    table.count["cpu_ns"] = process_time_ns() - start
    s.contracts.commit_calls(
        s,
        CallWitnesses(
            revision,
            ctx.lens.digest,
            records,
            tuple(sorted(table.count.items())),
            tuple(sorted(engine.matches)),
            edges,
            tuple(gate.certificates.values()),
            descriptor_conflicts=frozenset(engine.transfers.descriptor_conflicts),
            open_only=open_only,
        ),
    )


def current(s):
    return s.contracts.current_calls(s)
