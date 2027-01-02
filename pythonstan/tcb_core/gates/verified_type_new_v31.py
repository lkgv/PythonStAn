"""A positive __new__ use for a fresh, privately constructed decorator class.

The trigger is an existing native class call with a current exact factory
ingress and a direct type(...) return. Preserve the class's open result and
all unrelated arguments. This proof owns no stores, closures or return facts.
"""

from __future__ import annotations

from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    demand_sites_v31 as sites,
    type_decorator_source_v31 as source,
)
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_authority_v31 import UseCertificate
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_table_v31 import Event
from pythonstan.tcb_core.global_base.call_bind_processor import BindingPlan, BoundArgument
from pythonstan.tcb_core.global_base.constraint_builder import encode_tuple_index_key
from pythonstan.tcb_core.global_base.constraints_decorators import decorator_stage
from pythonstan.tcb_core.global_base.constraints_entries import _entry_site
from pythonstan.tcb_core.global_base.contract_store import Write
from pythonstan.tcb_core.lattice import intern_table as ids


def _closed(ctx, slot, kind, name, watch):
    token = sites.atom(ctx, slot, watch)
    require(ctx.slots.get_atom(token) == ids.AtomDescriptor(kind, name))
    return token


def _copy(ctx, src, dst):
    require(ctx.s.incoming_producers(dst) == (src,))


def _bind(ctx, item, target, watch, receiver=None):
    plan = ctx.s._binder.bind_constraint_call(
        item, target.param_sig, lambda k: sites.read(ctx, k, watch), {}, bound_self=receiver
    )
    require(isinstance(plan, BindingPlan) and plan.varargs is None and plan.kwargs is None)
    args = list(dict(plan.named).values())
    if receiver is not None:
        require(args and args.pop(0) is receiver)
    require(len(args) == len(item.pos_arg_slots))
    require(
        all(
            arg.producers == (slot,) and arg.value == watch[slot] and not star
            for arg, (slot, star) in zip(args, item.pos_arg_slots, strict=True)
        )
    )
    return args


def _entry(ctx, r, watch):
    item = sites.constraint(ctx, r.host, r.invoke)
    slot = sites.variable(ctx, r.module, r.invoke.func_var)
    _copy(ctx, slot, item.src_slot)
    _closed(ctx, slot, ids.AtomKind.FUNCTION, r.factory.qualname, watch)
    require(sites.read(ctx, item.src_slot, watch) == watch[slot])
    route = r.factory.scope_id, -1, r.invoke.stmt_id
    require(Write._current(ctx.s, route))
    args = _bind(ctx, item, r.factory, watch)
    name, base, _ = (a.producers[0] for a in args)
    literal = ctx.slots.get_atom(sites.atom(ctx, name, watch))
    require(literal.kind is ids.AtomKind.CONST_STR and literal.const_val == r.name)
    require(base == sites.variable(ctx, r.module, "str") and not ctx.s.incoming_producers(base))
    parent = _closed(ctx, base, ids.AtomKind.BUILTIN_FUNC, "builtins.str", watch)
    return item, route, parent


def _construction(ctx, r, invoke, watch):
    item = sites.constraint(ctx, r.factory, r.build)
    type_slot = sites.variable(ctx, r.module, "type")
    require(not ctx.s.incoming_producers(type_slot))
    _closed(ctx, type_slot, ids.AtomKind.BUILTIN_FUNC, "builtins.type", watch)
    _copy(ctx, type_slot, item.src_slot)
    require(sites.read(ctx, item.src_slot, watch) == watch[type_slot])
    (name, _), (bases, _), (namespace, _) = item.pos_arg_slots
    key = invoke.pos_arg_slots[0][0]
    require(key in ctx.s.incoming_producers(name))
    sites.read(ctx, name, watch)
    require(all(watch[name].v_exact.contains(i) for i in watch[key].v_exact))
    result = []
    for slot, op in ((bases, r.bases), (namespace, r.namespace)):
        token = sites.atom(ctx, slot, watch)
        val = ctx.slots.get_atom(token)
        require(val.kind is ids.AtomKind.INSTANCE and val.alloc_stmt_id == op.stmt_id)
        require(val.class_qualname == "builtins." + op.alloc_kind)
        result.append(token)
    return item, *result


