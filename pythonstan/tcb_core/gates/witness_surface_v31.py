"""Read-only receiver paths using distinct setter and getter scopes."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from pythonstan.frontend.semantic_index_v31 import Fn
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin,Receiver,Step
from pythonstan.tcb_core.gates.witness_search_v31 import first
from pythonstan.tcb_core.gates.witness_table_v31 import Table,var
from pythonstan.tcb_core.gates.witness_access_v31 import Local as Basic,_Conditional


class Nominal(Table):
    """Filter values against every known place, then discard all allocation identities."""
    def __init__(self,world,evidence):
        super().__init__(world,replace(evidence,known=frozenset()))
        self.definite={k:frozenset(c for _,_,c,_ in evidence.anchors.get(k,()))
                       for k in evidence.known}

    def add(self,where,value,proof):
        if proof.anchor is not None or value.ident is not None:
            raise ValueError("An open nominal graph accepts conditional projections only")
        if where in self.definite and value.cls not in self.definite[where]:
            self.count['closed_conflict_value']+=1
            return
        super().add(where,value,proof)


class Local(Basic):
    def __init__(self,world,ev,allow):
        super().__init__(world,ev,allow)
        self.table=Nominal(world,ev)
        self.transfers=_Conditional(self.table)
        self.count=self.table.count

    def properties(self):
        for c,u in self.world.classes.items():
            if not self.allow(c):continue
            for node in self.world.lens.classes[c].body:
                if not isinstance(node,Fn):continue
                label=node.name
                q=c+'.'+label
                if q not in self.world.lens.ambiguous:continue
                m=self.world.member(c,label)
                if m is None or m.binding!='property':continue
                if m.scope.parent_scope_id!=u.scope_id or m.scope.qualname!=q:continue
                self.getters[label].add(c)
                v=m.scope
                formal=first(v)
                if not formal or self.world.binding.get((v.scope_id,formal)):continue
                if not v.stmts:continue
                self.root(v,v.stmts[0],formal,c,'accessor')

    def physical(self):
        for place,rows in self.ev.anchors.items():
            seen=set()
            for _,_,c,site in rows:
                if c in seen or not self.allow(c):continue
                seen.add(c)
                why=Origin(None,None,None,(Step(site,'shape',c),))
                self.table.add(place,Receiver(c,None),why)
                self.count['projected']+=1

    def populate(self):
        self.properties()
        self.physical()
        super().populate()
