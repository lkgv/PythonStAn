"""Resolve possible receivers from current, signed Python declarations only."""
from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass

from pythonstan.frontend.semantic_index_v31 import Fn, dotted
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.global_base.descriptor_plan import DescriptorIndex
from pythonstan.tcb_core.gates.proof_index_v31 import _span


@dataclass(frozen=True, slots=True)
class Member:
    scope: ir.IRScopeUnit
    binding: str
    guarded: bool


def _c3(bases, parents):
    todo=[list(s) for s in parents]+[list(bases)]
    out=[]
    while any(todo):
        candidate=next((s[0] for s in todo if s and all(s[0] not in t[1:] for t in todo)),None)
        if candidate is None:return ()
        if candidate in out:return ()
        out.append(candidate)
        for s in todo:
            if s and s[0]==candidate:s.pop(0)
    return tuple(out)


def _bound(tree, klass, key):
    for nodes in (tree.body,klass.body):
        for n in nodes:
            if isinstance(n,(Fn,ast.ClassDef)) and n.name==key:return True
            if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id==key for t in n.targets):return True
            if isinstance(n,(ast.Import,ast.ImportFrom)):
                if any((t.asname or t.name) in (key,'*') for t in n.names):return True
    return False


class World:
    def __init__(self,lens,units,polluted,*,ctx=None):
        self.ctx=ctx
        self._verified_methods={}
        self.lens=lens
        self.units=units
        self.tainted=polluted
        self.index=DescriptorIndex(units)
        self.keys=defaultdict(list)
        self.binding=defaultdict(list)
        self.layout={}
        self._memo={}
        self._attrs={}
        for u in units.values():
            self.keys[u.qualname].append(u)
            for st in u.stmts:
                self.layout[st.stmt_id]=u,st
                for v in ir.stmt_write_vars(st):self.binding[u.scope_id,v].append(st)
        self.classes={q:rows[0] for q,rows in self.keys.items()
                      if len(rows)==1 and q not in lens.ambiguous and q in lens.classes
                      and rows[0].kind is ir.ScopeKind.CLASS}
        self._mro={}
        self.definitions={self.units[st.child_scope_id].qualname:(u,st)
            for u in units.values() for st in u.stmts if isinstance(st,ir.IRClassDef) and st.child_scope_id in units}
        for c in self.classes:self._order(c,())
        self.renamed={}
        for q in (*self.classes,*lens.defs):
            key=q.removeprefix('src.')
            self.renamed[key]=q if key not in self.renamed else None

    def name(self,q):
        return self.renamed.get(q.removeprefix('src.'))

    def single(self,unit,name):
        nodes=self.binding[unit.scope_id,name]
        return nodes[0] if len(nodes)==1 else None

    def symbol(self,mod,n,table):
        if isinstance(n,ast.Name):raw=n.id
        elif isinstance(n,ast.Attribute) and isinstance(n.value,ast.Name):raw=dotted(n)
        else:return None
        key,_,rest=raw.partition('.')
        name=self.lens.imports.get(mod,{}).get(key,mod+'.'+key)
        resolved=(name+'.'+rest).strip('.')
        for _ in range(5):
            if resolved in table:return resolved
            home,_,word=resolved.rpartition('.')
            expanded=self.lens.imports.get(home,{}).get(word)
            if not expanded:return None
            resolved=expanded
        return None

    def _order(self,c,stack):
        if c in self._mro:return self._mro[c]
        if c in stack or len(stack)>30:return (),False
        node=self.lens.classes[c]
        mod=self.classes[c].module_qualname
        exact=not (node.decorator_list or node.keywords or mod in self.tainted)
        bases=[]
        for n in node.bases:
            name=self.symbol(mod,n,self.classes)
            if name is not None:bases.append(name)
            elif not (isinstance(n,ast.Name) and n.id=='object'):exact=False
        parent=[self._order(b,(*stack,c)) for b in bases]
        seq=_c3(bases,[a for a,_ in parent])
        exact=exact and all(z for _,z in parent) and bool(seq or not bases)
        self._mro[c]=((c,*seq),exact)
        return self._mro[c]

    def order(self,c):
        return self._mro.get(c,((),False))[0]

    def lineage_ok(self,c):
        return self._mro.get(c,((),False))[1]

    def confirmed_method(self, cls, key, member):
        """Keep imported and copied names as proposals until their real lookup checks."""
        owner = self.classes.get(cls)
        if owner is None:
            return False
        if self.ctx is None:
            return False
        # A direct declaration does not exclude instance or class replacement.
        # This World belongs to one immutable publication. It is discarded
        # with that revision and never caches an activation or an argument.
        stamp = cls, key, member.scope.scope_id
        if stamp not in self._verified_methods:
            self._verified_methods[stamp] = self._confirmed_method(cls, key, member)
        return self._verified_methods[stamp]

    def _confirmed_method(self, cls, key, member):
        from pythonstan.tcb_core.gates import demand_super_v31 as dispatch, interference_v31
        from pythonstan.tcb_core.gates.recent_object_v31 import Refused

        watch = {}
        try:
            seq = interference_v31.order(self.ctx, cls, watch)
            if seq != self.order(cls):
                return False
            if member.binding in ("staticmethod", "classmethod"):
                interference_v31.member(self.ctx, seq, key, watch)
                return self._builtin_method(seq, key, member, watch)
            actual = dispatch.method(self.ctx, seq, key, watch)
        except Refused:
            return False
        return (actual is not None and actual.scope is member.scope
                and actual.binding == member.binding and not any(v.v_heur for v in watch.values()))

    def _builtin_method(self, seq, key, member, watch):
        """One signed builtin decorator, with the original function still present."""
        from pythonstan.tcb_core.gates import property_order_v31 as lookup
        from pythonstan.tcb_core.lattice import intern_table as ids

        kind = member.binding
        chosen = lookup.member(self.ctx, seq, key, kind)
        if not chosen or chosen.target is not member.scope:
            return False
        owner = self.classes[chosen.owner]
        node = self.lens.defs[member.scope.qualname].node
        if len(node.decorator_list) != 1:
            return False
        decorator = node.decorator_list[0]
        if not isinstance(decorator, ast.Name) or decorator.id != kind:
            return False
        if kind in owner.local_vars or not self.ctx.s._builtin_blocks.isdisjoint(
                {(owner.module_qualname, kind), (owner.module_qualname, "*"), ("*", kind)}):
            return False
        desc = ids.make_var_slot_desc(owner.scope_id, key)
        slot = self.ctx.slots._slot_map.get(desc)
        if slot is None:
            return False
        values = self.ctx.read(slot, watch)
        expected = ids.AtomDescriptor(ids.AtomKind.FUNCTION, member.scope.qualname)
        return (len(values.v_exact) == 1 and not any(v.v_heur for v in watch.values())
                and self.ctx.slots.get_atom(next(iter(values.v_exact))) == expected)

    def member(self,c,k,*,skip=False,action='read'):
        at=c,k,skip,action
        if at not in self._memo:
            self._memo[at]=self._locate(c,k,skip,action)
        return self._memo[at]

    def _locate(self,c,k,skip,action):
        for p in self.order(c)[int(skip):]:
            if k not in self.index.writes.get(p,()):continue
            m=self.index.direct(p,k)
            if not m:return None
            conditional=(p!=c and not self.lineage_ok(c)) or self.classes[p].module_qualname in self.tainted
            if p not in self.definitions:return None
            host,decl=self.definitions[p]
            conditional=conditional or decl.decorator_vars or self.single(host,decl.target_var) is not decl
            conditional=bool(conditional)
            if m.binding=='unknown':
                return self._accessor(p,k,action,conditional)
            if m.binding=='property' and action!='read':return None
            return Member(m.target,m.binding,conditional)
        return None

    def _accessor(self,p,k,action,guarded):
        key=p,k,'property'
        if key not in self._attrs:self._attrs[key]=self._properties(p,k)
        value=self._attrs[key].get(action)
        if value is None:return None
        return Member(value[0],"property",guarded or value[1])

    def _properties(self,p,k):
        unit=self.classes[p]
        tree=self.lens.modules[unit.module_qualname]
        cls=self.lens.classes[p]
        decl=[x for x in cls.body if isinstance(x,Fn) and x.name==k]
        writes=self.binding[unit.scope_id,k]
        records=[x for x in writes if isinstance(x,ir.IRFuncDef)]
        if len(records)!=len(decl) or not decl or len(writes)!=2*len(records):return {}
        result={}
        for i,(node,st) in enumerate(zip(decl,records)):
            if len(node.decorator_list)!=1 or len(st.decorator_vars)!=1:return {}
            dec=node.decorator_list[0]
            qual=dotted(dec)
            target=self.units.get(st.child_scope_id)
            if target is None or target.parent_scope_id!=unit.scope_id:return {}
            if i==0:
                builtin=qual=='property' and not _bound(tree,cls,'property')
                if not builtin and not qual.endswith('cached_property'):return {}
                result['read']=(target,not builtin)
            elif qual==k+'.setter' and 'write' not in result:
                result['write']=(target,result['read'][1])
            else:return {}
        return result

    def descriptor(self,c,k):
        key=(c,k,'descriptor')
        if key not in self._attrs:
            self._attrs[key]=self._descriptor(c,k)
        return self._attrs[key]

    def _descriptor(self,c,k):
        for owner in self.order(c):
            if k not in self.index.writes.get(owner,()):continue
            body=self.lens.classes[owner].body
            for n in body:
                if not isinstance(n,ast.Assign) or len(n.targets)!=1:continue
                target=n.targets[0]
                if not isinstance(target,ast.Name) or target.id!=k or not isinstance(n.value,ast.Call):continue
                unit=self.classes[owner]
                cls=self.symbol(unit.module_qualname,n.value.func,self.classes)
                if not cls or not self.member(cls,'__get__'):continue
                calls=[st for st in unit.stmts if isinstance(st,ir.IRCallStmt) and _span(st)==_span(n.value)]
                if len(calls)==1 and self.single(unit,k) is not None:return owner,cls,calls[0]
            return None
        return None
