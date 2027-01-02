"""Positive-only private CLASS invocation at an existing native return call.

The caller supplies a checked, signed factory proof.  This module grants no
authority to claim a CLASS or forge a constructor.  Each accepted proof family
is explicitly allowlisted, then independently re-derived at settlement.
An existing native instance at the same return and destination makes a
second heap context redundant. Its insertion can invalidate the first path.
"""

from __future__ import annotations

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    direct_factory_v31 as direct,
    property_guard_v31 as guard,
    registry_proof_v31 as registry,
)
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.global_base import scoped_runtime_v31 as runtime
from pythonstan.tcb_core.global_base.constraints_stmts import ConstraintKind, InclusionConstraint
from pythonstan.tcb_core.global_base.contract_store import Write
from pythonstan.tcb_core.global_base.scoped_runtime_v31 import (
    _PREFIX as _PREFIX,
    DIRECT as DIRECT,
    FAMILIES as FAMILIES,
    FAMILY as FAMILY,
    Active as Active,
    Scoped as Scoped,
    _direct_layouts as _direct_layouts,
    _token as _token,
    active as active,
    add as add,
    dispatch as dispatch,
    release as release,
    reserved as reserved,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value


def _original(ctx, site, scope):
    s = ctx.s
    require(scope not in s._frames.scopes | s._frames.external)
    native_calls = [
        item
        for item in s._dynamic
        if item.kind is ConstraintKind.CALL
        and item.stmt_id == site
        and item.scope_id == scope
        and not reserved(s, item.src_slot)
    ]
    require(len(native_calls) == 1)
    (item,) = native_calls
    require(item.src_slot is not None and item.dst_slot is not None)
    require(item.anchor_slot == item.dst_slot)
    require(s._intern.get_slot(item.src_slot) == ids.make_call_target_slot_desc(site))
    require(s._intern.get_slot(item.dst_slot) == ids.make_anchor_slot_desc(site))
    require(not item.synthetic_entry and not item.provenance_bit and item.generator_body is None)
    require(
        site not in s._operator_sites and s._frames.live(item) and not s._frames.conditional(item)
    )
    require(
        item.dst_slot not in s._suspended_coarse_edges
        and item.src_slot not in s._suspended_coarse_edges
    )
    return item


def _family(p):
    if type(p) is registry.Proof:
        return FAMILY, registry.derive
    if type(p) is direct.Proof:
        return DIRECT, direct.derive
    raise Refused


def _receiver(s, p, slots):
    """Only the checked allocation may supply an explicit factory argument."""
    receiver = s._intern.get_atom(p.receiver)
    holder = s._constructed_instances.get(p.receiver)
    require(holder is not None and receiver.alloc_stmt_id == p.holder_site)
    require(
        s._intern.get_atom(holder)
        == ids.AtomDescriptor(ids.AtomKind.CLASS, receiver.class_qualname)
    )
    args = () if p.argument is None else ((p.argument, False),)
    if args:
        require(
            p.argument in slots
            and slots[p.argument].v_exact == Value.from_exact_atom(p.receiver).v_exact
        )
        require(s._intern.get_slot(p.argument) == ids.make_anchor_slot_desc(p.holder_site))
    return args


def _class_binding(s, p, slots):
    require(
        all(not s._intern.get_slot(i).version_tag and i not in s._frames.mapping for i in slots)
    )
    require(s._intern.get_slot(p.class_slot).kind is ids.SlotKind.VAR)
    require(s._intern.get_slot(p.class_slot).owner_id in s._scopes)
    require(s._scopes[s._intern.get_slot(p.class_slot).owner_id].kind is ir.ScopeKind.MODULE)
    require(p.class_slot in slots and slots[p.class_slot].is_closed_exact())


def _active_call(s, p, uid, expected):
    """Match ordinary live metadata without copying its callee operand."""
    active_items = [
        it
        for it in s._dynamic
        if it.stmt_id == p.construct
        and it.scope_id == uid
        and it.kind is ConstraintKind.CALL
        and it.provenance_bit == expected
        and active(s, it) is None
        and s._frames.live(it)
    ]
    require(len(active_items) == 1)
    (item,) = active_items
    return item


def _direct(ctx, p, slots):
    """Use only CALL shape from a live version, never its pooled operand."""
    s = ctx.s
    uid, bit, site = p.entry
    require(uid == p.factory and site == p.invocation and Write._current(s, p.entry))
    require(p.construct not in s._operator_sites)
    args = _receiver(s, p, slots)
    _class_binding(s, p, slots)
    expected = int(bit == 1)
    item = _active_call(s, p, uid, expected)
    require(not item.synthetic_entry and item.generator_body is None and not item.kw_arg_slots)
    require(not s._frames.conditional(item) and len(item.pos_arg_slots) == len(args))
    require(all(not star for _, star in item.pos_arg_slots))
    return InclusionConstraint(
        ConstraintKind.CALL,
        p.construct,
        uid,
        None,
        None,
        pos_arg_slots=args,
        provenance_bit=expected,
    )


def _layouts(s, p, sources):
    result = runtime._layouts(s, p, sources)
    require(result is not None)
    return result


def _returned(ctx, p, family, slots, sources):
    s = ctx.s
    if family == FAMILY:
        require(p.entry == (p.factory, -1, p.invocation))
        returned = _original(ctx, p.construct, p.factory)
        require(not returned.pos_arg_slots and not returned.kw_arg_slots)
        require(not s._slot(returned.src_slot).v_heur and not s._slot(returned.dst_slot).v_heur)
        for slot in (returned.src_slot, returned.dst_slot):
            slots[slot] = s._slot(slot)
        _layouts(s, p, sources)
    else:
        returned = _direct(ctx, p, slots)
        graph, base_slots = s._class_graph(p.child)
        require(p.child in graph and len(graph) == 2)
        sources.update(base_slots)
        checked = _direct_layouts(s, p)
        for owner, bases in graph.items():
            require(checked._constructor_layout(owner, bases, sources) is not None)
    return returned


def _destination(ctx, p):
    s = ctx.s
    require(p.destination not in dict(p.inputs) and p.destination not in s.contracts.by_slot)
    invocation = _original(ctx, p.invocation, p.writer)
    require(invocation.dst_slot == p.destination)
    dest = s._slot(p.destination)
    require(dest.omega_open and not dest.v_heur)
    # An independently propagated constructor result already discharges the
    # transport obligation. Do not clone its heap and invalidate a dependent
    # caller by widening the same live return. Other call sites stay eligible.
    require(
        not any(
            s._constructed_instances.get(i) == p.child
            and s._intern.get_atom(i).alloc_stmt_id == p.construct
            for i in dest.v_exact
        )
    )


def issue(ctx, p):
    """Only a literal, directly returned class invocation has this transfer."""
    family, _ = _family(p)
    s = ctx.s
    require(ctx.slots.get_atom(p.child).kind is ids.AtomKind.CLASS)
    require(p.inputs and all(not v.v_heur for _, v in p.inputs))
    require(dict(p.inputs)[p.class_slot].v_exact.contains(p.child))
    require(p.prerequisites and p.entry)
    _destination(ctx, p)
    slots = dict(p.inputs)
    sources = set()
    returned = _returned(ctx, p, family, slots, sources)
    for slot in sources:
        require(not s._slot(slot).v_heur and not s._intern.get_slot(slot).version_tag)
        slots[slot] = s._slot(slot)
    # This private producer is deliberately invisible to public call-target
    # slot aggregators. Only native binder output can become a public edge.
    descriptor = ids.SlotDescriptor(
        ids.SlotKind.VERSIONED_PROD, p.construct, "scoped-class", _token(p)
    )
    private = s._intern.intern_slot(descriptor)
    require(private not in s._frames.mapping and s._frames.public_peer(private) is None)
    return Scoped(
        family,
        private,
        Value.from_exact_atom(p.child),
        tuple(sorted(slots.items())),
        entry=p.entry,
        prerequisites=p.prerequisites,
        proof=p,
        returned=returned,
    )


def authorize(store, s, w):
    """Typed branch only. Neither arbitrary writes nor transferable receipts."""
    ctx = getattr(store, "_scoped_index", None)
    if not (type(w) is Scoped and ctx is not None and ctx.s is s):
        return False
    try:
        family, replay = _family(w.proof)
        require(w.family == family and type(w.proof.demand) is int)
        with guard.sweep(ctx):
            p = replay(ctx, w.proof.demand)
            expected = issue(ctx, p)
        require(w == expected and w.inputs_current(s) and store._adds_support(s, w))
    except Refused:
        return False
    store.count("scoped_authorized")
    return True


def commit(s, claims, fp):
    """Replay scoped proofs in claim order within the original settlement.

    Ordinary storage has no capability to approve a scoped proposal. Only
    this typed gate can publish the subset that passes its second derivation.
    """
    store = s.contracts
    if not store._ready(s, claims, fp):
        return 0
    eligible = []
    for w in claims:
        if type(w) is Scoped:
            if type(w.returned) is not InclusionConstraint:
                continue
            if type(w.proof) is not registry.Proof and type(w.proof) is not direct.Proof:
                continue
            if store._eligible_inputs(s, w) and authorize(store, s, w):
                eligible.append(w)
        elif store._eligible(s, w):
            eligible.append(w)
    return store._publish(s, store._distinct(eligible), fp)
