"""Resolve constructor callback requests against this publication's IR, with terminal H only."""

from __future__ import annotations

from collections import defaultdict
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.indirection_v31.field_callback import Scanner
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
    require(len(q.members) == 3 and q.members[0] == "path=carrier", "channel")
    _, t, x = q.members
    require(t.startswith("target=") and symbol(q.scope) and symbol(t[7:]), "symbol")
    require(
        x.startswith("trace=") and len(x) == 70 and set(x[6:]) <= set("0123456789abcdef"), "address"
    )
    d = Direction(q.scope, numbers(q.subject), t[7:], "carrier", x[6:])
    require(d.query() == q, "encoding")
    return d


def _open(ctx, key):
    slot = ctx.slots._slot_map.get(key)
    if slot is None:
        return
    require(slot not in ctx.s._suspended_coarse_edges, "suspended")
    value = ctx.s.get_slot_val(slot)
    require(not value.v_exact or value.v_heur or value.omega_open, "closed_slot")


def _operand(engine, u, raw):
    # ev.known alone omits slots from mixed frames. Read existing slots
    # without interning a descriptor or manufacturing any positive evidence.
    require(var(u.scope_id, raw) not in engine.ev.known, "closed_operand")
    ctx = engine.world.ctx
    if ctx is None:
        return
    cell = dict((*u.cell_bindings, *u.free_bindings)).get(raw)
    if cell is not None:
        key = ids.SlotDescriptor(ids.SlotKind.CELL, cell, "")
    elif u.param_sig and raw in ctx.s._parameters(u.param_sig):
        key = ids.SlotDescriptor(ids.SlotKind.PARAM, u.scope_id, raw)
    else:
        owner = ctx.module[u.module_qualname] if raw in u.global_vars else u
        key = ids.make_var_slot_desc(owner.scope_id, raw)
    _open(ctx, key)


def _check(engine, claim, names):
    require(claim is not None, "missing")
    w = engine.world
    row, target = claim.row, claim.target
    if w.ctx is not None:
        require(w.ctx.s.settled_publication(), "unsettled")
    host, call = w.layout[row.statement]
    require(
        isinstance(call, ir.IRCallStmt)
        and _span(call) == row.span
        and call.stmt_id == row.statement
        and host.qualname == row.caller
        and names[norm(row.caller)] == [host],
        "location",
    )
    require(
        w.units[target.scope_id] is target
        and target.kind is ir.ScopeKind.FUNCTION
        and target.qualname == row.target
        and signed_target(row),
        "target",
    )
    require(
        host.qualname not in w.lens.ambiguous
        and row.level == "conditional"
        and 1 <= len(row.path) <= 64,
        "structure",
    )
    # Repeated @getter/@setter names are pinned to two distinct IRFuncDef
    # identities. A third occurrence or a normalized alias is never eligible.
    same = names[norm(target.qualname)]
    if len(same) != 1 or target.qualname in w.lens.ambiguous:
        require(
            len(same) == 2
            and all(
                t.qualname == target.qualname and t.parent_scope_id == target.parent_scope_id
                for t in same
            )
            and row.family in {"carrier.setter", "carrier.descriptor"}
            and any(x.operation == "setter-member" for x in row.path),
            "conflict",
        )
    for action, site, _ in row.path:
        unit, st = w.layout[site]
        if w.ctx is not None:
            pair = w.ctx.by_stmt.get(site)
            require(
                pair
                and pair[0] is unit
                and pair[1] is st
                and w.ctx.s._scopes.get(unit.scope_id) is unit,
                "stale",
            )
        require(
            unit.module_qualname not in w.tainted
            and unit.module_qualname not in engine.ev.polluted
            and symbol(norm(unit.module_qualname))
            and site not in unit.compiler_only_dispatch_ids,
            "module",
        )
        if action == "callback-declaration":
            require(
                isinstance(st, ir.IRFuncDef)
                and st.child_scope_id == target.scope_id
                and target.parent_scope_id == unit.scope_id,
                "declaration",
            )
        if action in {"callback-read", "bound-member", "receiver-read", "descriptor", "carried"}:
            require(isinstance(st, ir.IRLoadAttr), "read")
            _operand(engine, unit, st.base_var)
            _operand(engine, unit, st.target)
        if action == "descriptor-bind":
            require(site not in engine.ev.closed, "closed_descriptor")
            _operand(engine, unit, st.func_var)
    require(row.statement not in engine.ev.closed, "closed")
    _operand(engine, host, call.func_var)
    if w.ctx is not None:
        _open(w.ctx, ids.make_call_target_slot_desc(row.statement))
    return host


def admit(engine, index, claim, names):
    host = _check(engine, claim, names)
    row, target = claim.row, claim.target
    key = row.statement, target.scope_id
    if key in engine.table.events or (row.statement, row.target) in engine.ev.exact:
        return "covered"
    parent = engine.world.units.get(target.parent_scope_id)
    name = parent.qualname if parent and parent.kind is ir.ScopeKind.CLASS else target.qualname
    steps = tuple(Step(sid, op, label) for op, sid, label in row.path)
    engine.table.events[key] = Event(
        row.statement,
        host.scope_id,
        target.scope_id,
        "producer_" + row.family,
        Receiver(name, None),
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
            count["producer_carrier_" + str(exc)] += 1
    pending = {d: v[0] for d, v in questions.items() if len(v) == 1}
    n = sum(len(v) for v in questions.values() if len(v) > 1)
    count["producer_refused"] += n
    count["producer_carrier_duplicate"] += n
    if not pending:
        return
    w = engine.world
    view = production_view(w, count)
    scan = Scanner(view)
    found = {}
    for claim in scan.scan():
        d, _ = identify(view, "carrier", claim.row)
        if d in pending:
            found[d] = None if d in found else claim
    names = defaultdict(list)
    for u in w.units.values():
        names[norm(u.qualname)].append(u)
    count.update({"producer_carrier_" + k: v for k, v in scan.stats.items()})
    count["producer_carrier_enumerated"] += len(scan.results)
    count["producer_carrier_native_binds"] += scan.stats["native_trials"]
    for d, i in pending.items():
        try:
            state = admit(engine, i, found.get(d), names)
        except Refused as exc:
            count["producer_carrier_reject_" + str(exc)] += 1
            state = "refused"
        count["producer_" + state] += 1
        count["producer_carrier_" + state] += 1
    count["producer_carrier_cpu_ns"] += process_time_ns() - start