def _application(ctx, r):
    """Decorator lowering binds the private pre-application function slot."""
    key = r.host.scope_id, r.apply.stmt_id
    require(getattr(ctx, "demand_constraint_revision", None) is ctx.s.settled_publication())
    matches = ctx.demand_constraints.get(key, ())
    require(len(matches) == 1 and r.apply.stmt_id not in ctx.s._operator_sites)
    item = matches[0]
    require(ctx.s._frames.live(item) and not ctx.s._frames.conditional(item))
    require(not item.synthetic_entry and not item.provenance_bit and not item.kw_arg_slots)
    require(
        item.generator_body is None
        and item.src_slot == sites.slot(ctx, ids.make_call_target_slot_desc(r.apply.stmt_id))
    )
    raw = sites.variable(ctx, r.host, decorator_stage(r.definition.stmt_id, 0))
    require(item.pos_arg_slots == ((raw, False),) and not ctx.s.incoming_producers(raw))
    return item, raw


def _token(ctx, r, invoke, build, apply, name, watch):
    for item, st in ((invoke, r.invoke), (build, r.build), (apply, r.apply)):
        require(item.dst_slot == sites.slot(ctx, ids.make_anchor_slot_desc(st.stmt_id)))
    require(name == f"{r.factory.qualname}.DynType_{r.build.stmt_id}")
    value = sites.read(ctx, build.dst_slot, watch)
    token = sites.atom(ctx, build.dst_slot, watch, closed=False)
    require(
        ctx.slots.get_atom(token) == ids.AtomDescriptor(ids.AtomKind.CLASS, name, r.build.stmt_id)
    )
    sites.allocation_ports(ctx, value, r.build.stmt_id)
    created = sites.variable(ctx, r.factory, r.build.target)
    returned = sites.slot(ctx, ids.SlotDescriptor(ids.SlotKind.RET, r.factory.scope_id, "return"))
    decorator = sites.variable(ctx, r.host, r.invoke.target)
    _copy(ctx, build.dst_slot, created)
    _copy(ctx, created, returned)
    require(returned in ctx.s.incoming_producers(invoke.dst_slot))
    _copy(ctx, invoke.dst_slot, decorator)
    _copy(ctx, decorator, apply.src_slot)
    for slot in (created, returned, invoke.dst_slot, decorator, apply.src_slot):
        require(sites.read(ctx, slot, watch) == value)
    return token


def _bases(ctx, r, invoke, parent, bases, token, watch):
    """Prove the current application's lexical base before considering other entries."""
    actual = invoke.pos_arg_slots[1][0]
    cell = dict(r.factory.cell_bindings).get(r.bases.elem_vars[0])
    slot = sites.slot(ctx, ids.SlotDescriptor(ids.SlotKind.CELL, cell, ""))
    require({invoke.src_slot, actual}.issubset(ctx.s.incoming_producers(slot)))
    value = sites.read(ctx, slot, watch)
    require(sites.atom(ctx, slot, watch, closed=False) == parent)
    # Library exposure adds this factory's own external boundary to each
    # formal. The other activation cannot change the cell of this fresh
    # function. Require identical, attributable markers on name and base.
    name = sites.variable(ctx, r.factory, r.build.pos_args[0][0])
    require(watch[name].omega_open == value.omega_open)
    if value.omega_open:
        require(r.factory.scope_id in ctx.s.open_library_scopes)
        expected = ids.OpenBoundaryPort(
            ids.OpenPortKind.EXTERNAL_CALLER, _entry_site(r.factory.scope_id)
        )
        require(tuple(ctx.slots.get_port(i) for i in value.omega_open) == (expected,))
    for owner, kind, key in (
        (bases, ids.SlotKind.TUPLE_IDX, encode_tuple_index_key(0)),
        (token, ids.SlotKind.TUPLE_IDX, encode_tuple_index_key(0)),
        (token, ids.SlotKind.FIELD_CONST, "__bases__"),
    ):
        dest = sites.slot(ctx, ids.SlotDescriptor(kind, owner, key))
        _copy(ctx, slot, dest)
        require(sites.read(ctx, dest, watch) == value)
    return bool(value.omega_open)


def _methods(ctx, r, namespace, token, watch):
    kinds = set()
    for unit, decl in r.methods:
        label = decl.target_var
        src = sites.variable(ctx, r.factory, label)
        require(not ctx.s.incoming_producers(src))
        method = _closed(ctx, src, ids.AtomKind.FUNCTION, unit.qualname, watch)
        kinds.add(method)
        for owner, key in ((namespace, repr(label)), (token, label)):
            field = sites.slot(ctx, ids.make_field_slot_desc(owner, key))
            _copy(ctx, src, field)
            require(sites.read(ctx, field, watch) == watch[src])
    any_key = sites.slot(ctx, ids.make_field_slot_desc(namespace, None))
    members = sites.read(ctx, any_key, watch)
    require(members.is_closed_exact() and set(members.v_exact) == kinds)
    wildcard = ctx.slots._slot_map.get(ids.make_field_slot_desc(token, None))
    if wildcard is not None:
        value = sites.read(ctx, wildcard, watch)
        require(value.is_closed_exact() and not value.v_exact)


