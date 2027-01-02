"""Conditional implicit hooks at attribute and mapping lookups.

The operation, symbol, binding and original address are independently checked.
A direction can identify an admissible implementation. It cannot imply that
the runtime key is absent or that a particular receiver reaches the lookup.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass, replace
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_family_v31 as family, witness_protocol_v31 as proto
from pythonstan.tcb_core.gates.indirection_v31 import (
    protocol_proof as proof,
    protocol_release as publication,
)
from pythonstan.tcb_core.gates.indirection_v31.protocol_demand import Need
from pythonstan.tcb_core.gates.indirection_v31.protocol_operand import Roots
from pythonstan.tcb_core.gates.indirection_v31.receiver_supply import unshadowed
from pythonstan.tcb_core.gates.ordered_property_v31 import precedes
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_binding_v31 import bind
from pythonstan.tcb_core.gates.witness_lexical_v31 import permitted
from pythonstan.tcb_core.gates.witness_routes_v31 import production_view


def _plain(w, u, t):
    if not unshadowed(w, u, t):
        return False
    return not any(
        isinstance(n, ast.ImportFrom) and any(e.name == "*" for e in n.names)
        for n in w.lens.modules[u.module_qualname].body
    )


def _key(roots, u, st, node):
    key = node.args[1]
    arg = st.pos_args[1][0]
    if isinstance(key, ast.Constant):
        k = roots.w.single(u, arg)
        require(
            type(key.value) is str
            and isinstance(k, ir.IRAssignConst)
            and type(k.lit_val) is str
            and k.lit_val == key.value
            and _span(k) == _span(key)
            and precedes(u, k, st),
            "key",
        )
        return key.value
    require(
        isinstance(key, ast.Name) and key.id == arg and roots.inspect(u, arg, st) is not None,
        "dynamic",
    )
    return None


@dataclass(frozen=True, slots=True)
class Inspection(Need):
    key: str | None = None

    @property
    def action(self):
        if self.op.role == "builtin":
            suffix = "fallback" if self.op.name == "__getattr__" else "property"
            return self.op.stmt.func_var + "_" + suffix
        return self.op.role + "_" + self.op.name.strip("_")

    @property
    def evidence(self):
        return (*self.root.steps, ("lookup_key", self.op.stmt.stmt_id, self.key or "<dynamic>"))


def _builtins(roots, u, st):
    name = st.func_var
    sizes = (2, 3) if name == "getattr" else (2,)
    if len(st.pos_args) not in sizes or st.kw_args or any(s for _, s in st.pos_args):
        return
    node = roots.expression(u, st, ast.Call)
    if not (
        node
        and isinstance(node.func, ast.Name)
        and node.func.id == name
        and len(node.args) == len(st.pos_args)
        and not node.keywords
        and not any(isinstance(x, ast.Starred) for x in node.args)
        and _plain(roots.w, u, name)
    ):
        return
    raw = st.pos_args[0][0]
    origin = roots.inspect(u, raw, st)
    if not origin:
        return
    try:
        key = _key(roots, u, st, node)
    except Refused:
        return
    op = proto.Demand(st, raw, "builtin", "__getattr__", ((st.pos_args[1][0],), ()))
    yield Inspection(u, op, origin, key=key)
    if key and key.isidentifier() and not key.startswith("__"):
        yield Inspection(u, replace(op, name=key, params=((), ())), origin, key=key)


def _lookup(roots, u, st):
    if isinstance(st, ir.IRCallStmt) and st.func_var in ("getattr", "hasattr"):
        yield from _builtins(roots, u, st)
    elif isinstance(st, ir.IRLoadAttr):
        expr = roots.expression(u, st, ast.Attribute)
        if not (expr and isinstance(expr.ctx, ast.Load) and expr.attr == st.attr_name):
            return
        if (
            expr.attr.startswith("__")
            or not isinstance(expr.value, ast.Name)
            or expr.value.id != st.base_var
        ):
            return
        origin = roots.inspect(u, st.base_var, st)
        if not origin:
            return
        op = proto.Demand(st, st.base_var, "attribute", "__getattr__", ((None,), ()))
        yield Inspection(u, op, origin, key=st.attr_name)
    elif isinstance(st, ir.IRLoadSubscr):
        expr = roots.expression(u, st, ast.Subscript)
        if not (expr and isinstance(expr.ctx, ast.Load)):
            return
        origin = roots.inspect(u, st.base_var, st)
        if not origin:
            return
        op = proto.Demand(st, st.base_var, "miss", "__missing__", ((st.index_var,), ()))
        yield Inspection(u, op, origin)


def _dict(w, chain, c):
    seq = chain.local_order(c)
    if not seq:
        return False
    for cls in seq:
        if {"__getitem__", "__class_getitem__"} & set(w.index.writes.get(cls, ())):
            return False
        node = w.lens.classes[cls]
        if len(node.bases) != 1 or node.keywords or node.decorator_list:
            return False
    leaf = seq[-1]
    base = w.lens.classes[leaf].bases[0]
    return isinstance(base, ast.Name) and base.id == "dict" and _plain(w, w.classes[leaf], "dict")


def _getter(w, chain, c, name):
    member = chain.member(c, name)
    if not member or member.binding != "property" or not proof._legal(w, member.scope.qualname):
        return
    target = member.scope
    parent = w.units[target.parent_scope_id]
    body = w.lens.defs.get(target.qualname)
    if not (body and isinstance(body.node, ast.FunctionDef) and body.node.name == name):
        return
    dec = body.node.decorator_list
    if (
        len(dec) != 1
        or not isinstance(dec[0], ast.Name)
        or dec[0].id != "property"
        or not _plain(w, parent, "property")
    ):
        return
    rows = [
        s
        for s in parent.stmts
        if isinstance(s, ir.IRFuncDef)
        and s.child_scope_id == target.scope_id
        and s.stmt_id not in parent.compiler_only_dispatch_ids
    ]
    if len(rows) == 1:
        return member, rows[0]


def identify(w, r):
    d, steps = r.identify(w)
    return replace(d, channel="lookup"), steps


class Scanner(proof.Scanner):
    def __init__(self, w):
        super().__init__(w)
        self.roots = Roots(w, self.chain)
        self.entries.clear()
        for c in sorted(w.classes):
            if not proof._legal(w, c) or not family._public(c):
                continue
            for n in w.lens.classes[c].body:
                if not isinstance(n, ast.FunctionDef):
                    continue
                if n.name in ("__getattr__", "__missing__") or any(
                    isinstance(d, ast.Name) and d.id == "property" for d in n.decorator_list
                ):
                    self.entries[n.name].append(c)

    def verify(self, x, c):
        name = x.op.name
        if not proof._legal(self.w, c) or not family._public(c):
            return
        if name == "__getattr__":
            order = self.chain.local_order(c)
            if not order or any(x.key in self.w.index.writes.get(k, ()) for k in order):
                return
            return super().verify(x, c)
        if name == "__missing__":
            if _dict(self.w, self.chain, c):
                return super().verify(x, c)
            return
        self.count["getter_checks"] += 1
        item = _getter(self.w, self.chain, c, name)
        if item:
            member, decl = item
            self.count["binders"] += 1
            if bind(member, x.op.stmt, None, x.op.params) is not None:
                return proof.Route(x, c, member, decl, None)
            self.count["bad_bind"] += 1

    def scan(self, focus=None, select=None):
        for u in self.w.units.values():
            if (
                u.kind is not ir.ScopeKind.FUNCTION
                or not proof._legal(self.w, u.qualname)
                or not permitted(u.qualname, family._public)
            ):
                continue
            for st in u.stmts:
                if focus is not None and st.stmt_id not in focus:
                    continue
                if st.stmt_id in u.compiler_only_dispatch_ids or not isinstance(
                    st, (ir.IRLoadAttr, ir.IRLoadSubscr, ir.IRCallStmt)
                ):
                    continue
                if self.roots.bodies.get(u) is None:
                    continue
                self.count["statements"] += 1
                for x in _lookup(self.roots, u, st):
                    self.count["operands"] += 1
                    for c in self.candidates(x):
                        self.count["members"] += 1
                        if select and not select(x, c):
                            continue
                        if r := self.verify(x, c):
                            self.count["passed"] += 1
                            yield r


def release(engine, pairs, count):
    started = process_time_ns()
    active = defaultdict(list)
    for i, q in pairs:
        try:
            require(q.members and q.members[0] == "path=lookup", "channel")
            proxy = replace(q, members=("path=implicit", *q.members[1:]))
            d = replace(publication.parse(proxy), channel="lookup")
            require(d.query() == q, "encoding")
            active[d].append(i)
        except Refused as e:
            count["lookup_reject_" + str(e)] += 1
            count["producer_refused"] += 1
    requests = {k: v[0] for k, v in active.items() if len(v) == 1}
    repeats = sum(len(v) for v in active.values() if len(v) > 1)
    count["producer_refused"] += repeats
    count["lookup_reject_duplicate"] += repeats
    focus, select = publication._entries(engine.world, requests)
    result = {}
    if focus:
        w = production_view(engine.world, count)
        search = Scanner(w)
        for r in search.scan(focus, select):
            d, _ = identify(w, r)
            if d in requests:
                result[d] = None if d in result else r
        count.update({"lookup_" + k: v for k, v in search.count.items()})
    for d, i in requests.items():
        try:
            state = publication.admit(engine, i, result.get(d))
        except Refused as e:
            state = "refused"
            count["lookup_reject_" + str(e)] += 1
        count["producer_" + state] += 1
        count["lookup_" + state] += 1
    count["lookup_cpu_ns"] += process_time_ns() - started
