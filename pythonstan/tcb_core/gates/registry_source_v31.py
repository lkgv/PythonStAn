"""Recognize one positive literal registration by a sealed class declaration.

No execution, project identifiers, naming guesses, or guessed runtime types.
The hook must insert the class itself, at a syntax-derived literal key, into
the same project dictionary on which the later getter performs its read.
"""
from __future__ import annotations
import ast
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates import property_setter_v31 as setter
from pythonstan.tcb_core.gates import property_order_v31 as mro
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused,require
from pythonstan.tcb_core.lattice import intern_table as ids

@dataclass(frozen=True,slots=True)
class Factory:
    arg:str
    table:str
    normal:tuple
    lookup:ast.Call
    construction:ast.Call

@dataclass(frozen=True,slots=True)
class Hook:
    owner:str
    name:str
    collection:str
    normal:tuple
    write:ast.Subscript
    reads:tuple

def _normal(expr,key):
    match expr:
        case ast.Name(id=inp) if inp==key:return ()
        case ast.Call(func=ast.Attribute(value=ast.Name(id=inp),attr='lower'),args=[],keywords=[]) if inp==key:
            return ('lower',)
        case ast.Call(func=ast.Attribute(value=left,attr='replace'),
                      args=[ast.Constant(value=a),ast.Constant(value=b)],keywords=[]):
            require(type(a) is str and type(b) is str and len(a)==len(b)==1 and a.isascii() and b.isascii())
            match left:
                case ast.Call(func=ast.Attribute(value=ast.Name(id=inp),attr='lower'),args=[],keywords=[]):
                    require(inp==key)
                    return ('lower',a,b)
    raise Refused

def normalize(value,ops):
    require(type(value) is str and 0<len(value)<=128 and value.isascii())
    name=value.lower() if ops else value
    return name.replace(ops[1],ops[2]) if len(ops)==3 else name

def factory(fn):
    require(isinstance(fn,ast.FunctionDef) and not fn.decorator_list)
    key,=setter.formals(fn,1)
    body=setter.statements(fn)
    raw=key
    normal=()
    match body:
        case [ast.Assign(targets=[ast.Name(id=token)],value=expr),*remaining] if len(remaining)==3:
            normal=_normal(expr,key)
            require(key!=token)
            raw=token
            body=remaining
    match body:
        case [ast.Assign(targets=[ast.Name(id=cls)],value=ast.Call(
                func=ast.Attribute(value=ast.Name(id=table),attr='get'),
                args=[ast.Name(id=label)],keywords=[]) as lookup),
              ast.If(test=ast.Compare(left=ast.Name(id=test),ops=[ast.Is()],
                comparators=[ast.Constant(value=None)]),body=[ast.Raise()],orelse=[]),
              ast.Return(value=ast.Call(func=ast.Name(id=returned),args=[],keywords=[]) as make)]:
            require(test==cls==returned and raw==label)
            require(cls not in (key,raw,table) and table not in (key,raw))
            return Factory(key,table,normal,lookup,make)
    raise Refused

def hook(fn,owner,table):
    require(isinstance(fn,ast.FunctionDef) and not fn.decorator_list)
    args=fn.args
    pos=args.posonlyargs+args.args
    require(len(pos)==1 and not args.vararg and not args.defaults and not args.kwonlyargs)
    who=pos[0].arg
    match setter.statements(fn):
        case [ast.For(target=ast.Name(id=each),iter=ast.Attribute(value=ast.Name(id=alt),attr=field),
                      body=body,orelse=[])]:
            require(who==alt and len({who,each,table})==3 and not field.startswith('__'))
        case _:
            raise Refused
    reads=()
    match body:
        case [ast.If(test=ast.Compare(left=ast.Name(id=k),ops=[ast.In()],
                 comparators=[ast.Name(id=d) as read]),body=[ast.Raise()],orelse=[]),*tail]:
            require(k==each and d==table)
            reads=(read,);body=tail
    match body:
        case [ast.Assign(targets=[ast.Subscript(value=ast.Name(id=d),slice=expr) as target],
                         value=ast.Name(id=v))]:
            require(d==table and v==who)
            return Hook(owner,who,field,_normal(expr,each),target,reads)
    raise Refused

