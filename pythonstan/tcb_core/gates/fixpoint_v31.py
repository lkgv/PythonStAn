"""A trusted fixpoint pass over the current compilation, before and after open seeding."""
from __future__ import annotations

import ast
from time import process_time_ns
from collections.abc import Mapping

from pythonstan.graph.cfg_model import ScopeId
from pythonstan.tcb_core.gates import scoped_constructor_v31 as scoped
from pythonstan.tcb_core.gates import dispatch_use_v31, prefix_dispatch_v31, callable_use_v31
from pythonstan.tcb_core.gates import intermethod_v31, package_class_v31, property_call_v31
from pythonstan.tcb_core.gates import class_sets_v31, caller_guard_v31, caller_return_v31
from pythonstan.tcb_core.gates import normal_return_v31, finite_receiver_v31, finite_method_v31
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
        self.receiver_proof = finite_receiver_v31.trace(self.ctx)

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

    def _settle(self, candidates):
        store = self.ctx.s.contracts
        assert not hasattr(store, "_scoped_index")
        store._scoped_index = self.ctx
        # Count producer and binder work even if no claim survives this pass.
        # A commit can invoke native propagation. Charge it separately.
        previous = store.counters.get("commit_cpu_ns", 0)
        start = process_time_ns()
        try:
            return self._settle_owned(candidates)
        finally:
            elapsed = process_time_ns() - start
            delta = elapsed - (store.counters.get("commit_cpu_ns", 0) - previous)
            store.count("contracts_cpu_ns", delta)
            if getattr(candidates, "gi_code", None) is property_call_v31.writes.__code__:
                store.count("property_cpu_ns", delta)
            del store._scoped_index

    def _settle_owned(self, candidates):
        writes = tuple(
            dispatch_use_v31.link(self.ctx, w)
            for w in candidates if w.slot not in self.tried
        )
        if not writes:
            return 0
        self.tried.update(w.slot for w in writes)
        store = self.ctx.s.contracts
        start = process_time_ns()
        try:
            return scoped.commit(self.ctx.s, writes, self.fp)
        finally:
            store.count("commit_cpu_ns", process_time_ns() - start)

    def propagate(self) -> int:
        start = process_time_ns()
        try:
            return self._propagate()
        finally:
            self.ctx.s.contracts.count("propagate_cpu_ns", process_time_ns() - start)

    def _propagate(self) -> int:
        s = self.ctx.s
        count = 0
        while s.settled_publication() is not None:
            # A new class export changes the set of possible receivers. Read
            # fields after that expansion, before claiming single-use slots.
            applied = self._settle(self._writes())
            if not applied and s.settled_publication() is not None:
                applied = self._settle(property_call_v31.writes(self.ctx))
            if not applied and self.receiver_proof is not None and s.settled_publication() is not None:
                applied = self._settle(finite_method_v31.writes(self.ctx, self.receiver_proof))
            if not applied:
                break
            count += applied
        return count
