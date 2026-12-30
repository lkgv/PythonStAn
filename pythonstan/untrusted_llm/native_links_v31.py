"""Map gated source proposals to native, open IR call targets via full source spans."""

from __future__ import annotations

from collections import defaultdict

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.bound_v31 import request_method
from pythonstan.tcb_core.gates.calls_v31 import _binding, admit
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.protocols import SeedCandidateDTO
from pythonstan.untrusted_llm.routed_seed import RoutedSeed, anchors


def full_span(q, node):
    return (q, node.lineno, node.col_offset, node.end_lineno, node.end_col_offset)


def ir_span(q, st):
    s = st.span
    return (q.removeprefix("src."), s.start_line, s.start_col, s.end_line, s.end_col)


def owners(symbols, eligible):
    results = defaultdict(list)
    for sid in symbols.scope_ids_in_project():
        scope = symbols.get_scope_unit(sid)
        for st in scope.stmts:
            if isinstance(st, ir.IRCallStmt) and st.stmt_id in eligible:
                results[ir_span(scope.qualname, st)].append((scope.qualname, st.stmt_id))
    return results


class LinkedSeed(RoutedSeed):
    """Only unresolved, unversioned anchors qualify. Static fallback shares the same total cap."""

    def __init__(self, lens, decisions, limit=200, *, legacy_aliases=False, binding="plain"):
        self.legacy_aliases = legacy_aliases
        super().__init__(limit=limit, fallback=True)
        if binding not in {"plain", "seen", "coarse"}:
            raise ValueError("unsupported binding")
        self.binding = binding
        self.method_sites = set()
        self.lookup = {}
        for site, name, closed in decisions:
            verdict = admit(site, name, lens, closed=closed)
            self.stats["consulted"] += 1
            if not verdict.accepted:
                self.stats["excluded " + verdict.reason] += 1
                continue
            fn = lens.defs[verdict.target]
            path = fn.module + ":" + fn.name.removeprefix(fn.module + ".")
            at = full_span(site.host.name, site.node)
            if at in self.lookup:
                raise ValueError("Repeated source anchor")
            self.lookup[at] = path
            if binding != "plain" and _binding(fn, site, lens):
                self.method_sites.add(at)

    def _take(self, raw, stmt, slot, symbols, intern, norm):
        targets, equivalent = spellings(symbols, raw)
        if equivalent and not self.legacy_aliases:
            self.stats["equivalent spelling"] += 1
            targets = targets[:1]
        if len(targets) != 1:
            self.stats["ambiguous or missing symbol"] += 1
            return None
        cand = SeedCandidateDTO(slot, stmt, targets[0], "OpenSeed")
        receipt = self.gate.verify_and_prepare_seed(
            cand, ProductLatticeVal.bottom(), symbols, intern, norm
        )
        if not receipt.accepted:
            self.stats["symbol rejected"] += 1
            return None
        return receipt, targets[0]

    def adjust(self, at, receipt):
        if at in self.method_sites:
            self.stats["method proposals"] += 1
            return request_method(receipt, coarse=self.binding == "coarse")
        return receipt

    def propose_verified_seeds(self, ports, symbols, intern, norm):
        eligible = anchors(ports, intern)
        aligned = owners(symbols, eligible)
        routed = {}
        for at, name in sorted(self.lookup.items()):
            if len(routed) >= self.limit:
                self.stats["cap_reached"] += 1
                break
            if len(aligned[at]) != 1:
                self.stats["no unique open anchor"] += 1
                continue
            q, stmt = aligned[at][0]
            slot = eligible[stmt]
            candidate = self._take(name, stmt, slot, symbols, intern, norm)
            if candidate is not None:
                receipt, canonical = candidate
                routed[slot] = self.adjust(at, receipt)
                self.stats["source verified"] += 1
                self.decisions.append((q, at[1], stmt, slot, canonical, True, "source"))
        others = [p for p in ports if p[0] not in routed]
        limit = self.limit
        self.limit -= len(routed)
        try:
            fallback = (
                super().propose_verified_seeds(others, symbols, intern, norm) if self.limit else ()
            )
        finally:
            self.limit = limit
        return (*routed.values(), *fallback)


def spellings(symbols, raw):
    names = (raw, "src." + raw)
    resolved = {name: symbols.resolve_qualname(name) for name in names}
    targets = [q for q in names if resolved[q] is not None]
    same = len(targets) == 2 and len(set(resolved.values())) == 1
    return targets, same
