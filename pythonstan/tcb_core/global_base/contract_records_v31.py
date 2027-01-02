"""Immutable data shared by native ownership and checked call publication.

Only the admission layer derives a positive. Native support validates actual
object identity, settled frames and physical dependencies for its lifetime.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.global_base.solver_invalidation import DependencyFingerprint
from pythonstan.tcb_core.lattice.intern_table import AtomId, SlotId
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.constraints_stmts import InclusionConstraint
    from pythonstan.tcb_core.global_base.incremental_solver import (
        IncrementalPointsToSolver as Engine,
    )


@dataclass(frozen=True, slots=True)
class Dispatch:
    """A verified use of a producer in one specific native call frame."""

    site: StmtId
    anchor: SlotId
    operand: SlotId
    source: AtomId
    target: AtomId
    implicit: bool
    # This link observes an existing native binding rule with a different
    # calling convention. It can never add an atom to the call-target slot.
    observe_only: bool = False


@dataclass(frozen=True, slots=True)
class Write:
    family: str
    slot: SlotId
    exact: Value
    inputs: tuple[tuple[SlotId, Value], ...]
    narrow: bool = False
    uses: tuple[Dispatch, ...] = ()
    # A use-only certificate interprets an existing atom. It may add no base fact.
    use_only: bool = False
    # The bit and support must still refer to the same real caller. A new
    # peer expires this proof even if its facts leave the public join unchanged.
    entry: tuple[ScopeId, int, StmtId] | None = None

    # A one-sided dispatch is allowed to add a possible edge. Its producer
    # and call target must remain open for the entire certificate lifetime.
    open_dispatch: bool = False
    prerequisites: tuple[tuple[ScopeId, int, StmtId], ...] = ()

    def frame_current(self, s: Engine) -> bool:
        if self.entry is not None and not self._current(s, self.entry):
            return False
        return all(self._current(s, entry) for entry in self.prerequisites)

    @staticmethod
    def _current(s: Engine, entry: tuple[ScopeId, int, StmtId]) -> bool:
        uid, bit, site = entry
        if uid not in s._scopes or uid in s._frames.external:
            return False
        if not Write._routed(s, uid, bit, site):
            return False
        return any(
            e.provenance == "Exact" and e.callee_qualname == s._scopes[uid].qualname
            for e in s._calls_by_stmt.get(site, ())
        )

    @staticmethod
    def _routed(s: Engine, uid: ScopeId, bit: int, site: StmtId) -> bool:
        f = s._frames
        # -1 denotes a live ordinary argument, never a third split version.
        if bit == -1:
            return uid not in f.scopes
        if bit not in (0, 1) or uid not in f.scopes or (uid, site, bit) not in f.routes:
            return False
        if bit == 1 and uid not in f.supported:
            return False
        return (uid in f.clean) != (bit == 1) and (uid in f.active) == bool(bit)

    def inputs_current(self, s: Engine) -> bool:
        return self.frame_current(s) and all(
            s.get_slot_val(slot) == val for slot, val in self.inputs
        )


@dataclass(frozen=True, slots=True)
class Receiver:
    cls: str
    ident: int | None
    form: str = "instance"

    def limited(self):
        return self if self.ident is None else Receiver(self.cls, None, self.form)


@dataclass(frozen=True, slots=True)
class Step:
    site: int
    operation: str
    symbol: str


@dataclass(frozen=True, slots=True)
class Origin:
    anchor: int | None
    allocation: int | None
    request: int | None
    path: tuple[Step, ...]

    def next(self, site, action, name, *, guarded=False):
        step = Step(site, action, name)
        return Origin(
            None if guarded else self.anchor, self.allocation, self.request, (*self.path, step)
        )

    def join(self, other):
        # Both operands must have independent positive support.
        src = self.anchor if other.anchor is not None else None
        req = self.request if self.request is not None else other.request
        extra = () if self == other else other.path
        return Origin(src, self.allocation, req, self.path + extra)


@dataclass(frozen=True, slots=True)
class Event:
    site: int
    host: int
    target: int
    operation: str
    receiver: Receiver
    proof: Origin

    @property
    def exact(self):
        return self.proof.anchor is not None and self.receiver.ident is not None


@dataclass(frozen=True, slots=True)
class DriverDependency:
    """Retain an already verified input-free entry. It grants no call or value."""

    owner: ir.IRScopeUnit
    ordinal: int
    count: int
    marker: InclusionConstraint
    bindings: tuple[tuple[SlotId, SlotId], ...] = ()

    def _bound(self, s):
        # A joined formal may retain the right object via a different call.
        # Verify the forward and reverse incidence of this actual binding.
        return all(
            dst in s._dependencies.get(src, ()) and s._incoming_sources.get(dst, {}).get(src, 0) > 0
            for src, dst in self.bindings
        )

    def _active(self, s):
        root = self.marker
        evidence = s._entry_evidence.get((root.scope_id, root.stmt_id))
        return (
            s._entry_calls_by_callee.get(root.src_slot) is root
            and evidence is not None
            and not evidence.binding_errors
        )

    def current(self, s):
        uid = self.owner.scope_id
        f = s._frames
        return (
            s._scopes.get(uid) is self.owner
            and uid not in f.external
            and uid not in f.active
            and uid not in f.scopes
            and not f.speculative_only(uid)
            and len(s._dynamic) == self.count
            and 0 <= self.ordinal < self.count
            and s._dynamic[self.ordinal] is self.marker
            and self._active(s)
            and self._bound(s)
        )


@dataclass(frozen=True, slots=True)
class UseCertificate:
    """One immutable, checked path, tied to current support on all inputs."""

    family: str
    event: Event
    fingerprint: DependencyFingerprint
    revision: object
    inputs: tuple
    frames: tuple
    allocation: tuple
    identity: tuple
    driver: DriverDependency | None = None

    def frame_current(self, s):
        if self.driver is not None:
            if type(self.driver) is not DriverDependency or not self.driver.current(s):
                return False
        return all(Write._current(s, entry) for entry in self.frames)

    def current(self, s):
        if (
            s._budget_exhausted
            or self.revision is not s.settled_publication()
            or s._tamper_indexer.current_epoch() != self.fingerprint.tamper_epoch
        ):
            return False
        if not self.frame_current(s):
            return False
        if not all(v == s.get_slot_val(i) for i, v in self.inputs):
            return False
        for site, name in self.allocation:
            if not any(
                r.provenance == "Exact" and r.callee_qualname == name
                for r in s._calls_by_stmt.get(site, ())
            ):
                return False
        return all(s._scopes.get(i) is u for i, u in self.identity)

    def supports(self, event, source):
        return (
            self.event is event
            and self.fingerprint.config_hash == source
            and self.event.exact
            and self.event.proof.anchor is not None
        )