def sole(ctx,slot,watch):
    require(slot is not None and slot not in ctx.s._frames.mapping and ctx.s._frames.public_peer(slot) is None)
    atom=ctx.sole(slot,watch)
    require(atom is not None)
    return atom

def signed_class(ctx,module,name,watch,*,root):
    cls=ctx.signed(name)
    require(cls and cls.kind is ir.ScopeKind.CLASS and cls.scope_id in ctx.class_nodes)
    mod,decl=ctx.class_nodes[cls.scope_id]
    source=ctx.lens.classes.get(name)
    require(mod is module and source in ck.source(ctx,module).body and ctx.single(module,source.name) is decl)
    require(not source.keywords and not source.decorator_list and not cls.free_vars)
    require(len(source.bases)==len(decl.base_vars)==int(not root))
    require(not ({"__new__","__getattr__","__getattribute__","__setattr__","__delattr__","__class__",
                 "__slots__","__dict__"} & cls.local_vars))
    if not root:require('__init_subclass__' not in cls.local_vars)
    class_slot=ctx.source(module,source.name)
    atom=sole(ctx,class_slot,watch)
    require(ctx.slots.get_atom(atom)==ids.AtomDescriptor(ids.AtomKind.CLASS,name))
    return source,decl,atom,class_slot

def aliases(ctx,cls,source,label,watch):
    bindings=[n for n in source.body if isinstance(n,ast.Assign) and len(n.targets)==1
              and isinstance(n.targets[0],ast.Name) and n.targets[0].id==label]
    require(len(bindings)==1)
    # A class-body call or second use could mutate the list before the
    # registration hook runs. Later method reads are irrelevant to that step.
    binding=bindings[0].targets[0]
    for statement in source.body:
        if isinstance(statement,(ast.FunctionDef,ast.AsyncFunctionDef)):
            require(not any(isinstance(x,ast.Name) and x.id==label
                            for expr in (*statement.decorator_list,*statement.args.defaults)
                            for x in ast.walk(expr)))
        else:
            require(all(n is binding for n in ast.walk(statement)
                        if isinstance(n,ast.Name) and n.id==label))
    expr=bindings[0].value
    require(isinstance(expr,(ast.List,ast.Tuple)) and 1<=len(expr.elts)<=64)
    require(all(isinstance(e,ast.Constant) and type(e.value) is str for e in expr.elts))
    assigned=ctx.single(cls,label)
    require(assigned)
    atom=sole(ctx,ctx.source(cls,label),watch)
    value=ctx.slots.get_atom(atom)
    require(value.kind is ids.AtomKind.INSTANCE and value.alloc_stmt_id==assigned.stmt_id)
    return tuple(e.value for e in expr.elts)

def _dictionary(ctx,module,plan,registration,watch):
    table=plan.table
    decl=ctx.single(module,table)
    require(isinstance(decl,ir.IRAllocObj) and decl.alloc_kind=='dict')
    tree=ck.source(ctx,module)
    nodes=[n for n in tree.body if isinstance(n,ast.Assign) and len(n.targets)==1
           and isinstance(n.targets[0],ast.Name) and n.targets[0].id==table]
    require(len(nodes)==1 and isinstance(nodes[0].value,ast.Dict) and not nodes[0].value.keys)
    allowed={nodes[0].targets[0],registration.write.value,plan.lookup.func.value,*registration.reads}
    require(all(n in allowed for n in ast.walk(tree) if isinstance(n,ast.Name) and n.id==table))
    slot=ctx.source(module,table)
    ident=sole(ctx,slot,watch)
    obj=ctx.slots.get_atom(ident)
    require(obj.kind is ids.AtomKind.INSTANCE and obj.alloc_stmt_id==decl.stmt_id)
    heap=ctx.slots._slot_map.get(ids.SlotDescriptor(ids.SlotKind.FIELD_ANY,ident,'*'))
    require(heap is not None)
    known=ctx.read(heap,watch)
    require(not known.v_heur and 1<=len(known.v_exact)<=256)
    return ident,heap,known.v_exact

