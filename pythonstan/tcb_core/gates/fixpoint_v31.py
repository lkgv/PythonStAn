"""A trusted fixpoint pass over the current compilation, before and after open seeding."""
from __future__ import annotations

import ast
from collections.abc import Mapping

from pythonstan.graph.cfg_model import ScopeId
from pythonstan.tcb_core.gates import dispatch_use_v31, prefix_dispatch_v31, callable_use_v31
from pythonstan.tcb_core.gates import intermethod_v31, package_class_v31
from pythonstan.tcb_core.gates import class_sets_v31, caller_guard_v31, caller_return_v31
from pythonstan.tcb_core.gates import normal_return_v31
from pythonstan.tcb_core.gates.proof_index_v31 import ProofIndex
from pythonstan.tcb_core.gates.structural_returns_v31 import StructuralReturns
from pythonstan.tcb_core.global_base.incremental_solver import (
    DependencyFingerprint, IncrementalPointsToSolver,
)
from pythonstan.tcb_core.lattice.intern_table import SlotId


class AdmittedContracts:
    """No untrusted caller can submit a transfer, write set or certificate through the plan."""

    def __init__(
        self, solver: IncrementalPointsToSolver,
        modules: Mapping[ScopeId, ast.Module], hashes: Mapping[str, str], residuals=(),
    ) -> None:
        self.ctx = ProofIndex(solver, modules, hashes)
        self.ctx.residuals = frozenset(residuals)
        self.ctx.tampered.update(self.ctx.residuals)
        self.fp = DependencyFingerprint(
            tuple(sorted(hashes.items())), frozenset(hashes),
            solver._tamper_indexer.current_epoch(), self.ctx.lens.digest,
        )
        self.structural = StructuralReturns(self.ctx) if solver._stage_one else None
        self.guards = caller_guard_v31.prepare(self.ctx)
        self.tried: set[SlotId] = set()

    def _writes(self):
        if self.structural is not None:
            yield from self.structural.writes()

        if self.ctx.s._plan.package_classes:
            yield from package_class_v31.writes(self.ctx)

        if self.ctx.s._plan.callable_support:
            yield from callable_use_v31.writes(self.ctx)

        yield from prefix_dispatch_v31.writes(self.ctx)

        yield from intermethod_v31.writes(self.ctx)

        yield from class_sets_v31.writes(self.ctx)

        yield from normal_return_v31.writes(self.ctx)

        yield from caller_return_v31.writes(self.ctx, self.guards)

    def propagate(self) -> int:
        s = self.ctx.s
        count = 0
        while s.settled_publication() is not None:
            writes = tuple(
                dispatch_use_v31.link(self.ctx, w)
                for w in self._writes() if w.slot not in self.tried
            )
            if not writes:
                break
            self.tried.update(w.slot for w in writes)
            applied = s.contracts.commit(s, writes, self.fp)
            if not applied:
                break
            count += applied
        return count
