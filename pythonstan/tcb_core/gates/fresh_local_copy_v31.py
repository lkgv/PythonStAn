"""Narrow positive member guard for a fresh object.__new__ shallow copy.

This is never an exclusivity or absence proof. The receiver argument of an
unrelated method is not a source of class, receiver or call evidence.
"""
from __future__ import annotations
import ast
from pythonstan.tcb_core.gates import property_families_v31 as families
from pythonstan.tcb_core.gates import property_integrity_v31 as integrity
from pythonstan.tcb_core.gates.recent_object_v31 import Refused,require

def _local(ctx,seq,mod,node,owner,watch):
    require(isinstance(node,ast.Attribute) and node.attr=='__dict__' and owner)
    label,fn=owner
    name=mod+'.'+label
    unit=ctx.signed(name+'.'+fn.name)
    require(unit and not fn.decorator_list)
    for statement in fn.body:
        match statement:
            case ast.Expr(value=ast.Call(func=ast.Attribute(
                    value=ast.Attribute(value=ast.Name() as target,attr='__dict__') as destination,
                    attr='update'),args=[ast.Attribute(value=ast.Name(id=src),attr='__dict__') as origin],
                    keywords=[])):
                if node is not destination and node is not origin:continue
                require(target.id!=src and integrity._clone(ctx,mod,fn,unit,target)==src)
                require(families.method_owner(ctx,unit,src)==name)
                require(families.disjoint(ctx,name,seq))
                cls=ctx.lens.classes.get(name)
                require(cls and not cls.keywords and not cls.decorator_list and not cls.bases)
                # A subclass shared with the target or a local descriptor for
                # these attributes would invalidate this syntactic exception.
                family=families.descendants(ctx,name)|{name}
                require(len(family)<=64)
                for child in family:
                    if isinstance(child, str):
                        parsed=ctx.signed(child)
                    else:
                        from pythonstan.tcb_core.gates import copy_descendant_v31
                        parsed=copy_descendant_v31.local(ctx,child,name,watch)
                    require(parsed and not ({'__getattribute__','__dict__','__class__'} & parsed.local_vars))
                require(not {'__dict__','__getattribute__','__class__','__new__'} & ctx.s._attribute_writes)
                return
    raise Refused

def check(ctx,seq,label,watch):
    """Keep C's sensitive-name and deletion guards, only specialize clone syntax."""
    require(not {None,'*',label} & ctx.s._attribute_writes)
    require(label not in ctx.deleted_attribute_names)
    keys=integrity._sensitive(ctx,seq,label)
    for name in seq:
        owner=ctx.signed(name)
        require(owner)
        mod=owner.module_qualname
        if mod not in ctx.property_writes:
            tree=ctx.lens.modules.get(mod)
            require(tree is not None)
            ctx.property_writes[mod]=tuple(integrity._hazards(tree))
        for node,parent,who in ctx.property_writes[mod]:
            _,safe=integrity._subject(node,parent,keys)
            if not safe:
                _local(ctx,seq,mod,node,who,watch)
                ctx.count('direct_shallow_copy_checked')
