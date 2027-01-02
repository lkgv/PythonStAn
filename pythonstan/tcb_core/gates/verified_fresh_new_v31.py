"""Prove entry into an authored __new__ at a fresh class's first module use.

The evidence is a current CLASS call and its own local implicit-static
declaration. Never infer a returned type, an initializer or a closed call.
"""

from __future__ import annotations

import ast
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    demand_entry_v31 as entries,
    demand_packing_v31 as packing,
    demand_sites_v31 as sites,
    fresh_new_phase_v31 as phase,
)
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_authority_v31 import UseCertificate
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_table_v31 import Event
from pythonstan.tcb_core.global_base.call_bind_processor import BoundArgument
from pythonstan.tcb_core.global_base.constraint_builder import encode_tuple_index_key
from pythonstan.tcb_core.lattice import intern_table as ids


def _declarations(ctx, host, call, name):
    cls = ctx.signed(name)
    sites.signed(ctx, cls)
    require(cls.kind is ir.ScopeKind.CLASS and cls.parent_scope_id == host.scope_id)
    require(cls.scope_id in ctx.class_nodes and not cls.free_vars)
    outer, decl = ctx.class_nodes[cls.scope_id]
    require(outer is host and ctx.single(host, call.func_var) is decl)
    require(not decl.is_dataclass and not decl.is_enum and not decl.metaclass_var)
    require(not decl.keyword_vars and not decl.decorator_vars and len(decl.base_vars) == 1)
    source = ctx.lens.classes.get(name)
    require(source and ctx.statement(host, _span(source), ir.IRClassDef) is decl)
    require(phase.prefix(ctx, host, source, call))
    sites.before(ctx, host, decl, call)
    target = ctx.signed(name + ".__new__")
    method = sites.function(ctx, target)
    require(target.parent_scope_id == cls.scope_id and method in source.body)
    issued = ctx.single(cls, "__new__")
    sites.position(ctx, cls, issued)
    return cls, decl, source, target, issued


def _base(ctx, host, src, decl, token, watch):
    """Ordinary unshadowed tuple is unmaterialized. Require both live empty copies."""
    op = ctx.single(host, decl.base_vars[0])
    require(isinstance(op, ir.IRCopyVar) and op.source == "tuple" and not op.may_read_unbound)
    require(ctx.statement(host, _span(src.bases[0]), ir.IRCopyVar) is op)
    sites.before(ctx, host, op, decl)
    builtin = sites.variable(ctx, host, "tuple")
    copy = sites.variable(ctx, host, op.target)
    index = sites.slot(
        ctx, ids.SlotDescriptor(ids.SlotKind.TUPLE_IDX, token, encode_tuple_index_key(0))
    )
    require(not ctx.s.incoming_producers(builtin))
    require(ctx.s._native_method_copy_source(copy) == builtin)
    require(ctx.s._native_method_copy_source(index) == copy)
    for slot in (builtin, copy, index):
        v = sites.read(ctx, slot, watch)
        require(v.is_closed_exact() and not v.v_exact)
    return op


def _application(ctx, host, call, name, watch):
    expr = sites.syntax(ctx, host, call)
    require(isinstance(expr.func, ast.Name) and expr.func.id == call.func_var)
    require(all(isinstance(a, ast.Constant) for a in expr.args))
    require(all(k.arg and isinstance(k.value, ast.Constant) for k in expr.keywords))
    sites.edge(ctx, host, call, name)
    s = ctx.s
    evidence = s._call_evidence.get((host.scope_id, call.stmt_id))
    require(evidence and not evidence.callee_closed and not evidence.binding_errors)
    item = sites.constraint(ctx, host, call)
    token = sites.atom(ctx, item.src_slot, watch)
    require(ctx.slots.get_atom(token) == ids.AtomDescriptor(ids.AtomKind.CLASS, name))
    raw = sites.variable(ctx, host, call.func_var)
    require(s._native_method_copy_source(item.src_slot) == raw)
    require(sites.atom(ctx, raw, watch) == token)
    output = sites.variable(ctx, host, call.target)
    require(item.dst_slot is not None and ctx.anchor(call) == item.dst_slot)
    require(s._native_method_copy_source(output) == item.dst_slot)
    result = sites.read(ctx, item.dst_slot, watch)
    require(not result.v_exact and result.omega_open and result == sites.read(ctx, output, watch))
    sites.allocation_ports(ctx, result, call.stmt_id)
    return item.src_slot, token


