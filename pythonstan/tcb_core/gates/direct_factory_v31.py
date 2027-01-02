"""A direct factory route from authenticated host call to a native constructor.

Input is one existing host callsite, never an asserted class or receiver.
Only f(self): return C() and f(self): return C(self) are accepted.  The CLASSES,
method and instance must already exist. The native constructor dispatcher creates
the result. There is no read of a versioned method target, local, formal or return.
"""
from __future__ import annotations
import ast
from dataclasses import dataclass
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates import fresh_local_copy_v31 as fresh
from pythonstan.tcb_core.gates import constructor_property_alias_v31 as properties
from pythonstan.tcb_core.gates import positive_routes_v31 as routes
from pythonstan.tcb_core.gates import property_guard_v31 as guard
from pythonstan.tcb_core.gates import property_order_v31 as mro
from pythonstan.tcb_core.gates import property_setter_v31 as setter
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused,require
from pythonstan.tcb_core.global_base.contract_store import Write
from pythonstan.tcb_core.lattice import intern_table as ids

@dataclass(frozen=True,slots=True)
class Proof:
    demand:int
    receiver:int
    holder_site:int
    writer:int
    factory:int
    invocation:int
    destination:int
    construct:int
    child:int
    class_slot:int
    argument:int|None
    aliases:tuple
    entry:tuple
    prerequisites:tuple
    inputs:tuple

def _exact(ctx,slot,watch,*,closed=False):
    s=ctx.s
    require(slot is not None and not ctx.slots.get_slot(slot).version_tag)
    require(slot not in s._frames.mapping and s._frames.public_peer(slot) is None)
    require(slot not in s._suspended_coarse_edges)
    row=ctx.read(slot,watch)
    require(not row.v_heur and len(row.v_exact)==1 and (not closed or not row.omega_open))
    return next(iter(row.v_exact))

def _route(ctx,u,site,watch):
    f=ctx.s._frames
    uid=u.scope_id
    require(guard.available(ctx,u) and uid not in f.external)
    bit=int(uid in f.active) if uid in f.scopes else -1
    via=(uid,bit,site)
    require(Write._current(ctx.s,via))
    watch.routes.add(via)
    return via

def _bound_init(ctx,seq,call,watch):
    mro.concrete(ctx,seq)
    fresh.check(ctx,seq,'__init__',watch)
    decl=mro.member(ctx,seq,'__init__','method')
    if not decl:
        require(not call.pos_args and not call.kw_args)
        return
    require(not ck.source(ctx,decl.target).decorator_list and decl.target.scope_id not in ctx.s._suspending)
    require(compatible(decl.target.param_sig,call,True))

def _holder(ctx,host,call,receiver,watch):
    s=ctx.s
    value=ctx.slots.get_atom(receiver)
    require(value.kind is ids.AtomKind.INSTANCE and value.alloc_stmt_id in ctx.by_stmt)
    who,make=ctx.by_stmt[value.alloc_stmt_id]
    require(who is host and make.stmt_id<call.stmt_id)
    require(isinstance(make,ir.IRCallStmt) and make.stmt_id not in host.compiler_only_dispatch_ids)
    require(make.target and call.func_var and call.target)
    load=ctx.single(host,call.func_var,call.stmt_id)
    require(isinstance(load,ir.IRLoadAttr) and load.target==call.func_var)
    require(load.base_var==make.target and ctx.single(host,load.base_var,load.stmt_id) is make)
    require(load.base_var not in host.cell_vars|host.free_vars and call.func_var not in host.cell_vars|host.free_vars)
    target=ctx.slots._slot_map.get(ids.make_call_target_slot_desc(make.stmt_id))
    owner=_exact(ctx,target,watch,closed=True)
    expected=ids.AtomDescriptor(ids.AtomKind.CLASS,value.class_qualname)
    require(ctx.slots.get_atom(owner)==expected)
    source=ctx.anchor(make)
    require(_exact(ctx,source,watch)==receiver)
    seq=mro.order(ctx,value.class_qualname,watch)
    _bound_init(ctx,seq,make,watch)
    cls=ctx.signed(value.class_qualname)
    require(cls and cls.kind is ir.ScopeKind.CLASS and not mro.member(ctx,seq,'__new__','method'))
    _route(ctx,cls,make.stmt_id,watch)
    init=mro.member(ctx,seq,'__init__','method')
    if init:_route(ctx,init.target,make.stmt_id,watch)
    return load,source,seq,make

