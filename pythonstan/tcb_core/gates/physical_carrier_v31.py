"""Enumerate bound-instance alternatives in one actual live dispatch vector."""
from __future__ import annotations
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import property_guard_v31 as guard
from pythonstan.tcb_core.gates import positive_routes_v31 as routes
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.lattice import intern_table as ids

def _parents(ctx, unit, site, watch):
    """Filter one native call anchor, never infer a target or cross a split."""
    require(site in ctx.by_stmt)
    host, call = ctx.by_stmt[site]
    require(host is not unit and ctx.signed(host.qualname) is host)
    require(isinstance(call, ir.IRCallStmt) and site not in host.compiler_only_dispatch_ids)
    require(unit.param_sig and compatible(unit.param_sig, call, True))
    require(any(e.provenance == "Exact" and e.callee_qualname == unit.qualname
                for e in ctx.s._calls_by_stmt.get(site, ())))
    via = routes.entry(ctx, host, watch, (unit.scope_id,))
    slot = ctx.slots._slot_map.get(ids.make_call_target_slot_desc(site))
    atoms = routes.live(ctx, host, slot, via, watch)
    require(len(atoms) <= 512)
    seen = set()
    for i in atoms:
        ctx.count("physical_bound_target")
        target = ctx.slots.get_atom(i)
        if target.kind is not ids.AtomKind.BOUND_METHOD or target.qualname != unit.qualname:
            continue
        parent = target.receiver_atom
        if parent is None or parent in seen:
            continue
        seen.add(parent)
        yield parent

def carriers(ctx, unit, base):
    """At most eight live entry sites, eight complete paths and no union."""
    frames, uid = ctx.s._frames, unit.scope_id
    require(guard.available(ctx, unit) and uid not in frames.external)
    plain = routes.Evidence()
    if uid in frames.scopes:
        bit = int(uid in frames.active)
        sites = ctx.property_routes.get((uid, bit), ())
    else:
        bit = -1
        sites = routes._index(ctx).get(unit.qualname, ())
        terms = guard.receivers(ctx, unit, base.base_var, plain, None)
    remaining = 8
    for site in sorted(sites, key=lambda i: routes._priority(ctx, i))[:8]:
        ctx.count("physical_entry_attempt")
        watch = plain.copy()
        try:
            for parent in _parents(ctx, unit, site, watch):
                branch = watch.copy()
                via = None if bit == -1 else (uid, bit, site, parent)
                try:
                    if via is None:
                        require(terms.contains(parent))
                    else:
                        guard.receivers(ctx, unit, base.base_var, branch, via)
                except Refused:
                    continue
                branch.routes.add((uid, bit, site))
                yield parent, via, branch
                remaining -= 1
                if not remaining:
                    return
        except Refused:
            continue
