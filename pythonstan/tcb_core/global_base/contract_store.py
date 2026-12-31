"""Storage for checked positive facts and frame-complete normal-return redirects.

Callers of this module are the trusted admission gate and the solver. The model
interface has no access to certificates, slots, dependency snapshots, or atoms.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.global_base.solver_invalidation import (
    ActiveAnchorRedirect, DependencyFingerprint, _Certificate, suspend_coarse_producers_batch,
)
from pythonstan.tcb_core.lattice.intern_table import AtomId, CertId, PortId, SlotId, SlotKind
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver as Engine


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
        self.by_call: dict[SlotId, set[tuple[CertId, Dispatch]]] = {}
        self.counters: dict[str, int] = {}

    def count(self, key: str, n: int = 1) -> None:
        self.counters[key] = self.counters.get(key, 0) + n

    def release(self, cert: CertId) -> tuple[SlotId, ...]:
        if owner := self.owned.pop(cert, None):
            for use in owner.write.uses:
                links = self.by_call[use.anchor]
                links.discard((cert, use))
                if not links:
                    del self.by_call[use.anchor]
            self.by_slot.pop(owner.write.slot, None)
            self.count("revoked")
            return tuple(link.anchor for link in owner.write.uses)
        return ()

    def _live(self, s: Engine, cert: CertId, use: Dispatch) -> bool:
        w = self.owned[cert].write
        return (
            s._slot(w.slot).v_exact.contains(use.source)
            and s._slot(use.operand).v_exact.contains(use.source)
        )

    def dispatch(self, s: Engine, anchor: SlotId, values: Value) -> Value:
        """Interpret a callable instance through its verified special method at this use.

        Keep the original storage and every unrelated hypothesis or open port.
        Other member receipts add positive facts only. A speculative entry cannot
        use this transfer. The ordinary binder still checks each actual call.
        """
        targets = values.v_exact
        for cert, use in self.by_call[anchor]:
            if use.observe_only or not self._live(s, cert, use):
                continue
            if use.implicit:
                if not values.v_exact.contains(use.source):
                    continue
                if not self.owned[cert].write.use_only:
                    targets = targets.difference(Value.from_exact_atom(use.source).v_exact)
            targets = targets.union(Value.from_exact_atom(use.target).v_exact)
        return Value(targets, values.v_heur, values.omega_open)

    def matched_operator(self, s: Engine, anchor: SlotId, site: StmtId, actual: SlotId, atom: AtomId):
        """Attest an already-supported operand to the operator binder, tied to this frame."""
        for cert, use in self.by_call.get(anchor, ()):
            if not use.observe_only or use.site != site or use.operand != actual or use.source != atom:
                continue
            if self._live(s, cert, use):
                return s._intern.get_atom(use.target).qualname
        return None

    def supported_edges(self, s: Engine):
        """List only settled native edges, including their certificate and site."""
        if s.settled_publication() is None or s._budget_exhausted:
            return
        for cert, owner in self.owned.items():
            for use in owner.write.uses:
                if not self._live(s, cert, use):
                    continue
                if use.implicit and not s._slot(use.anchor).v_exact.contains(use.source):
                    continue
                target = s._intern.get_atom(use.target).qualname
                for edge in s._calls_by_stmt.get(use.site, ()):
                    if edge.callee_qualname == target and edge.provenance == "Exact":
                        yield cert, use.site, edge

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
        if w.use_only:
            return self._backed_use(s, w)
        return self._can_replace(s, w) if w.narrow else self._adds_support(s, w)

    @staticmethod
    def _backed_use(s: Engine, w: Write) -> bool:
        if w.narrow or not w.uses or any(v.v_heur for _, v in w.inputs):
            return False
        watched = dict(w.inputs)
        if w.slot not in watched or w.exact.v_exact != s._slot(w.slot).v_exact:
            return False
        if {link.source for link in w.uses} != set(w.exact.v_exact):
            return False
        return all(ContractStore._backed_link(link, w.exact, watched) for link in w.uses)

    @staticmethod
    def _backed_link(link: Dispatch, proposed: Value, watched: dict[SlotId, Value]) -> bool:
        if not link.implicit:
            return False
        return all(k in watched and watched[k].v_exact == proposed.v_exact
                   for k in (link.operand, link.anchor))

    @staticmethod
    def _new_member_dispatch(s: Engine, w: Write) -> bool:
        """A live producer may already exist while the verified target is absent."""
        if not w.family.endswith(("PropertyInvocation", "FieldInvocation", "CachedInvocation")):
            return False
        current = s._slot(w.slot)
        if current.v_heur or not w.uses:
            return False
        missing = False
        for link in w.uses:
            if link.implicit or link.observe_only or not current.v_exact.contains(link.source):
                return False
            operand = s._slot(link.operand)
            if operand.v_heur or not operand.v_exact.contains(link.source):
                return False
            missing |= not s._slot(link.anchor).v_exact.contains(link.target)
        return missing

    @staticmethod
    def _adds_support(s: Engine, w: Write) -> bool:
        if w.exact == s._slot(w.slot) and any(link.implicit for link in w.uses):
            return True
        if w.exact.join(s._slot(w.slot), s._norm) != s._slot(w.slot):
            return True
        return ContractStore._new_member_dispatch(s, w)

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
        # A new use can alter dispatch even when the producer already had this type.
        affected = batch | {u.anchor for w in writes for u in w.uses}
        if affected:
            s._rederive(tuple(sorted(affected)))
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
        for use in w.uses:
            self.by_call.setdefault(use.anchor, set()).add((cert, use))
            s._add_dependency(w.slot, use.anchor)
            if use.operand != use.anchor:
                s._add_dependency(use.operand, use.anchor)
            self.count("dispatch_" + w.family)
        self.count("admitted_" + w.family)
        if not w.use_only:
            s.add_base_fact(w.slot, w.exact, cert)
