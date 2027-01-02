"""Evaluate bounded, non-closing call directions on one signed IR revision."""
from __future__ import annotations
from collections import defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_table_v31 import Table, var, returned, field
from pythonstan.tcb_core.gates.witness_transfer_v31 import Transfers


@dataclass(frozen=True,slots=True)
class Question:
    scope: str
    position: tuple
    members: tuple[str,...]
    kind: str = 'method'


def first(u):
    if not u.param_sig:return None
    names=(*u.param_sig.posonly_params,*u.param_sig.pos_or_kw_params)
    return names[0] if names else None


def receiver(world,unit,st):
    load=world.single(unit,st.func_var)
    if isinstance(load,ir.IRLoadAttr) and load.stmt_id<st.stmt_id:
        return load
    return None


class Search:
    def __init__(self,world,ev):
        self.table=Table(world,ev)
        self.transfers=Transfers(self.table)
        self.world=world
        self.ev=ev
        self.count=self.table.count
        self.by=defaultdict(list)
        self.matches=set()

    def index(self):
        for u in self.world.units.values():
            if u.kind is not ir.ScopeKind.FUNCTION:continue
            sid=u.scope_id
            name=u.qualname.removeprefix('src.')
            for st in u.stmts:
                if st.stmt_id in u.compiler_only_dispatch_ids:continue
                if isinstance(st,ir.IRCopyVar):
                    guarded=(st.may_read_unbound or self.world.single(u,st.target) is not st
                             or not self.transfers.auth.live(u,st))
                    self.table.link(var(sid,st.source),var(sid,st.target),st,'copy',guarded=guarded)
                if isinstance(st,ir.IRReturnStmt) and st.value_var:
                    self.table.link(var(sid,st.value_var),returned(sid),st,'return')
                if isinstance(st,ir.IRCallStmt):
                    self.by[name,_span(st),'method'].append((u,st))
                    self._call(u,st)
                if isinstance(st,(ir.IRLoadAttr,ir.IRStoreAttr,ir.IRLoadSubscr,ir.IRStoreSubscr)):
                    self.by[name,_span(st),'access'].append((u,st))
                    self.table.watch[var(sid,st.base_var)].append((u,st,None))

    def _call(self,u,st):
        sid=u.scope_id
        if st.func_var=='super' and not st.kw_args and not st.pos_args and st.target and first(u):
            self.table.link(var(sid,first(u)),var(sid,st.target),st,'super',guarded=True)
        load=receiver(self.world,u,st)
        if load:
            self.table.watch[var(sid,load.base_var)].append((u,st,load.attr_name))
        else:
            self.table.watch[var(sid,st.func_var)].append((u,st,None))

    def ground(self):
        for slot,rows in self.ev.anchors.items():
            for i,token,c,site in rows:
                if c not in self.world.classes:continue
                physical=self.transfers.auth.root(slot,i,token,c,site)
                origin=Origin(i if physical else None,site if physical else None,None,
                              (Step(site,'allocation',c),))
                self.table.add(slot,Receiver(c,token),origin)
        self.table.drain(self.transfers.consume)

    def _owner(self,u,raw,proposed):
        if raw!=first(u):return proposed
        owner=self.world.units.get(u.parent_scope_id)
        if owner is None or owner.kind is not ir.ScopeKind.CLASS:return proposed
        current=self.world.index.functions.get(u.scope_id)
        if not current or current.binding!='method':return proposed
        if proposed in self.world.order(owner.qualname):return owner.qualname
        if owner.qualname in self.world.order(proposed):return proposed
        return None

    def _method(self,u,st,q):
        load=receiver(self.world,u,st)
        if not load:return None
        target=self.world.name(q)
        if not target:return None
        cls,_,label=target.rpartition('.')
        if label!=load.attr_name:return None
        owner=self._owner(u,load.base_var,cls)
        if not owner:return None
        method=self.world.member(owner,label)
        if method is None or method.scope.qualname!=target:return None
        if method.binding not in ('method','classmethod','staticmethod'):return None
        if bind(method,st,None,arguments(st),bound=method.binding!='staticmethod') is None:return None
        return load.base_var,owner

    def _access(self,u,st,q):
        owner=self.world.name(q)
        if owner not in self.world.classes:return None
        cls=self._owner(u,st.base_var,owner)
        if cls is None:return None
        if isinstance(st,(ir.IRLoadSubscr,ir.IRStoreSubscr)):
            key='__getitem__' if isinstance(st,ir.IRLoadSubscr) else '__setitem__'
            if self.world.member(cls,key):return st.base_var,cls
            return None
        key=st.attr_name
        if self.world.descriptor(cls,key) or self.world.member(cls,key):return st.base_var,cls
        hook='__getattr__' if isinstance(st,ir.IRLoadAttr) else '__setattr__'
        if self.world.member(cls,hook):return st.base_var,cls
        return None

    def ask(self,q,idx,branches=False):
        at=q.scope.removeprefix('src.'),q.position,q.kind
        self.count['directions']+=1
        pairs=self.by.get(at,())
        if len(pairs)!=1:
            self.count['no_alignment']+=1
            return
        u,st=pairs[0]
        if st.stmt_id in self.ev.closed:
            self.count['closed']+=1
            return
        if u.qualname in self.world.lens.ambiguous or len(self.world.keys[u.qualname])!=1:
            self.count['ambiguous']+=1
            return
        derive=self._method if q.kind=='method' else self._access
        for name in q.members:
            self.count['checks_requested']+=1
            pair=derive(u,st,name)
            if not pair:
                self.count['bad_direction']+=1
                continue
            raw,owner=pair
            place=var(u.scope_id,raw)
            if place in self.ev.known:
                self.count['already_bound']+=1
                continue
            self.count['possible']+=1
            self.matches.add((idx,st.stmt_id,name))
            o=Origin(None,None,idx,(Step(st.stmt_id,'request',owner),))
            self.table.add(place,Receiver(owner,None),o)
            if branches:self._project(u,raw,owner,o)

    def _project(self,u,raw,owner,origin):
        load=self.world.single(u,raw)
        if not isinstance(load,ir.IRLoadAttr) or load.base_var!=first(u):return
        container=self.world.units.get(u.parent_scope_id)
        if not container or container.kind is not ir.ScopeKind.CLASS:return
        c=container.qualname
        value=Receiver(c,None)
        self.table.add(field(value,load.attr_name),Receiver(owner,None),origin)

    def run(self,questions,*,branches=False):
        self.index()
        self.ground()
        for i,q in enumerate(questions):self.ask(q,i,branches)
        self.table.drain(self.transfers.consume)
        return self.table
