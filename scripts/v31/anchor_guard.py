"""A diagnostic, expression-specific filter ahead of the ordinary native source adapter.

Only simple facts from the settled pre-admission revision are retained. No labels,
semantic claims, added candidates, or modified solver instructions enter here.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from hashlib import sha256

from scripts.v31.native_report import fingerprint

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice.intern_table import SlotId
from pythonstan.untrusted_llm.native_links_v31 import LinkedSeed, full_span, ir_span
from pythonstan.untrusted_llm.routed_seed import anchors


@dataclass(frozen=True, slots=True)
class Anchor:
    stmt: int
    slot: int
    ranked: bool
    exact: int
    heuristic: int
    ports: int
    exact_edge: bool

    def reason(self):
        if not self.ports:
            return "closed_or_empty"
        if self.exact:
            return "exact_atom"
        if self.exact_edge:
            return "exact_edge"
        if not self.ranked:
            return "unavailable"
        return "open"


def unversioned(intern):
    members = defaultdict(list)
    for slot in map(SlotId, range(intern.slot_count())):
        item = intern.get_slot(slot)
        if item.kind.value == "CallTargetAnchor" and not item.version_tag:
            members[item.owner_id].append(slot)
    return {k: v[0] for k, v in members.items() if len(v) == 1}


def inventory(view, intern, ports):
    current = view.settled_publication()
    if current is None or view._budget_exhausted:
        return {}
    available = anchors(ports, intern)
    exact = {s for s, edge in view.call_edges_by_statement() if edge.provenance == "Exact"}
    result = {}
    for sid, slot in unversioned(intern).items():
        value = view.get_slot_val(slot)
        result[sid] = Anchor(
            sid,
            slot,
            available.get(sid) == slot,
            len(value.v_exact),
            len(value.v_heur),
            len(value.omega_open),
            sid in exact,
        )
    if current is not view.settled_publication():
        return {}
    return result


def locations(symbols):
    calls = defaultdict(list)
    for sid in symbols.scope_ids_in_project():
        scope = symbols.get_scope_unit(sid)
        for stmt in scope.stmts:
            if isinstance(stmt, ir.IRCallStmt):
                calls[ir_span(scope.qualname, stmt)].append(stmt.stmt_id)
    return calls


def decision(rows, states):
    if len(rows) != 1:
        return dict(reason="ambiguous_span", stmt=None)
    sid = rows[0]
    state = states.get(sid)
    if state is None or state.stmt != sid:
        return dict(reason="no_unique_anchor", stmt=sid)
    return dict(reason=state.reason(), **asdict(state))


def configure(root, arm, rule, offers):
    assert arm in ("S2", "O2") and rule == "coarse"
    lens = Lens(root, legacy_locations=True)
    if lens.digest != offers["source"]:
        raise ValueError("Unexpected source digest")
    index = {sha256(c.site.encode()).hexdigest()[:14]: c for c in lens.calls.values()}
    if len(index) != len(lens.calls):
        raise ValueError("Ambiguous source key")
    name = "static" if arm == "S2" else "model"
    proposals = [
        (row["key"], index[row["key"]], row[name], row["protected"]) for row in offers["offers"]
    ]
    return Controlled(lens, proposals, rule)


class Controlled:
    """One solver invocation, one read-only observation, one ordinary injector."""

    def __init__(self, lens, proposals, rule):
        self.lens = lens
        self.proposals = proposals
        self.rule = rule
        self.used = False
        self.evidence = {}
        self.facts = None
        self.decisions = []
        self.stats = {}

    def inspect(self, native):
        def observe(view, intern):
            ports = native(view, intern)
            if self.facts is not None:
                raise RuntimeError("Expected a single global pass")
            self.facts = inventory(view, intern, ports)
            return ports

        return observe

    def filter_rows(self, symbols):
        by_span = locations(symbols)
        inputs = []
        for key, site, target, blocked in self.proposals:
            if blocked:
                at = full_span(site.host.name, site.node)
                x = decision(by_span.get(at, ()), self.facts or {})
                self.evidence[key] = dict(offered=bool(target), **x)
                blocked = x["reason"] != "open"
            if target:
                inputs.append((site, target, blocked))
        return inputs

    def propose_verified_seeds(self, ports, symbols, intern, norm):
        if self.used:
            raise RuntimeError("Reusing a solver-local guard")
        self.used = True
        decisions = self.filter_rows(symbols)
        adapter = LinkedSeed(self.lens, decisions, binding=self.rule)
        receipts = adapter.propose_verified_seeds(ports, symbols, intern, norm)
        self.stats = adapter.stats
        self.decisions = adapter.decisions
        return receipts

    def report(self):
        assert self.facts is not None and self.used
        return dict(
            items=self.evidence,
            initial=fingerprint([asdict(self.facts[k]) for k in sorted(self.facts)]),
            anchors=len(self.facts),
        )
