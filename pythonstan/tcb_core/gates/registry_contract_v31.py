"""Positive-only scoped factory and dependent method contracts."""
from __future__ import annotations
from dataclasses import replace
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates import property_guard_v31 as guard
from pythonstan.tcb_core.gates import property_order_v31 as mro
from pythonstan.tcb_core.gates import registry_proof_v31 as registry
from pythonstan.tcb_core.gates import scoped_constructor_v31 as scoped
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused,require
from pythonstan.tcb_core.global_base.contract_store import Dispatch
from pythonstan.tcb_core.global_base.solver_descriptors import method
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.options import ContractKind as Kind

def sites(ctx):
    plan=ctx.s._plan
    if not plan.independent_stages or not plan.stage_one:return
    for u in ctx.s._scopes.values():
        if u.kind is not ir.ScopeKind.FUNCTION or not guard.available(ctx,u):continue
        matches={q.subject for q in ctx.requests(u,Kind.PROPERTY)}
        if not matches and not plan.enumerate_property_calls:continue
        for st in u.stmts:
            if not isinstance(st,ir.IRCallStmt) or st.stmt_id in u.compiler_only_dispatch_ids:continue
            if not plan.enumerate_property_calls and '.'.join(map(str,_span(st))) not in matches:continue
            yield st.stmt_id

def _read(ctx,w,p,base,watch):
    s=ctx.s
    require(w.slot in s.contracts.by_slot and w.inputs_current(s))
    owner=s.contracts.owned[s.contracts.by_slot[w.slot]].write
    require(type(owner) is scoped.Scoped and owner.inputs_current(s))
    require(scoped._token(owner.proof)==scoped._token(p))
    watch.update(owner.inputs)
    cls=ctx.read(w.slot,watch)
    require(not cls.v_heur and cls.v_exact==w.exact.v_exact and cls.omega_open)
    result=ctx.read(p.destination,watch)
    require(not result.v_heur and result.omega_open and result.v_exact)
    name=ctx.slots.get_atom(p.child).qualname
    require(any(e.callee_qualname==name and e.provenance=='Exact'
                for e in s._calls_by_stmt.get(p.construct,())))
    fields=ctx.slots._slot_map.get(ids.make_field_slot_desc(p.receiver,base.attr_name))
    require(fields is not None)
    values=ctx.read(fields,watch)
    require(not values.v_heur and values.v_exact)
    choices=[]
    for child in result.v_exact:
        atom=ctx.slots.get_atom(child)
        if (atom.kind is ids.AtomKind.INSTANCE and atom.alloc_stmt_id==p.construct
                and atom.class_qualname==name and values.v_exact.contains(child)
                and s._constructed_instances.get(child)==p.child
                and ctx.slots.get_context(atom.heap_context_id)==scoped._token(p)):
            choices.append(child)
    require(len(choices)==1)
    return choices[0]

def relay(ctx,w,p):
    u,call,label,base,matches=registry.question(ctx,p.demand)
    watch=dict(w.inputs)
    child=_read(ctx,w,p,base,watch)
    seq=tuple(ctx.slots.get_atom(i).qualname for i in (p.child,p.base))
    _,make=ctx.by_stmt[p.construct]
    decl=registry._method(ctx,seq,call,label,matches,make)
    require(decl.target.qualname==p.direction)
    bound=method(ctx.s,decl,child,call.stmt_id)
    require(bound.is_closed_exact() and len(bound.v_exact)==1)
    atom=next(iter(bound.v_exact))
    require(ctx.slots.get_atom(atom).receiver_atom==child)
    anchor=ctx.slots._slot_map.get(ids.make_call_target_slot_desc(call.stmt_id))
    require(anchor is not None)
    links=(Dispatch(call.stmt_id,anchor,ctx.source(u,base.target),child,atom,False),)
    tier='Requested' if matches else 'Enumerated'
    value=Value.from_exact_atom(child)
    write=ck.positive(ctx,u,tier+'RegisteredFieldInvocation',base,value,watch)
    require(write and not write.narrow and not write.use_only)
    incoming=None
    if u.scope_id in ctx.s._frames.scopes:
        rows=[r for r in p.prerequisites if r[0]==u.scope_id]
        require(len(rows)==1)
        incoming=(*rows[0],p.receiver)
    guarded=guard.guarded(ctx,u,write,links,base,incoming)
    routes=set(w.prerequisites)|{w.entry}
    deps=tuple(sorted(routes-{guarded.entry}))
    claim=replace(guarded,open_dispatch=True,prerequisites=deps)
    require(claim.inputs_current(ctx.s))
    return claim

def writes(ctx,*,meter=None):
    with guard.sweep(ctx):
        emitted=set()
        for site in sites(ctx):
            ctx.count('registry_attempt')
            try:
                proof=registry.derive(ctx,site)
                ctx.count('registry_derived')
                w=scoped.issue(ctx,proof)
                existing=ctx.s.contracts.by_slot.get(w.slot)
                if existing is not None:
                    ctx.count('registry_owned')
                    w=relay(ctx,w,proof)
                    ctx.count('registry_relay')
                if w.slot in emitted:
                    ctx.count('registry_coalesced')
                    continue
                emitted.add(w.slot)
                ctx.count('registry_scheduled')
            except Refused as error:
                ctx.count('registry_refused')
                if meter:meter(ctx,site,error)
                continue
            if meter:meter(ctx,site,w)
            yield w