def _shape(fn):
    require(isinstance(fn,ast.FunctionDef) and not fn.decorator_list)
    key,=setter.formals(fn,1)
    match setter.statements(fn):
        case [ast.Return(value=ast.Call(func=ast.Name(id=cls),args=args,keywords=[]) as make)]:
            require(cls!=key and not cls.startswith('__'))
            if args:
                require(len(args)==1 and isinstance(args[0],ast.Name) and args[0].id==key)
            return key,cls,make,bool(args)
    raise Refused

def _body(ctx,unit):
    require(unit.scope_id not in ctx.s._suspending and not unit.free_vars and not unit.cell_vars)
    key,name,node,forward=_shape(ck.source(ctx,unit))
    require(name in unit.global_vars and name not in unit.local_vars)
    require(not ctx.writers[unit.scope_id,key] and name not in ctx.s._attribute_writes)
    make=ctx.statement(unit,_span(node),ir.IRCallStmt)
    require(make and make.func_var==name and make.target and not make.kw_args)
    require(make.stmt_id not in unit.compiler_only_dispatch_ids)
    require(make.pos_args==(((key,False),) if forward else ()))
    outputs=[st for st in unit.stmts if isinstance(st,ir.IRReturnStmt)]
    require(len(outputs)==1 and outputs[0].value_var==make.target)
    require(ctx.single(unit,make.target,outputs[0].stmt_id) is make)
    return make,name,forward

def _returned_class(ctx,unit,make,name,watch):
    mod=ctx.module[unit.module_qualname]
    require(ctx.signed(mod.qualname) is mod)
    label=mod.qualname+'.'+name
    cls=ctx.signed(label)
    require(cls and cls.kind is ir.ScopeKind.CLASS and cls.scope_id in ctx.class_nodes)
    owner,decl=ctx.class_nodes[cls.scope_id]
    require(owner is mod and ctx.single(mod,name) is decl and decl.child_scope_id==cls.scope_id)
    node=ctx.lens.classes.get(label)
    require(node in ck.source(ctx,mod).body and not node.keywords and not node.decorator_list)
    require(not node.bases or len(node.bases)==1 and isinstance(node.bases[0],ast.Name)
            and node.bases[0].id=='object' and 'object' not in mod.local_vars)
    require(not {'__new__','__init_subclass__','__getattribute__','__getattr__',
                 '__setattr__','__delattr__','__class__','__dict__'} & cls.local_vars)
    slot=ctx.source(mod,name)
    child=_exact(ctx,slot,watch,closed=True)
    require(ctx.slots.get_atom(child)==ids.AtomDescriptor(ids.AtomKind.CLASS,label))
    seq=mro.order(ctx,label,watch)
    require(seq==(label,))
    _bound_init(ctx,seq,make,watch)
    initializer=mro.member(ctx,seq,'__init__','method')
    if initializer:
        uid=initializer.target.scope_id
        # Do not use a private transfer to activate a speculative peer of a
        # clean constructor. Simple direct stores have unsplit initializers.
        require(uid not in ctx.s._frames.scopes|ctx.s._frames.external)
    return child,slot