def _evidence(ctx, auth, r, name):
    for unit, site, symbol, closed in (
        (r.host, r.invoke, r.factory.qualname, True),
        (r.factory, r.build, "builtins.type", True),
        (r.host, r.apply, name, False),
    ):
        require(auth.live(unit, site))
        sites.edge(ctx, unit, site, symbol)
        obs = ctx.s._call_evidence.get((unit.scope_id, site.stmt_id))
        require(obs and not obs.binding_errors and bool(obs.callee_closed) == closed)
        require(not site.kw_args and site.generator_body is None and site.subscript_delete is None)
        require(
            all(
                row.provenance == "Exact" and row.callee_qualname == symbol
                for row in ctx.s._calls_by_stmt.get(site.stmt_id, ())
            )
        )
    require(auth.live(r.module, r.creation))


def _receipt(gate, auth, host, call, name):
    ctx, count = gate.ctx, gate.table.count
    require(gate.revision and gate.revision is ctx.s.settled_publication())
    require(gate.fingerprint.ast_hashes and call.stmt_id not in gate.table.ev.closed)
    r = source.authenticate(ctx, host, call)
    count["type_new_source"] += 1
    _evidence(ctx, auth, r, name)
    watch = {}
    invoke, route, parent = _entry(ctx, r, watch)
    build, bases, namespace = _construction(ctx, r, invoke, watch)
    count["type_new_factory"] += 1
    apply, raw = _application(ctx, r)
    _closed(ctx, raw, ids.AtomKind.FUNCTION, r.getter.qualname, watch)
    token = _token(ctx, r, invoke, build, apply, name, watch)
    count["type_new_class"] += 1
    projected = _bases(ctx, r, invoke, parent, bases, token, watch)
    _methods(ctx, r, namespace, token, watch)
    count["type_new_fields"] += 1
    target, definition = r.methods[0]
    receiver = BoundArgument(watch[apply.src_slot], (apply.src_slot,))
    _bind(ctx, apply, target, watch, receiver)
    units = (r.module, host, r.getter, r.factory, *(u for u, d in r.methods))
    require(not any(u.module_qualname in gate.table.ev.polluted for u in units))
    require(all(not v.v_heur and v == ctx.s.get_slot_val(k) for k, v in watch.items()))
    origin = Origin(
        apply.src_slot,
        None,
        None,
        (
            Step(r.creation.stmt_id, "class_body", host.qualname),
            Step(r.invoke.stmt_id, "decorator_factory", r.factory.qualname),
            Step(definition.stmt_id, "namespace_method", target.qualname),
            Step(r.build.stmt_id, "type_created", name),
            Step(r.definition.stmt_id, "raw_function", r.getter.qualname),
            Step(call.stmt_id, "bind_new", target.qualname),
        ),
    )
    event = Event(
        call.stmt_id,
        host.scope_id,
        target.scope_id,
        "verified_type_new",
        Receiver(name, token, "class"),
        origin,
    )
    support = (
        (r.invoke.stmt_id, r.factory.qualname),
        (r.build.stmt_id, "builtins.type"),
        (call.stmt_id, name),
    )
    receipt = UseCertificate(
        "FreshDecoratorNew",
        event,
        gate.fingerprint,
        gate.revision,
        tuple(sorted(watch.items())),
        (route,),
        support,
        tuple((u.scope_id, u) for u in units),
    )
    require(receipt.current(ctx.s))
    count["type_new_projected" if projected else "type_new_closed_base"] += 1
    return receipt


def release(gate, auth):
    """Consider only native exact dynamic-class applications in class bodies."""
    ctx, table = gate.ctx, gate.table
    if table.stop or ctx.s._budget_exhausted:
        return
    start = process_time_ns()
    for site, name in sorted(table.ev.exact):
        if (
            site < 0
            or site in table.ev.closed
            or site not in ctx.by_stmt
            or not name.rpartition(".")[2].startswith("DynType_")
        ):
            continue
        host, call = ctx.by_stmt[site]
        if host.kind is not ir.ScopeKind.CLASS or not isinstance(call, ir.IRCallStmt):
            continue
        table.count["type_new_candidates"] += 1
        if table.count["type_new_candidates"] > 64 or ctx.s._budget_exhausted:
            table.count["type_new_limit"] += 1
            break
        try:
            committed = gate.install(_receipt(gate, auth, host, call, name))
        except Refused:
            table.count["type_new_refused"] += 1
            continue
        table.count["type_new_admitted" if committed else "type_new_redundant"] += 1
    table.count["type_new_cpu_ns"] += process_time_ns() - start
