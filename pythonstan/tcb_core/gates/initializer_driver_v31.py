"""Authenticate a possible exception call inside an entered instance method.

An input-free driver supplies a physical allocation and the same receiver
must flow through each real bound call. The result only concerns dispatch
if a particular raise statement is evaluated. It supplies no argument value,
branch outcome, instance, field, activation or return to the solver.
"""

from __future__ import annotations

import ast
from dataclasses import replace
from typing import NamedTuple

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    alias_prefix_v31 as prefix,
    demand_names_v31 as names,
    demand_sites_v31 as sites,
    interference_v31 as integrity,
    property_families_v31 as families,
    property_order_v31 as order,
    verified_self_call_v31 as configured,
    witness_binding_v31 as binding,
)
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_evidence_v31 import Step
from pythonstan.tcb_core.gates.witness_world_v31 import Member
from pythonstan.tcb_core.global_base.constraints_entries import _entry_site
from pythonstan.tcb_core.global_base.contract_store import Write
from pythonstan.tcb_core.lattice import intern_table as ids


class Link(NamedTuple):
    source: ir.IRScopeUnit
    load: ir.IRLoadAttr
    call: ir.IRCallStmt
    syntax: ast.Call
    host: ir.IRScopeUnit


class Path(NamedTuple):
    driver: object
    routes: tuple
    witnesses: tuple
    scopes: frozenset
    first: Step
    builtins: frozenset[str] = frozenset()


def _name(node):
    return node.id if isinstance(node, ast.Name) else None


def _first(unit):
    sig = unit.param_sig
    params = (*sig.posonly_params, *sig.pos_or_kw_params)
    require(params)
    return params[0]


def _test(test, loop):
    """A stable formal can witness the true arm without a caller's data."""
    if isinstance(test, ast.Name):
        return test.id
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
        return _test(test.values[0], loop)
    require(isinstance(test, ast.Compare) and len(test.ops) == 1)
    op, rhs = test.ops[0], test.comparators[0]
    if isinstance(op, ast.NotIn):
        require(isinstance(test.left, ast.Constant) and type(test.left.value) is str)
        return _name(rhs)
    require(
        isinstance(op, (ast.Is, ast.IsNot)) and isinstance(rhs, ast.Constant) and rhs.value is None
    )
    if isinstance(test.left, ast.Name):
        return test.left.id
    call = test.left
    require(loop and isinstance(op, ast.Is) and isinstance(call, ast.Call))
    require(isinstance(call.func, ast.Attribute) and call.func.attr == "get")
    require(len(call.args) == 1 and _name(call.args[0]) == loop and not call.keywords)
    return _name(call.func.value)


def _terminal(ctx, host, call):
    """Restrict the guard to independent, satisfiable tests on inputs."""
    body = sites.function(ctx, host)
    sig = host.param_sig
    names = {*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params}
    params = {
        key
        for key in names - {_first(host)}
        if not any(
            _span(node)[:2] <= _span(call)[:2] for node in ctx.writers.get((host.scope_id, key), ())
        )
    }
    _terminal_shape(body, call, params, ctx.s._parameters(sig))


def _terminal_shape(body, call, params, formals):
    suite = body.body
    loop = None
    if suite and isinstance(suite[0], ast.For):
        item = suite[0]
        loop = _name(item.target)
        require(loop and loop not in formals)
        require(isinstance(item.iter, ast.Subscript) and isinstance(item.iter.slice, ast.Constant))
        owner = _name(item.iter.value)
        require(owner in params and isinstance(item.iter.slice.value, str))
        params.remove(owner)
        suite = item.body
    for branch in suite[:4]:
        require(isinstance(branch, ast.If) and branch.body)
        key = _test(branch.test, loop)
        require(key in params)
        action = branch.body[0]
        if (
            isinstance(action, ast.Raise)
            and isinstance(action.exc, ast.Call)
            and _span(action.exc) == _span(call)
        ):
            expr = action.exc
            require(not expr.keywords and len(expr.args) == 1)
            arg = expr.args[0]
            require(
                isinstance(arg, ast.Constant)
                or (isinstance(arg, ast.Name) and (arg.id == loop or arg.id in params))
            )
            return
        # Independent preceding optional-input checks may all be skipped.
        require(not branch.orelse and isinstance(branch.test, ast.Compare))
        require(isinstance(branch.test.ops[0], ast.Is) and isinstance(branch.test.left, ast.Name))
        params.remove(key)
    raise Refused


