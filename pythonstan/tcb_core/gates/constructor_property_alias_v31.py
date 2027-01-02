"""Admit only an ordinary class-body alias = property(local_getter).

Calling the real builtins.property with one function constructs a descriptor.
It does not call the getter. This guard supplies no descriptor read, type,
closure, or initializer. All other class-body calls retain native handling.
"""
from __future__ import annotations
import ast
from dataclasses import dataclass
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused,require
from pythonstan.tcb_core.global_base.scoped_runtime_v31 import Layouts as Layouts
from pythonstan.tcb_core.lattice import intern_table as ids

@dataclass(frozen=True,slots=True)
class Alias:
    scope:int
    site:int
    target:str
    function:str
    callee:int
    getter:int

def _symbol(ctx,slot,watch,expected):
    s=ctx.s
    require(slot is not None and not ctx.slots.get_slot(slot).version_tag)
    require(slot not in s._frames.mapping and s._frames.public_peer(slot) is None)
    require(slot not in s._suspended_coarse_edges)
    atom=ctx.sole(slot,watch)
    require(atom is not None and ctx.slots.get_atom(atom)==expected)
    return slot

def _prove(ctx,cls,decl,watch):
    match decl:
        case ast.Assign(targets=[ast.Name(id=label)],value=ast.Call(func=ast.Name(id='property'),
            args=[ast.Name(id=key)],keywords=[]) as node):pass
        case _:raise Refused
    require(len({'property',label,key})==3)
    require(not label.startswith('__') and not key.startswith('__'))
    mod=ctx.module[cls.module_qualname]
    require('property' not in cls.local_vars|mod.local_vars)
    require(ctx.s._stable_property_environment(cls))
    stmt=ctx.statement(cls,_span(node),ir.IRCallStmt)
    require(stmt and stmt.func_var=='property' and stmt.target==label)
    require(not stmt.kw_args and stmt.pos_args==((key,False),))
    require(ctx.single(cls,label) is stmt)
    getter=ctx.single(cls,key,stmt.stmt_id)
    require(isinstance(getter,ir.IRFuncDef) and not getter.decorator_vars)
    target=ctx.signed(cls.qualname+'.'+key)
    require(target and target.scope_id==getter.child_scope_id and target.parent_scope_id==cls.scope_id)
    require(target.scope_id not in ctx.s._suspending)
    fn=ck.source(ctx,target)
    require(isinstance(fn,ast.FunctionDef) and not fn.decorator_list and fn in ctx.lens.classes[cls.qualname].body)
    require(fn.lineno<decl.lineno)
    # C keeps the ordinary property result open.  Its value never licenses an
    # instance. The actual descriptor callee and argument are both exact.
    callee=ctx.slots._slot_map.get(ids.make_call_target_slot_desc(stmt.stmt_id))
    _symbol(ctx,callee,watch,ids.AtomDescriptor(ids.AtomKind.BUILTIN_FUNC,'builtins.property'))
    slot=ctx.source(cls,key)
    _symbol(ctx,slot,watch,ids.AtomDescriptor(ids.AtomKind.FUNCTION,target.qualname))
    return Alias(cls.scope_id,stmt.stmt_id,label,key,callee,slot)

def aliases(ctx,child,watch):
    name=ctx.slots.get_atom(child).qualname
    cls=ctx.signed(name)
    require(cls and not cls.free_vars and cls.kind is ir.ScopeKind.CLASS)
    records=[]
    for node in ctx.lens.classes[name].body:
        if isinstance(node,ast.Assign) and isinstance(node.value,ast.Call):
            fun=node.value.func
            if isinstance(fun,ast.Name) and fun.id=='property':
                records.append(_prove(ctx,cls,node,watch))
                require(len(records)<=8)
    return tuple(records)
