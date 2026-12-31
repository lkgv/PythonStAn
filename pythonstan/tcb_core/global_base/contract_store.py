"""Storage for checked positive facts and frame-complete normal-return redirects.

Callers of this module are the trusted admission gate and the solver. The model
interface has no access to certificates, slots, dependency snapshots, or atoms.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pythonstan.tcb_core.global_base.solver_invalidation import (
    ActiveAnchorRedirect, DependencyFingerprint, _Certificate, suspend_coarse_producers_batch,
)
from pythonstan.tcb_core.lattice.intern_table import CertId, PortId, SlotId, SlotKind
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver as Engine


@dataclass(frozen=True, slots=True)
class Write:
    family: str
    slot: SlotId
    exact: Value
    inputs: tuple[tuple[SlotId, Value], ...]
    narrow: bool = False

    def inputs_current(self, s: Engine) -> bool:
        return all(s.get_slot_val(slot) == val for slot, val in self.inputs)


@dataclass(frozen=True, slots=True)
class OwnedWrite:
    ident: CertId
    write: Write
    fingerprint: DependencyFingerprint
    removed: tuple[PortId, ...]


class ContractStore:
    """One owner per target, with revalidation on every settlement and DRed."""
    def __init__(self) -> None:
        self.owned: dict[CertId, OwnedWrite] = {}
        self.by_slot: dict[SlotId, CertId] = {}
        self.counters: dict[str, int] = {}

    def count(self, key: str, n: int = 1) -> None:
        self.counters[key] = self.counters.get(key, 0) + n

    def release(self, cert: CertId) -> None:
        if owner := self.owned.pop(cert, None):
            self.by_slot.pop(owner.write.slot, None)
            self.count("revoked")

    def expired(self, s: Engine) -> tuple[CertId, ...]:
        if not self.owned:
            return ()
        epoch = s._tamper_indexer.current_epoch()
        return tuple(
            cert for cert, owner in self.owned.items()
            if s._budget_exhausted or owner.fingerprint.tamper_epoch != epoch
            or not owner.write.inputs_current(s)
        )

    def _eligible(self, s: Engine, w: Write) -> bool:
        if w.slot in self.by_slot or w.slot in s._suspended_coarse_edges:
            return False
        if not w.exact.v_exact or w.exact.v_heur or w.exact.omega_open or not w.inputs:
            return False
        if not any(v.v_exact for _, v in w.inputs) or not w.inputs_current(s):
            return False
        if not w.narrow:
            return w.exact.join(s._slot(w.slot), s._norm) != s._slot(w.slot)
        return self._can_replace(s, w)

    @staticmethod
    def _can_replace(s: Engine, w: Write) -> bool:
        desc = s._intern.get_slot(w.slot)
        current = s._slot(w.slot)
        return (
            desc.kind is SlotKind.PRODUCER_ANCHOR and not desc.version_tag
            and w.slot not in s._fallbacked_anchors and not s._base_facts.get(w.slot)
            and not current.v_heur and current != w.exact
            and s._frames.public_peer(w.slot) is None
            and w.slot not in s._frames.mapping
        )

    def commit(self, s: Engine, claims: tuple[Write, ...], fp: DependencyFingerprint) -> int:
        """Batch one stratum of already proved obligations. Never overwrite another owner."""
        if not claims or s.settled_publication() is None:
            return 0
        if fp.tamper_epoch != s._tamper_indexer.current_epoch():
            return 0
        writes = self._choose(s, claims)
        return self._publish(s, writes, fp)

    def _choose(self, s: Engine, claims: tuple[Write, ...]) -> list[Write]:
        unique = {}
        conflicts = set()
        for w in claims:
            if not self._eligible(s, w):
                continue
            if unique.setdefault(w.slot, w) != w:
                conflicts.add(w.slot)
        return [w for slot, w in sorted(unique.items()) if slot not in conflicts]

    def _publish(self, s: Engine, writes: list[Write], fp: DependencyFingerprint) -> int:
        if not writes:
            return 0
        batch = {w.slot for w in writes if w.narrow}
        suspend_coarse_producers_batch(s, batch)
        for w in writes:
            self._add(s, w, fp)
        if batch:
            s._rederive(tuple(sorted(batch)))
        self.count("batches")
        steps = s.solve_to_fixpoint()
        self.count("propagated_steps", steps)
        return len(writes)

    def _add(self, s: Engine, w: Write, fp: DependencyFingerprint) -> None:
        cert = s._intern.alloc_cert_id()
        record = _Certificate(fingerprint=fp)
        s._cert_index[cert] = record
        removed: tuple[PortId, ...] = ()
        if w.narrow:
            record.redirects[w.slot] = ActiveAnchorRedirect(cert, w.slot, object())
            removed = tuple(map(PortId, s._slot(w.slot).omega_open))
        self.owned[cert] = OwnedWrite(cert, w, fp, removed)
        self.by_slot[w.slot] = cert
        self.count("admitted_" + w.family)
        s.add_base_fact(w.slot, w.exact, cert)
