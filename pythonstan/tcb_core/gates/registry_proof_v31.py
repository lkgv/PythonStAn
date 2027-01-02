"""Demand-directed proof of a class-valued lookup, specialized to one clean caller."""
from __future__ import annotations
import ast
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import callable_use_v31 as cb
from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates import physical_carrier_v31 as carriers
from pythonstan.tcb_core.gates import physical_initializer_v31 as init
from pythonstan.tcb_core.gates import positive_member_v31 as member
from pythonstan.tcb_core.gates import positive_routes_v31 as routes
from pythonstan.tcb_core.gates import positive_transfer_v31 as transfer
from pythonstan.tcb_core.gates import property_argument_v31 as argument
from pythonstan.tcb_core.gates import property_call_v31 as calls
from pythonstan.tcb_core.gates import property_families_v31 as families
from pythonstan.tcb_core.gates import property_guard_v31 as guard
from pythonstan.tcb_core.gates import property_integrity_v31 as integrity
from pythonstan.tcb_core.gates import property_method_v31 as methods
from pythonstan.tcb_core.gates import property_order_v31 as mro
from pythonstan.tcb_core.gates import registry_source_v31 as source
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused,require
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.options import ContractKind as Kind

@dataclass(frozen=True,slots=True)
class Proof:
    demand:int
    direction:str
    receiver:int
    holder_site:int
    writer:int
    store:int
    factory:int
    invocation:int
    destination:int
    lookup:int
    construct:int
    key:str
    child:int
    base:int
    dictionary:int
    wildcard:int
    class_slot:int
    entry:tuple
    prerequisites:tuple
    inputs:tuple

def _string(ctx,unit,key,watch,entry=None):
    # Read a string only from its concrete actual or default. The factory's
    # pooled formal and merged return are never used as premises or written.
    values=routes.live(ctx,unit,ctx.source(unit,key),entry,watch)
    require(len(values)==1)
    atom=ctx.slots.get_atom(next(iter(values)))
    require(atom.kind is ids.AtomKind.CONST_STR)
    return atom

def _matches(atom,value):
    return type(value) is str and atom.qualname==repr(value)

def _literal(ctx,host,st,name,watch,entry):
    item=ctx.single(host,name,st.stmt_id)
    require(isinstance(item,ir.IRAssignConst) and item.lit_kind is ir.LiteralKind.STR)
    require(name not in host.cell_vars|host.free_vars)
    require(_matches(_string(ctx,host,name,watch,entry),item.lit_val))
    return item.lit_val

def _default(ctx,unit,key,watch):
    fn=ctx.lens.defs[unit.qualname].node
    params=[a.arg for a in fn.args.posonlyargs+fn.args.args]
    require(key in params[1:])
    depth=len(params)-params.index(key)
    require(depth<=len(fn.args.defaults))
    expr=fn.args.defaults[-depth]
    require(not {"__defaults__","__kwdefaults__","__code__"} & ctx.s._attribute_writes)
    match expr:
        case ast.Constant(value=value) if type(value) is str:pass
        case ast.Name(id=name):
            mod=ctx.module[unit.module_qualname]
            cls=ctx.s._scopes[unit.parent_scope_id]
            require(name not in cls.local_vars and name not in ctx.s._attribute_writes)
            owner=mod
            binding=ctx.single(mod,name)
            actual=name
            if isinstance(binding,ir.IRImportStmt):
                owner=ctx.signed(binding.module_qualname)
                actual=binding.imported_symbol
                require(owner and owner.kind is ir.ScopeKind.MODULE and actual)
                binding=ctx.single(owner,actual)
            require(isinstance(binding,ir.IRAssignConst) and binding.lit_kind is ir.LiteralKind.STR)
            value=binding.lit_val
            require(_matches(_string(ctx,owner,actual,watch),value))
            require(_matches(_string(ctx,mod,name,watch),value))
        case _:raise Refused
    cls=ctx.s._scopes[unit.parent_scope_id]
    tmp=dict(unit.param_sig.default_init_vars).get(key)
    require(tmp and _matches(_string(ctx,cls,tmp,watch),value))
    return value

