"""Conditional contribution-hook lookups on a dynamic class operand.

A verified installation path is necessary. An unresolved operand from an
actual call, formal, iteration, field or subscription may denote a compatible
class. That final association remains an explicit hypothesis in every result.
The registration and its live allocation have the same guards as direct reads.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from hashlib import sha256
from json import dumps

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    witness_registered_descriptor_v31 as hooks,
    witness_routes_v31 as routes,
)
from pythonstan.tcb_core.gates.indirection_v31 import lookup
from pythonstan.tcb_core.gates.indirection_v31.protocol_operand import Roots
from pythonstan.tcb_core.gates.indirection_v31.route_labels import stable
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, require
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_table_v31 import Event


@dataclass(frozen=True, slots=True)
class Reading:
    event: Event
    install: hooks.Installed
    root: object

    @property
    def inputs(self):
        return self.install.class_inputs


def identify(w, row):
    event = row.event
    st = w.layout[event.site][1]
    steps = []
    for s in event.proof.path:
        u, op = w.layout[s.site]
        steps.append((s.operation, norm(u.qualname), type(op).__name__, _span(op), norm(s.symbol)))
    steps = list(stable(steps))
    labels = ("classuse/v1", row.install.field, steps)
    digest = sha256(dumps(labels, separators=(",", ":")).encode()).hexdigest()
    d = routes.Direction(
        norm(w.units[event.host].qualname),
        _span(st),
        norm(w.units[event.target].qualname),
        "classuse",
        digest,
    )
    return d, steps


def _eligible(w, u):
    return (
        u.kind is ir.ScopeKind.FUNCTION
        and hooks._unique(w, u)
        and routes.symbol(norm(u.qualname))
        and routes.symbol(norm(u.module_qualname))
    )


def _operand(roots, u, op, fields):
    if isinstance(op, ir.IRLoadAttr) and op.attr_name in fields:
        node = roots.expression(u, op, ast.Attribute)
        if not node or not isinstance(node.ctx, ast.Load) or node.attr != op.attr_name:
            return
        if isinstance(node.value, ast.Name):
            if node.value.id != op.base_var:
                return
        else:
            prev = roots.w.single(u, op.base_var)
            if prev is None or _span(prev) != _span(node.value):
                return
        root = roots.inspect(u, op.base_var, op)
        if root:
            yield op.attr_name, root
    elif isinstance(op, ir.IRCallStmt) and op.func_var in ("getattr", "hasattr"):
        for demand in lookup._builtins(roots, u, op):
            if demand.key in fields and demand.op.name == demand.key:
                yield demand.key, demand.root


class Scanner:
    def __init__(self, w):
        self.w = w
        self.stats = Counter()
        self.by = defaultdict(list)
        if not hooks._possible(w):
            return
        self.registry = r = hooks.Inventory(w)
        self.roots = Roots(w, r.i.chain)
        for (owner, name), rec in sorted(r.installed.items()):
            if not name.isidentifier() or name.startswith("__"):
                continue
            seq = self._honor(owner, name, rec)
            if seq:
                self.by[name].append((rec, seq))

    def _honor(self, owner, name, rec):
        w = self.w
        if not all(_eligible(w, u) for u in (rec.getter, rec.wrapper)):
            return
        if not hooks._unique(w, w.classes[owner]):
            return
        if any(self.registry.i.replaced(owner, k) for k in (name, "__class__", "__bases__")):
            return
        decl = w.definitions.get(owner)
        if not decl or not hooks._basis(w, *decl):
            return
        path = (Step(decl[1].stmt_id, "registered_owner", owner), *rec.path)
        return self.registry._extended(path, rec)

    def _route(self, u, op, root, rec, support):
        target = rec.getter
        if target is u or root.direct or root.kind == "first":
            return
        if not root.uses or len(root.steps) > 6:
            return
        path = (
            *support,
            *(Step(st, "operand_" + kind, name) for kind, st, name in root.steps),
            Step(op.stmt_id, "possible_registered_class", rec.owner),
            Step(op.stmt_id, "bind", target.qualname),
        )
        if len(path) > hooks.Table.depth:
            return
        if not all(hooks._basis(self.w, *self.w.layout[k.site]) for k in path):
            return
        origin = Origin(None, None, None, path)
        return Reading(
            Event(
                op.stmt_id,
                u.scope_id,
                target.scope_id,
                "conditional_classuse",
                Receiver(rec.descriptor, None),
                origin,
            ),
            rec,
            root,
        )

    def scan(self, focus=None):
        if not self.by:
            return
        for u in self.w.units.values():
            if not _eligible(self.w, u):
                continue
            for op in u.stmts:
                if focus is not None and (norm(u.qualname), _span(op)) not in focus:
                    continue
                if op.stmt_id in u.compiler_only_dispatch_ids:
                    continue
                for key, root in _operand(self.roots, u, op, self.by):
                    self.stats["operands"] += 1
                    for rec, seq in self.by[key]:
                        row = self._route(u, op, root, rec, seq)
                        if row:
                            yield row
                        else:
                            self.stats["unsupported"] += 1


def check(engine, row, positive):
    ev = engine.ev
    if any(v in ev.blocked or v in ev.known for v in row.root.uses):
        return "operand"
    return hooks._check(engine, row, positive)


def _current(engine):
    w, t = engine.world, engine.table
    if not w.ctx or t.stop or w.ctx.s._budget_exhausted:
        return False
    plan = w.ctx.s._plan
    if not (
        plan
        and plan.stage_one
        and plan.positive_events
        and plan.conditional_events
        and plan.contributed_descriptors
    ):
        return False
    auth = engine.transfers.auth
    revision = w.ctx.s.settled_publication()
    return (
        revision is not None
        and auth.ctx is w.ctx
        and auth.revision is revision
        and auth.ev is engine.ev
        and t.ev is engine.ev
        and t.world is w
        and auth.current()
    )


def _resolve(w, wanted, count):
    keys = Counter(norm(u.qualname) for u in w.units.values())
    focus = {(d.host, d.span) for d in wanted if keys[d.host] == keys[d.target] == 1}
    if not focus:
        return {}
    scanner = Scanner(w)
    result = {}
    for row in scanner.scan(focus):
        d, _ = identify(w, row)
        if d in wanted:
            result[d] = row if d not in result else None
    count.update({"classuse_" + k: v for k, v in scanner.stats.items()})
    return result


def _record(engine, pending, idx, row, count):
    if not row:
        return "refused"
    w = engine.world
    flag = check(engine, row, lambda v, c: hooks._positive(w.ctx, v, c))
    count["classuse_" + flag] += 1
    e = row.event
    key = e.site, e.target
    if flag == "duplicate_or_closed" or key in pending:
        return "covered"
    if flag != "admitted":
        return "refused"
    assert not e.exact and e.proof.anchor is None and e.receiver.ident is None
    pending[key] = replace(e, proof=replace(e.proof, request=idx))
    return "accepted"


def release(engine, source, count):
    if not _current(engine):
        count["producer_refused"] += len(source)
        return
    wanted = {}
    for idx, q in source:
        try:
            d = routes.Direction.request(q)
            require(d.channel == "classuse" and d not in wanted, "channel")
            wanted[d] = idx
        except Refused:
            count["producer_refused"] += 1
    found = _resolve(engine.world, wanted, count)
    pending = {}
    for d, idx in wanted.items():
        mark = _record(engine, pending, idx, found.get(d), count)
        count["producer_" + mark] += 1
    if not _current(engine):
        count["producer_accepted"] -= len(pending)
        count["producer_refused"] += len(pending)
        return
    assert not pending.keys() & engine.table.events.keys()
    engine.table.events.update(pending)
