"""Replay immutable source choices against the native solver's open call sites."""
from __future__ import annotations

from dataclasses import dataclass

from pythonstan.frontend.semantic_index_v31 import Call, Lens
from pythonstan.tcb_core.gates.bound_v31 import request_method
from pythonstan.tcb_core.gates.calls_v31 import _binding, admit_set
from pythonstan.tcb_core.gates.reflect_v31 import check as check_reflection
from pythonstan.untrusted_llm.native_links_v31 import LinkedSeed, full_span, owners
from pythonstan.untrusted_llm.routed_seed import RoutedSeed, anchors


@dataclass(frozen=True, slots=True)
class Selection:
    call: Call
    targets: tuple[str, ...]
    closed: bool = False
    reason: str = ""


class PlannedSeed(LinkedSeed):
    """Suppress every reviewed slot during fallback, even when the answer was empty."""

    def __init__(self, lens: Lens, choices, *, limit=200, fallback=True, skip_unbound=False,
                 reflective_cues=None):
        super().__init__(lens, (), limit=limit, binding="coarse")
        self.skip_unbound = skip_unbound
        self.fallback = fallback
        self._cues = reflective_cues
        self.plan = {}
        self.received = []
        self._blocked_lines = set()
        self.rejections = []
        for decision in choices:
            self._prepare(lens, decision)

    def _prepare(self, lens, decision):
        call = decision.call
        where = full_span(call.host.name, call.node)
        if where in self.plan:
            raise ValueError("Repeated source coordinate")
        if lens.calls.get(call.site) is not call:
            raise ValueError("Foreign source snapshot")
        self.plan[where] = ()
        self.stats["reviewed"] += 1
        if not decision.targets:
            self.stats[decision.reason or "abstained"] += 1
            return
        rows, reason = admit_set(call, decision.targets, lens, closed=decision.closed)
        if not rows and self._cues is not None and len(decision.targets) == 1:
            # Only the existing bounded configuration / operator verifier can
            # admit an indirect singleton. Overrides retain the ordinary gate.
            verdict = check_reflection(call, decision.targets[0], lens, self._cues,
                                       closed=decision.closed)
            if verdict.accepted:
                rows = (verdict,)
                self.stats["reflective request"] += 1
        if not rows:
            self.stats["rejected " + reason] += 1
            self.rejections.append((where, reason))
            return
        group = []
        for row in rows:
            fn = lens.defs[row.target]
            symbol = fn.module + ":" + fn.name.removeprefix(fn.module + ".")
            group.append((symbol, bool(fn.owner and _binding(fn, call, lens))))
        self.plan[where] = tuple(group)

    def _group(self, group, slot, stmt, symbols, intern, norm):
        batch = []
        for name, bound in group:
            candidate = self._take(name, stmt, slot, symbols, intern, norm)
            if candidate is None:
                return ()
            receipt, target = candidate
            if bound:
                receipt = request_method(receipt, coarse=True)
            batch.append((receipt, target))
        return tuple(batch)

    def _place(self, eligible, aligned, symbols, intern, norm):
        reserved = set()
        out = []
        for where, group in sorted(self.plan.items()):
            matches = aligned[where]
            reserved.update(eligible[stmt] for _, stmt in matches)
            if len(matches) != 1:
                self.stats["no unique open anchor"] += 1
                continue
            if not group:
                continue
            if len(out) + len(group) > self.limit:
                self.stats["cap_reached"] += 1
                continue
            (caller, stmt), = matches
            slot = eligible[stmt]
            validated = self._group(group, slot, stmt, symbols, intern, norm)
            if not validated:
                self.stats["incomplete native group"] += 1
                continue
            self.stats["groups"] += 1
            for receipt, name in validated:
                out.append(receipt)
                self.decisions.append((caller, where[1], stmt, slot, name, True, "source"))
        return reserved, out

    def select(self, route):
        if (route.scope.removeprefix("src."), route.line) in self._blocked_lines:
            self.stats["unresolved reviewed line"] += 1
            return None
        return super().select(route)

    def propose_verified_seeds(self, ports, symbols, intern, norm):
        eligible = anchors(ports, intern)
        aligned = owners(symbols, eligible)
        self._blocked_lines = {w[:2] for w in self.plan if len(aligned[w]) != 1}
        reserved, out = self._place(eligible, aligned, symbols, intern, norm)
        self.stats["reserved"] = len(reserved)
        self.stats["accepted source atoms"] = len(out)
        if self.fallback and len(out) < self.limit:
            other = [p for p in ports if p[0] not in reserved]
            limit = self.limit
            self.limit -= len(out)
            try:
                out.extend(RoutedSeed.propose_verified_seeds(self, other, symbols, intern, norm))
            finally:
                self.limit = limit
        self.received = [
            (r.target_slot, intern.get_atom(r.verified_atom).qualname, type(r).__name__)
            for r in out if r.accepted and r.verified_atom is not None
        ]
        return tuple(out)
