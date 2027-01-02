"""Optional replay-only checks for installed members. No state mutation."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import NamedTuple

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_routes_v31 as native
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, numbers, require
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_table_v31 import Event, var
from pythonstan.tcb_core.options import ContractKind

from pythonstan.tcb_core.gates.indirection_v31.installation_routes import (
    ACCESS,
    CALL,
    access_reason,
    channel,
    project,
)


class Audit(NamedTuple):
    addresses: dict
    counts: Counter


class Plan(NamedTuple):
    events: tuple
    counts: Counter


def identify(w, row):
    return native.identify(w, channel(row), row)[0]


def audit(w, rows):
    """Encode only signed and unambiguous proposals from the source projection."""
    index = {}
    count = Counter()
    for row in rows:
        route = channel(row)
        if not row.family.startswith("Installed.") or row.level != "structural":
            count["diagnostic"] += 1
            continue
        reason = access_reason(w, row) if route == ACCESS else native.reason(w, row)
        if reason or not native.signed_target(row):
            count["refused_" + (reason or "unsigned")] += 1
            continue
        key = identify(w, row)
        if key in index:
            count["ambiguous"] += 1
            index[key] = None
        else:
            index[key] = row
    valid = {k: v for k, v in index.items() if v is not None}
    count.update(k.channel for k in valid)
    count["addressable"] = len(valid)
    return Audit(valid, count)


def request(q):
    require(
        q.kind is ContractKind.CHAIN_EVENT and type(q.members) is tuple and len(q.members) == 3,
        "members",
    )
    require(type(q.scope) is str and type(q.subject) is str, "direction")
    method, target, proof = q.members
    require(type(method) is str and method in ("path=" + ACCESS, "path=" + CALL), "channel")
    require(
        type(target) is str
        and target.startswith("target=")
        and native.symbol(target[7:])
        and native.symbol(q.scope),
        "symbol",
    )
    require(
        type(proof) is str
        and len(proof) == 70
        and proof.startswith("trace=")
        and set(proof[6:]) <= set("0123456789abcdef"),
        "trace",
    )
    key = native.Direction(q.scope, numbers(q.subject), target[7:], method[5:], proof[6:])
    require(key.query() == q, "encoding")
    return key


def focus(w, requests):
    names = defaultdict(list)
    for u in w.units.values():
        names[norm(u.qualname)].append(u)
    selected = defaultdict(set)
    for key in requests:
        if (
            key.channel not in (ACCESS, CALL)
            or len(names[key.host]) != 1
            or len(names[key.target]) != 1
        ):
            continue
        selected[names[key.host][0].scope_id].add((key.span, key.channel))
    result = set()
    for uid, points in selected.items():
        u = w.units[uid]
        for st in u.stmts:
            if isinstance(st, ir.IRCallStmt):
                route = CALL
            elif isinstance(st, (ir.IRLoadAttr, ir.IRStoreAttr)):
                route = ACCESS
            else:
                continue
            if st.stmt_id not in u.compiler_only_dispatch_ids and (_span(st), route) in points:
                result.add(st.stmt_id)
    return result


def resolve(w, requests, count):
    sites = focus(w, requests)
    if not sites:
        return {}
    # Production requests may have been made without test modules. Use
    # the identical IR units for proposal generation. All event checks
    # continue to refer to the current, unrestricted world.
    view = native.production_view(w, count)
    proposals = project(view, sites)
    count["enumerated"] += len(proposals.rows)
    for k, n in proposals.stats.items():
        count["source_" + k] += n
    checked = audit(view, proposals.rows)
    count.update(checked.counts)
    return {k: v for k, v in checked.addresses.items() if k in requests and identify(w, v) == k}


def _event(engine, row, idx):
    require(row is not None, "unavailable")
    w = engine.world
    require(len(w.keys.get(row.target, ())) == 1, "target_identity")
    require(row.statement in w.layout, "identity")
    check = access_reason(w, row) if channel(row) == ACCESS else native.reason(w, row)
    require(check is None and native.signed_target(row), "source")
    u, st = w.layout[row.statement]
    site = st.stmt_id
    (target,) = w.keys[row.target]
    require(target.kind is ir.ScopeKind.FUNCTION, "target")
    require(site not in engine.ev.closed, "closed")
    key = st.func_var if isinstance(st, ir.IRCallStmt) else st.base_var
    require(var(u.scope_id, key) not in engine.ev.known, "closed_operand")
    if isinstance(st, (ir.IRCallStmt, ir.IRLoadAttr)) and st.target:
        require(var(u.scope_id, st.target) not in engine.ev.known, "closed_result")
    require(
        (site, target.scope_id) not in engine.table.events
        and (site, target.qualname) not in engine.ev.exact,
        "covered",
    )
    require(not any(s == site for s, _ in engine.ev.exact), "other_exact")
    require(not any(s == site for s, _ in engine.table.events), "other_event")
    links = [s.symbol for s in row.path if s.operation == "descriptor" and s.site == site]
    if channel(row) == ACCESS and not links:
        links = [s.symbol for s in row.path if s.operation == "access-receiver" and s.site == site]
    parent = w.units.get(target.parent_scope_id)
    fallback = parent.qualname if parent and parent.kind is ir.ScopeKind.CLASS else target.qualname
    require(len(links) <= 1, "unverified_receiver")
    actor = links[0] if links else fallback
    trace = tuple(Step(x.site, x.operation, x.symbol) for x in row.path)
    proof = Origin(None, None, idx, trace)
    return Event(
        site, u.scope_id, target.scope_id, "producer_" + row.family, Receiver(actor, None), proof
    )


def prepare(engine, queries, *, enabled=False):
    """Rebuild every requested source path. Never admit an event into the engine."""
    counts = Counter()
    todo = {}
    duplicates = set()
    if not enabled or engine.table.stop:
        return Plan((), counts)
    for idx, q in enumerate(queries):
        if (
            q.kind is not ContractKind.CHAIN_EVENT
            or type(q.members) is not tuple
            or not q.members
            or q.members[0] not in ("path=" + ACCESS, "path=" + CALL)
        ):
            continue
        counts["requested"] += 1
        try:
            key = request(q)
            if key in todo:
                duplicates.add(key)
            todo[key] = idx
        except Refused as ex:
            counts["denied_" + str(ex)] += 1
    for key in duplicates:
        del todo[key]
    counts["duplicate_keys"] = len(duplicates)
    if not todo:
        return Plan((), counts)
    rows = resolve(engine.world, todo, counts)
    locations = Counter(r.statement for r in rows.values())
    events = []
    for key, idx in todo.items():
        try:
            row = rows.get(key)
            require(row is not None, "unavailable")
            require(locations[row.statement] == 1, "competing")
            ev = _event(engine, row, idx)
            require(
                not ev.exact
                and ev.receiver.ident is None
                and ev.proof.request == idx
                and ev.proof.allocation is None
                and ev.proof.anchor is None,
                "authority",
            )
            events.append(ev)
        except Refused as ex:
            counts["denied_" + str(ex)] += 1
    counts["accepted"] = len(events)
    return Plan(tuple(events), counts)
