"""Positive-only reads and writes through source-ordered property descriptors.

A request is a receiver-class hypothesis at one source expression. It cannot
provide a function, a property binding, an argument signature or a proof.
The receiver remains open throughout. Never change the pointer state here.
"""

from __future__ import annotations
import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import ordered_property_v31 as prop
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, numbers, require
from pythonstan.tcb_core.gates.witness_binding_v31 import bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_routes_v31 import symbol
from pythonstan.tcb_core.gates.witness_search_v31 import first
from pythonstan.tcb_core.gates.witness_table_v31 import var
from pythonstan.tcb_core.options import ContractKind


@dataclass(frozen=True, slots=True)
class Site:
    host: ir.IRScopeUnit
    stmt: ir.IRLoadAttr | ir.IRStoreAttr
    node: ast.Attribute
    action: str
    lexical: str | None
    shape: str

    @property
    def key(self):
        return norm(self.host.qualname), _span(self.stmt)


@dataclass(frozen=True, slots=True)
class Proposal:
    receiver: str
    access: prop.Accessor


def _node(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _formal(u, name):
    sig = u.param_sig
    return sig and name in (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params)


def _source(w, u, st, n):
    value = n.value
    raw = st.base_var
    rows = w.binding.get((u.scope_id, raw), ())
    if isinstance(value, ast.Name):
        require(raw == value.id, "operand")
        family = w.units.get(u.parent_scope_id)
        if raw == first(u) and family and family.kind is ir.ScopeKind.CLASS and not rows:
            require(family.qualname in w.classes and raw != "cls", "class-receiver")
            fn = w.index.functions.get(u.scope_id)
            require(fn and fn.binding in ("method", "property", "unknown"), "not-instance")
            return family.qualname, "first"
        if _formal(u, raw) and not rows:
            return None, "parameter"
        if raw not in u.local_vars and raw not in u.free_vars:
            require(not w.symbol(u.module_qualname, value, w.classes), "class-expression")
            require(raw not in w.lens.imports.get(u.module_qualname, {}), "imported-name")
        if len(rows) == 1:
            definition = rows[0]
            require(
                not isinstance(definition, (ir.IRAssignConst, ir.IRClassDef, ir.IRFuncDef)),
                "wrong-base",
            )
            if isinstance(definition, ir.IRCallStmt) and prop.precedes(u, definition, st):
                value = definition.func_var
                if value.isidentifier() and value not in u.local_vars | u.free_vars:
                    candidate = w.lens.resolve(u.module_qualname, value, w.classes)
                    if candidate:
                        return candidate, "constructor"
        return None, "name"
    require(len(rows) == 1, "base-count")
    source = rows[0]
    require(
        prop.precedes(u, source, st)
        and source.stmt_id not in u.compiler_only_dispatch_ids
        and _span(source) == _span(value),
        "base-reach",
    )
    if isinstance(value, ast.Attribute):
        require(
            isinstance(source, ir.IRLoadAttr) and source.attr_name == value.attr, "base-attribute"
        )
        return None, "field"
    if isinstance(value, ast.Call):
        require(isinstance(source, ir.IRCallStmt), "base-call")
        cls = w.symbol(u.module_qualname, value.func, w.classes)
        if cls:
            return cls, "constructor"
        return None, "call"
    require(isinstance(value, ast.Subscript) and isinstance(source, ir.IRLoadSubscr), "base-index")
    return None, "index"


class Domain:
    def __init__(self, w, ev, count, focus=None):
        self.w = w
        self.ev = ev
        self.count = count
        self.lookup = prop.Catalogue(w, count)
        syms = self.lookup.options
        cases = []
        need = defaultdict(set)
        self.by = defaultdict(list)
        for sid, (u, st) in w.layout.items():
            if not isinstance(st, (ir.IRLoadAttr, ir.IRStoreAttr)):
                continue
            action = "read" if isinstance(st, ir.IRLoadAttr) else "write"
            if (st.attr_name, action) not in syms:
                continue
            if sid in u.compiler_only_dispatch_ids or sid in ev.closed:
                continue
            if u.kind is not ir.ScopeKind.FUNCTION or not symbol(u.qualname):
                continue
            host = norm(u.qualname)
            if len(w.keys[u.qualname]) != 1 or u.qualname in w.lens.ambiguous:
                continue
            if focus is not None and (host, _span(st)) not in focus:
                continue
            cases.append((u, st, action))
            need[u.module_qualname].add(_span(st))
        syntax = defaultdict(list)
        for mod, positions in need.items():
            if mod not in w.lens.modules:
                continue
            for n in ast.walk(w.lens.modules[mod]):
                if isinstance(n, ast.Attribute) and _span(n) in positions:
                    syntax[mod, _span(n)].append(n)
        for u, st, action in cases:
            nodes = syntax.get((u.module_qualname, _span(st)), ())
            if len(nodes) != 1 or nodes[0].attr != st.attr_name:
                continue
            n = nodes[0]
            if not isinstance(n.ctx, ast.Load if action == "read" else ast.Store):
                continue
            try:
                own, shape = _source(w, u, st, n)
            except Refused as exc:
                count["base_" + str(exc)] += 1
                continue
            site = Site(u, st, n, action, own, shape)
            self.by[site.key].append(site)
        count["positions"] = len(self.by)

    def match(self, site, c):
        w = self.w
        st = site.stmt
        owner = site.lexical
        require(c in w.classes and symbol(c), "class")
        if owner is not None:
            if site.shape == "constructor":
                require(c == owner, "constructor")
            else:
                require(owner in w.order(c), "lexical")
        access = self.lookup.member(c, st.attr_name, site.action)
        require(access and symbol(access.target.qualname), "absent")
        place = var(site.host.scope_id, st.base_var)
        if place in self.ev.known:
            require(any(row[2] == c for row in self.ev.anchors.get(place, ())), "disjoint")
        args = () if site.action == "read" else (st.value_var,)
        self.count["native_binds"] += 1
        require(bind(access.member, st, None, (args, ())) is not None, "signature")
        return Proposal(c, access)

    def menus(self):
        for key, sites in sorted(self.by.items()):
            if len(sites) != 1:
                continue
            site = sites[0]
            st = site.stmt
            names = set(self.lookup.options.get((st.attr_name, site.action), {}))
            if site.lexical:
                names.add(site.lexical)
            choices = []
            for c in sorted(names):
                try:
                    choices.append(self.match(site, c))
                except Refused as exc:
                    self.count["skip_" + str(exc)] += 1
            if choices:
                yield site, choices


def _commit(engine, selected, site, index):
    a = selected.access
    u = site.host
    st = site.stmt
    final = "property_" + site.action
    steps = (
        Step(st.stmt_id, "conditional_receiver", selected.receiver),
        Step(a.definition, "accessor", a.target.qualname),
        Step(a.factory, a.form, a.name),
        Step(st.stmt_id, final, a.target.qualname),
    )
    proof = Origin(None, None, index, steps)
    engine.transfers.record(u, st, a.member, Receiver(selected.receiver, None), proof, final)


def requests(plan, kind):
    out = []
    for i, q in enumerate(plan.queries):
        if q.kind != kind:
            continue
        try:
            p = numbers(q.subject)
            require(
                q.scope == norm(q.scope) and symbol(q.scope) and q.subject == ".".join(map(str, p)),
                "key",
            )
            key = (q.scope, p)
        except Refused:
            key = None
        for name in q.members:
            out.append((key, name, i))
    return out


def release(engine, plan):
    start = process_time_ns()
    chosen = requests(plan, ContractKind.PROPERTY_EVENT)
    if not chosen:
        return
    count = Counter(attempts=len(chosen))
    domain = Domain(engine.world, engine.ev, count, {key for key, _, _ in chosen if key})
    from pythonstan.tcb_core.gates.ordered_follow_v31 import Follow

    flow = Follow(domain)
    pairs = set()
    off = engine.table.count.get("directions", 0) + len(plan.queries) * 2
    for key, name, i in chosen:
        try:
            require(key and symbol(name) and norm(name) == name, "identity")
            require((key, name) not in pairs, "duplicate")
            pairs.add((key, name))
            sites = domain.by.get(key, ())
            require(len(sites) == 1, "alignment")
            site = sites[0]
            selected = domain.match(site, engine.world.name(name))
            address = (site.stmt.stmt_id, selected.access.target.scope_id)
        except Refused as exc:
            count["refused"] += 1
            count["veto_" + str(exc)] += 1
        else:
            if address in engine.table.events:
                count["covered"] += 1
            else:
                _commit(engine, selected, site, off + i)
                count["accepted"] += 1
            flow.commit(engine, site, selected, off + i)
    count["cpu_ns"] = process_time_ns() - start
    engine.table.count.update({"ordered_" + k: v for k, v in count.items()})
