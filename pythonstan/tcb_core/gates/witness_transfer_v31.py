"""Positive dispatch through checked method, descriptor, and protocol branches."""
from __future__ import annotations

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.witness_reaching_v31 import Authority, limited
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver
from pythonstan.tcb_core.gates.witness_table_v31 import Event, field, returned, var


class Transfers:
    def __init__(self,table):
        self.table=table
        self.world=table.world
        self.ev=table.ev
        self.count=table.count
        self.shapes={}
        self.auth=Authority(self.world,self.ev)
        self.descriptor_conflicts=set()

    def _guarded(self,unit,value,member):
        if member.guarded or value.ident is None:return True
        if unit.scope_id in self.ev.visited or unit.module_qualname in self.ev.polluted:return True
        if self.world.member(value.cls,'__getattribute__'):return True
        if not self.world.lineage_ok(value.cls):
            owner=self.world.classes.get(value.cls)
            if owner is None or member.scope.parent_scope_id!=owner.scope_id:return True
        return False

    def record(self,unit,st,member,value,proof,kind):
        site=st.stmt_id
        t=member.scope
        event=Event(site,unit.scope_id,t.scope_id,kind,value,proof)
        if not event.exact:event=limited(event)
        key=site,t.scope_id
        if key not in self.table.events or event.exact and not self.table.events[key].exact:
            self.table.events[key]=event

    def invoke(self,unit,st,value,proof,m,params,kind,out=None,*,label=None):
        if not m:return
        if m.binding=='unknown' or (m.binding=='property' and kind not in ('getter','setter')):return
        if value.form=='class' and m.binding=='method':bound=False
        else:bound=m.binding!='staticmethod'
        site=st.stmt_id
        name=m.scope.qualname
        # A distinct shape must reach the binder even after a prior failure.
        key=site,m.scope.scope_id,value,kind,params,bound
        if key in self.table.seen:return
        self.count['checks']+=1
        signature=(site,m.scope.scope_id,params,bound)
        if signature not in self.shapes:
            self.shapes[signature]=bind(m,st,out,params,bound=bound)
            self.count['argument_checks']+=1
        shape=self.shapes[signature]
        if shape is None:
            self.count['binding_failed']+=1
            return
        if site in self.ev.closed and (site,name) not in self.ev.exact:
            self.count['closed_conflict']+=1
            return
        self.table.seen.add(key)
        guarded=self._guarded(unit,value,m) or not self.auth.live(unit,st)
        if not guarded and not label:
            key=st.attr_name if kind in ('setter','getter') else name.rpartition('.')[2]
            guarded=not self.auth.member(value.cls,key)
        if not guarded and label and not self.world.confirmed_method(value.cls,label,m):
            guarded=True
            self.count["uncertain_member"]+=1
        if kind in ('setter','descriptor_write') and self.world.member(value.cls,'__setattr__'):
            guarded=True
        child=proof.next(site,kind,name,guarded=guarded)
        self.count['accepted']+=1
        self.record(unit,st,m,value,child,kind)
        if len(child.path)>=self.table.depth:return
        if m.scope.scope_id in self.ev.visited and child.anchor is not None:return
        self.enter(unit,st,m,shape,value,child,out)

    def _supported_link(self,left,right,st,kind,proof,allowed):
        # Conditional terminal sinks accept the original guarded-link API.
        # Only a physically supported transfer needs the per-value filter.
        if proof.anchor is None or not allowed:
            self.table.link(left,right,st,kind,proof,guarded=True)
        else:
            self.table.link(left,right,st,kind,proof,allowed=allowed)

    def enter(self,unit,st,member,shape,value,child,out):
        first,params=shape
        src,dst=unit.scope_id,member.scope.scope_id
        if first:
            if member.binding=='classmethod':
                val=Receiver(value.cls,None,'class')
                sent=child.next(st.stmt_id,'class_context',value.cls,guarded=True)
            else:
                val=Receiver(value.cls,value.ident)
                sent=child
            self.table.add(var(dst,first),val,sent)
        for arg,formal in params:
            allowed=self.auth.values(unit,arg,st) if child.anchor is not None else frozenset()
            self._supported_link(var(src,arg),var(dst,formal),st,'argument',child,allowed)
        if out:
            self.table.link(returned(dst),out,st,'result',child,guarded=True)

    def external(self,unit,st,value,proof,action,params,role,out=None):
        member=self.world.member(value.cls,action)
        if member and member.binding in ('method','classmethod','staticmethod'):
            self.invoke(unit,st,value,proof,member,(params,()),role,out)
            return True
        return False

    def _descriptor_conflict(self,u,st,recv,dcls,alloc):
        """Record only a failed strict store check for this non-data descriptor."""
        from pythonstan.tcb_core.gates import interference_v31 as checks, property_guard_v31 as stores
        from pythonstan.tcb_core.gates.recent_object_v31 import Refused

        ctx=self.world.ctx
        if not ctx.stores.get(st.attr_name) or not self.auth.receiver_load(u,st,recv.ident):
            return
        getter=self.world.member(dcls,'__get__')
        if not getter or getter.guarded or getter.binding!='method':return
        target=getter.scope.qualname
        if ctx.signed(target) is not getter.scope or (st.stmt_id,target) in self.ev.exact:return
        watch={}
        try:
            seq=checks.order(ctx,recv.cls,watch)
            desc=checks.order(ctx,dcls,watch)
            for key in ('__set__','__delete__'):
                if any(key in self.world.index.writes.get(c,()) for c in desc):return
                checks.member(ctx,desc,key,watch)
            candidates=stores._stores(ctx,st.attr_name)
        except Refused:
            return
        for writer in candidates:
            try:
                stores._separate(ctx,writer,seq,watch,strict=True)
            except Refused:
                self.descriptor_conflicts.add((st.stmt_id,recv.ident,alloc,target))
                return

    def descriptor(self,u,st,recv,proof,decl,store,out):
        owner,dcls,ctor=decl
        alloc=self.ev.allocations.get((ctor.stmt_id,dcls))
        cls=self.world.classes[owner]
        rows=self.ev.anchors.get(var(cls.scope_id,st.attr_name),())
        live=next((slot for slot,obj,c,_ in rows if obj==alloc and c==dcls),None)
        guarded=live is None or recv.ident is None or not self.world.lineage_ok(recv.cls)
        guarded=guarded or (store and self.world.member(recv.cls,'__setattr__') is not None)
        guarded=guarded or self.world.member(recv.cls,'__getattribute__') is not None
        guarded=guarded or not self.auth.allocation(ctor.stmt_id,alloc,dcls)
        if not guarded and not self.auth.member(recv.cls,st.attr_name):
            if not store and proof.anchor is not None and proof.request is None:
                self._descriptor_conflict(u,st,recv,dcls,alloc)
            guarded=True
        if not guarded:
            event=Origin(live,ctor.stmt_id,None,())
            proof=proof.join(event)
        path=proof.next(ctor.stmt_id,'descriptor',dcls,guarded=guarded)
        value=Receiver(dcls,None if guarded else alloc)
        extra=st.value_var if store else None
        method='__set__' if store else '__get__'
        args=st.base_var,extra
        return self.external(u,st,value,path,method,args,'descriptor_write' if store else 'descriptor_read',out)

    def fallback(self,u,st,v,o,out):
        for c in self.world.order(v.cls):
            if st.attr_name in self.world.index.writes.get(c,()):return
        if v.ident is not None and not self.auth.member(v.cls,st.attr_name):
            o=o.next(st.stmt_id,'uncertain_absence',st.attr_name,guarded=True)
        self.external(u,st,v,o,'__getattr__',(None,),'fallback',out)

    def _property(self,u,st,v,o,m,store,out):
        argv=(st.value_var,) if store else ()
        self.invoke(u,st,v,o,m,(argv,()),'setter' if store else 'getter',out)

    def attribute(self,u,st,v,o):
        if v.form=='class':return
        name=st.attr_name
        store=isinstance(st,ir.IRStoreAttr)
        out=None if store else var(u.scope_id,st.target)
        if store:
            self.external(u,st,v,o,'__setattr__',(None,st.value_var),'write')
        desc=self.world.descriptor(v.cls,name)
        if desc and self.descriptor(u,st,v,o,desc,store,out):return
        m=self.world.member(v.cls,name,skip=v.form=='super',action='write' if store else 'read')
        if m and m.binding=='property':
            self._property(u,st,v,o,m,store,out)
            return
        if m:return
        where=field(v,name)
        allowed=(self.auth.live(u,st) and self.auth.field(
            v.cls,name,v.ident,expected=st if store else None,at=st))
        if store:
            src=var(u.scope_id,st.value_var)
            unsafe=bool(self.world.member(v.cls,'__setattr__') or not self.world.lineage_ok(v.cls))
            if allowed:allowed &= self.auth.values(u,st.value_var,st)
            self._supported_link(src,where,st,'store',o,None if unsafe else allowed)
        else:
            self._supported_link(where,out,st,'load',o,allowed)
            self.fallback(u,st,v,o,out)

    def method(self,u,st,key,v,o):
        if v.form=='super':
            parent=self.world.units.get(u.parent_scope_id)
            if not parent or parent.qualname!=v.cls:return
        m=self.world.member(v.cls,key,skip=v.form=='super')
        if not m or m.binding=='property':return
        out=var(u.scope_id,st.target) if st.target else None
        role='super' if v.form=='super' else 'method'
        self.invoke(u,st,v,o,m,arguments(st),role,out,label=key)

    def _operand(self,u,st,key,v,o):
        use=self.world.single(u,st.func_var) if key else st
        if use is None or (key and use.stmt_id >= st.stmt_id):return False
        raw=use.func_var if isinstance(use,ir.IRCallStmt) else use.base_var
        # An independently proved parent invocation may be the only ingress
        # for a receiver in a newly witnessed method. Preserve that derivation
        # only for an unchanged formal of this exact host.
        if o.path and o.path[-1].operation in ('method','argument','callable'):
            sig=u.param_sig
            if (sig and raw in (*sig.posonly_params,*sig.pos_or_kw_params,*sig.kwonly_params)
                    and not self.world.binding.get((u.scope_id,raw))):
                return self.auth.live(u,use)
        return self.auth.reaches(u,raw,use,v.ident)

    def consume(self,u,st,key,v,o):
        if v.ident is not None and not self._operand(u,st,key,v,o):
            o=o.next(st.stmt_id,'uncertain_operand',v.cls,guarded=True)
            v=v.limited()
        if isinstance(st,ir.IRCallStmt):
            if key:self.method(u,st,key,v,o)
            else:
                m=self.world.member(v.cls,'__call__')
                out=var(u.scope_id,st.target) if st.target else None
                self.invoke(u,st,v,o,m,arguments(st),'callable',out)
        elif isinstance(st,(ir.IRLoadAttr,ir.IRStoreAttr)):self.attribute(u,st,v,o)
        elif isinstance(st,ir.IRLoadSubscr):
            self.external(u,st,v,o,'__getitem__',(st.index_var,),'index',var(u.scope_id,st.target))
        elif isinstance(st,ir.IRStoreSubscr):
            self.external(u,st,v,o,'__setitem__',(st.index_var,st.value_var),'set_index')
