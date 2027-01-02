"""Addressable conditional proof obligations for implicit Python protocols.

No activation is implied by a class hypothesis. A direction only selects a
specific supplier, protocol event and checked target method. The actual
receiver checks run in the full solver world at the point of publication.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from json import dumps

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.indirection_v31.protocol_demand import METHODS, demands
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import norm
from pythonstan.tcb_core.gates.witness_binding_v31 import bind
from pythonstan.tcb_core.gates.witness_lexical_v31 import permitted
from pythonstan.tcb_core.gates.witness_routes_v31 import Direction


@dataclass(frozen=True, slots=True)
class Route:
    need: object
    receiver: str
    member: object
    decl: object
    support: object | None

    def steps(self):
        d = self.need.op
        target = self.member.scope.qualname
        side = (("hash-method", self.support.stmt_id, self.receiver),) if self.support else ()
        return (
            *self.need.evidence,
            ("hypothesize", d.stmt.stmt_id, self.receiver),
            ("protocol-member", self.decl.stmt_id, target),
            *side,
            (self.need.action, d.stmt.stmt_id, target),
            ("bind", d.stmt.stmt_id, target),
        )

    def identify(self, w):
        steps = []
        d = self.need.op
        for action, site, name in self.steps():
            host, st = w.layout[site]
            steps.append((action, norm(host.qualname), type(st).__name__, _span(st), norm(name)))
        raw = dumps(
            ["implicit/1", d.role, d.name, d.fallback, steps], separators=(",", ":")
        ).encode()
        return Direction(
            norm(self.need.owner.qualname),
            _span(d.stmt),
            norm(self.member.scope.qualname),
            "implicit",
            sha256(raw).hexdigest(),
        ), steps


def _legal(w, name):
    return (
        len(w.keys.get(name, ())) == 1
        and name not in w.lens.ambiguous
        and w.keys[name][0].module_qualname not in w.tainted
    )


def _method(w, chain, c, name):
    m = chain.member(c, name)
    if not m or m.binding != "method" or not family._public(m.scope.qualname):
        return
    fn = m.scope
    parent = w.units[fn.parent_scope_id]
    body = w.lens.defs.get(fn.qualname)
    if not (
        parent.kind is ir.ScopeKind.CLASS
        and _legal(w, fn.qualname)
        and body
        and isinstance(body.node, ast.FunctionDef)
        and body.node.name == name
        and not body.node.decorator_list
    ):
        return
    decl = [
        x
        for x in parent.stmts
        if isinstance(x, ir.IRFuncDef)
        and x.child_scope_id == fn.scope_id
        and x.target_var == name
        and x.stmt_id not in parent.compiler_only_dispatch_ids
    ]
    if len(decl) == 1:
        return m, decl[0]


class Scanner:
    def __init__(self, w):
        self.w = w
        self.count = Counter()
        self.chain = family.Lineage(w, family._public)
        self.entries = defaultdict(list)
        self.cached = {}
        self.uses = defaultdict(list)
        for c in sorted(w.classes):
            if not _legal(w, c) or not family._public(c):
                continue
            for base in self.chain.local_order(c):
                self.uses[base].append(c)
            for n in w.lens.classes[c].body:
                if isinstance(n, ast.FunctionDef) and n.name in METHODS:
                    self.entries[n.name].append(c)

    def method(self, c, name):
        k = c, name
        if k not in self.cached:
            self.cached[k] = _method(self.w, self.chain, c, name)
        return self.cached[k]

    def candidates(self, x):
        r = x.root
        op = x.op
        if not r.direct:
            yield from self.entries.get(op.name, ())
            return
        if r.kind != "first":
            yield r.direct
            return
        defining = self.w.layout[r.origin][1].child_scope_id
        host = self.w.units[defining]
        label = host.qualname.rpartition(".")[2]
        for c in self.uses.get(r.direct, ()):
            method = self.chain.member(c, label)
            if method and method.scope is host:
                yield c

    def verify(self, x, c):
        d = x.op
        self.count["attempts"] += 1
        if not _legal(self.w, c) or not family._public(c):
            return
        if d.fallback and any(
            d.fallback in self.w.index.writes.get(k, ()) for k in self.chain.local_order(c)
        ):
            self.count["fallback_overridden"] += 1
            return
        info = self.method(c, d.name)
        if not info:
            return
        member, decl = info
        second = None
        if d.role == "collision":
            other = self.method(c, "__hash__")
            if not other:
                return
            hasher, second = other
            self.count["hash_binders"] += 1
            if bind(hasher, d.stmt, None, ((), ())) is None:
                return
        self.count["binders"] += 1
        if bind(member, d.stmt, None, d.params) is None:
            self.count["bad_bind"] += 1
            return
        return Route(x, c, member, decl, second)

    def scan(self, focus=None, select=None):
        for x in demands(self.w, self.chain, self.count, focus):
            q = x.owner.qualname
            if not _legal(self.w, q) or not permitted(q, family._public):
                continue
            self.count["operands"] += 1
            for c in self.candidates(x):
                self.count["members"] += 1
                if select and not select(x, c):
                    continue
                r = self.verify(x, c)
                if r:
                    self.count["passed"] += 1
                    yield r
