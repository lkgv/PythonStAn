"""Non-closing two-hop property receivers with a signed initializer path.

The result field can be mutable. Proof of the initializer branch and a
physical load are sufficient only for a conditional use. Never grant a
unique return class, mutate a slot, or close a missing-attribute path.
"""

from __future__ import annotations
import ast
from collections import defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.ordered_property_v31 import precedes
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_binding_v31 import bind, arguments
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_routes_v31 import symbol
from pythonstan.tcb_core.gates.witness_search_v31 import first
from pythonstan.tcb_core.gates.witness_table_v31 import var
from pythonstan.tcb_core.gates.witness_world_v31 import Member


@dataclass(frozen=True, slots=True)
class Flow:
    receiver: str
    source: int
    store: int
    read: int
    ret: int
    field: str


@dataclass(frozen=True, slots=True)
class Use:
    flow: Flow
    site: int
    member: Member
    op: str


def _unique(w, unit, raw, prior):
    site = w.single(unit, raw)
    require(
        site
        and precedes(unit, site, prior)
        and site.stmt_id not in unit.compiler_only_dispatch_ids,
        "origin",
    )
    return site


class Follow:
    def __init__(self, domain):
        self.d = domain
        self.w = domain.w
        self.count = domain.count
        self.cache = {}
        self.by_mod = {}
        self.lookups = {}

    def node(self, u, st, kind):
        mod = u.module_qualname
        if mod not in self.by_mod:
            tree = self.w.lens.modules[mod]
            entries = defaultdict(list)
            for n in ast.walk(tree):
                if isinstance(n, (ast.Return, ast.Attribute, ast.Call)):
                    entries[type(n), _span(n)].append(n)
            self.by_mod[mod] = entries
        hits = self.by_mod[mod].get((kind, _span(st)), ())
        require(len(hits) == 1, "syntax")
        return hits[0]

    def project(self, selected):
        key = (selected.receiver, selected.access.definition)
        if key not in self.cache:
            try:
                self.cache[key] = self._project(selected)
            except Refused as err:
                self.count["chain_veto_" + str(err)] += 1
                self.cache[key] = None
        return self.cache[key]

    def _project(self, selected):
        w = self.w
        getter = selected.access.target
        self.count["chain_checked"] += 1
        name = first(getter)
        require(name and not w.binding.get((getter.scope_id, name)), "getter")
        returns = [s for s in getter.stmts if isinstance(s, ir.IRReturnStmt)]
        require(len(returns) == 1 and returns[0].value_var, "return")
        ret = returns[0]
        node = self.node(getter, ret, ast.Return)
        require(
            isinstance(node.value, ast.Attribute)
            and isinstance(node.value.value, ast.Name)
            and node.value.value.id == name,
            "direct-field",
        )
        read = _unique(w, getter, ret.value_var, ret)
        require(
            isinstance(read, ir.IRLoadAttr)
            and read.base_var == name
            and _span(node.value) == _span(read)
            and read.attr_name == node.value.attr,
            "read",
        )
        initializer = w.member(selected.receiver, "__init__")
        require(
            initializer and initializer.binding == "method" and symbol(initializer.scope.qualname),
            "initializer",
        )
        body = initializer.scope
        self_arg = first(body)
        require(self_arg and not w.binding.get((body.scope_id, self_arg)), "initializer-receiver")
        stores = [
            s
            for s in body.stmts
            if isinstance(s, ir.IRStoreAttr)
            and s.base_var == self_arg
            and s.attr_name == read.attr_name
        ]
        require(
            len(stores) == 1 and stores[0].stmt_id not in body.compiler_only_dispatch_ids, "writes"
        )
        store = stores[0]
        assignment = self.node(body, store, ast.Attribute)
        require(
            isinstance(assignment.ctx, ast.Store)
            and isinstance(assignment.value, ast.Name)
            and assignment.value.id == self_arg
            and assignment.attr == read.attr_name,
            "write",
        )
        call = _unique(w, body, store.value_var, store)
        require(isinstance(call, ir.IRCallStmt) and call.target == store.value_var, "allocation")
        node = self.node(body, call, ast.Call)
        require(
            isinstance(node.func, ast.Name)
            and node.func.id == call.func_var
            and node.func.id not in body.local_vars | body.free_vars,
            "head",
        )
        cls = w.symbol(body.module_qualname, node.func, w.classes)
        require(cls and symbol(cls) and cls != selected.receiver, "result-class")
        require(not w.member(cls, "__new__"), "allocator")
        init = w.member(cls, "__init__")
        self.count["chain_ctor_binds"] += 1
        if init:
            require(
                init.binding == "method" and bind(init, call, None, arguments(call)) is not None,
                "constructor-bind",
            )
        else:
            require(not call.pos_args and not call.kw_args and w.lineage_ok(cls), "unknown-init")
        self.count["chain_producers"] += 1
        return Flow(cls, call.stmt_id, store.stmt_id, read.stmt_id, ret.stmt_id, read.attr_name)

    def child(self, site, flow, op):
        owner = flow.receiver
        w = self.w
        load = site.stmt
        u = site.host
        place = var(u.scope_id, op.base_var)
        if place in self.d.ev.known:
            require(any(row[2] == owner for row in self.d.ev.anchors.get(place, ())), "disjoint")
        label = op.attr_name
        n = self.node(u, op, ast.Attribute)
        read = isinstance(op, ir.IRLoadAttr)
        require(
            n.attr == label and isinstance(n.ctx, ast.Load if read else ast.Store),
            "child-attribute",
        )
        direct = isinstance(n.value, ast.Attribute) and _span(n.value) == _span(load)
        named = isinstance(n.value, ast.Name) and n.value.id == load.target
        require(direct or named, "operand")
        require(not label.startswith("__") and not w.member(owner, "__getattribute__"), "override")
        getter = self.d.lookup.member(owner, label, "read" if read else "write")
        args = () if read else (op.value_var,)
        if getter:
            member = getter.member
            kind = "indirect_property"
        else:
            if read:
                require(
                    not any(
                        label in w.index.writes.get(c, ())
                        or w.binding.get((w.classes[c].scope_id, label))
                        for c in w.order(owner)
                    ),
                    "bound-attribute",
                )
                kind = "indirect_getattr"
            else:
                kind = "indirect_setattr"
            member = w.member(owner, "__getattr__" if read else "__setattr__")
            require(member and member.binding == "method", "absent")
            args = ("$implicit_name", *args)
        require(symbol(member.scope.qualname), "scope")
        self.count["chain_binds"] += 1
        require(bind(member, op, None, (args, ())) is not None, "child-bind")
        return Use(flow, op.stmt_id, member, kind)

    def options(self, site, selected):
        st = site.stmt
        if not isinstance(st, ir.IRLoadAttr) or not st.target:
            return
        u = site.host
        if self.w.single(u, st.target) is not st:
            return
        if u.scope_id not in self.lookups:
            uses = defaultdict(list)
            for z in u.stmts:
                if (
                    isinstance(z, (ir.IRLoadAttr, ir.IRStoreAttr))
                    and z.stmt_id not in u.compiler_only_dispatch_ids
                ):
                    uses[z.base_var].append(z)
            self.lookups[u.scope_id] = uses
        uses = self.lookups[u.scope_id].get(st.target, ())
        if not uses:
            return
        flow = self.project(selected)
        if not flow:
            return
        for op in uses:
            if not precedes(u, st, op) or op.stmt_id in self.d.ev.closed:
                continue
            self.count["chain_attempts"] += 1
            try:
                yield self.child(site, flow, op)
            except Refused as err:
                self.count["chain_refused"] += 1
                self.count["child_veto_" + str(err)] += 1

    def commit(self, engine, site, selected, index):
        for link in self.options(site, selected):
            address = (link.site, link.member.scope.scope_id)
            if address in engine.table.events:
                self.count["chain_covered"] += 1
                continue
            flow = link.flow
            unit, op = self.w.layout[link.site]
            steps = (
                Step(site.stmt.stmt_id, "conditional_receiver", selected.receiver),
                Step(selected.access.definition, "getter", selected.access.target.qualname),
                Step(flow.source, "allocation_branch", flow.receiver),
                Step(flow.store, "initializer", flow.field),
                Step(flow.read, "backing_field", flow.field),
                Step(flow.ret, "return_value", flow.receiver),
                Step(link.site, link.op, link.member.scope.qualname),
            )
            engine.transfers.record(
                unit,
                op,
                link.member,
                Receiver(flow.receiver, None),
                Origin(None, None, index, steps),
                link.op,
            )
            self.count["chain_accepted"] += 1
