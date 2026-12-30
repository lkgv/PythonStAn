"""Publish a session result against its settled graph and source snapshots."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Never, TypeVar

from pythonstan.frontend.symbol_index import ProjectSymbolIndex
from pythonstan.graph.cfg_model import ControlFlowGraph, StmtId
from pythonstan.tcb_core import errors, slice_telemetry_collector
from pythonstan.tcb_core.backfill import producer_backfill as backfill
from pythonstan.tcb_core.global_base import incremental_solver
from pythonstan.tcb_core.lattice import intern_table as ids, product_lattice as lattice
from pythonstan.tcb_core.slice_telemetry_collector import SourceSnapshot
from pythonstan.utils.immutable_map import ImmutableMap

if TYPE_CHECKING:
    from pythonstan.tcb_core.orchestrator import AnalysisSession, SessionOutput

FrontendSyntaxResidual = errors.SyntaxResidualRecord
_Refinements = ImmutableMap[StmtId, lattice.ProductLatticeVal]
_Result = TypeVar("_Result")


_Redirect = incremental_solver.ActiveAnchorRedirect
_Redirects = dict[ids.CertId, _Redirect]


def _same_redirect(known: _Redirect | None, active: _Redirect) -> bool:
    return (
        known is not None
        and known.anchor == active.anchor
        and known.acceptance_id is active.acceptance_id
    )


def _owned_backfills(
    solver: incremental_solver.IncrementalPointsToSolver,
    records: Sequence[backfill.BackfillRecord],
    accepted: _Redirects,
    *,
    reject_foreign: bool = False,
) -> tuple[backfill.BackfillRecord, ...]:
    active: set[ids.CertId] = set()
    contested: set[ids.CertId] = set()
    for redirect in solver.active_anchor_redirects():
        cert = redirect.cert_id
        if cert in active or not _same_redirect(accepted.get(cert), redirect):
            contested.add(cert)
        active.add(cert)
    if reject_foreign and contested:
        _unavailable_publication("The points-to solver carries independently installed redirects")
    return tuple(
        record
        for record in records
        if record.cert_id not in contested
        and (
            record.mode is not backfill.BackfillMode.CERTIFIED_ANCHOR_REDIRECT
            or record.cert_id in active
        )
    )


@dataclass(slots=True)
class _Publication:
    solver: incremental_solver.IncrementalPointsToSolver
    revision: object | None
    tamper_epoch: int
    snapshot: SourceSnapshot
    records: list[backfill.BackfillRecord]
    accepted: _Redirects
    compiled_cfgs: tuple[ControlFlowGraph, ...] | None = None

    def checked_backfills(self) -> tuple[backfill.BackfillRecord, ...]:
        return _owned_backfills(self.solver, self.records, self.accepted, reject_foreign=True)

    def retire_backfill(self, records: tuple[backfill.BackfillRecord, ...]) -> None:
        for record in reversed(records):
            self.solver.invalidate_certificate(record.cert_id)
            self.records.remove(record)


def _read_current(output: SessionOutput, consume: Callable[[SessionOutput], _Result]) -> _Result:
    """Read against a settled revision, validating evidence around the consumer."""
    proof = output._publication
    solver = output.pt_solver
    if proof is None or proof.solver is not solver:
        _unavailable_publication("This output has no matching publication witness")
    _check_read_cfgs(proof, output.sym_index)
    owned = proof.checked_backfills()
    _revoke_changed_sources(output, proof.snapshot, owned)
    epoch = output.tamper_indexer.current_epoch()
    if epoch != proof.tamper_epoch:
        proof.retire_backfill(owned)
        owned = ()
    revision = solver.settled_publication()
    if revision is None:
        _unavailable_publication("Settle the points-to solver before reading")
    if revision is not proof.revision:
        proof.retire_backfill(owned)
        revision = solver.settled_publication()
        if revision is None:
            _unavailable_publication("Redirect withdrawal did not reach a fixed point")
        output = replace(
            output,
            refined_queries=ImmutableMap.empty(),
            call_target_refinements=ImmutableMap.empty(),
            mode_a_overlays=ImmutableMap.empty(),
            backfill_records=(),
            _publication=replace(
                proof, revision=revision, tamper_epoch=epoch, records=[], accepted={}
            ),
        )
    result = consume(output)
    _check_read_cfgs(proof, output.sym_index)
    _revoke_changed_sources(output, proof.snapshot, proof.checked_backfills())
    if solver.settled_publication() is not revision:
        _unavailable_publication("The points-to graph changed during the read")
    return result


def _unavailable_publication(detail: str) -> Never:
    raise errors.TCBInvariantViolationError(
        "REFINEMENT_PUBLICATION_CHANGED", "SessionOutput", detail
    )


def _check_compiled_cfgs(
    symbols: ProjectSymbolIndex,
    compiled: tuple[ControlFlowGraph, ...],
    *,
    proof: _Publication | None = None,
) -> None:
    scope_ids = symbols.scope_ids_in_project()
    try:
        matches = len(scope_ids) == len(compiled) and all(
            scope_id == graph.scope_id and symbols.get_cfg(scope_id) is graph
            for scope_id, graph in zip(scope_ids, compiled, strict=True)
        )
    except KeyError:
        matches = False
    if not matches:
        if proof is not None:
            proof.retire_backfill(proof.checked_backfills())
        _unavailable_publication("The indexed control-flow graphs no longer match the frontend")


def _check_read_cfgs(proof: _Publication, symbols: ProjectSymbolIndex) -> None:
    if proof.compiled_cfgs is not None:
        _check_compiled_cfgs(symbols, proof.compiled_cfgs, proof=proof)


def _revoke_changed_sources(
    session: AnalysisSession | SessionOutput,
    snapshot: SourceSnapshot,
    records: Sequence[backfill.BackfillRecord] = (),
    sources: slice_telemetry_collector.SliceSourceEvidence | None = None,
) -> None:
    sources = sources or slice_telemetry_collector.SliceSourceEvidence(set(snapshot.hashes))
    if changes := sources.changed_sources(session.sym_index, snapshot):
        hashes, location, detail = changes.hashes, changes.location, changes.detail
        solver = session.pt_solver
        backfill.DualModeBackfillBridge().revalidate_or_revoke_records(records, hashes, solver)
        raise errors.TCBInvariantViolationError("SOURCE_SNAPSHOT_CHANGED", location, detail)
