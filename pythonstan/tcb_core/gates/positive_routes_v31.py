"""Read an exact allocation across at most three grounded method calls.

An extra positive witness may originate in a different split method. Its
receiver, entry, version and live values must be proved independently. All
entry routes become lifetime dependencies of the single-use dispatch.
"""
from __future__ import annotations

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import callable_use_v31 as cb, property_guard_v31 as guard
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.lattice import intern_table as ids


class Evidence(dict):
    """A forkable slot snapshot plus the routes which give those slots meaning."""

    def __init__(self):
        super().__init__()
        self.routes = set()

    def update(self, other):
        super().update(other)
        self.routes.update(getattr(other, "routes", ()))

    def copy(self):
        other = Evidence()
        other.update(self)
        return other


def version(ctx, unit, slot, incoming):
    require(slot is not None)
    frames = ctx.s._frames
    if incoming is None:
        require(unit.scope_id not in frames.scopes and slot not in frames.mapping)
        require(frames.public_peer(slot) is None)
        return slot
    uid, bit, _, _ = incoming
    require(uid == unit.scope_id and frames.owner.get(slot) == uid and slot in frames.mapping)
    require(guard.available(ctx, unit))
    return frames.version(slot, bit)


def live(ctx, unit, slot, incoming, watch):
    values = ctx.read(version(ctx, unit, slot, incoming), watch)
    require(not values.v_heur and values.v_exact)
    return values.v_exact


def _caller(ctx, unit, site, watch, trail):
    require(site in ctx.by_stmt)
    host, call = ctx.by_stmt[site]
    require(isinstance(call, ir.IRCallStmt) and ctx.signed(host.qualname) is host)
    require(unit.param_sig)
    require(any(e.provenance == "Exact" and e.callee_qualname == unit.qualname
                for e in ctx.s._calls_by_stmt.get(site, ())))
    incoming = entry(ctx, host, watch, trail)
    slot = ctx.slots._slot_map.get(ids.make_call_target_slot_desc(site))
    targets = live(ctx, host, slot, incoming, watch)
    atoms = [ctx.slots.get_atom(i) for i in targets]
    require(len(atoms) <= 4)
    return _receiver(ctx, unit, call, atoms)


def _receiver(ctx, unit, call, atoms):
    matches = [b for b in atoms if b.qualname == unit.qualname]
    require(len(matches) == 1)
    target = matches[0]
    if target.kind is ids.AtomKind.FUNCTION:
        module = ctx.s._scopes.get(unit.parent_scope_id)
        require(module and module.kind is ir.ScopeKind.MODULE)
        binding = ctx.single(module, unit.qualname.rsplit(".", 1)[-1])
        require(isinstance(binding, ir.IRFuncDef) and not binding.decorator_vars)
        require(binding.child_scope_id == unit.scope_id and compatible(unit.param_sig, call, False))
        return None
    require(target.kind is ids.AtomKind.BOUND_METHOD and target.receiver_atom is not None)
    require(compatible(unit.param_sig, call, True))
    return target.receiver_atom


def entry(ctx, unit, watch, trail=()):
    f, uid = ctx.s._frames, unit.scope_id
    if uid not in f.scopes:
        return None
    require(uid not in trail and len(trail) < 3 and guard.available(ctx, unit))
    bit = int(uid in f.active)
    sites = ctx.property_routes.get((uid, bit), ())
    # Prefer a direct, unversioned caller. Do not union incompatible entries.
    for site in sorted(sites, key=lambda i: _priority(ctx, i))[:4]:
        branch = watch.copy()
        try:
            atom = _caller(ctx, unit, site, branch, (*trail, uid))
        except Refused:
            continue
        watch.update(branch)
        watch.routes.add((uid, bit, site))
        return uid, bit, site, atom
    raise Refused


def _priority(ctx, site):
    return (site not in ctx.by_stmt or ctx.by_stmt[site][0].scope_id in ctx.s._frames.scopes, site)


def origin(ctx, atom, watch):
    desc = ctx.slots.get_atom(atom)
    require(desc.kind is ids.AtomKind.INSTANCE and desc.alloc_stmt_id in ctx.by_stmt)
    unit, call = ctx.by_stmt[desc.alloc_stmt_id]
    if unit.scope_id not in ctx.s._frames.scopes:
        return (*cb._origin(ctx, atom, watch), None)
    require(isinstance(call, ir.IRCallStmt) and ctx.signed(unit.qualname) is unit)
    incoming = entry(ctx, unit, watch)
    slot = ctx.slots._slot_map.get(ids.make_call_target_slot_desc(call.stmt_id))
    targets = live(ctx, unit, slot, incoming, watch)
    name = desc.class_qualname
    require(len(targets) == 1)
    require(ctx.slots.get_atom(next(iter(targets))) == ids.AtomDescriptor(ids.AtomKind.CLASS, name))
    require(live(ctx, unit, ctx.anchor(call), incoming, watch).contains(atom))
    require(any(e.provenance == "Exact" and e.callee_qualname == name
                for e in ctx.s._calls_by_stmt.get(call.stmt_id, ())))
    return unit, call, name, incoming


def initializer(ctx, unit, call, parent, watch):
    """Pin a class invocation that supplies self to a split initializer.

    A normal constructor has a class at its target, not a bound method.
    The caller has proved the exact allocation with origin. Require the
    second edge and the routed instance independently at the very same site.
    """
    f, uid = ctx.s._frames, unit.scope_id
    require(guard.available(ctx, unit))
    if uid not in f.scopes:
        return None
    bit, site = int(uid in f.active), call.stmt_id
    require(ctx.slots.get_atom(parent).alloc_stmt_id == site)
    require((uid, site, bit) in f.routes and unit.qualname.endswith(".__init__"))
    require(any(e.provenance == "Exact" and e.callee_qualname == unit.qualname
                for e in ctx.s._calls_by_stmt.get(site, ())))
    require(compatible(unit.param_sig, call, True))
    incoming = (uid, bit, site, parent)
    sig = ctx.lens.defs[unit.qualname].node.args
    args = sig.posonlyargs + sig.args
    require(args and live(ctx, unit, ctx.source(unit, args[0].arg), incoming, watch).contains(parent))
    watch.routes.add(incoming[:3])
    return incoming


def _index(ctx):
    """Build once per verification pass. Synthetic entry is never a source."""
    if not hasattr(ctx, "plain_incoming"):
        index = {}
        for site, calls in ctx.s._calls_by_stmt.items():
            if site not in ctx.by_stmt:
                continue
            for edge in calls:
                if edge.provenance == "Exact":
                    index.setdefault(edge.callee_qualname, set()).add(site)
        ctx.plain_incoming = index
    return ctx.plain_incoming


def establish(ctx, unit, watch):
    """Recover an actual parameter even if this function has no split frame.

    No parameter can be justified by the public union alone. Minus one marks
    a dependency on a concrete unversioned call, never a third frame version.
    """
    uid = unit.scope_id
    require(uid not in ctx.s._frames.scopes and uid not in ctx.s._frames.external)
    sites = _index(ctx).get(unit.qualname, ())
    for site in sorted(sites, key=lambda i: _priority(ctx, i))[:4]:
        if ctx.by_stmt[site][0] is unit:
            continue
        branch = watch.copy()
        try:
            atom = _caller(ctx, unit, site, branch, (uid,))
        except Refused:
            continue
        watch.update(branch)
        watch.routes.add((uid, -1, site))
        return site, atom
    raise Refused
