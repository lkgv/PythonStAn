"""Realize a bounded, positive receiver witness through ordinary native binding."""
from __future__ import annotations

from dataclasses import replace

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.gates.value_origins_v31 import unshared
from pythonstan.tcb_core.global_base.contract_store import Dispatch
from pythonstan.tcb_core.global_base.solver_descriptors import method
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import ContractKind as K


def _ordinary(ctx, q, *, creator=False):
    unit = ctx.signed(q)
    require(unit is not None and unit.kind is ir.ScopeKind.FUNCTION)
    require(not creator or unit.scope_id not in ctx.s._frames.scopes)
    return unit


def _receiver(ctx, proof, candidate, watch):
    name = candidate.obj.owner.name
    require(ctx.simple_class(name) is not None)
    birth = proof.objects.get(candidate.obj)
    require(birth is not None)
    source = _ordinary(ctx, birth[0], creator=True)
    call = ctx.statement(source, birth[1], ir.IRCallStmt)
    require(call is not None and (source.scope_id, call.stmt_id) in ctx.s._explicit_calls)
    require(ctx.callee(call, watch) == ids.AtomDescriptor(ids.AtomKind.CLASS, name))
    slot = ctx.anchor(call)
    require(slot is not None)
    value = ctx.read(slot, watch)
    require(not value.v_heur and len(value.v_exact) == 1)
    index = ids.AtomId(next(iter(value.v_exact)))
    atom = ctx.slots.get_atom(index)
    require(atom.kind is ids.AtomKind.INSTANCE and atom.alloc_stmt_id == call.stmt_id)
    require(atom.class_qualname == name)
    return index


def _member(ctx, candidate, call, index):
    label = candidate.method.syntax.name
    require(not label.startswith("__"))
    require(not {label, None, "*"} & ctx.s._attribute_writes)
    fn = _ordinary(ctx, candidate.method.name)
    require(ck.source(ctx, fn) is candidate.method.syntax)
    member = ctx.s._descriptors.direct(candidate.obj.owner.name, label)
    require(member is not None and member.binding == "method" and member.target is fn)
    test = replace(call, pos_args=()) if candidate.mode == "operator" else call
    require(compatible(fn.param_sig, test, True))
    bound = method(ctx.s, member, index, call.stmt_id)
    require(bound.is_closed_exact() and len(bound.v_exact) == 1)
    return ids.AtomId(next(iter(bound.v_exact)))


def _source(ctx, unit, name, use, depth=0):
    require(depth < 5 and unshared(ctx, unit, name))
    require(ctx.uses[unit.scope_id, name] == [use])
    stmt = ctx.single(unit, name, use.stmt_id)
    if isinstance(stmt, ir.IRCopyVar):
        require(not stmt.may_read_unbound)
        return _source(ctx, unit, stmt.source, stmt, depth + 1)
    require(isinstance(stmt, (ir.IRLoadAttr, ir.IRLoadSubscr, ir.IRCallStmt)))
    require(stmt.target == name and ctx.statement(unit, _span(stmt), type(stmt)) is stmt)
    return stmt


def _input(ctx, unit, call, candidate):
    if candidate.mode == "operator":
        site = ctx.s._operator_sites.get(call.stmt_id)
        require(site is not None and site.label == candidate.method.syntax.name)
        require(len(call.pos_args) == 1 and not call.pos_args[0][1] and not call.kw_args)
        arg = call.pos_args[0][0]
        return _source(ctx, unit, arg, call), arg, True
    head = _source(ctx, unit, call.func_var, call)
    if isinstance(head, ir.IRLoadAttr) and head.attr_name == candidate.method.syntax.name:
        return _source(ctx, unit, head.base_var, head), head.base_var, True
    return head, call.func_var, False


def _label(ctx, unit, candidate):
    addr = ".".join(map(str, candidate.span))
    name = candidate.method.name
    choices = ctx.requests(unit, K.FINITE_METHOD)
    if any(q.subject == addr and ck.accepts(q.members, {name}) for q in choices):
        return "RequestedFiniteMethod"
    require(ctx.s._plan.enumerate_finite_methods)
    return "EnumeratedFiniteMethod"


def _candidate(ctx, proof, candidate):
    unit = _ordinary(ctx, candidate.host)
    family = _label(ctx, unit, candidate)
    call = ctx.statement(unit, candidate.span, ir.IRCallStmt)
    require(call is not None and (unit.scope_id, call.stmt_id) in ctx.s._explicit_calls)
    watch = {}
    index = _receiver(ctx, proof, candidate, watch)
    target = _member(ctx, candidate, call, index)
    stmt, variable, instance = _input(ctx, unit, call, candidate)
    concrete = candidate.obj if instance else candidate.handle
    require(concrete in proof.observed.get((unit.qualname, _span(stmt)), ()))
    ident = index if instance else target
    write = ck.positive(ctx, unit, family, stmt, Value.from_exact_atom(ident), watch)
    require(write is not None and write.slot not in watch)
    anchor = ctx.slots._slot_map.get(ids.make_call_target_slot_desc(call.stmt_id))
    require(anchor is not None)
    bit = int(bool(ctx.slots.get_slot(write.slot).version_tag))
    operand = ctx.s._frames.version(ctx.source(unit, variable), bit)
    anchor = ctx.s._frames.version(anchor, bit)
    observe = candidate.mode == "operator"
    link = Dispatch(call.stmt_id, anchor, operand, ident, target, False, observe)
    return replace(write, uses=(link,))


def writes(ctx, proof):
    """No contributions for a guessed class without a matching original allocation."""
    for event in proof.candidates:
        try:
            yield _candidate(ctx, proof, event)
        except Refused:
            continue
