"""Conditional, terminal constructor demands for signed IR. No allocation or receiver injection."""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_table_v31 import var


@dataclass(frozen=True, slots=True)
class Host:
    raw: str
    cls: str
    member: object


def _host(world, u):
    owner = world.units.get(u.parent_scope_id)
    if not owner or owner.qualname not in world.classes:
        return
    tag = u.qualname.rpartition(".")[2]
    m = world.member(owner.qualname, tag)
    if not m or m.scope is not u or m.binding not in ("method", "classmethod"):
        return
    first = family._first(u)
    if not first or world.binding.get((u.scope_id, first)):
        return
    return Host(first, owner.qualname, m)


def _default(node, raw):
    sig = node.args
    pos = (*sig.posonlyargs, *sig.args)
    for key, val in zip(pos[len(pos) - len(sig.defaults) :], sig.defaults, strict=True):
        if key.arg == raw:
            return val
    for key, val in zip(sig.kwonlyargs, sig.kw_defaults, strict=True):
        if key.arg == raw:
            return val


def _syntax(world, u, st, node):
    f = node.func
    if isinstance(f, ast.Name):
        return st.func_var == f.id
    if not isinstance(f, (ast.Attribute, ast.Call)):
        return False
    source = world.single(u, st.func_var)
    if not source or _span(source) != _span(f):
        return False
    if isinstance(f, ast.Attribute):
        return (
            isinstance(source, ir.IRLoadAttr)
            and source.attr_name == f.attr
            and (not isinstance(f.value, ast.Name) or source.base_var == f.value.id)
        )
    return bool(
        isinstance(source, ir.IRCallStmt)
        and source.func_var == "type"
        and isinstance(f.func, ast.Name)
        and f.func.id == "type"
        and not f.keywords
        and len(f.args) == 1
        and isinstance(f.args[0], ast.Name)
        and source.pos_args == ((f.args[0].id, False),)
        and not source.kw_args
    )


def _bind(engine, u, host, expr, st, c, m, role, count):
    args = arguments(st)
    if args is not None:
        count["binders"] += 1
        return bind(m, st, None, args, bound=role != "unbound") is not None
    if role == "unbound" or not host:
        return False
    site = family.Site(u, st, host.raw, host.cls, None, "__init__", True)
    shape = family._shape(site, m, count)
    if shape is None:
        return False
    stars = {k for k, packed in st.pos_args if packed}
    maps = {raw for key, raw in st.kw_args if key is None}
    w = engine.world
    if any(w.binding.get((u.scope_id, key)) for key in stars | maps):
        return False
    fn = w.lens.defs[u.qualname].node
    interval = family._side_effects(fn, expr, stars, maps)
    option = family.Alternative(c, m, 0, 0, shape)
    return bool(interval is not None and family._bounds(st, option, host.member, interval, count))