def _hook(ctx,module,plan):
    seen=[]
    for n in ck.source(ctx,module).body:
        if not isinstance(n,ast.ClassDef):continue
        for child in n.body:
            if not isinstance(child,ast.FunctionDef) or child.name!='__init_subclass__':continue
            if not any(isinstance(t,ast.Name) and t.id==plan.table for t in ast.walk(child)):continue
            seen.append(hook(child,module.qualname+'.'+n.name,plan.table))
    require(len(seen)==1)
    return seen[0]

def recognize(ctx,module,plan,key,watch):
    registration=_hook(ctx,module,plan)
    info=signed_class(ctx,module,registration.owner,watch,root=True)
    source,_,base,_=info
    hook_unit=ctx.signed(registration.owner+'.__init_subclass__')
    require(hook_unit and hook_unit.scope_id not in ctx.s._suspending)
    require(hook_unit.scope_id not in ctx.s._frames.scopes|ctx.s._frames.external)
    require(plan.table in hook_unit.global_vars)
    root=ctx.signed(registration.owner)
    declared=ctx.single(root,'__init_subclass__')
    require(isinstance(declared,ir.IRFuncDef) and declared.child_scope_id==hook_unit.scope_id
            and not declared.decorator_vars and not hook_unit.cell_vars and not hook_unit.free_vars)
    receiver=ctx.source(hook_unit,registration.name)
    hooked=ctx.read(receiver,watch)
    require(not hooked.v_heur)
    ident,heap,registered=_dictionary(ctx,module,plan,registration,watch)
    # The native heap is the candidate universe. A model, nearby class or
    # unrelated registry can never expand it. Only a signed literal match is used.
    chosen=[]
    for index in registered:
        ctx.count('registry_candidates')
        atom=ctx.slots.get_atom(index)
        require(atom.kind is ids.AtomKind.CLASS)
        if not hooked.v_exact.contains(index):
            continue
        node=ctx.lens.classes.get(atom.qualname)
        if not node or len(node.bases)!=1 or not isinstance(node.bases[0],ast.Name):continue
        if node.bases[0].id!=source.name or node not in ck.source(ctx,module).body:continue
        matching=False
        for n in node.body:
            if not (isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name)
                    and n.targets[0].id==registration.collection and isinstance(n.value,(ast.List,ast.Tuple))):
                continue
            for raw in n.value.elts:
                if isinstance(raw,ast.Constant) and type(raw.value) is str and raw.value.isascii():
                    if normalize(raw.value,registration.normal)==key:matching=True
        if matching:chosen.append((index,atom.qualname))
    require(len(chosen)==1)
    index,name=chosen[0]
    node,decl,child,source_slot=signed_class(ctx,module,name,watch,root=False)
    require(child==index)
    cls=ctx.signed(name)
    values=aliases(ctx,cls,node,registration.collection,watch)
    require(sum(normalize(k,registration.normal)==key for k in values)==1)
    require(mro._slot(ctx,child,0,watch)==base)
    require(any(e.provenance=='Exact' and e.callee_qualname==hook_unit.qualname
                for e in ctx.s._calls_by_stmt.get(decl.stmt_id,())))
    watch.routes.add((hook_unit.scope_id,-1,decl.stmt_id))
    require(not {None,"*","__init__","__new__","__class__","__bases__","__init_subclass__",
                 registration.collection,plan.table} & ctx.s._attribute_writes)
    return (name,registration.owner),child,base,ident,heap,source_slot
