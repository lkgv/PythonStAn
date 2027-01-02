"""Storage for checked positive facts and frame-complete normal-return redirects.

Callers of this module are the trusted admission gate and the solver. The model
interface has no access to certificates, slots, dependency snapshots, or atoms.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.global_base import scoped_runtime_v31 as scoped
from pythonstan.tcb_core.global_base.contract_records_v31 import (
    Dispatch as Dispatch,
    Event,
    UseCertificate,
    Write as Write,
)
from pythonstan.tcb_core.global_base.solver_invalidation import (
    ActiveAnchorRedirect,
    DependencyFingerprint,
    _Certificate,
    suspend_coarse_producers_batch,
)
from pythonstan.tcb_core.lattice.intern_table import AtomId, CertId, PortId, SlotId, SlotKind
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.incremental_solver import (
        IncrementalPointsToSolver as Engine,
    )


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
        # Observational counts, excluded from every proof and solver decision.
        self.property_visits: dict[tuple[StmtId, str, str], int] = {}
        self.call_witnesses = None

    @staticmethod
    def _lookup(index, event):
        # The key locates a bucket only. Equal-valued copies and distinct
        # physical uses of the same statement and target are different events.
        choices = index.get((event.site, event.target), ())
        return next((r for r in choices if r.event is event), None)

    @staticmethod
    def _group(certificates):
        grouped = {}
        for r in certificates:
            grouped.setdefault((r.event.site, r.event.target), []).append(r)
        return grouped

    def _verify_certificates(self, s: Engine, batch):
        records = {}
        for event in batch.proof:
            if type(event) is not Event:
                raise ValueError("Invalid call publication")
            records.setdefault((event.site, event.target), []).append(event)
        verified = {}
        for receipt in batch.certificates:
            if type(receipt) is not UseCertificate or not receipt.current(s):
                raise ValueError("Invalid call certificate")
            event = receipt.event
            if type(event) is not Event:
                raise ValueError("Invalid call certificate")
            key = event.site, event.target
            if not any(record is event for record in records.get(key, ())) or not receipt.supports(
                event, batch.source
            ):
                raise ValueError("Invalid call certificate")
            if self._lookup(verified, event) is not None:
                raise ValueError("Duplicate positive support")
            verified.setdefault(key, []).append(receipt)
        return verified

    def _verify_edges(self, s: Engine, batch, verified) -> None:
        for event, (site, edge) in zip(batch.proof, batch.edges, strict=True):
            if (
                event.site != site
                or event.exact != (edge.provenance == "Exact")
                or s._scopes[event.host].qualname != edge.caller_scope
                or s._scopes[event.target].qualname != edge.callee_qualname
            ):
                raise ValueError("Unrelated call receipt")
            if (
                event.exact
                and event.proof.request is not None
                and self._lookup(verified, event) is None
            ):
                raise ValueError("Requested dispatch lacks independent support")

    def commit_calls(self, s: Engine, batch) -> None:
        """Install revision-local, non-closing edges and per-use certificates."""
        if batch.revision is None or batch.revision is not s.settled_publication():
            raise ValueError("Unsettled call publication")
        if len(batch.edges) != len(batch.proof):
            raise ValueError("Invalid call publication")
        verified = self._verify_certificates(s, batch)
        self._verify_edges(s, batch, verified)
        if batch.open_only:
            licensed = {
                (event.site, event.target)
                for event in batch.proof
                if not event.exact and event.proof.anchor is None and event.receiver.ident is None
            }
            if not batch.open_only.issubset(licensed):
                raise ValueError("Supplemental candidates cannot grant exact support")
        self.call_witnesses = batch
        if verified:
            self.count("verified_event_uses", len(batch.certificates))

    def current_calls(self, s: Engine):
        batch = self.call_witnesses
        if batch is None or batch.revision is not s.settled_publication():
            return None
        stale = [r for r in batch.certificates if not r.current(s)]
        if not stale:
            return batch
        expired = self._group(stale)
        remaining = [
            (event, row)
            for event, row in zip(batch.proof, batch.edges, strict=True)
            if self._lookup(expired, event) is None
        ]
        self.call_witnesses = replace(
            batch,
            proof=tuple(e for e, _ in remaining),
            edges=tuple(r for _, r in remaining),
            certificates=tuple(
                c for c in batch.certificates if self._lookup(expired, c.event) is None
            ),
        )
        self.count("revoked_event_uses", len(stale))
        return self.call_witnesses

    def supported_calls(self, s: Engine):
        """Read-only positive uses. These never redirect or replace existing write owners."""
        batch = self.current_calls(s)
        if batch is None:
            return
        receipts = self._group(batch.certificates)
        for event, (site, edge) in zip(batch.proof, batch.edges, strict=True):
            receipt = self._lookup(receipts, event)
            if receipt is not None:
                yield receipt, site, edge

    def count(self, key: str, n: int = 1) -> None:
        self.counters[key] = self.counters.get(key, 0) + n

    def release(self, cert: CertId) -> tuple[SlotId, ...]:
        scoped.release(self, cert)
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
            w.frame_current(s)
            and s._slot(w.slot).v_exact.contains(use.source)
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

    def matched_operator(
        self, s: Engine, anchor: SlotId, site: StmtId, actual: SlotId, atom: AtomId
    ):
        """Attest an already-supported operand to the operator binder, tied to this frame."""
        for cert, use in self.by_call.get(anchor, ()):
            if (
                not use.observe_only
                or use.site != site
                or use.operand != actual
                or use.source != atom
            ):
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
            cert
            for cert, owner in self.owned.items()
            if s._budget_exhausted
            or owner.fingerprint.tamper_epoch != epoch
            or not owner.write.inputs_current(s)
        )

    def _eligible(self, s: Engine, w: Write) -> bool:
        return type(w) is Write and self._eligible_inputs(s, w) and self._transfer_allowed(s, w)

    def _eligible_inputs(self, s: Engine, w: Write) -> bool:
        if w.slot in self.by_slot or w.slot in s._suspended_coarse_edges:
            return False
        if not w.exact.v_exact or w.exact.v_heur or w.exact.omega_open or not w.inputs:
            return False
        if not any(v.v_exact for _, v in w.inputs) or not w.inputs_current(s):
            return False
        return True

    def _transfer_allowed(self, s: Engine, w: Write) -> bool:
        # Only the trusted gate can replay a scoped proof. Neither a bare
        # family label nor the reserved slot grants publication authority.
        if type(w) is not Write or w.family in scoped.FAMILIES or scoped.reserved(s, w.slot):
            return False
        if w.prerequisites and not w.open_dispatch:
            return False
        if w.open_dispatch and not self._open_link(s, w):
            return False
        if w.use_only:
            return self._backed_use(s, w)
        return self._can_replace(s, w) if w.narrow else self._adds_support(s, w)

    @staticmethod
    def _open_link(s: Engine, w: Write) -> bool:
        if w.narrow or w.use_only or not w.uses or any(v.v_heur for _, v in w.inputs):
            return False
        if {u.source for u in w.uses} != set(w.exact.v_exact):
            return False
        return ContractStore._guarded_transfers(s, w)

    @staticmethod
    def _guarded_transfers(s: Engine, w: Write) -> bool:
        for link in w.uses:
            if link.implicit or link.observe_only or link.anchor in s._suspended_coarse_edges:
                return False
            if s._intern.get_atom(link.target).receiver_atom != link.source:
                return False
            if link.anchor in dict(w.inputs) or w.slot == link.anchor:
                return False
        return True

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
        return all(
            k in watched and watched[k].v_exact == proposed.v_exact
            for k in (link.operand, link.anchor)
        )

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
            desc.kind is SlotKind.PRODUCER_ANCHOR
            and not desc.version_tag
            and w.slot not in s._fallbacked_anchors
            and not s._base_facts.get(w.slot)
            and not current.v_heur
            and current != w.exact
            and s._frames.public_peer(w.slot) is None
            and w.slot not in s._frames.mapping
        )

    def commit(self, s: Engine, claims: tuple[Write, ...], fp: DependencyFingerprint) -> int:
        """Batch one stratum of already proved obligations. Never overwrite another owner."""
        if not self._ready(s, claims, fp):
            return 0
        writes = self._choose(s, claims)
        return self._publish(s, writes, fp)

    @staticmethod
    def _ready(s: Engine, claims: tuple[Write, ...], fp: DependencyFingerprint) -> bool:
        return bool(
            claims
            and s.settled_publication() is not None
            and fp.tamper_epoch == s._tamper_indexer.current_epoch()
        )

    def _choose(self, s: Engine, claims: tuple[Write, ...]) -> list[Write]:
        return self._distinct([w for w in claims if self._eligible(s, w)])

    @staticmethod
    def _distinct(eligible: list[Write]) -> list[Write]:
        unique = {}
        conflicts = set()
        for w in eligible:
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
        if w.open_dispatch:
            # The native binder sees a non-closed callee and leaves the result
            # open even when the one method returns a constant. Removing this
            # owner retracts both ports and the newly derived edges together.
            ports = Value.bottom()
            for link in w.uses:
                port = s._open(link.site)
                s.add_base_fact(link.anchor, port, cert)
                ports = ports.join(port, s._norm)
            s.add_base_fact(w.slot, w.exact.join(ports, s._norm), cert)
            self.count("open_dispatch_writes")
        elif not w.use_only:
            s.add_base_fact(w.slot, w.exact, cert)
        if type(w) is scoped.Scoped:
            scoped.add(self, s, w)
