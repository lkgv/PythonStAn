"""Optional synchronous publication of monotone local expansions."""

from __future__ import annotations

from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver
from pythonstan.tcb_core.lattice.intern_table import CertId, SlotId
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as _Val


def settle_additive_backfills(solver: IncrementalPointsToSolver) -> int:
    if solver.settled_publication() is not None:
        return 0
    return solver.propagate_incremental_delta() if solver._budget_exhausted else solver.solve_to_fixpoint()


class SettlementRequired(Exception):
    """The current query needs to read after a positive-only publication."""


class AdditiveRound:
    """Collect independently certified expansions at one immutable read revision."""

    def __init__(self) -> None:
        self.pending: list[tuple[SlotId, _Val, CertId]] = []
        self.revision: object | None = None
        self.epoch: int | None = None
        self.expansions = 0
        self.rounds = 0

    def _current(self, solver: IncrementalPointsToSolver) -> bool:
        return (self.revision is not None and solver.settled_publication() is self.revision
                and self.epoch == solver._tamper_indexer.current_epoch())

    def stage(self, solver: IncrementalPointsToSolver, slot: SlotId, value: _Val, cert: CertId) -> None:
        if not self.pending:
            self.revision = solver.settled_publication()
            self.epoch = solver._tamper_indexer.current_epoch()
        if not self._current(solver) or not value.is_closed_exact() or value.v_exact.is_empty():
            raise RuntimeError("Expected a positive expansion on the same settled publication")
        self.pending.append((slot, value, cert))

    def release(self, solver: IncrementalPointsToSolver) -> None:
        if not self.pending:
            return
        if not self._current(solver):
            raise RuntimeError("Stale positive expansion batch")
        # Adding facts may trigger invalidations. Delay all consumers until
        # the full worklist and its certificate checks settle again.
        for slot, value, cert in self.pending:
            solver.add_base_fact(slot, value, cert)
        settle_additive_backfills(solver)
        if solver.settled_publication() is None:
            raise RuntimeError("Incomplete additive publication")
        self.rounds += 1
        self.expansions += len(self.pending)
        self.pending.clear()
        self.revision = self.epoch = None