def _arguments(expr, call):
    require(binding.arguments(call) is not None)
    require(
        len(expr.args) == len(call.pos_args)
        and not any(isinstance(x, ast.Starred) for x in expr.args)
    )
    require(tuple(x.arg for x in expr.keywords) == tuple(k for k, v in call.kw_args))


def _literal(node):
    if isinstance(node, (ast.List, ast.Tuple)):
        return all(_literal(x) for x in node.elts)
    if isinstance(node, ast.Dict):
        return all(isinstance(x, ast.Constant) for x in node.keys) and all(
            _literal(x) for x in node.values
        )
    return isinstance(node, ast.Constant)


def _root_use(fn, expr):
    available = set()
    for stmt in fn.body:
        require(isinstance(stmt, (ast.Return, ast.Assign, ast.Expr)))
        if stmt.value is expr:
            require(
                all(
                    _literal(x) or _name(x) in available
                    for x in (*expr.args, *(kw.value for kw in expr.keywords))
                )
            )
            return
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
            continue
        require(isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and _literal(stmt.value))
        key = _name(stmt.targets[0])
        require(key and key not in available)
        available.add(key)
    raise Refused


def _intermediate(source, fn, node):
    guards = []
    for stmt in fn.body:
        if isinstance(stmt, (ast.Return, ast.Expr)) and stmt.value is node:
            return
        require(isinstance(stmt, (ast.Assign, ast.Expr, ast.If)))
        if not isinstance(stmt, ast.If):
            continue
        test = stmt.test
        if stmt.body and isinstance(stmt.body[0], ast.Expr) and stmt.body[0].value is node:
            require(isinstance(test, ast.Subscript) and isinstance(test.slice, ast.Constant))
            sig = source.param_sig
            require(
                _name(test.value)
                in (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params)
            )
            require(_name(test.value) != _first(source))
            require(ast.dump(test) not in guards)
            return
        require(not stmt.orelse)
        if any(isinstance(n, (ast.Raise, ast.Return)) for n in ast.walk(stmt)):
            require(any(isinstance(n, ast.Name) for n in ast.walk(test)))
            guards.append(ast.dump(test))
    raise Refused


def _link(ctx, auth, host, site):
    require(site >= 0 and site in ctx.by_stmt)
    source, call = ctx.by_stmt[site]
    require(source.kind is ir.ScopeKind.FUNCTION and isinstance(call, ir.IRCallStmt))
    require(auth.live(source, call) and source.scope_id not in ctx.s._frames.scopes)
    sites.clean(ctx, source)
    fn = sites.function(ctx, source)
    require(ctx.statement(source, _span(call), ir.IRCallStmt) is call)
    matches = [n for n in families.owned(fn) if isinstance(n, ast.Call) and _span(n) == _span(call)]
    require(len(matches) == 1 and isinstance(matches[0].func, ast.Attribute))
    node = matches[0]
    _arguments(node, call)
    load = ctx.single(source, call.func_var, site)
    require(isinstance(load, ir.IRLoadAttr) and auth.live(source, load))
    require(
        _span(load) == _span(node.func)
        and ctx.statement(source, _span(load), ir.IRLoadAttr) is load
    )
    require(load.attr_name == node.func.attr == host.qualname.rpartition(".")[2])
    if isinstance(node.func.value, ast.Call):
        _root_use(fn, node)
    else:
        key = _first(source)
        require(_name(node.func.value) == load.base_var == key)
        require(not ctx.writers.get((source.scope_id, key)))
        _intermediate(source, fn, node)
    return Link(source, load, call, node, host)


