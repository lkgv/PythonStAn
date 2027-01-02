"""Recover method use of an enclosing receiver cell in a separate IR body.

Eager comprehensions have a public caller in their enclosing frame. Deferred
generators retain their own caller. In both cases the evidence is local to the
actual invocation and carries no authority over the outer frame.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from json import dumps
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_family_v31 as family, witness_lexical_v31 as lex
from pythonstan.tcb_core.gates.indirection_v31.protocol_release import _classes
from pythonstan.tcb_core.gates.ordered_property_v31 import precedes
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, numbers, require
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_routes_v31 import Direction, production_view
from pythonstan.tcb_core.gates.witness_table_v31 import Event, var


@dataclass(frozen=True, slots=True)
class Path:
    host: object
    unit: object
    root: object
    site: family.Site
    load: object
    entry: object
    option: family.Alternative

    def steps(self):
        target = self.option.member.scope.qualname
        return (
            Step(self.entry.stmt_id, "capture_cell", self.root.qualname),
            Step(self.load.stmt_id, "lookup", self.option.cls),
            Step(self.site.call.stmt_id, "bind", target),
        )

    def identify(self, w):
        steps = []
        for step in self.steps():
            sid, action, label = step.site, step.operation, step.symbol
            u, st = w.layout[sid]
            steps.append([action, norm(u.qualname), type(st).__name__, _span(st), norm(label)])
        code = dumps([self.site.formal, self.site.label, steps], separators=(",", ":")).encode()
        return Direction(
            norm(self.host.qualname),
            _span(self.site.call),
            norm(self.option.member.scope.qualname),
            "enclosed",
            sha256(code).hexdigest(),
        ), steps


def _eager(w, u):
    parent = w.units.get(u.parent_scope_id)
    if not parent or parent.scope_id != u.eager_call_owner or not u.is_comprehension:
        return
    if (u.file_path, u.module_qualname) != (parent.file_path, parent.module_qualname):
        return
    if u.qualname != parent.qualname + lex.NESTED + "<listcomp>":
        return
    defs = [
        t
        for t in parent.stmts
        if isinstance(t, ir.IRFuncDef)
        and t.child_scope_id == u.scope_id
        and t.target_var == "<listcomp>"
    ]
    if len(defs) != 1:
        return
    definition = defs[0]
    calls = [
        t
        for t in parent.stmts
        if isinstance(t, ir.IRCallStmt)
        and t.func_var == "<listcomp>"
        and t.stmt_id in parent.compiler_only_dispatch_ids
        and _span(t) == _span(definition)
    ]
    source = w.lens.defs.get(parent.qualname)
    if len(calls) != 1 or not source:
        return
    nodes = [
        n
        for n in ast.walk(source.node)
        if isinstance(n, ast.ListComp) and _span(n) == _span(definition)
    ]
    if len(nodes) == 1:
        return parent, definition, nodes[0]


def _cell(w, u, root, raw):
    if raw not in u.free_vars or raw in u.local_vars:
        return False
    if w.binding.get((u.scope_id, raw)):
        return False
    token = dict(root.cell_bindings).get(raw)
    return raw in root.cell_vars and token is not None and token == dict(u.free_bindings).get(raw)


def _read(w, u, call, expr, raw):
    attr = expr.func
    if (
        not isinstance(attr, ast.Attribute)
        or not isinstance(attr.value, ast.Name)
        or attr.value.id != raw
    ):
        return
    if attr.attr in family._FORBID or arguments(call) is None:
        return
    load = w.single(u, call.func_var)
    if (
        not isinstance(load, ir.IRLoadAttr)
        or load.attr_name != attr.attr
        or _span(attr) != _span(load)
    ):
        return
    if load.stmt_id in u.compiler_only_dispatch_ids or not precedes(u, load, call):
        return
    if load.base_var != raw:
        alias = w.single(u, load.base_var)
        if (
            not isinstance(alias, ir.IRCopyVar)
            or alias.source != raw
            or _span(alias) != _span(attr.value)
        ):
            return
        if not precedes(u, alias, load):
            return
    return load


class Scanner:
    def __init__(self, w):
        from pythonstan.tcb_core.gates.witness_evidence_v31 import roots

        ev = roots(w.units, (), (), None, (), (), w.tainted)
        self.w = w
        self.bodies = lex.Bodies(w, ev, family._public)
        self.domain = family.Domain(w, ev, allow=family._public)
        self.count = Counter()

    def _owner(self, u):
        if u.eager_call_owner is not None:
            if row := _eager(self.w, u):
                parent, entry, node = row
                return parent, parent, entry, node
        elif len(self.w.keys[u.qualname]) == 1 and u.qualname not in self.w.lens.ambiguous:
            node = self.bodies.get(u)
            if node and u.scope_id in self.bodies.entries:
                return u, self.w.units[u.parent_scope_id], self.bodies.entries[u.scope_id], node

    def _visits(self, u, focus):
        record = self._owner(u)
        if not record:
            return
        host, root, entry, node = record
        physical = family._host(self.w, root)
        if not physical or not family._public(root.qualname):
            return
        raw, owner, _ = physical
        if not _cell(self.w, u, root, raw):
            return
        calls = defaultdict(list)
        for n in ast.walk(node):
            if isinstance(n, ast.Call):
                calls[_span(n)].append(n)
        for st in u.stmts:
            if (
                not isinstance(st, ir.IRCallStmt)
                or st.stmt_id in u.compiler_only_dispatch_ids
                or st.generator_body is not None
            ):
                continue
            if focus is not None and (norm(host.qualname), _span(st)) not in focus:
                continue
            found = calls.get(_span(st), ())
            if len(found) != 1:
                continue
            load = _read(self.w, u, st, found[0], raw)
            if not load:
                continue
            site = family.Site(root, st, raw, owner, None, load.attr_name, False)
            for option in self.domain.options(site):
                yield Path(host, u, root, site, load, entry, option)

    def scan(self, focus=None):
        for u in self.w.units.values():
            if (
                not u.free_vars
                or u.kind is not ir.ScopeKind.FUNCTION
                or u.module_qualname in self.w.tainted
            ):
                continue
            if u.eager_call_owner is None and lex.NESTED not in u.qualname:
                continue
            for x in self._visits(u, focus):
                if x.option.member.scope.module_qualname in self.w.tainted:
                    continue
                self.count["enumerated"] += 1
                yield x
        self.count.update(self.domain.count)


def parse(q):
    require(len(q.members) == 3 and q.members[0] == "path=enclosed", "channel")
    _, t, x = q.members
    require(
        lex.permitted(q.scope, family._public)
        and t.startswith("target=")
        and family._public(t[7:]),
        "symbol",
    )
    require(
        x.startswith("trace=") and len(x) == 70 and set(x[6:]) <= set("0123456789abcdef"), "address"
    )
    d = Direction(q.scope, numbers(q.subject), t[7:], "enclosed", x[6:])
    require(d.query() == q, "encoding")
    return d


def admit(engine, index, x):
    require(x is not None, "missing")
    w = engine.world
    site = x.site.call.stmt_id
    target = x.option.member.scope
    require(
        w.layout[site][0] is x.unit
        and w.layout[site][1] is x.site.call
        and w.units[target.scope_id] is target,
        "identity",
    )
    require(
        not any(u.module_qualname in engine.ev.polluted for u in (x.host, x.root, x.unit, target)),
        "pollution",
    )
    require(site not in engine.ev.closed, "closed")
    for u, raw in ((x.root, x.site.formal), (x.unit, x.site.formal), (x.unit, x.load.base_var)):
        place = var(u.scope_id, raw)
        known = _classes(w, place)
        if known is None and place in engine.ev.known:
            known = {c for _, _, c, _ in engine.ev.anchors.get(place, ())}
        require(known is None or x.option.cls in known, "closed_receiver")
    key = site, target.scope_id
    if key in engine.table.events or (site, target.qualname) in engine.ev.exact:
        return "covered"
    engine.table.events[key] = Event(
        site,
        x.unit.scope_id,
        target.scope_id,
        "producer_enclosed",
        Receiver(x.option.cls, None),
        Origin(None, None, index, x.steps()),
    )
    return "accepted"


def release(engine, pairs, count):
    start = process_time_ns()
    questions = defaultdict(list)
    for i, q in pairs:
        try:
            questions[parse(q)].append(i)
        except Refused as e:
            count["producer_refused"] += 1
            count["enclosed_" + str(e)] += 1
    active = {d: xs[0] for d, xs in questions.items() if len(xs) == 1}
    duplicates = sum(len(xs) for xs in questions.values() if len(xs) > 1)
    count["producer_refused"] += duplicates
    count["enclosed_duplicate"] += duplicates
    if active:
        w = production_view(engine.world, count)
        scan = Scanner(w)
        found = {}
        for x in scan.scan({(d.host, d.span) for d in active}):
            d, _ = x.identify(w)
            if d in active:
                found[d] = None if d in found else x
        count.update({"enclosed_" + k: v for k, v in scan.count.items()})
        for d, i in active.items():
            try:
                state = admit(engine, i, found.get(d))
            except Refused as e:
                count["enclosed_reject_" + str(e)] += 1
                state = "refused"
            count["producer_" + state] += 1
            count["enclosed_" + state] += 1
    count["enclosed_cpu_ns"] += process_time_ns() - start
