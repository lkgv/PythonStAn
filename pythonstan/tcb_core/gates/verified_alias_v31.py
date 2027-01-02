"""Recover a stable bound method through an imported module's singleton alias.

The question only identifies an obligation. Reconstruct both the actual driver
of the host and the module's allocation, lookup and binding. A generic external
placeholder supplies neither identity. The certificate records one conditional
call. All open ports, return values and frame routes are left unchanged.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import replace
from time import process_time_ns
from typing import NamedTuple

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    alias_prefix_v31 as prefix,
    demand_names_v31 as names,
    demand_sites_v31 as sites,
    initializer_driver_v31 as driver,
    interference_v31 as integrity,
    property_order_v31 as order,
    replacement_guard_v31 as replacements,
    verified_self_call_v31 as configured,
    witness_binding_v31 as binding,
)
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_table_v31 import Event
from pythonstan.tcb_core.gates.witness_world_v31 import Member
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.options import ContractKind


class Capture(NamedTuple):
    module: ir.IRScopeUnit
    site: ir.IRLoadAttr
    alloc: ir.IRCallStmt
    receiver: Receiver
    anchor: int
    init: ir.IRScopeUnit
    mro_names: tuple[str, ...]


def _load(ctx, base, op, token, watch):
    """Require that every possible shadow of the selected attribute is empty."""
    storage = ctx.anchor(op)
    require(storage is not None)
    sources = set(ctx.s.incoming_producers(storage))
    require(base in sources)
    for key in sources - {base}:
        desc = ctx.slots.get_slot(key)
        require(desc.owner_id == token and not desc.version_tag)
        require(
            (desc.kind, desc.key_label)
            in ((ids.SlotKind.FIELD_ANY, "*"), (ids.SlotKind.FIELD_CONST, op.attr_name))
        )
        value = sites.read(ctx, key, watch)
        require(not value.v_exact and not value.omega_open)
    return storage


def _call_syntax(ctx, host, call, load):
    body = sites.function(ctx, host)
    matches = [
        n.value
        for n in body.body
        if isinstance(n, (ast.Return, ast.Assign, ast.Expr))
        and isinstance(n.value, ast.Call)
        and _span(n.value) == _span(call)
    ]
    require(len(matches) == 1)
    expr = matches[0]
    driver._arguments(expr, call)
    require(isinstance(expr.func, ast.Attribute) and _span(expr.func) == _span(load))
    require(
        isinstance(expr.func.value, ast.Name)
        and expr.func.value.id == load.base_var
        and expr.func.attr == load.attr_name
    )


def _consumer(ctx, auth, host, call, watch):
    """Only an explicit call via a lexically unique imported module name."""
    sites.clean(ctx, host)
    require(host.scope_id not in ctx.s._frames.scopes)
    require(isinstance(call, ir.IRCallStmt) and auth.live(host, call))
    require(call.generator_body is None and call.subscript_delete is None)
    require(ctx.statement(host, _span(call), ir.IRCallStmt) is call)
    load = ctx.single(host, call.func_var, call.stmt_id)
    require(isinstance(load, ir.IRLoadAttr) and auth.live(host, load))
    require(load.base_var in host.global_vars)
    require(load.base_var not in host.local_vars | host.free_vars | host.cell_vars)
    require(ctx.uses[host.scope_id, call.func_var] == [call])
    _call_syntax(ctx, host, call, load)
    require(ctx.statement(host, _span(load), ir.IRLoadAttr) is load)
    module = names._binding(ctx, host.module_qualname, load.base_var, watch, ())
    require(module.kind is ids.AtomKind.MODULE and module.qualname != host.module_qualname)
    op = ctx.single(ctx.module[host.module_qualname], load.base_var)
    require(isinstance(op, ir.IRImportStmt))
    place = sites.variable(ctx, host, load.base_var)
    token = sites.atom(ctx, place, watch)
    require(ctx.slots.get_atom(token) == module)
    anchor = _load(ctx, place, load, token, watch)
    source = sites.variable(ctx, host, call.func_var)
    use = sites.constraint(ctx, host, call).src_slot
    require(ctx.s._native_method_copy_source(use) == source)
    require(ctx.s._native_method_copy_source(source) == anchor)
    # Only repair the native opaque import projection. A concrete allocation,
    # bound method or function on a competing branch is a different case.
    placeholder = ids.AtomDescriptor(ids.AtomKind.INSTANCE, module.qualname + "." + load.attr_name)
    for key in (anchor, source, use):
        atom = sites.atom(ctx, key, watch, closed=False)
        require(ctx.slots.get_atom(atom) == placeholder)
        require(watch[key].omega_open)
        sites.allocation_ports(ctx, watch[key], load.stmt_id)
    current = ctx.s._call_evidence.get((host.scope_id, call.stmt_id))
    require(current and not current.binding_errors and not current.callee_closed)
    return module.qualname, load


def _alias_syntax(body, label, alias):
    defs = [
        n
        for n in body.body
        if isinstance(n, ast.Assign)
        and len(n.targets) == 1
        and isinstance(n.targets[0], ast.Name)
        and n.targets[0].id == label
    ]
    require(len(defs) == 1)
    expr = defs[0].value
    require(isinstance(expr, ast.Attribute) and _span(expr) == _span(alias))
    require(
        isinstance(expr.value, ast.Name)
        and expr.value.id == alias.base_var
        and expr.attr == alias.attr_name
    )


def _declaration(ctx, auth, module, label, watch):
    unit, blocked = names._module(ctx, module)
    sites.clean(ctx, unit)
    require(not label.startswith("__") and label not in blocked)
    alias = ctx.single(unit, label)
    require(isinstance(alias, ir.IRLoadAttr) and auth.live(unit, alias))
    require(alias.target == label and alias.base_var not in blocked)
    alloc = ctx.single(unit, alias.base_var)
    require(isinstance(alloc, ir.IRCallStmt) and auth.live(unit, alloc))
    require(ctx.statement(unit, _span(alias), ir.IRLoadAttr) is alias)
    require(alloc.target == alias.base_var and alloc.stmt_id < alias.stmt_id)
    require(
        ctx.s._attribute_writes.isdisjoint(
            {label, alias.base_var, alias.attr_name, "__getattr__", "__getattribute__", None, "*"}
        )
    )
    body = ctx.lens.modules[module]
    _alias_syntax(body, label, alias)
    require(_span(alloc)[:2] < _span(alias)[:2])
    require(alloc.func_var in unit.local_vars)
    place = sites.variable(ctx, unit, alias.base_var)
    token = sites.atom(ctx, place, watch, closed=False)
    value = ctx.slots.get_atom(token)
    require(value.kind is ids.AtomKind.INSTANCE and value.class_qualname)
    require(
        value.alloc_stmt_id == alloc.stmt_id and not ctx.slots.get_context(value.heap_context_id)
    )
    return unit, body, alias, alloc, token, value


def _producer(ctx, auth, module, label, target, watch):
    unit, body, alias, alloc, token, value = _declaration(ctx, auth, module, label, watch)
    cls = value.class_qualname
    seq = integrity.order(ctx, cls, watch)
    require(seq == auth.w.order(cls))
    order.concrete(ctx, seq)
    require(not any(auth.w.member(cls, k) for k in ("__new__", "__getattr__", "__getattribute__")))
    init = driver._method(ctx, seq, "__init__", watch)
    require(driver._method(ctx, seq, alias.attr_name, watch) is target)
    place = configured._allocation(ctx, unit, body, alloc, token, value, init, watch)
    source = _load(ctx, place, alias, token, watch)
    bound = sites.variable(ctx, unit, label)
    require(ctx.s._native_method_copy_source(bound) == source)
    for key in (source, bound):
        actual = sites.atom(ctx, key, watch, closed=False)
        desc = ctx.slots.get_atom(actual)
        require(desc.kind is ids.AtomKind.BOUND_METHOD and desc.receiver_atom == token)
        require(desc.qualname == target.qualname)
        sites.allocation_ports(ctx, watch[key], alloc.stmt_id)
    return Capture(unit, alias, alloc, Receiver(cls, token), ctx.anchor(alloc), init, seq)


def _entry(ctx, auth, host, call, incoming, watch, count):
    """Find one whole, independently active caller path. Never splice alternatives."""
    local = Counter()
    try:
        for path in driver._paths(ctx, auth, host, incoming, local, [64]):
            extra = {}
            count["alias_paths"] += 1
            try:
                support = driver._check(ctx, auth, path, extra, local)
                count["alias_prefix_checked"] += 1
                try:
                    used = prefix.check(ctx, auth.w, path, host, call)
                except prefix.EarlierExit:
                    count["alias_earlier_exit"] += 1
                    continue
                except Refused:
                    count["alias_unproved_prefix"] += 1
                    continue
                support = support._replace(builtins=used)
                count["alias_prefix_passed"] += 1
            except Refused:
                continue
            require(all(k not in watch or watch[k] == v for k, v in extra.items()))
            watch.update(extra)
            return support
    finally:
        count["alias_backsteps"] += local["init_driver_backsteps"]
    raise Refused


def _protected_route(gate, receipt, support, capture, host, load):
    ctx = gate.ctx
    s = ctx.s
    scopes = {i for i, _ in receipt.identity}
    scopes.update(support.scopes)
    scopes.update(ctx.signed(c).scope_id for c in capture.mro_names)
    scopes.update(
        (
            capture.init.scope_id,
            support.driver.owner.scope_id,
            ctx.module[host.module_qualname].scope_id,
        )
    )
    replacements.check_route(
        ctx,
        scopes,
        {
            load.base_var,
            load.attr_name,
            capture.site.attr_name,
            capture.site.base_var,
            capture.alloc.func_var,
            ctx.by_stmt[support.first.site][1].func_var,
            "dict",  # The existing module binding premise also authenticates dict.
            *support.builtins,
        },
    )
    for i in scopes:
        require(s._scopes[i].module_qualname not in gate.table.ev.polluted)
        sites.signed(ctx, s._scopes[i])
    return scopes


def _receipt(gate, auth, host, call, target, idx, incoming, count):
    ctx = gate.ctx
    s = ctx.s
    watch = {}
    site = call.stmt_id
    require(site not in gate.table.ev.closed and (site, target.qualname) not in gate.table.ev.exact)
    module, load = _consumer(ctx, auth, host, call, watch)
    count["alias_uses"] += 1
    capture = _producer(ctx, auth, module, load.attr_name, target, watch)
    count["alias_producers"] += 1
    packet = binding.bind(Member(target, "method", False), call, None, binding.arguments(call))
    require(packet and packet[0] == driver._first(target))
    count["alias_bindings"] += 1
    support = _entry(ctx, auth, host, call, incoming, watch, count)
    alloc = capture.alloc.stmt_id
    cls = capture.receiver.cls
    origin = Origin(
        capture.anchor,
        alloc,
        idx,
        (
            support.first,
            *(Step(k, "activation", s._scopes[i].qualname) for i, _, k in support.routes),
            Step(alloc, "module_allocation", cls),
            Step(capture.site.stmt_id, "capture", target.qualname),
            Step(load.stmt_id, "module_member", module + "." + load.attr_name),
            Step(site, "bind", target.qualname),
        ),
    )
    event = Event(
        site, host.scope_id, target.scope_id, "verified_bound_alias", capture.receiver, origin
    )
    receipt = gate.check("bound_module_alias", event, watch, support.routes)
    scopes = _protected_route(gate, receipt, support, capture, host, load)
    return replace(
        receipt,
        identity=tuple((i, s._scopes[i]) for i in sorted(scopes)),
        driver=support.driver,
        allocation=(*receipt.allocation, (alloc, capture.init.qualname), *support.witnesses),
    )


def _asks(plan):
    rows = {}
    for i, query in enumerate(plan.queries):
        if query.kind is not ContractKind.METHOD_EVENT:
            continue
        fields = query.subject.split(".")
        if len(fields) != 4 or not all(
            k.isascii() and k.isdecimal() and len(k) <= 9 for k in fields
        ):
            continue
        span = tuple(map(int, fields))
        if ".".join(map(str, span)) != query.subject:
            continue
        for name in query.members:
            rows.setdefault((query.scope, span, name), i)
    return rows


def candidates(gate, rows, *, enumerate_uses=False):
    """A query may only select a positive at the same signed span and target."""
    ctx = gate.ctx
    for (site, uid), event in sorted(gate.table.events.items()):
        if event.exact or site not in ctx.by_stmt or uid not in ctx.s._scopes:
            continue
        host, call = ctx.by_stmt[site]
        if not isinstance(call, ir.IRCallStmt) or host.scope_id != event.host:
            continue
        target = ctx.s._scopes[uid]
        address = (
            host.qualname.removeprefix("src."),
            _span(call),
            target.qualname.removeprefix("src."),
        )
        if not enumerate_uses and address not in rows:
            continue
        load = ctx.single(host, call.func_var, site)
        if isinstance(load, ir.IRLoadAttr) and load.base_var in host.global_vars:
            yield host, call, target, rows.get(address)


def release(gate, auth, plan):
    start = process_time_ns()
    count = gate.table.count
    queries = _asks(plan)
    if not queries and not plan.enumerate_alias_uses:
        return
    work = list(candidates(gate, queries, enumerate_uses=plan.enumerate_alias_uses))
    count["alias_enumerated"] += len(work) if plan.enumerate_alias_uses else 0
    count["alias_candidates"] += len(work)
    if not work:
        count["alias_cpu_ns"] += process_time_ns() - start
        return
    incoming = defaultdict(set)
    for site, rows in gate.ctx.s._calls_by_stmt.items():
        if site >= 0:
            for edge in rows:
                if edge.provenance == "Exact":
                    incoming[edge.callee_qualname].add(site)
    for host, call, target, idx in work:
        count["alias_attempts"] += 1
        try:
            receipt = _receipt(gate, auth, host, call, target, idx, incoming, count)
            require(gate.install(receipt))
            count["alias_admitted"] += 1
        except Refused:
            count["alias_refused"] += 1
    count["alias_cpu_ns"] += process_time_ns() - start
