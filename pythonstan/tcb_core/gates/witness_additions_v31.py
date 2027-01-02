"""Independent conditional supplements to a revision-local event map."""

from __future__ import annotations

from time import process_time_ns

from pythonstan.tcb_core.gates import (
    witness_carrier2_v31 as carrier,
    witness_split_v31 as split,
    witness_ctor_v31 as ctor,
    witness_family_v31 as family,
    witness_nested_query_v31 as nested,
    witness_protocol_v31 as protocol,
    witness_surface_v31 as surface,
)
from pythonstan.tcb_core.options import ContractKind


def choices(plan):
    """Reject duplicate site records and malformed requests as a unit per site."""
    rows = {}
    duplicate = set()
    for q in plan.queries:
        if q.kind != ContractKind.FAMILY_EVENT:
            continue
        parts = q.subject.split(".")
        if len(parts) != 4 or any(
            not s.isascii() or not s.isdecimal() or len(s) > 9 for s in parts
        ):
            continue
        key = (family.norm(q.scope), tuple(int(s) for s in parts))
        if key in rows:
            duplicate.add(key)
        else:
            rows[key] = q.members
    return {key: row for key, row in rows.items() if key not in duplicate}


def access(engine):
    started = process_time_ns()
    flow = surface.Local(engine.world, engine.ev, family._public)
    flow.populate()
    if not flow.table.stop:
        flow.demands()
    if not flow.table.stop:
        for k, e in flow.emit("natural"):
            if k not in engine.table.events:
                engine.table.events[k] = e
                flow.count["added"] += 1
    flow.count["cpu_ns"] = process_time_ns() - started
    engine.table.count.update({"access_" + k: v for k, v in flow.count.items()})


def release(engine, plan):
    """Final pass. Never discard a primary event or take physical authority."""
    tbl = engine.table
    if tbl.stop:
        return
    before = dict(tbl.events)
    family.release(engine, choices(plan))
    access(engine)
    protocol.release(engine, nominal=True)
    ctor.release(engine, nominal=True)
    nested.release(engine, plan)
    from pythonstan.tcb_core.gates import ordered_use_v31
    ordered_use_v31.release(engine, plan)
    from pythonstan.tcb_core.gates.indirection_v31 import receiver_use
    receiver_use.release(engine, plan)
    split.release(engine, family._public)
    carrier.release(engine, None, allow=family._public)
    if any(tbl.events.get(k) != v for k, v in before.items()):
        raise ValueError("An auxiliary policy changed an existing dispatch")
    for (sid, tid), ev in tbl.events.items():
        if (sid, tid) in before:
            continue
        host, _ = engine.world.layout[sid]
        if (
            ev.site != sid
            or host.scope_id != ev.host
            or ev.target != tid
            or ev.exact
            or ev.receiver.ident is not None
            or ev.proof.anchor is not None
            or sid in engine.ev.closed
            or sid in host.compiler_only_dispatch_ids
        ):
            raise ValueError("Invalid conditional event")
    tbl.count["terminal_added"] = len(tbl.events) - len(before)