def _receipt(gate, auth, host, call, name):
    ctx, count = gate.ctx, gate.table.count
    require(auth.live(host, call) and gate.revision and gate.fingerprint.ast_hashes)
    require(gate.revision is ctx.s.settled_publication())
    require(call.target and call.target.isidentifier() and not call.target.startswith("__"))
    cls, decl, src, target, issued = _declarations(ctx, host, call, name)
    count["fresh_new_prefix"] += 1
    watch = {}
    anchor, token = _application(ctx, host, call, name, watch)
    count["fresh_new_operand"] += 1
    base = _base(ctx, host, src, decl, token, watch)
    key = sites.variable(ctx, cls, "__new__")
    function = sites.atom(ctx, key, watch)
    require(
        ctx.slots.get_atom(function) == ids.AtomDescriptor(ids.AtomKind.FUNCTION, target.qualname)
    )
    count["fresh_new_base"] += 1
    extra = phase.current(ctx, host, call, watch)
    count["fresh_new_phase"] += 1
    receiver = BoundArgument(watch[anchor], (anchor,))
    plan = packing.bind(ctx, host, call, target, receiver, watch)
    require(dict(plan.plan.named).get(entries.first(target)) is receiver)
    count["fresh_new_bind"] += 1
    site = call.stmt_id
    origin = Origin(
        anchor,
        None,
        None,
        (
            Step(base.stmt_id, "builtin_base", "builtins.tuple"),
            Step(decl.stmt_id, "class_definition", name),
            Step(issued.stmt_id, "implicit_static", target.qualname),
            Step(site, "class_application", name),
            Step(site, "bind_new", target.qualname),
        ),
    )
    event = Event(
        site, host.scope_id, target.scope_id, "verified_new", Receiver(name, token, "class"), origin
    )
    units = {u.scope_id: u for u in (host, cls, target, *extra)}
    require(not any(u.module_qualname in gate.table.ev.polluted for u in units.values()))
    require(all(not v.v_heur and v == ctx.s.get_slot_val(k) for k, v in watch.items()))
    receipt = UseCertificate(
        "FreshClassNew",
        event,
        gate.fingerprint,
        gate.revision,
        tuple(sorted(watch.items())),
        (),
        ((site, name),),
        tuple(sorted(units.items())),
    )
    require(receipt.current(ctx.s))
    return receipt


def release(gate, auth):
    """Consider only an open module call already resolved to its own exact class."""
    ctx, table = gate.ctx, gate.table
    if table.stop or ctx.s._budget_exhausted:
        return
    count, start = table.count, process_time_ns()
    for site, name in sorted(table.ev.exact):
        if site < 0 or site in table.ev.closed or site not in ctx.by_stmt:
            continue
        host, call = ctx.by_stmt[site]
        if (
            host.kind is not ir.ScopeKind.MODULE
            or not isinstance(call, ir.IRCallStmt)
            or site in host.compiler_only_dispatch_ids
            or name != host.qualname + "." + call.func_var
            or name not in ctx.lens.classes
            or name + ".__new__" not in ctx.lens.defs
            or (site, name + ".__new__") in table.ev.exact
        ):
            continue
        count["fresh_new_candidates"] += 1
        if count["fresh_new_candidates"] > 64:
            count["fresh_new_limit"] += 1
            break
        try:
            receipt = _receipt(gate, auth, host, call, name)
            committed = gate.install(receipt)
        except Refused:
            count["fresh_new_refused"] += 1
            continue
        count["fresh_new_admitted" if committed else "fresh_new_redundant"] += 1
    count["fresh_new_cpu_ns"] += process_time_ns() - start
