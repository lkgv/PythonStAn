"""Conditional dispatch from installed property aliases and reflected class dictionaries.

A finite name or installed callback is sufficient to check a possible
descriptor call. It is not evidence that the host has a concrete ingress.
These terminal events do not write the field or refine its return.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_proof_v31 import _alias
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused
from pythonstan.tcb_core.gates.witness_binding_v31 import bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_search_v31 import first
from pythonstan.tcb_core.gates.witness_table_v31 import Event, var
from pythonstan.tcb_core.gates.witness_world_v31 import _bound


@dataclass(frozen=True, slots=True)
class Candidate:
    host: int
    site: int
    cls: str
    label: str
    target: int
    action: str
    installed: int


def _name(n, value):
    return isinstance(n, ast.Name) and n.id == value


def _instance_cls(n, raw):
    return (
        (isinstance(n, ast.Attribute) and _name(n.value, raw) and n.attr == "__class__")
        or (isinstance(n, ast.Call)
        and _name(n.func, "type")
        and not n.keywords
        and len(n.args) == 1
        and _name(n.args[0], raw))
    )


def _class_items(node, raw):
    if not (
        isinstance(node, ast.Call)
        and not node.args
        and not node.keywords
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "items"
    ):
        return False
    source = node.func.value
    if isinstance(source, ast.Attribute) and source.attr == "__dict__":
        return _instance_cls(source.value, raw)
    return (
        isinstance(source, ast.Call)
        and _name(source.func, "vars")
        and not source.keywords
        and len(source.args) == 1
        and _instance_cls(source.args[0], raw)
    )


def _public(test, label):
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        x = test.operand
        return (
            isinstance(x, ast.Call)
            and isinstance(x.func, ast.Attribute)
            and x.func.attr == "startswith"
            and _name(x.func.value, label)
            and len(x.args) == 1
            and isinstance(x.args[0], ast.Constant)
            and x.args[0].value == "_"
            and not x.keywords
        )
    if not (
        isinstance(test, ast.Compare)
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.NotEq)
        and isinstance(test.comparators[0], ast.Constant)
        and test.comparators[0].value == "_"
    ):
        return False
    x = test.left
    return (
        isinstance(x, ast.Subscript)
        and _name(x.value, label)
        and isinstance(x.slice, ast.Slice)
        and x.slice.lower is None
        and isinstance(x.slice.upper, ast.Constant)
        and x.slice.upper.value == 1
        and x.slice.step is None
    )


def _filters(node, label, value):
    terms = node.values if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And) else [node]
    public = typed = False
    for t in terms:
        if (
            _name(getattr(t, "func", None), "isinstance")
            and isinstance(t, ast.Call)
            and not t.keywords
            and len(t.args) == 2
            and _name(t.args[0], value)
            and _name(t.args[1], "property")
        ):
            typed = True
        elif _public(t, label):
            public = True
        else:
            return None
    return public if typed else None


def _getters(fn, raw):
    """Recognize a class items traversal with an explicit property type test."""
    for n in fn.body:
        if not isinstance(n, ast.For) or not _class_items(n.iter, raw):
            continue
        if not (
            isinstance(n.target, ast.Tuple)
            and len(n.target.elts) == 2
            and all(isinstance(x, ast.Name) for x in n.target.elts)
        ):
            continue
        key, value = (x.id for x in n.target.elts)
        if len({key, value, raw}) != 3 or len(n.body) != 1 or not isinstance(n.body[0], ast.If):
            continue
        guard = n.body[0]
        public = _filters(guard.test, key, value)
        if public is None or len(guard.body) != 1:
            continue
        stmt = guard.body[0]
        if not isinstance(stmt, (ast.Assign, ast.Expr, ast.Return)):
            continue
        expr = stmt.value
        if (
            isinstance(expr, ast.Call)
            and _name(expr.func, "getattr")
            and len(expr.args) == 2
            and not expr.keywords
            and _name(expr.args[0], raw)
            and _name(expr.args[1], key)
        ):
            yield expr, public, key


def _methods(w, cls, u, name):
    member = w.member(cls, name)
    return bool(member and member.binding == "method" and member.scope is u)


class Installed:
    def __init__(self, w):
        self.w = w
        self.inherited = defaultdict(list)
        self.alias = defaultdict(dict)
        for cls in sorted(w.classes):
            node = w.lens.classes[cls]
            for base in w.order(cls):
                self.inherited[base].append(cls)
            for a in node.body:
                if (
                    isinstance(a, ast.Assign)
                    and len(a.targets) == 1
                    and isinstance(a.targets[0], ast.Name)
                    and isinstance(a.value, ast.Call)
                    and _name(a.value.func, "property")
                ):
                    self.alias[cls][a.targets[0].id] = a

    def _rows(self, u, raw, st, cls, key, action):
        w = self.w
        for owner in w.order(cls):
            if key not in w.index.writes.get(owner, ()):
                continue
            if key not in self.alias.get(owner, {}):
                break
            try:
                callback = _alias(self, cls, key, action)
            except Refused:
                break
            installed = w.single(w.classes[owner], key)
            if not installed:
                break
            params = ((st.value_var,) if action == "write" else (), ())
            if bind(callback, st, None, params) is not None:
                yield Candidate(
                    u.scope_id,
                    st.stmt_id,
                    cls,
                    key,
                    callback.scope.scope_id,
                    "property_alias_" + action,
                    installed.stmt_id,
                )
            break

    def _loop(self, u, cls, fn, raw, public, key, expr):
        w = self.w
        node = w.lens.classes[cls]
        tree = w.lens.modules[u.module_qualname]
        builtins = ("getattr", "property", "isinstance", "type", "vars")
        if any(_bound(tree, node, b) or b in u.local_vars | u.free_vars for b in builtins):
            return
        sites = [
            s
            for s in u.stmts
            if isinstance(s, ir.IRCallStmt)
            and _span(s) == _span(expr)
            and s.func_var == "getattr"
            and s.pos_args == ((raw, False), (key, False))
            and not s.kw_args
            and s.stmt_id not in u.compiler_only_dispatch_ids
        ]
        if len(sites) != 1:
            return
        st = sites[0]
        for decl in node.body:
            if (
                not isinstance(decl, ast.FunctionDef)
                or len(decl.decorator_list) != 1
                or not _name(decl.decorator_list[0], "property")
                or (public and decl.name.startswith("_"))
            ):
                continue
            member = w.member(cls, decl.name)
            if (
                not member
                or member.binding != "property"
                or member.scope.parent_scope_id != w.classes[cls].scope_id
                or bind(member, st, None, ((), ())) is None
            ):
                continue
            signed = [
                i
                for i in w.classes[cls].stmts
                if isinstance(i, ir.IRFuncDef)
                and i.child_scope_id == member.scope.scope_id
                and _span(i) == _span(decl)
            ]
            if len(signed) == 1:
                yield Candidate(
                    u.scope_id,
                    st.stmt_id,
                    cls,
                    decl.name,
                    member.scope.scope_id,
                    "reflected_property",
                    signed[0].stmt_id,
                )

    def scan(self):
        w = self.w
        keyed = {k for v in self.alias.values() for k in v}
        for u in w.units.values():
            if u.kind is not ir.ScopeKind.FUNCTION or u.qualname in w.lens.ambiguous:
                continue
            parent = w.units.get(u.parent_scope_id)
            raw = first(u)
            if (
                not raw
                or not parent
                or parent.qualname not in w.classes
                or w.binding.get((u.scope_id, raw))
            ):
                continue
            cls = parent.qualname
            fn = w.lens.defs.get(u.qualname)
            if not fn or fn.owner != cls or not _methods(w, cls, u, fn.node.name):
                continue
            for expr, public, key in _getters(fn.node, raw):
                yield from self._loop(u, cls, fn.node, raw, public, key, expr)
            for st in u.stmts:
                if (
                    st.stmt_id in u.compiler_only_dispatch_ids
                    or not isinstance(st, (ir.IRLoadAttr, ir.IRStoreAttr))
                    or st.base_var != raw
                    or st.attr_name not in keyed
                ):
                    continue
                kind = "write" if isinstance(st, ir.IRStoreAttr) else "read"
                for c in self.inherited[cls][:96]:
                    if _methods(w, c, u, fn.node.name):
                        yield from self._rows(u, raw, st, c, st.attr_name, kind)


def effect_of_getattr(engine, row):
    """The direct target remains getattr. Only its implicit read is a hypothesis."""
    if row.action != "reflected_property":
        return False
    ctx = engine.world.ctx
    if ctx is None or (row.site, "builtins.getattr") not in engine.ev.exact:
        return False
    targets = {e.callee_qualname for e in ctx.s._calls_by_stmt.get(row.site, ())}
    return targets == {"builtins.getattr"}


def release(engine):
    if engine.table.stop:
        return
    t = process_time_ns()
    table = engine.table
    w = engine.world
    for row in Installed(w).scan():
        table.count["reflect_descriptor_checks"] += 1
        if row.action == "reflected_property":
            if not effect_of_getattr(engine, row):
                table.count["reflect_not_builtin"] += 1
                continue
        elif row.site in engine.ev.closed:
            continue
        host = w.units[row.host]
        place = var(row.host, first(host))
        if place in engine.ev.known and not any(
            c == row.cls for _, _, c, _ in engine.ev.anchors.get(place, ())
        ):
            table.count["reflect_closed_conflict"] += 1
            continue
        key = row.site, row.target
        if key in table.events:
            continue
        proof = Origin(
            None,
            None,
            None,
            (
                Step(row.installed, "installed", row.label),
                Step(row.site, row.action, w.units[row.target].qualname),
            ),
        )
        table.events[key] = Event(
            row.site, row.host, row.target, row.action, Receiver(row.cls, None), proof
        )
        table.count["reflect_descriptor_added"] += 1
    table.count["reflect_descriptor_ns"] += process_time_ns() - t