class Routes:
    def __init__(self, engine, permitted):
        self.engine = engine
        self.w = engine.world
        self.allow = permitted
        self.count = Counter()
        self.domain = family.Domain(self.w, engine.ev, allow=permitted)
        self.chain = self.domain.chain
        self.native = defaultdict(set)
        self.names = defaultdict(list)
        self.assign = {}
        for c in sorted(self.w.classes):
            if not permitted(c):
                continue
            self.names[c.rpartition(".")[2]].append(c)
            self._constants(c)
        for site, q in engine.ev.exact:
            if q in self.w.classes and permitted(q):
                self.native[site].add(q)

    def _constants(self, c):
        mod = self.w.classes[c].module_qualname
        for n in self.w.lens.classes[c].body:
            if not isinstance(n, ast.Assign) or len(n.targets) != 1:
                continue
            if not isinstance(n.targets[0], ast.Name):
                continue
            key = n.targets[0].id
            if not (candidate := self.chain.expanded(mod, n.value)):
                continue
            if (c, key) in self.assign:
                self.assign[c, key] = None
            else:
                self.assign[c, key] = candidate

    def _owners(self, u, host):
        related = self.domain.desc.get(host.cls, ())
        if len(related) > 256:
            return
        place = var(u.scope_id, host.raw)
        actual = None
        if host.member.binding == "method" and place in self.engine.ev.known:
            actual = {z[2] for z in self.engine.ev.anchors.get(place, ())}
        for c in related:
            if actual is not None and c not in actual:
                continue
            m = self.chain.member(c, u.qualname.rpartition(".")[2])
            if m and m.scope is u:
                yield c

    def _class_attr(self, u, host, key):
        for owner in self._owners(u, host):
            for b in self.chain.local_order(owner):
                if (b, key) in self.assign:
                    if candidate := self.assign[b, key]:
                        yield candidate
                    break
                if key in self.w.index.writes.get(b, ()):
                    break

    def _unshadowed(self, u, name):
        if name in u.local_vars or name in u.free_vars:
            return False
        if name in self.w.lens.imports.get(u.module_qualname, {}):
            return False
        units = self.w.keys.get(u.module_qualname, ())
        if len(units) != 1 or self.w.binding.get((units[0].scope_id, name)):
            return False
        return not any(
            isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names)
            for n in self.w.lens.modules[u.module_qualname].body
        )

    def _declared(self, u, f):
        head = f.value if isinstance(f, ast.Attribute) else f
        if not isinstance(head, ast.Name) or head.id in u.local_vars or head.id in u.free_vars:
            return
        return self.chain.expanded(u.module_qualname, f)

    def _named(self, u, host, f):
        if isinstance(f, ast.Name):
            if c := self._declared(u, f):
                yield c, "direct"
            elif host and f.id == host.raw and host.member.binding == "classmethod":
                for c in self._owners(u, host):
                    yield c, "cls"
            elif not self.w.binding.get((u.scope_id, f.id)):
                value = _default(self.w.lens.defs[u.qualname].node, f.id)
                if value and (c := self.chain.expanded(u.module_qualname, value)):
                    yield c, "default"
            return
        if isinstance(f, ast.Call):
            if (
                host
                and host.member.binding == "method"
                and f.args[0].id == host.raw
                and self._unshadowed(u, "type")
            ):
                for c in self._owners(u, host):
                    yield c, "type"
            return

    def _attribute(self, u, host, st, f):
        if f.attr == "__init__":
            if (
                host
                and host.member.binding == "method"
                and st.pos_args
                and st.pos_args[0] == (host.raw, False)
                and (c := self._declared(u, f.value))
                and c in self.chain.local_order(host.cls)
            ):
                yield c, "unbound"
            return
        if c := self._declared(u, f):
            yield c, "direct"
            return
        if host and isinstance(f.value, ast.Name) and f.value.id == host.raw:
            if f.attr == "__class__" and host.member.binding == "method":
                for c in self._owners(u, host):
                    yield c, "class"
                return
            constants = tuple(self._class_attr(u, host, f.attr))
            if constants:
                for c in constants:
                    yield c, "constant"
                return

    def _classes(self, u, host, st, node, nominal):
        f = node.func
        if self.native.get(st.stmt_id):
            for c in sorted(self.native[st.stmt_id]):
                yield c, "native"
            return
        if var(u.scope_id, st.func_var) in self.engine.ev.known:
            return
        if not isinstance(f, ast.Attribute):
            yield from self._named(u, host, f)
            return
        attrs = tuple(self._attribute(u, host, st, f))
        if attrs:
            yield from attrs
            return
        if nominal and f.attr[:1].isupper():
            group = self.names.get(f.attr, ())
            if len(group) <= 8:
                for c in group:
                    yield c, "symbol"

    def _targets(self, u, host, st, node, nominal):
        seen = set()
        for c, role in self._classes(u, host, st, node, nominal):
            if c in seen:
                continue
            seen.add(c)
            self.count["attempted"] += 1
            m = self.chain.member(c, "__init__") if self.allow(c) else None
            if not m or m.binding != "method" or not self.allow(m.scope.qualname):
                self.count["refused"] += 1
                continue
            q = m.scope.qualname
            if q in self.w.lens.ambiguous or len(self.w.keys[q]) != 1:
                self.count["ambiguous"] += 1
                continue
            if (st.stmt_id, q) in self.engine.ev.exact or (
                st.stmt_id,
                m.scope.scope_id,
            ) in self.engine.table.events:
                self.count["covered"] += 1
                continue
            if not _bind(self.engine, u, host, node, st, c, m, role, self.count):
                self.count["binding_refused"] += 1
                continue
            yield c, role, m

    def _calls(self, u):
        fn = self.w.lens.defs.get(u.qualname)
        if not fn or not isinstance(fn.node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return
        head = _host(self.w, u)
        calls = defaultdict(list)
        for n in ast.walk(fn.node):
            if isinstance(n, ast.Call):
                calls[_span(n)].append(n)
        for st in u.stmts:
            if not isinstance(st, ir.IRCallStmt) or st.stmt_id in self.engine.ev.closed:
                continue
            if st.stmt_id in u.compiler_only_dispatch_ids or st.generator_body is not None:
                continue
            group = calls.get(_span(st), ())
            if len(group) != 1 or not _syntax(self.w, u, st, group[0]):
                continue
            self.count["calls"] += 1
            yield head, st, group[0]

    def emit(self, nominal):
        for u in self.w.units.values():
            if u.kind is not ir.ScopeKind.FUNCTION or not self.allow(u.qualname):
                continue
            if len(self.w.keys[u.qualname]) != 1 or u.qualname in self.w.lens.ambiguous:
                continue
            for host, st, node in self._calls(u):
                for c, role, m in self._targets(u, host, st, node, nominal):
                    i = st.stmt_id
                    form = "ctor_" + role
                    path = (Step(i, form, c), Step(i, "constructor", m.scope.qualname))
                    proof = Origin(None, None, None, path)
                    self.engine.transfers.record(u, st, m, Receiver(c, None), proof, form)
                    self.count["conditional"] += 1
                    self.count[role] += 1


def release(engine, *, nominal=False, allow=None):
    """Untrusted-independent positive alternatives only, never sufficient to close a call."""
    begin = process_time_ns()
    permitted = family._public if allow is None else lambda q: family._public(q) and allow(q)
    route = Routes(engine, permitted)
    prior = len(engine.table.events)
    if not engine.table.stop:
        route.emit(nominal)
    route.count["emitted"] = len(engine.table.events) - prior
    route.count["cpu_ns"] = process_time_ns() - begin
    engine.table.count.update({"ctor_" + k: v for k, v in route.count.items()})
    return route.count
