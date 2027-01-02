"""Isolate open member producers from any physical or closed interpretation.

Build a separate possible-receiver graph. Every root is conditional, even
when the main solver also holds a matching allocation. An open receiver
admission can justify looking for a specific consumer, never ground a type.
"""
from __future__ import annotations

import ast
from collections import defaultdict
from time import process_time_ns

from pythonstan.frontend.semantic_index_v31 import members
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments,bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin,Receiver,Step
from pythonstan.tcb_core.gates.witness_search_v31 import Search,first
from pythonstan.tcb_core.gates.witness_table_v31 import var,returned
from pythonstan.tcb_core.gates.witness_transfer_v31 import Transfers


class _Conditional(Transfers):
    def record(self,unit,st,member,value,proof,kind):
        if proof.anchor is not None or value.ident is not None:
            raise ValueError("A conditional access cannot manufacture physical evidence")
        super().record(unit,st,member,value,proof,kind)


class Local(Search):
    def __init__(self,world,ev,allow):
        super().__init__(world,ev)
        self.transfers=_Conditional(self.table)
        self.allow=allow
        self.getters=defaultdict(set)
        self.local=set()
        self.ready=set()
        self.targets=set()
        self.by_scope={}
        self.calls=defaultdict(list)
        self.guesses=set()

    def root(self,u,st,target,c,operation):
        place=var(u.scope_id,target)
        if place in self.ev.known:return
        site=st.stmt_id
        why=Origin(None,None,None,(Step(site,operation,c),))
        self.table.add(place,Receiver(c,None),why)
        self.count[operation]+=1

    def owner(self,u,definition):
        cls=definition.owner
        if cls not in self.world.classes:return
        block=self.world.classes[cls]
        if block.scope_id!=u.parent_scope_id:return
        t=self.world.member(cls,definition.node.name)
        if t is None or t.binding not in ('method','property'):return
        if t.scope is not u:return
        if t.binding=='property':self.getters[definition.node.name].add(cls)
        formal=first(u)
        if not formal or self.world.binding.get((u.scope_id,formal)):return
        if not u.stmts:return
        self.root(u,u.stmts[0],formal,cls,'lexical')

    def constructor(self,u,st,node):
        if not st.target:return
        if st.stmt_id in self.ev.closed:return
        c=self.world.symbol(u.module_qualname,node.func,self.world.classes)
        if not c or not self.allow(c):return
        key=node.func
        if isinstance(key,ast.Attribute):key=key.value
        if not isinstance(key,ast.Name):return
        if key.id in u.local_vars or key.id in u.free_vars:return
        init=self.world.member(c,'__init__')
        self.count["initializer_candidates"]+=1
        if init and (init.binding!='method' or bind(init,st,None,arguments(st)) is None):
            self.count["initializer_reject"]+=1
            return
        self.root(u,st,st.target,c,"constructed")

    def populate(self):
        self.index()
        for name,d in self.world.lens.defs.items():
            if name in self.world.lens.ambiguous or not self.allow(name):continue
            units=self.world.keys.get(name,())
            if len(units)!=1:continue
            u=units[0]
            if u.kind is not ir.ScopeKind.FUNCTION:continue
            self.by_scope[u.scope_id]=d
            self.owner(u,d)
            calls={_span(n):n for n in members(d.node) if isinstance(n,ast.Call)}
            for st in u.stmts:
                if st.stmt_id in u.compiler_only_dispatch_ids:continue
                if isinstance(st,ir.IRCallStmt) and _span(st) in calls:
                    self.constructor(u,st,calls[_span(st)])
                if isinstance(st,ir.IRLoadAttr):
                    self.calls[st.attr_name].append((u,st))
        self.table.drain(self.transfers.consume)
        self.local=set(self.table.events)
        self.count["local_events"]=len(self.local)

    def possible(self,cap):
        # The admissible read is this one member, not every use of its receiver.
        for label in sorted(self.getters):
            classes=self.getters[label]
            if len(classes)>cap:continue
            for cls in sorted(classes):
                m=self.world.member(cls,label)
                if not m or m.binding!='property':continue
                slot=returned(m.scope.scope_id)
                if not self.table.values.get(slot):continue
                for u,st in self.calls.get(label,()):
                    if st.stmt_id in self.ev.closed:continue
                    if st.stmt_id in u.compiler_only_dispatch_ids:continue
                    if st.base_var==first(u) and self.by_scope[u.scope_id].owner:continue
                    place=var(u.scope_id,st.base_var)
                    if place in self.ev.known or self.table.values.get(place):continue
                    if var(u.scope_id,st.target) in self.ev.known:continue
                    yield u,st,cls,m

    def demands(self,cap=3):
        for u,st,cls,m in self.possible(cap):
            self.count['projected_owners']+=1
            name=m.scope.qualname
            value=Receiver(cls,None)
            step=Step(st.stmt_id,'assumed_owner',name)
            proof=Origin(None,None,None,(step,))
            self.transfers.invoke(u,st,value,proof,m,((),()),'getter',var(u.scope_id,st.target))
            self.guesses.add((st.stmt_id,m.scope.scope_id))
        self.table.drain(self.transfers.consume)
        self.count["conditional_events"]=len(self.table.events)-len(self.local)

    def valid(self,e):
        u,st=self.world.layout[e.site]
        q=self.world.units[e.target].qualname
        return (e.host in self.by_scope and self.allow(q) and e.site not in self.ev.closed
                and e.site not in u.compiler_only_dispatch_ids
                and not e.exact and e.proof.anchor is None and e.receiver.ident is None)

    def emit(self,rule):
        terminal={'descriptor_read','descriptor_write','fallback'}
        events=[(k,e) for k,e in self.table.events.items() if self.valid(e)]
        producers={(e.host,s.site,s.symbol) for _,e in events if e.operation in terminal
                   for s in e.proof.path if s.operation=='getter'}
        for k,e in events:
            important=(e.operation in terminal or e.operation=='getter' and
                       (e.host,e.site,self.world.units[e.target].qualname) in producers)
            initial=k in self.local
            direct=initial and len(e.proof.path)<=3
            if rule=='all' or rule=='linked' and important or rule=='local' and initial:
                yield k,e
            elif rule=='direct' and (important or direct):
                yield k,e
            elif rule=='precise' and (important or initial and e.operation=='method'):
                yield k,e
            elif rule=='natural' and (important or initial):
                yield k,e


def release(engine,allow,rule='natural'):
    start=process_time_ns()
    flow=Local(engine.world,engine.ev,allow)
    flow.populate()
    flow.demands()
    for k,e in flow.emit(rule):
        if k not in engine.table.events:
            engine.table.events[k]=e
            flow.count['added']+=1
    flow.count['cpu_ns']=process_time_ns()-start
    return dict(flow.count)
