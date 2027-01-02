"""Ground each demand in a distinct real call and an existing allocation."""

from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    demand_names_v31 as names,
    demand_packing_v31 as packing,
    demand_sites_v31 as sites,
    demand_super_v31 as dispatch,
    property_families_v31 as families,
    property_order_v31 as mro,
)
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.global_base.call_bind_processor import BoundArgument
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value


@dataclass(frozen=True, slots=True)
class Physical:
    instance: ids.AtomId
    allocation: ir.IRCallStmt
    anchor: ids.SlotId
    order: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Entry:
    activation: packing.Activation
    sites: tuple[int, ...]
    watch: dict


def first(unit):
    sig = unit.param_sig
    names = (*sig.posonly_params, *sig.pos_or_kw_params)
    require(names)
    return names[0]


def _allocated(ctx, host, st, cls, watch):
    node = sites.syntax(ctx, host, st)
    head = families.spelling(node.func).partition(".")[0]
    if host.kind is ir.ScopeKind.FUNCTION:
        require(head not in host.local_vars | host.free_vars and head in host.global_vars)
    require(names.resolve(ctx, host.module_qualname, node.func, watch) == cls)
    item = sites.constraint(ctx, host, st)
    ident = sites.atom(ctx, item.src_slot, watch)
    require(ctx.slots.get_atom(ident) == ids.AtomDescriptor(ids.AtomKind.CLASS, cls))
    sites.edge(ctx, host, st, cls)
    return ident


def _initializer(ctx, host, st, order, receiver, watch, prior):
    init = dispatch.method(ctx, order, "__init__", watch)
    if init is None:
        require(not st.pos_args and not st.kw_args)
        return None
    target = init.scope
    sites.edge(ctx, host, st, target.qualname)
    return packing.bind(ctx, host, st, target, receiver, watch, prior)


def _physical(ctx, argument, watch, discarded=None):
    require(argument.producers and not argument.value.v_heur and len(argument.value.v_exact) == 1)
    ident = ids.AtomId(next(iter(argument.value.v_exact)))
    desc = ctx.slots.get_atom(ident)
    require(desc.kind is ids.AtomKind.INSTANCE and desc.class_qualname)
    require(desc.alloc_stmt_id in ctx.by_stmt and desc.alloc_stmt_id >= 0)
    require(not ctx.slots.get_context(desc.heap_context_id))
    host, op = ctx.by_stmt[desc.alloc_stmt_id]
    require(isinstance(op, ir.IRCallStmt))
    cls = _allocated(ctx, host, op, desc.class_qualname, watch)
    require(ctx.s._constructed_instances.get(ident) == cls)
    anchor = ctx.anchor(op)
    if discarded is None:
        require(anchor is not None and op.target and ctx.single(host, op.target) is op)
        require(sites.atom(ctx, anchor, watch, closed=False) == ident)
        source = sites.variable(ctx, host, op.target)
        require(
            argument.producers == (source,)
            and sites.atom(ctx, source, watch, closed=False) == ident
        )
        require(watch[source] == argument.value)
        sites.allocation_ports(ctx, watch[source], op.stmt_id)
        sites.allocation_ports(ctx, watch[anchor], op.stmt_id)
    else:
        require(op.target is None and anchor is None and discarded in argument.producers)
        anchor = discarded
    order = dispatch.order(ctx, desc.class_qualname, watch)
    require(order and order[0] == desc.class_qualname)
    mro.concrete(ctx, order)
    return Physical(ident, op, anchor, order)


def physical(ctx, argument, watch, activation=None):
    """A live allocation and a separately checked constructor application."""
    discarded = None
    if activation and activation.target.qualname.endswith(".__init__"):
        entry = activation.ingress
        if entry.target is None and ctx.anchor(entry) is None:
            param = sites.variable(ctx, activation.target, first(activation.target))
            if argument.producers == (param,):
                require(dict(activation.plan.named)[first(activation.target)] is argument)
                discarded = param
    proof = _physical(ctx, argument, watch, discarded)
    if discarded is not None:
        require(proof.allocation is activation.ingress)
    host, op = ctx.by_stmt[proof.allocation.stmt_id]
    _initializer(ctx, host, op, proof.order, argument, watch, None)
    return proof


def _constructed(ctx, unit, host, st, watch, prior):
    anchor = ctx.anchor(st)
    discarded = None
    if anchor is None:
        # A bare expression has no result slot. Its actual constructor
        # receiver must be present in this initializer at that exact site.
        require(st.target is None)
        discarded = sites.variable(ctx, unit, first(unit))
        current = sites.read(ctx, discarded, watch)
        matches = [t for t in current.v_exact if ctx.slots.get_atom(t).alloc_stmt_id == st.stmt_id]
        require(len(matches) == 1)
        arg = BoundArgument(Value.from_exact_atom(matches[0]), (discarded,))
    else:
        require(st.target is not None)
        raw = sites.variable(ctx, host, st.target)
        arg = BoundArgument(sites.read(ctx, raw, watch), (raw,))
    proof = _physical(ctx, arg, watch, discarded)
    require(proof.allocation is st)
    activation = _initializer(ctx, host, st, proof.order, arg, watch, prior)
    require(activation and activation.target is unit)
    require(packing.current(ctx, unit, first(unit), activation, watch) is arg)
    return activation