def _paths(ctx, auth, host, incoming, count, fuel, suffix=()):
    if len(suffix) >= 4 or any(link.host is host for link in suffix):
        return
    for site in sorted(incoming.get(host.qualname, ()))[:32]:
        if fuel[0] <= 0:
            return
        fuel[0] -= 1
        count["init_driver_backsteps"] += 1
        try:
            link = _link(ctx, auth, host, site)
        except Refused:
            continue
        path = (link, *suffix)
        if isinstance(link.syntax.func.value, ast.Call):
            yield path
        else:
            yield from _paths(ctx, auth, link.source, incoming, count, fuel, path)


def _method(ctx, seq, label, watch):
    integrity.member(ctx, seq, label, watch)
    item = order.member(ctx, seq, label, "method")
    require(item)
    sites.function(ctx, item.target)
    owner = ctx.signed(item.owner)
    token = sites.atom(ctx, sites.variable(ctx, owner, label), watch)
    require(
        ctx.slots.get_atom(token) == ids.AtomDescriptor(ids.AtomKind.FUNCTION, item.target.qualname)
    )
    return item.target


def _allocation(ctx, auth, link, watch):
    source, load, _call, expr, _host = link
    syntax = expr.func.value
    alloc = ctx.single(source, load.base_var, load.stmt_id)
    require(isinstance(alloc, ir.IRCallStmt) and auth.live(source, alloc))
    require(ctx.statement(source, _span(syntax), ir.IRCallStmt) is alloc)
    require(isinstance(syntax.func, ast.Name) and syntax.func.id == alloc.func_var)
    require(alloc.func_var in source.global_vars)
    require(not syntax.args and not syntax.keywords)
    _arguments(syntax, alloc)
    body, driver = configured._driver(ctx, source, alloc, watch)
    require(driver is not None and body is sites.function(ctx, source))
    cls = names.resolve(ctx, source.module_qualname, syntax.func, watch)
    ev = ctx.s._call_evidence.get((source.scope_id, alloc.stmt_id))
    require(ev and not ev.binding_errors)
    constraint = sites.constraint(ctx, source, alloc)
    actual = sites.atom(ctx, constraint.src_slot, watch)
    require(ctx.slots.get_atom(actual) == ids.AtomDescriptor(ids.AtomKind.CLASS, cls))
    sites.edge(ctx, source, alloc, cls)
    seq = integrity.order(ctx, cls, watch)
    require(seq == auth.w.order(cls))
    order.concrete(ctx, seq)
    require(
        not any(auth.w.member(cls, name) for name in ("__new__", "__getattr__", "__getattribute__"))
    )
    init = _method(ctx, seq, "__init__", watch)
    sites.edge(ctx, source, alloc, init.qualname)
    require(binding.bind(Member(init, "method", False), alloc, None, binding.arguments(alloc)))
    place = sites.variable(ctx, source, alloc.target)
    anchor = constraint.dst_slot
    require(anchor is not None and anchor == ctx.anchor(alloc))
    require(ctx.s._native_method_copy_source(place) == anchor)
    token = sites.atom(ctx, place, watch, closed=False)
    require(sites.atom(ctx, anchor, watch, closed=False) == token)
    sites.allocation_ports(ctx, watch[anchor], alloc.stmt_id)
    sites.allocation_ports(ctx, watch[place], alloc.stmt_id)
    instance = ctx.slots.get_atom(token)
    require(instance.kind is ids.AtomKind.INSTANCE and instance.class_qualname == cls)
    require(
        instance.alloc_stmt_id == alloc.stmt_id
        and not ctx.slots.get_context(instance.heap_context_id)
    )
    require(ctx.s._constructed_instances.get(token) == actual)
    return driver, alloc, token, seq, init


