"""OpenSeed v2 recovery. Dispatch candidates may enter only their owning call anchor.

Analyzer callbacks receive no observations, scorer or expected-answer map. The ordinary
symbol gate still admits the returned atom as V_H only. A static dispatch hint can
guide the choice but can neither close an open call nor prune any exact target.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.symbol_index_gate import SymbolIndexGate
from pythonstan.tcb_core.lattice.intern_table import AtomKind
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.protocols import SeedCandidateDTO
from pythonstan.untrusted_llm.clue_sanitizer import SanitizedCluePack, validate_qualname_format
from pythonstan.untrusted_llm.offline_seed import DispatchIndex
from pythonstan.untrusted_llm.symbol_menu_indexer import SessionSymbolSearchIndex


@dataclass(frozen=True, slots=True)
class Route:
    slot: int
    stmt: int
    scope: str
    line: int
    menu: tuple[str, ...]
    evidence_count: int


def anchors(ports, intern):
    """Reject conflicting or versioned bindings, even if a propagated statement matches."""
    owners = {}
    for slot in sorted({s for s, _, _ in ports}):
        sd = intern.get_slot(slot)
        if sd.kind.value != "CallTargetAnchor" or sd.version_tag:
            continue
        owners[sd.owner_id] = slot if sd.owner_id not in owners else None
    return {k: s for k, s in owners.items() if s is not None}


def profile(p, sym):
    return dict(
        name=p.canon,
        kind=p.kind.value,
        short=p.short,
        ancestors=sorted(p.anc),
        atom=sym.resolve_qualname(p.canon),
    )


def route_rows(index, ports, clues):
    """Compute the original deterministic Top-20 and retrieve line-aligned dispatch names."""
    eligible = anchors(ports, index._intern)
    slots = {}
    data = dict(profiles=[profile(p, index._sym) for p in index.profiles], slots=slots)
    rank = DispatchIndex(data)
    visited = set()
    for slot, stmt, _ in index.select_prioritized_sites(ports):
        if stmt not in eligible or stmt in visited or stmt not in index._stmt_owner:
            continue
        sc, st = index._stmt_owner[stmt]
        if type(st).__name__ != "IRCallStmt":
            continue
        ctx = index._resolve_site(slot, stmt)
        if ctx is None or getattr(ctx[2], "stmt_id", None) != stmt:
            continue
        result = index.build_site_menu_request(slot, stmt, clues)
        if result is None:
            continue
        sd = index._intern.get_slot(slot)
        slots[str(slot)] = [sd.kind.value, sd.owner_id, sd.key_label, sd.version_tag]
        row = dict(
            slot=slot,
            stmt=stmt,
            scope=sc.qualname,
            kind="IRCallStmt",
            focus_stmt=stmt,
            request=result[0].user_prompt,
        )
        ranked = rank.propose(row)
        visited.add(stmt)
        yield Route(
            eligible[stmt],
            stmt,
            sc.qualname,
            st.span.start_line,
            tuple(ranked["candidate_menu"]),
            len(ranked["dispatch_hints"]),
        )


def method_names(symbols):
    """A fallback symbol lacks the mandatory receiver request for any class method."""
    scopes = [symbols.get_scope_unit(sid) for sid in symbols.scope_ids_in_project()]
    owners = {s.scope_id for s in scopes if s.kind is ir.ScopeKind.CLASS}
    return {s.qualname for s in scopes if s.parent_scope_id in owners}


def requires_binding(name, methods, symbols, intern):
    atom = symbols.resolve_qualname(name)
    if atom is None:
        return False
    desc = intern.get_atom(atom)
    return desc.kind is AtomKind.FUNCTION and desc.qualname in methods


class RoutedSeed:
    """Selector with a hard cap. The static arm uses one dispatch-evidenced candidate per call."""

    def __init__(self, choices=None, *, limit=128, clues=None, fallback=False, skip_unbound=False):
        self.skip_unbound = skip_unbound
        self.choices = choices
        self.limit = limit
        self.clues = clues or SanitizedCluePack((), ())
        self.fallback = fallback
        self.stats = Counter()
        self.decisions = []
        self.gate = SymbolIndexGate()

    def select(self, route):
        if self.choices is not None:
            value = self.choices.get((route.scope, route.line, route.stmt))
            if value is not None and value in route.menu:
                return value
            if not self.fallback:
                return None
        return route.menu[0] if route.evidence_count and route.menu else None

    def propose_verified_seeds(self, ports, symbols, intern, norm):
        out = []
        index = SessionSymbolSearchIndex(symbols, intern)
        methods = method_names(symbols) if self.skip_unbound else set()
        for route in route_rows(index, ports, self.clues):
            self.stats["routed"] += 1
            if len(out) >= self.limit:
                self.stats["cap_reached"] += 1
                break
            name = self.select(route)
            if not name or not validate_qualname_format(name):
                self.stats["abstained"] += 1
                continue
            if methods and requires_binding(name, methods, symbols, intern):
                self.stats["unbound fallback skipped"] += 1
                continue
            cand = SeedCandidateDTO(route.slot, route.stmt, name, "OpenSeed")
            receipt = self.gate.verify_and_prepare_seed(
                cand, ProductLatticeVal.bottom(), symbols, intern, norm
            )
            self.decisions.append(
                (route.scope, route.line, route.stmt, route.slot, name, receipt.accepted)
            )
            self.stats["verified" if receipt.accepted else "rejected"] += 1
            if receipt.accepted:
                out.append(receipt)
        return tuple(out)