def _host(ctx,site,watch):
    require(site in ctx.by_stmt)
    u,st=ctx.by_stmt[site]
    require(u.kind in (ir.ScopeKind.FUNCTION,ir.ScopeKind.MODULE))
    require(ctx.signed(u.qualname) is u and u.scope_id not in ctx.s._frames.scopes|ctx.s._frames.external)
    require(isinstance(st,ir.IRCallStmt) and st.target and not st.pos_args and not st.kw_args)
    require(site not in u.compiler_only_dispatch_ids and u.scope_id not in ctx.s._suspending)
    if u.kind is ir.ScopeKind.FUNCTION:
        # An unversioned body is not by itself an entry witness.
        routes.establish(ctx,u,watch)
    slot=ctx.slots._slot_map.get(ids.make_call_target_slot_desc(site))
    atom=ctx.slots.get_atom(_exact(ctx,slot,watch))
    require(atom.kind is ids.AtomKind.BOUND_METHOD and atom.receiver_atom is not None)
    unit=ctx.signed(atom.qualname)
    require(unit and unit.kind is ir.ScopeKind.FUNCTION and compatible(unit.param_sig,st,True))
    via=_route(ctx,unit,site,watch)
    load,actual,seq,holder=_holder(ctx,u,st,atom.receiver_atom,watch)
    fresh.check(ctx,seq,load.attr_name,watch)
    decl=mro.member(ctx,seq,load.attr_name,'method')
    require(decl and decl.target is unit and decl.binding=='method')
    return u,st,unit,via,atom.receiver_atom,holder,actual

def derive(ctx,site):
    """Replay the whole chain on the current snapshot, keyed only by host site."""
    require(ctx.s._plan.independent_stages and ctx.s._plan.stage_one)
    watch=routes.Evidence()
    u,st,fn,via,receiver,holder,actual=_host(ctx,site,watch)
    returned,name,forward=_body(ctx,fn)
    child,slot=_returned_class(ctx,fn,returned,name,watch)
    aliases=properties.aliases(ctx,child,watch)
    dest=ctx.anchor(st)
    require(dest is not None and dest not in watch and not ctx.slots.get_slot(dest).version_tag)
    require(watch and all(not v.v_heur and not ctx.slots.get_slot(i).version_tag
            and i not in ctx.s._frames.mapping and ctx.s._frames.public_peer(i) is None
            for i,v in watch.items()))
    return Proof(site,receiver,holder.stmt_id,u.scope_id,fn.scope_id,site,dest,
            returned.stmt_id,child,slot,actual if forward else None,aliases,
            via,tuple(sorted(watch.routes-{via})),tuple(sorted(watch.items())))

def sites(ctx):
    """Optional finite deterministic diagnostic. Production can supply site IDs."""
    if not hasattr(ctx,'_factory_shapes'):
        names=[]
        for name,node in ctx.lens.defs.items():
            ctx.count('direct_declarations_examined')
            try:_shape(node.node)
            except Refused:continue
            names.append(name)
        ctx._factory_shapes=tuple(sorted(names))
    live=routes._index(ctx)
    return {site for name in ctx._factory_shapes for site in live.get(name,())}

def writes(ctx,*,meter=None,requests=None):
    from pythonstan.tcb_core.gates import scoped_constructor_v31 as scoped
    if not ctx.s._plan.independent_stages or not ctx.s._plan.stage_one:return
    with guard.sweep(ctx):
        ids=sites(ctx) if requests is None else {i for i in requests if type(i) is int}
        ctx.count('direct_routed_candidates',len(ids))
        for site in sorted(ids)[:128]:
            ctx.count('direct_attempts')
            try:
                p=derive(ctx,site)
                ctx.count('direct_derived')
                w=scoped.issue(ctx,p)
            except Refused as error:
                ctx.count('direct_refused')
                if meter:meter(ctx,site,error)
                continue
            if w.slot in ctx.s.contracts.by_slot:
                ctx.count('direct_held')
                continue
            if meter:meter(ctx,site,w)
            ctx.count('direct_proposed')
            yield w