def _data(ctx, unit, slot, alloc, watch):
    """Watch the entire slot. Unresolved values cannot supply the selected token."""
    val = sites.read(ctx, slot, watch)
    for key in val.omega_open:
        port = ctx.slots.get_port(key)
        if port == ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, alloc.stmt_id):
            continue
        require(port.kind is ids.OpenPortKind.UNRESOLVED_PARAM)
        require(port.site_stmt_id == _entry_site(unit.scope_id) and port.target_atom is not None)
        require(
            ctx.slots.get_atom(port.target_atom)
            == ids.AtomDescriptor(ids.AtomKind.FUNCTION, unit.qualname)
        )
    return tuple(val.v_exact)


def _forward(ctx, link, token, seq, alloc, watch):
    source, load, call, _expr, host = link
    sites.clean(ctx, host)
    require(host.scope_id not in ctx.s._frames.scopes)
    route = host.scope_id, -1, call.stmt_id
    require(Write._current(ctx.s, route))
    sites.edge(ctx, source, call, host.qualname)
    ev = ctx.s._call_evidence.get((source.scope_id, call.stmt_id))
    require(ev and not ev.binding_errors)
    require(_method(ctx, seq, load.attr_name, watch) is host)
    first = _first(host)
    require(not ctx.writers.get((host.scope_id, first)))
    bound = binding.bind(Member(host, "method", False), call, None, binding.arguments(call))
    require(bound and bound[0] == first)
    receiver = sites.variable(ctx, source, load.base_var)
    require(token in _data(ctx, source, receiver, alloc, watch))
    constraint = sites.constraint(ctx, source, call)
    place = sites.variable(ctx, source, call.func_var)
    anchor = ctx.anchor(load)
    require(anchor is not None and ctx.uses[source.scope_id, call.func_var] == [call])
    require(receiver in ctx.s.incoming_producers(anchor))
    require(ctx.s._native_method_copy_source(place) == anchor)
    require(ctx.s._native_method_copy_source(constraint.src_slot) == place)
    evidence = _data(ctx, source, constraint.src_slot, alloc, watch)
    for key in (anchor, place, constraint.src_slot):
        require(evidence == _data(ctx, source, key, alloc, watch))
        require(watch[key].omega_open.issubset(watch[receiver].omega_open))
    matches = []
    for key in evidence:
        obj = ctx.slots.get_atom(key)
        if obj.kind is ids.AtomKind.BOUND_METHOD and obj.receiver_atom == token:
            matches.append(obj.qualname)
    require(matches == [host.qualname])
    destination = sites.variable(ctx, host, first)
    require(token in _data(ctx, host, destination, alloc, watch))
    return route, (constraint.src_slot, destination)


def _check(ctx, auth, path, watch, count):
    driver, alloc, token, seq, init = _allocation(ctx, auth, path[0], watch)
    count["init_driver_allocations"] += 1
    links = [_forward(ctx, link, token, seq, alloc, watch) for link in path]
    routes, bindings = zip(*links, strict=True)
    driver = replace(driver, bindings=bindings)
    require(driver.current(ctx.s))
    return Path(
        driver,
        routes,
        ((alloc.stmt_id, seq[0]), (alloc.stmt_id, init.qualname)),
        frozenset((init.scope_id, *(ctx.signed(cls).scope_id for cls in seq))),
        Step(alloc.stmt_id, "driver_allocation", seq[0]),
    )


def verify(ctx, auth, host, call, incoming, watch, count):
    _terminal(ctx, host, call)
    count["init_driver_candidates"] += 1
    for path in _paths(ctx, auth, host, incoming, count, [64]):
        extra = {}
        count["init_driver_paths"] += 1
        try:
            result = _check(ctx, auth, path, extra, count)
            count["init_driver_prefixes"] += 1
            try:
                used = prefix.check_raise(ctx, auth.w, path, host, call)
            except prefix.EarlierExit:
                count["init_driver_earlier_exit"] += 1
                continue
            except Refused:
                count["init_driver_unproved_prefix"] += 1
                continue
            result = result._replace(builtins=used)
            count["init_driver_feasible"] += 1
        except Refused:
            continue
        require(all(k not in watch or watch[k] == v for k, v in extra.items()))
        watch.update(extra)
        count["init_driver_confirmed"] += 1
        return result
    raise Refused
