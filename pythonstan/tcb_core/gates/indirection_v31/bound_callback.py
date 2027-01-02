"""Reconstruct nonlocal bound-callable deliveries without inferring a closure."""

from __future__ import annotations

import ast
from collections import Counter, defaultdict

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.indirection_v31.bound_supplier import Suppliers
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.indirection_v31.variadic_use import _body, _valid
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, require
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_routes_v31 import symbol
from pythonstan.tcb_core.gates.witness_table_v31 import var


def _compatible(w, ev, root, uid, label):
    place = var(uid, label)
    if place not in ev.known:
        return True
    for _, _, cls, _ in ev.anchors.get(place, ()):
        if cls == root or root in w.order(cls):
            return True
    return False


def check_receiver(engine, row):
    w = engine.world
    for action, sid, label in row.path:
        unit, st = w.layout[sid]
        if action == "bound-member":
            require(isinstance(st, ir.IRLoadAttr), "origin")
            place = var(unit.scope_id, st.base_var)
            if place in engine.ev.known:
                for _, _, cls, _ in engine.ev.anchors.get(place, ()):
                    m = w.member(cls, st.attr_name)
                    if m and m.scope.qualname == row.target:
                        break
                else:
                    raise Refused("closed_receiver")
            slot = var(unit.scope_id, st.target)
            require(slot not in engine.ev.known, "closed_member")
        if action == "read-alias":
            parent = w.units[unit.parent_scope_id]
            require(
                _compatible(w, engine.ev, parent.qualname, unit.scope_id, st.base_var),
                "closed_owner",
            )


class Scanner:
    def __init__(self, w):
        self.w = w
        self.stats = Counter()
        self.source = Suppliers(w)
        self.owners = defaultdict(list)
        self.mro = family.Lineage(w, lambda q: symbol(norm(q)))
        for c in sorted(w.classes):
            if not symbol(norm(c)):
                continue
            for n in w.lens.classes[c].body:
                if isinstance(n, ast.FunctionDef) and not n.name.startswith("__"):
                    self.owners[n.name].append(c)

    def receivers(self, a):
        w = self.w
        unit = a.owner
        key = a.value.base_var
        expr = a.expr.value
        method = a.value.attr_name
        if isinstance(expr, ast.Name):
            cls = w.units.get(unit.parent_scope_id)
            if cls and cls.kind is ir.ScopeKind.CLASS and family._first(unit) == key:
                root = w.member(cls.qualname, method)
                if root:
                    yield cls.qualname, root
                return
            if not w.binding.get((unit.scope_id, key)) and key not in unit.local_vars:
                ref = w.lens.imports.get(unit.module_qualname, {}).get(key)
                if ref and (ref in w.lens.modules or ref in w.classes):
                    return
            local = unit.module_qualname + "." + key
            if local in w.classes or local in w.lens.defs:
                return
            writer = w.single(unit, key)
            if isinstance(writer, (ir.IRAssignConst, ir.IRAllocObj)):
                return
            if isinstance(writer, ir.IRCallStmt):
                nodes = self.source.calls.get((unit.module_qualname, _span(writer)), ())
                if len(nodes) == 1:
                    direct = self.mro.expanded(unit.module_qualname, nodes[0].func)
                    if direct:
                        m = self.mro.member(direct, method)
                        if m:
                            yield direct, m
                        return
        elif isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name):
            target = self.mro.expanded(unit.module_qualname, expr.func)
            if target:
                m = self.mro.member(target, method)
                if m:
                    yield target, m
                return
        if len(self.owners[method]) > 64:
            self.stats["width_limit"] += 1
            return
        for cls in self.owners[method]:
            m = self.mro.member(cls, method)
            if m and m.scope.parent_scope_id == w.classes[cls].scope_id:
                yield cls, m

    def prove(self, u, call, cls, m, a, channel, transfer, expr):
        w = self.w
        target = m.scope
        require(_valid(w, target), "signature")
        _body(w, m)
        require(arguments(call) is not None, "unpack")
        self.stats["native_binds"] += 1
        require(
            bind(m, call, None, arguments(call), bound=m.binding != "staticmethod") is not None,
            "rejected_arity",
        )
        require(a.value.attr_name == target.qualname.rpartition(".")[2], "nonidentity")
        # A real function definition is required; no bare method-string witness.
        parent = w.units[target.parent_scope_id]
        decls = [
            d
            for d in parent.stmts
            if isinstance(d, ir.IRFuncDef)
            and d.child_scope_id == target.scope_id
            and d.stmt_id not in parent.compiler_only_dispatch_ids
        ]
        require(len(decls) == 1, "definition")
        declaration = decls[0]
        steps = [
            Step("declare-member", declaration.stmt_id, target.qualname),
            Step("bound-member", a.value.stmt_id, cls),
            *transfer,
            Step(
                "deliver-" + channel,
                call.stmt_id,
                call.func_var if channel != "field" else expr.func.attr,
            ),
            Step("bind", call.stmt_id, target.qualname),
        ]
        return Candidate(
            u.qualname,
            target.qualname,
            _span(call),
            call.stmt_id,
            "bound." + channel,
            "structural",
            tuple(steps),
            ("binding-retained", "control-flow", "host-activation", "nominal-receiver"),
        )

    def scan(self, focus=None):
        valid = {}
        for u, call in self.w.layout.values():
            if not isinstance(call, ir.IRCallStmt) or (
                focus is not None and call.stmt_id not in focus
            ):
                continue
            if (
                u.kind is not ir.ScopeKind.FUNCTION
                or call.stmt_id in u.compiler_only_dispatch_ids
                or self.source.bodies.get(u) is None
            ):
                continue
            self.stats["searched"] += 1
            try:
                a, channel, transfer, expr = self.source.find(u, call)
            except Refused as e:
                self.stats["skip_" + str(e)] += 1
                continue
            self.stats["roots"] += 1
            for cls, m in self.receivers(a):
                self.stats["candidate_paths"] += 1
                try:
                    r = self.prove(u, call, cls, m, a, channel, transfer, expr)
                except Refused as e:
                    self.stats[str(e)] += 1
                    continue
                valid[r.statement, r.target] = r
        return list(valid.values())