def _bound(ctx, unit, host, st, item, ident, node, watch, prior):
    require(isinstance(node.func, ast.Attribute))
    load = ctx.single(host, st.func_var)
    require(isinstance(load, ir.IRLoadAttr) and load.attr_name == node.func.attr)
    require(ctx.uses[host.scope_id, st.func_var] == [st])
    receiver = packing._ordinary(ctx, host, load.base_var, load, prior, watch)
    proof = physical(ctx, receiver, watch)
    require(ctx.slots.get_atom(ident).receiver_atom == proof.instance)
    # The source, method producer and callee must agree on one dispatch.
    # A foreign open port on a method value is not the receiver extension.
    owner = sites.read(ctx, sites.variable(ctx, host, load.base_var), watch)
    require(owner.v_exact.contains(proof.instance))
    for slot in (ctx.anchor(load), sites.variable(ctx, host, st.func_var), item.src_slot):
        require(sites.atom(ctx, slot, watch, closed=False) == ident)
        require(watch[slot].omega_open.issubset(owner.omega_open))
    member = dispatch.method(ctx, proof.order, load.attr_name, watch)
    require(member and member.scope is unit)
    activation = packing.bind(ctx, host, st, unit, receiver, watch, prior)
    require(dict(activation.plan.named).get(first(unit)) is receiver)
    return activation, receiver, proof


def _incoming(ctx, unit, host, st, watch):
    sites.clean(ctx, unit, st.stmt_id)
    sites.function(ctx, unit)
    sites.edge(ctx, host, st, unit.qualname)
    node = sites.syntax(ctx, host, st)
    item = sites.constraint(ctx, host, st)
    ident = sites.atom(ctx, item.src_slot, watch, closed=False)
    return node, item, ident


def _entry(ctx, unit, host, st, watch, prior):
    node, item, ident = _incoming(ctx, unit, host, st, watch)
    target = ctx.slots.get_atom(ident)
    if target.kind is ids.AtomKind.CLASS:
        require(unit.qualname.endswith(".__init__"))
        return _constructed(ctx, unit, host, st, watch, prior)
    require(target.qualname == unit.qualname)
    if target.kind is ids.AtomKind.BOUND_METHOD:
        activation, receiver, _ = _bound(ctx, unit, host, st, item, ident, node, watch, prior)
        require(packing.current(ctx, unit, first(unit), activation, watch) is receiver)
        return activation
    require(target.kind is ids.AtomKind.FUNCTION and not watch[item.src_slot].omega_open)
    require(isinstance(node.func, ast.Name) and node.func.id == st.func_var)
    require(unit.qualname == host.module_qualname + "." + st.func_var)
    return packing.bind(ctx, host, st, unit, None, watch, prior)


class Entries:
    """Enumerate ingress sites independently, with no site-only success cache."""

    def __init__(self, ctx, count):
        self.ctx = ctx
        self.count = count
        self.incoming = defaultdict(set)
        for site, rows in ctx.s._calls_by_stmt.items():
            if site >= 0 and site in ctx.by_stmt:
                for row in rows:
                    if row.provenance == "Exact":
                        self.incoming[row.callee_qualname].add(site)

    def _prior(self, host, trail):
        if host.kind is ir.ScopeKind.MODULE:
            yield None, (), {}
        elif host.kind is ir.ScopeKind.FUNCTION:
            for entry in self.paths(host, trail):
                yield entry.activation, entry.sites, entry.watch.copy()

    def paths(self, unit, trail=()):
        if unit.scope_id in trail or len(trail) >= 3:
            return
        ctx = self.ctx
        remaining = 32
        incoming = self.incoming.get(unit.qualname, ())
        if len(incoming) > remaining:
            self.count["demand_trimmed_ingresses"] += len(incoming) - remaining
        for site in sorted(incoming)[:remaining]:
            host, call = ctx.by_stmt[site]
            if not isinstance(call, ir.IRCallStmt):
                continue
            for prior, via, watch in self._prior(host, (*trail, unit.scope_id)):
                self.count["demand_entry_checks"] += 1
                try:
                    activation = _entry(ctx, unit, host, call, watch, prior)
                except Refused:
                    self.count["demand_entry_refused"] += 1
                else:
                    yield Entry(activation, (*via, site), watch)
                remaining -= 1
                if not remaining:
                    self.count["demand_entry_limit"] += 1
                    return