def _actual(ctx,host,bootstrap,outer,expression,watch):
    key=host.receiver
    unit=host.unit
    call=host.call
    match expression:
        case ast.Constant(value=value) if type(value) is str:
            require(bootstrap.pos_args and _literal(ctx,unit,bootstrap,bootstrap.pos_args[0][0],watch,host.route)==value)
            return value
        case ast.Name(id=param):
            require(transfer._formal(ctx,unit,param)==key)
            require(bootstrap.pos_args==((param,False),) and not bootstrap.kw_args)
        case _:raise Refused
    fn=ctx.lens.defs[unit.qualname].node
    params=[a.arg for a in fn.args.posonlyargs+fn.args.args]
    require(param in params[1:])
    if params.index(param)<=len(call.pos_args) or param in dict(call.kw_args):
        owner,_,incoming=outer
        supplied=argument._binding(ctx,owner,call,unit.param_sig,param)
        value=_literal(ctx,owner,call,supplied,watch,incoming)
    else:
        value=_default(ctx,unit,param,watch)
    require(_matches(_string(ctx,unit,param,watch,host.route),value))
    return value

def _holder(ctx,unit,base,parent,watch):
    atom=ctx.slots.get_atom(parent)
    require(atom.kind is ids.AtomKind.INSTANCE and atom.alloc_stmt_id in ctx.by_stmt)
    seq=mro.order(ctx,atom.class_qualname,watch)
    require(cb._self(ctx,unit,base.base_var,watch) in seq)
    caller=methods.resolve(ctx,seq,unit.qualname.rsplit('.',1)[-1],watch)
    require(caller and caller.target is unit)
    require(guard.literal_default(ctx,seq,base.attr_name,watch))
    require(not mro.member(ctx,seq,'__setattr__','method'))
    integrity.validate(ctx,seq,base.attr_name,watch,field=True)
    outer=member._origin(ctx,parent,seq,watch)
    first=mro.member(ctx,seq,'__init__','method')
    require(first)
    writer=first.target
    require(writer.scope_id not in ctx.s._frames.scopes)
    step=init._pin(ctx,writer,outer[1],parent,True,watch)
    stores=[st for st in ctx.stores[base.attr_name] if ctx.by_stmt[st.stmt_id][0] is writer]
    require(len(stores)==1)
    store,=stores
    require(store.base_var==step.receiver)
    expr=init._rhs(ctx,writer,store)
    require(isinstance(expr,ast.Call) and len(expr.args)==1 and not expr.keywords)
    call=ctx.statement(writer,_span(expr),ir.IRCallStmt)
    require(call and call.target==store.value_var and ctx.single(writer,store.value_var,store.stmt_id) is call)
    require(call.stmt_id not in writer.compiler_only_dispatch_ids and not call.kw_args)
    require(len(call.pos_args)==1 and not call.pos_args[0][1])
    literal=_actual(ctx,step,call,outer,expr.args[0],watch)
    return writer,store,expr,call,literal

def _function(ctx,writer,expr,call,watch):
    ident=source.sole(ctx,ctx.slots._slot_map.get(ids.make_call_target_slot_desc(call.stmt_id)),watch)
    fn=ctx.slots.get_atom(ident)
    require(fn.kind is ids.AtomKind.FUNCTION)
    factory=ctx.signed(fn.qualname)
    require(factory and factory.kind is ir.ScopeKind.FUNCTION)
    require(factory.scope_id not in ctx.s._suspending and factory.scope_id not in ctx.s._frames.external)
    require(guard.available(ctx,factory) and compatible(factory.param_sig,call,False))
    require(factory.scope_id not in ctx.s._frames.scopes)
    require(any(e.provenance=='Exact' and e.callee_qualname==factory.qualname
                for e in ctx.s._calls_by_stmt.get(call.stmt_id,())))
    mod=ctx.module[factory.module_qualname]
    require(ctx.signed(mod.qualname) is mod and factory.parent_scope_id==mod.scope_id)
    name=factory.qualname.rsplit('.',1)[-1]
    symbol=ctx.single(mod,name)
    require(isinstance(symbol,ir.IRFuncDef) and symbol.child_scope_id==factory.scope_id and not symbol.decorator_vars)
    require(source.sole(ctx,ctx.source(mod,name),watch)==ident)
    spelling=families.spelling(expr.func)
    head=spelling.split('.',1)[0]
    require(head not in writer.local_vars|writer.cell_vars|writer.free_vars)
    if writer.module_qualname!=mod.qualname or spelling!=name:
        require(families.imported(ctx,writer.module_qualname,expr.func)==factory.qualname)
    fn=ck.source(ctx,factory)
    plan=source.factory(fn)
    require(not ctx.writers[factory.scope_id,plan.arg] and plan.table in factory.global_vars)
    require(not factory.cell_vars and not factory.free_vars)
    watch.routes.add((factory.scope_id,-1,call.stmt_id))
    return factory,mod,plan

