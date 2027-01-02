"""Proof objects for independently checked, positive call uses.

A schedule can choose an obligation. Only the verifier can construct the
witness, the set of reads and the physical caller chain. These are use
certificates, not solver writes. They never close an open return, modify
the points-to graph or own a negative reachability decision.
"""

from __future__ import annotations

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.recent_object_v31 import require
from pythonstan.tcb_core.global_base.contract_records_v31 import (
    DriverDependency as DriverDependency,
    Event as Event,
    UseCertificate as UseCertificate,
)
from pythonstan.tcb_core.global_base.contract_store import Write
from pythonstan.tcb_core.global_base.solver_invalidation import DependencyFingerprint
from pythonstan.tcb_core.lattice import intern_table as ids


class Admissions:
    """Private builder owned by one signed solver revision."""

    def __init__(self, ctx, hashes, table):
        self.s = ctx.s
        self.ctx = ctx
        self.table = table
        self.revision = self.s.settled_publication()
        self.fingerprint = DependencyFingerprint(
            tuple(sorted(hashes.items())),
            frozenset(hashes),
            self.s._tamper_indexer.current_epoch(),
            ctx.lens.digest,
        )
        self.certificates = {}

    def check(self, family, event, watch, entries):
        """Reject a dangling receiver, a stale version or missing physical ingress."""
        s = self.s
        require(self.revision is not None and self.revision is s.settled_publication())
        require(self.fingerprint.ast_hashes and not s._budget_exhausted)
        require(event.exact and event.proof.anchor in watch and event.proof.path)
        atom, origin = self._producer(event, watch)
        host = self._host(event)
        routes, reached = self._routes(event, watch, entries, host, origin)
        receipt = UseCertificate(
            family,
            event,
            self.fingerprint,
            self.revision,
            tuple(sorted(watch.items())),
            routes,
            ((atom.alloc_stmt_id, atom.class_qualname),),
            tuple((i, s._scopes[i]) for i in sorted(reached)),
        )
        require(receipt.current(s))
        return receipt

    def _producer(self, event, watch):
        s = self.s
        receiver = event.receiver
        slot = watch[event.proof.anchor]
        require(slot.v_exact.contains(receiver.ident))
        require(all(not v.v_heur and v == s.get_slot_val(i) for i, v in watch.items()))
        atom = s._intern.get_atom(receiver.ident)
        require(atom.kind is ids.AtomKind.INSTANCE and atom.class_qualname == receiver.cls)
        require(
            atom.alloc_stmt_id == event.proof.allocation and atom.alloc_stmt_id in self.ctx.by_stmt
        )
        origin, creation = self.ctx.by_stmt[atom.alloc_stmt_id]
        require(
            isinstance(creation, ir.IRCallStmt)
            and atom.alloc_stmt_id not in origin.compiler_only_dispatch_ids
        )
        return atom, origin

    def _host(self, event):
        s = self.s
        host, stmt = self.ctx.by_stmt[event.site]
        require(host.scope_id == event.host and event.site not in host.compiler_only_dispatch_ids)
        require(event.target in s._scopes and stmt.stmt_id == event.site)
        require(
            event.site not in self.table.ev.closed
            or (event.site, s._scopes[event.target].qualname) in self.table.ev.exact
        )
        return host

    def _routes(self, event, watch, entries, host, origin):
        s = self.s
        routes = tuple(sorted(set(entries) | set(getattr(watch, "routes", ()))))
        require(
            all(site >= 0 and Write._current(s, (owner, bit, site)) for owner, bit, site in routes)
        )
        owners = {owner for owner, _, _ in routes}
        for unit in (host, origin):
            require(unit.kind is ir.ScopeKind.MODULE or unit.scope_id in owners)
        reached = {u.scope_id for u in (host, origin, s._scopes[event.target])} | owners
        # A split body with a real ingress may also have an open version.
        # No joined local or synthetic-only route may supply the receiver.
        for uid in owners:
            require(not s._frames.speculative_only(uid))
            require(uid not in s._frames.clean or uid not in s._frames.active)
        require(not any(s._scopes[u].module_qualname in self.table.ev.polluted for u in reached))
        return routes, reached

    def commit(self, family, event, watch, entries):
        return self.install(self.check(family, event, watch, entries))

    def install(self, receipt):
        """Install a checked instance or class use on this revision."""
        require(type(receipt) is UseCertificate and receipt.revision is self.revision)
        require(receipt.fingerprint == self.fingerprint and receipt.current(self.s))
        event = receipt.event
        require(receipt.supports(event, self.ctx.lens.digest))
        key = event.site, event.target
        prior = self.table.events.get(key)
        if prior is not None and prior.exact:
            self.table.count["independent_redundant"] += 1
            return False
        self.table.events[key] = event
        self.certificates[key] = receipt
        self.table.count["independent_admitted"] += 1
        if prior is not None:
            self.table.count["independent_promoted"] += 1
        return True
