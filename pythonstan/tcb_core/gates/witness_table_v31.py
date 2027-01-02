"""A finite monotone table for positive receiver paths.

The order separates open receiver hypotheses from witnesses rooted in the
current exact heap. A speculative step cannot reach the exact stratum.
"""
from __future__ import annotations

from collections import Counter,defaultdict,deque
from dataclasses import dataclass

from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin,Receiver
from pythonstan.tcb_core.global_base.contract_records_v31 import Event as Event


@dataclass(frozen=True,slots=True)
class Arc:
    destination: tuple
    site: int
    operation: str
    source: Origin | None = None
    guarded: bool = False
    allowed: frozenset[int] | None = None


def var(scope,label):
    return 'v',scope,label


def returned(scope):
    return 'r',scope,''


def field(value,attr):
    if value.ident is None:
        return 'a',value.cls,attr
    return 'f',value.ident,attr


class Table:
    limit=400000
    width=24
    depth=24

    def __init__(self,world,evidence):
        self.world=world
        self.ev=evidence
        self.count=Counter()
        self.values=defaultdict(dict)
        self.pending=deque()
        self.links=defaultdict(dict)
        self.watch=defaultdict(list)
        self.events={}
        self.seen=set()
        self.stop=False

    def add(self,where,value,proof):
        if self.stop or not where or value.cls not in self.world.classes:return
        if len(proof.path)>self.depth:
            self.count['depth_limit']+=1
            return
        if where in self.ev.known and not any(row[1]==value.ident for row in self.ev.anchors.get(where,())):
            self.count['incompatible_closed_value']+=1
            return
        if proof.anchor is None:
            value=value.limited()
        elif where in self.ev.blocked or value.ident is None:
            self.count['unusable_version']+=1
            return
        self._enqueue(where, value, proof)

    def _enqueue(self, where, value, proof):
        found=self.values[where]
        if value in found:return
        if len(found)>=self.width:
            self.count['width_limit']+=1
            return
        if self.count['updates']>=self.limit:
            self.stop=True
            return
        found[value]=proof
        self.pending.append((where,value,proof))
        self.count['updates']+=1

    def send(self,link,value,proof):
        if link.source is not None:proof=proof.join(link.source)
        if len(proof.path)>=self.depth:
            self.count['depth_limit']+=1
            return
        if link.operation=='super':
            value=Receiver(value.cls,value.ident,'super')
        blocked=link.allowed is not None and value.ident not in link.allowed
        path=proof.next(link.site,link.operation,value.cls,guarded=link.guarded or blocked)
        self.add(link.destination,value,path)

    def link(self,left,right,st,op,context=None,*,guarded=False,allowed=None):
        if not left or not right or left==right:return
        arc=Arc(right,st.stmt_id,op,context,guarded,allowed)
        destination=self.links[left]
        key=right,st.stmt_id,op,guarded,allowed,context is not None and context.anchor is None
        if key in destination:return
        destination[key]=arc
        for value,proof in tuple(self.values[left].items()):
            self.send(arc,value,proof)

    def drain(self,consume):
        while self.pending and not self.stop:
            src,val,proof=self.pending.popleft()
            for arc in tuple(self.links[src].values()):
                self.send(arc,val,proof)
            for call in self.watch[src]:
                consume(*call,val,proof)
        self.count["exhausted"]=int(self.stop)
