"""Check and publish terminal implicit calls using signed source and the current operands."""

from __future__ import annotations

from collections import defaultdict
from time import process_time_ns

from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.indirection_v31.protocol_proof import Scanner
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.property_families_v31 import existing_slot
from pythonstan.tcb_core.gates.recent_object_v31 import Refused as Missing
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, numbers, require
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_lexical_v31 import permitted
from pythonstan.tcb_core.gates.witness_routes_v31 import Direction, production_view
from pythonstan.tcb_core.gates.witness_table_v31 import Event
from pythonstan.tcb_core.lattice import intern_table as ids


def parse(q):
    require(len(q.members) == 3 and q.members[0] == "path=implicit", "channel")
    _, t, x = q.members
    require(
        permitted(q.scope, family._public) and t.startswith("target=") and family._public(t[7:]),
        "name",
    )
    require(
        x.startswith("trace=") and len(x) == 70 and set(x[6:]) <= set("0123456789abcdef"), "address"
    )
    d = Direction(q.scope, numbers(q.subject), t[7:], "implicit", x[6:])
    require(d.query() == q, "encoding")
    return d


def _entries(w, requests):
    keys = defaultdict(list)
    sites = defaultdict(set)
    targets = defaultdict(set)
    for u in w.units.values():
        keys[norm(u.qualname)].append(u)
    for d in requests:
        if len(keys[d.host]) != 1 or len(keys[d.target]) != 1:
            continue
        host = keys[d.host][0]
        target = keys[d.target][0]
        if host.qualname in w.lens.ambiguous or target.qualname in w.lens.ambiguous:
            continue
        sites[host.scope_id].add(d.span)
        targets[host.scope_id, d.span].add(target.qualname)
    focus = {
        st.stmt_id
        for uid, spans in sites.items()
        for st in w.units[uid].stmts
        if _span(st) in spans
    }

    def select(x, c):
        if x.root.direct:
            return True
        names = targets[x.owner.scope_id, _span(x.op.stmt)]
        return c + "." + x.op.name in names

    return focus, select


def matches(w, requests, count):
    result = {}
    focus, select = _entries(w, requests)
    if not focus:
        return result
    view = production_view(w, count)
    index = Scanner(view)
    for r in index.scan(focus, select):
        d, _ = r.identify(view)
        if d in requests:
            result[d] = None if d in result else r
    count.update({"implicit_" + k: v for k, v in index.count.items()})
    return result


def _classes(w, place):
    # A closed point can veto a hypothesis even if its atom is a built-in
    # with no allocation summary. Never materialize a slot just to ask.
    _, uid, name = place
    if w.ctx is None:
        return None
    try:
        slot = existing_slot(w.ctx, w.units[uid], name)
    except Missing:
        return None
    value = w.ctx.s.get_slot_val(slot)
    if not value.v_exact or not value.is_closed_exact():
        return None
    result = set()
    for ident in value.v_exact:
        a = w.ctx.s._intern.get_atom(ident)
        if a.kind is ids.AtomKind.INSTANCE and a.class_qualname:
            result.add(a.class_qualname)
    return result


def _operands(engine, r):
    w = engine.world
    ev = engine.ev
    x = r.need
    for place in x.root.uses:
        known = _classes(w, place)
        if known is None and place in ev.known:
            known = {c for _, _, c, _ in ev.anchors.get(place, ())}
        if known is not None:
            require(r.receiver in known, "closed_receiver")
    if x.container:
        for place in x.container.uses:
            known = _classes(w, place)
            if known is not None:
                require(x.container.name in known, "closed_container")
            elif place in ev.known:
                raise Refused("container_identity")


def _outer(engine, x):
    d = x.op
    st = d.stmt
    site = st.stmt_id
    if d.role == "builtin":
        full = "builtins." + st.func_var
        # Even an open direct call can refer to a shadowing global. A
        # pristine source is sufficient only on an otherwise unresolved path.
        if site not in engine.ev.closed and not any(
            s == site and t != full for s, t in engine.ev.exact
        ):
            return
        ctx = engine.world.ctx
        require(ctx is not None and (site, full) in engine.ev.exact, "builtin")
        require(
            {e.callee_qualname for e in ctx.s._calls_by_stmt.get(site, ())} == {full},
            "ambiguous_builtin",
        )
        return
    if site in engine.ev.closed and x.container and x.container.method:
        name = x.container.name + "." + x.container.method
        ctx = engine.world.ctx
        require(
            ctx
            and (site, name) in engine.ev.exact
            and {e.callee_qualname for e in ctx.s._calls_by_stmt.get(site, ())} == {name},
            "dictionary_method",
        )
        return
    require(site not in engine.ev.closed, "closed_site")


def admit(engine, index, r):
    require(r is not None, "unavailable")
    w = engine.world
    x = r.need
    site = x.op.stmt.stmt_id
    u, st = w.layout[site]
    target = r.member.scope
    require(u is x.owner and st is x.op.stmt and w.units[target.scope_id] is target, "identity")
    require(site not in u.compiler_only_dispatch_ids and r.receiver in w.classes, "location")
    require(
        all(w.layout[s][0].module_qualname not in engine.ev.polluted for _, s, _ in r.steps()),
        "pollution",
    )
    _outer(engine, x)
    _operands(engine, r)
    key = (site, target.scope_id)
    if key in engine.table.events or (site, target.qualname) in engine.ev.exact:
        return "covered"
    proof = Origin(None, None, index, tuple(Step(s, o, n) for o, s, n in r.steps()))
    engine.table.events[key] = Event(
        site,
        u.scope_id,
        target.scope_id,
        "producer_implicit_" + x.action,
        Receiver(r.receiver, None),
        proof,
    )
    return "accepted"


def release(engine, pairs, count):
    t = process_time_ns()
    queued = defaultdict(list)
    for i, q in pairs:
        try:
            queued[parse(q)].append(i)
        except Refused as e:
            count["producer_refused"] += 1
            count["implicit_reject_" + str(e)] += 1
    requests = {d: p[0] for d, p in queued.items() if len(p) == 1}
    repeated = sum(len(p) for p in queued.values() if len(p) > 1)
    count["implicit_reject_duplicate"] += repeated
    count["producer_refused"] += repeated
    result = matches(engine.world, requests, count)
    for d, i in requests.items():
        try:
            state = admit(engine, i, result.get(d))
        except Refused as e:
            state = "refused"
            count["implicit_reject_" + str(e)] += 1
        count["producer_" + state] += 1
        count["implicit_" + state] += 1
    count["implicit_cpu_ns"] += process_time_ns() - t