def _sites(ctx,factory,plan,watch):
    read=ctx.statement(factory,_span(plan.lookup),ir.IRCallStmt)
    make=ctx.statement(factory,_span(plan.construction),ir.IRCallStmt)
    require(read and make and read.stmt_id not in factory.compiler_only_dispatch_ids)
    require(make.stmt_id not in factory.compiler_only_dispatch_ids and not make.pos_args and not make.kw_args)
    require(ctx.single(factory,make.func_var,make.stmt_id) is read)
    require(read.target==make.func_var and read.target and make.target)
    load=ctx.single(factory,read.func_var,read.stmt_id)
    require(isinstance(load,ir.IRLoadAttr) and (load.base_var,load.attr_name)==(plan.table,'get'))
    target=ctx.slots._slot_map.get(ids.make_call_target_slot_desc(read.stmt_id))
    atom=ctx.slots.get_atom(source.sole(ctx,target,watch))
    require(atom.kind is ids.AtomKind.BUILTIN_FUNC and atom.qualname=='builtins.dict.get')
    out=[st for st in factory.stmts if isinstance(st,ir.IRReturnStmt)]
    require(len(out)==1 and out[0].value_var==make.target)
    return read,make

def _method(ctx,seq,call,label,matching,constructor):
    require(label not in ctx.s._attribute_writes and label not in ctx.deleted_attribute_names)
    mro.concrete(ctx,seq)
    decl=mro.member(ctx,seq,label,'method')
    require(decl and compatible(decl.target.param_sig,call,True))
    fn=ck.source(ctx,decl.target)
    require(not fn.decorator_list and decl.target.scope_id not in ctx.s._suspending)
    init_method=mro.member(ctx,seq,'__init__','method')
    if init_method:
        require(compatible(init_method.target.param_sig,constructor,True))
        require(not ck.source(ctx,init_method.target).decorator_list)
    if matching:require(any(len(q.members)==1 and ck.accepts(q.members,{decl.target.qualname}) for q in matching))
    else:require(ctx.s._plan.enumerate_property_calls)
    return decl

def path(ctx,unit,call,label,base,matching,parent,via,watch):
    writer,store,expr,site,literal=_holder(ctx,unit,base,parent,watch)
    factory,module,plan=_function(ctx,writer,expr,site,watch)
    read,make=_sites(ctx,factory,plan,watch)
    key=source.normalize(literal,plan.normal)
    seq,child,root,dictionary,wildcard,class_slot=source.recognize(ctx,module,plan,key,watch)
    decl=_method(ctx,seq,call,label,matching,make)
    require(watch and all(not v.v_heur for v in watch.values()))
    dest=ctx.anchor(site)
    require(dest is not None and dest not in watch)
    entry=(factory.scope_id,-1,site.stmt_id)
    return Proof(call.stmt_id,decl.target.qualname,parent,ctx.slots.get_atom(parent).alloc_stmt_id,
        writer.scope_id,store.stmt_id,factory.scope_id,site.stmt_id,dest,read.stmt_id,make.stmt_id,
        key,child,root,dictionary,wildcard,class_slot,entry,tuple(sorted(watch.routes-{entry})),
        tuple(sorted(watch.items())))

def question(ctx,site):
    require(site in ctx.by_stmt and ctx.s._plan.independent_stages and ctx.s._plan.stage_one)
    unit,call=ctx.by_stmt[site]
    require(isinstance(call,ir.IRCallStmt) and site not in unit.compiler_only_dispatch_ids)
    require(unit.kind is ir.ScopeKind.FUNCTION and ctx.signed(unit.qualname) is unit)
    require(isinstance(ck.source(ctx,unit),ast.FunctionDef))
    stamp='.'.join(map(str,_span(call)))
    matching=tuple(q for q in ctx.requests(unit,Kind.PROPERTY) if q.subject==stamp)
    require(matching or ctx.s._plan.enumerate_property_calls)
    label,base=calls._shape(ctx,unit,call)
    return unit,call,label,base,matching

def derive(ctx,site):
    unit,call,label,base,matching=question(ctx,site)
    failure=None
    for parent,via,watch in carriers.carriers(ctx,unit,base):
        try:return path(ctx,unit,call,label,base,matching,parent,via,watch)
        except Refused as e:failure=e
    raise failure or Refused()
