"""Verify a typed manager use on the current publication. Only emit terminal H."""

from __future__ import annotations

from collections import defaultdict
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.indirection_v31.field_publication import _open, _operand
from pythonstan.tcb_core.gates.indirection_v31.with_context import Scanner, one
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, numbers, require
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_routes_v31 import (
    Direction,
    identify,
    production_view,
    signed_target,
    symbol,
)
from pythonstan.tcb_core.gates.witness_table_v31 import Event, var
from pythonstan.tcb_core.lattice import intern_table as ids


def parse(q):
    require(len(q.members) == 3 and q.members[0] == "path=context", "channel")
    _, t, x = q.members
    require(t.startswith("target=") and symbol(q.scope) and symbol(t[7:]), "symbol")
    require(
        x.startswith("trace=") and len(x) == 70 and set(x[6:]) <= set("0123456789abcdef"), "address"
    )
    d = Direction(q.scope, numbers(q.subject), t[7:], "context", x[6:])
    require(d.query() == q, "encoding")
    return d


def _method(engine, c):
    """The distinct METHOD_EVENT question must have passed at this exact statement."""
    u, call = c.use.unit, c.use.call
    site = call.stmt_id
    w = engine.world
    found = {w.name(q) for _, s, q in engine.matches if s == site and w.name(q)}
    require(found == {c.method}, "premise")
    pair = engine._method(u, call, c.method)
    require(pair and pair[1] == c.method.rpartition(".")[0], "receiver")
    _operand(engine, u, pair[0])
    # The returned direct class must already be independently established.
    op = one((x for x in c.row.path if x.operation == "constructor_call"), "construction")
    exact = {q for s, q in engine.ev.exact if s == op.site}
    require(op.site in engine.ev.closed and exact == {c.cls, op.symbol}, "construction")
    if w.ctx is not None:
        ctx = w.ctx
        slot = ctx.slots._slot_map.get(ids.make_call_target_slot_desc(op.site))
        require(slot is not None and slot not in ctx.s._suspended_coarse_edges, "stale-class")
        value = ctx.s.get_slot_val(slot)
        require(not value.v_heur and not value.omega_open and len(value.v_exact) == 1, "class-slot")
        atom = ctx.s._intern.get_atom(next(iter(value.v_exact)))
        require(atom.kind is ids.AtomKind.CLASS and atom.qualname == c.cls, "class-atom")


def _path(engine, c, names):
    w = engine.world
    ctx = w.ctx
    for op, site, _ in c.row.path:
        u, st = w.layout[site]
        require(names[norm(u.qualname)] == [u] and u.qualname not in w.lens.ambiguous, "owner")
        require(
            u.module_qualname not in engine.ev.polluted
            and u.module_qualname not in w.tainted
            and site not in u.compiler_only_dispatch_ids,
            "module",
        )
        if ctx is not None:
            pair = ctx.by_stmt.get(site)
            require(
                pair
                and pair[0] is u
                and pair[1] is st
                and ctx.signed(u.qualname) is u
                and ctx.s._scopes.get(u.scope_id) is u,
                "stale",
            )
        if op in {"holder-field", "receiver-field", "method-read"}:
            require(isinstance(st, ir.IRLoadAttr), "operand")
            _operand(engine, u, st.base_var)
            _operand(engine, u, st.target)


def _open_site(engine, stmt):
    site = stmt.stmt_id
    require(site not in engine.ev.closed, "closed")
    if engine.world.ctx is not None:
        _open(engine.world.ctx, ids.make_call_target_slot_desc(site))


def admit(engine, index, c, names):
    require(c is not None, "missing")
    w = engine.world
    row, use = c.row, c.use
    if w.ctx is not None:
        require(w.ctx.s.settled_publication(), "unsettled")
    _path(engine, c, names)
    host, op = w.layout[row.statement]
    require(
        host is use.unit
        and host.qualname == row.caller
        and (op is use.enter or op is use.exit)
        and _span(op) == row.span
        and len(row.path) <= 64
        and signed_target(row),
        "endpoint",
    )
    target = one(names[norm(row.target)], "target")
    require(
        w.classes.get(c.cls) is w.units.get(target.parent_scope_id)
        and target.qualname == row.target
        and w.name(row.target) == row.target,
        "protocol",
    )
    if w.ctx is not None:
        require(w.ctx.signed(row.target) is target, "target")
    _open_site(engine, use.call)
    _open_site(engine, use.enter)
    if op is use.exit:
        _open_site(engine, op)
    read = w.single(host, use.call.func_var)
    require(isinstance(read, ir.IRLoadAttr), "method")
    for raw in (use.call.func_var, use.enter.ctx_var, read.base_var):
        require(var(host.scope_id, raw) not in engine.ev.blocked, "blocked")
        _operand(engine, host, raw)
    if c.method:
        _method(engine, c)
    key = row.statement, target.scope_id
    if key in engine.table.events or (row.statement, row.target) in engine.ev.exact:
        return "covered"
    steps = tuple(Step(sid, op, label) for op, sid, label in row.path)
    engine.table.events[key] = Event(
        row.statement,
        host.scope_id,
        target.scope_id,
        "producer_" + row.family,
        Receiver(c.cls, None),
        Origin(None, None, index, steps),
    )
    return "accepted"


def release(engine, pairs, count):
    start = process_time_ns()
    questions = defaultdict(list)
    for i, q in pairs:
        try:
            questions[parse(q)].append(i)
        except Refused as exc:
            count["producer_refused"] += 1
            count["producer_context_" + str(exc)] += 1
    pending = {d: v[0] for d, v in questions.items() if len(v) == 1}
    n = sum(len(v) for v in questions.values() if len(v) > 1)
    count["producer_refused"] += n
    count["producer_context_duplicate"] += n
    if not pending:
        return
    w = engine.world
    view = production_view(w, count)
    scan = Scanner(view)
    found = {}
    for claim in scan.scan():
        d, _ = identify(view, "context", claim.row)
        if d in pending:
            found[d] = None if d in found else claim
    names = defaultdict(list)
    for u in w.units.values():
        names[norm(u.qualname)].append(u)
    count.update({"producer_context_" + k: v for k, v in scan.stats.items()})
    count["producer_context_enumerated"] += len(scan.rows)
    for d, i in pending.items():
        try:
            state = admit(engine, i, found.get(d), names)
        except Refused as exc:
            count["producer_context_reject_" + str(exc)] += 1
            state = "refused"
        count["producer_" + state] += 1
        count["producer_context_" + state] += 1
    count["producer_context_cpu_ns"] += process_time_ns() - start
