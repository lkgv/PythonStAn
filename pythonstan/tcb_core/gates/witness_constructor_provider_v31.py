"""Class-valued properties and one explicitly forwarded instance property.

The first object can itself be a role hypothesis. Keep the establishing store,
accessor or co-use in the proof. A candidate cannot arise from a class spelling
or a property name alone.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import replace

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_constructor_flow_v31 import declaration
from pythonstan.tcb_core.gates.witness_constructor_shape_v31 import Shapes
from pythonstan.tcb_core.gates.witness_constructor_source_v31 import defaults, literal, named
from pythonstan.tcb_core.gates.witness_evidence_v31 import Step
from pythonstan.tcb_core.gates.witness_family_v31 import _first
from pythonstan.tcb_core.gates.witness_world_v31 import Member

_FORBIDDEN = frozenset({"__init__", "__new__", "__bases__", "__class__"})


def _parameters(sig):
    return (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params)


def _base_parameter(u, bases):
    if not isinstance(bases, ast.Tuple) or len(bases.elts) != 1:
        return
    base = bases.elts[0]
    if isinstance(base, ast.Name) and base.id in _parameters(u.param_sig) and base.id != _first(u):
        return base.id


def _safe_namespace(body):
    return not any(
        isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value in _FORBIDDEN
        for n in ast.walk(body)
    )


class Providers:
    def __init__(self, index):
        self.i = index
        self.makers = defaultdict(list)
        self.properties = defaultdict(list)
        self.getters = defaultdict(list)
        for u, label, node, op in self._collect_makers():
            owner = index.owned[u.scope_id]
            if base := index.entry(u, node, index.classes):
                route = declaration(index, base[0], "property")
                if route:
                    self.properties[label].append(
                        (owner, route.hop(op.stmt_id, "class_property", u.qualname), None)
                    )
            if isinstance(node, ast.Call):
                site = index.find(u, node, ir.IRCallStmt)
                if site and site.stmt_id in index.sites and arguments(site) is not None:
                    self._class_property(u, label, owner, node, op, site)
                    self._getter(u, label, owner, node, op, site)
        index.stat["class_properties"] = sum(map(len, self.properties.values()))

    def _collect_makers(self):
        index = self.i
        possible = []
        for uid, ret in index.returns.items():
            if uid not in index.owned or len(ret) != 1:
                continue
            unit = index.w.units[uid]
            value, st = ret[0]
            method = index.method(unit)
            if not method:
                continue
            label = unit.qualname.rpartition(".")[2]
            if method.binding == "property":
                possible.append((unit, label, value, st))
            elif (
                method.binding == "method"
                and isinstance(value, ast.Call)
                and named(value.func, "type")
            ):
                self._maker(method, label, value)
        return possible

    def _creation(self, u, value):
        i = self.i
        if not i.builtin(u, "type") or len(value.args) != 3 or value.keywords:
            return
        key = _base_parameter(u, value.args[1])
        if key is None:
            return
        st = i.find(u, value, ir.IRCallStmt)
        pack = i.find(u, value.args[1], ir.IRAllocObj)
        if not st or st.stmt_id not in i.sites or not pack or pack.alloc_kind != "tuple":
            return
        if st.pos_args[1] == (pack.target, False) and pack.elem_vars == (key,):
            return key, st.stmt_id

    def _lookup(self, u, key, value):
        i = self.i
        if not i.w.binding.get((u.scope_id, key)):
            return None, ()
        prior = i.assignment(u, key, value)
        if not prior:
            return
        call, site = prior
        if not isinstance(call, ast.Call) or len(call.args) != 1 or call.keywords:
            return
        imports = []
        if not named(call.args[0], key) or not i.external(u, call.func, imports):
            return
        if i.sites.get(site) is call:
            return site, tuple(imports)

    def _namespace(self, u, value):
        if not _safe_namespace(self.i.trees[u.scope_id]):
            return
        mapping = value.args[2]
        if isinstance(mapping, ast.Name):
            row = self.i.assignment(u, mapping.id, value)
            if not row:
                return
            mapping = row[0]
        if isinstance(mapping, ast.Call):
            if not named(mapping.func, "dict") or not self.i.builtin(u, "dict"):
                return
            if len(mapping.args) != 1:
                return
            for kw in mapping.keywords:
                if kw.arg in _FORBIDDEN or (
                    kw.arg is None and not named(kw.value, u.param_sig.kwarg_name)
                ):
                    return
            mapping = mapping.args[0]
        return mapping

    def _maker(self, m, label, value):
        u = m.scope
        creation = self._creation(u, value)
        if not creation:
            return
        key, site = creation
        source = self._lookup(u, key, value)
        if not source:
            return
        lookup, imports = source
        mapping = self._namespace(u, value)
        if not isinstance(mapping, ast.Dict):
            return
        roles = []
        for k, v in zip(mapping.keys, mapping.values, strict=True):
            if k is None:
                return
            if named(v, _first(u)):
                roles.append(k)
            elif not literal(k):
                return
        role = roles[0] if len(roles) == 1 else None
        self.makers[label].append((m, key, site, lookup, role, imports))

    def _source(self, u, value):
        if direct := self.i.entry(u, value, self.i.classes):
            return direct
        text = literal(value)
        if not text or "." not in text or text.count(":") > 1:
            return
        full = text.replace(":", ".")
        if not all(x.isidentifier() for x in full.split(".")):
            return
        cls = self.i.lookup(full, self.i.classes)
        if cls and cls in self.i.w.definitions:
            return cls, self.i.w.definitions[cls][1].stmt_id

    def _contradiction(self, u, value, expected):
        """An inferred role cannot replace a visibly different allocation."""
        if isinstance(value, ast.Constant):
            return True
        if not expected:
            return False
        if named(value, _first(u)) and u.scope_id in self.i.owned:
            return expected not in self.i.chain.local_order(self.i.owned[u.scope_id])
        if isinstance(value, ast.Call):
            ref = self.i.entry(u, value.func, self.i.classes)
            if ref and expected not in self.i.chain.local_order(ref[0]):
                return True
        return False

    def _initial_store(self, rows, expected):
        if len(rows) != 1:
            return
        who, op, rhs = rows[0]
        if not who.qualname.endswith(".__init__") or self._contradiction(who, rhs, expected):
            return
        if isinstance(rhs, ast.Name) and rhs.id not in _parameters(who.param_sig):
            return
        return op.stmt_id

    def _stored(self, owner, key, expected=None):
        if self.i.replaced(owner, key):
            return
        for c in self.i.chain.local_order(owner):
            rows = self.i.fields.get((c, key), ())
            if rows:
                return self._initial_store(rows, expected)
            member = self.i.w.member(c, key)
            if member and member.binding == "property":
                if self.i.method(member.scope) != member:
                    return
                returns = self.i.returns.get(member.scope.scope_id, ())
                if len(returns) == 1 and not self._contradiction(
                    member.scope, returns[0][0], expected
                ):
                    return returns[0][1].stmt_id
                return
            if key in self.i.w.index.writes.get(c, ()):
                return

    def _options(self, u, node):
        if not isinstance(node.func, ast.Attribute):
            return
        base = node.func.value
        direct = named(base, _first(u))
        remote = isinstance(base, ast.Attribute) and named(base.value, _first(u))
        if not direct and not remote:
            return
        options = self.makers.get(node.func.attr, ())
        if remote and len(options) != 1:
            return
        if any(kw.arg in _FORBIDDEN for kw in node.keywords):
            return
        for option in options:
            yield option, direct, remote

    def _bindings(self, u, owner, node):
        for option, direct, remote in self._options(u, node):
            maker = option[0]
            provider = self.i.owned.get(maker.scope.scope_id)
            if not provider or self.i.replaced(provider, node.func.attr):
                continue
            storage = self._stored(owner, node.func.value.attr, provider) if remote else None
            if remote and storage is None:
                continue
            if direct and self.i.chain.member(owner, node.func.attr) != maker:
                continue
            kws = tuple((kw.arg, kw.value) for kw in node.keywords)
            link = Shapes(self.i, u).feed(maker, node.args, kws, bound=True)
            if link:
                yield option, storage, link

    def _bases(self, u, owner, link, key, lookup):
        for _, param, arg in link:
            if param != key:
                continue
            candidates = [(u, arg, None)]
            if isinstance(arg, ast.Attribute) and named(arg.value, _first(u)):
                candidates.extend(self.i.class_terms(owner, arg.attr))
            for provider, value, slot in candidates:
                found = self._source(provider, value)
                if not found or (literal(value) is not None and lookup is None):
                    continue
                yield found[0], found[1], slot

    def _class_property(self, u, label, owner, node, op, site):
        for option, storage, link in self._bindings(u, owner, node):
            maker, key, creation, lookup, role_key, imports = option
            role = literal(role_key)
            if isinstance(role_key, ast.Name):
                inputs = defaults(self.i.trees[maker.scope.scope_id])
                inputs.update({param: arg for _, param, arg in link})
                role = literal(inputs.get(role_key.id))
            if role in _FORBIDDEN:
                continue
            for cls, reference, slot in self._bases(u, owner, link, key, lookup):
                route = declaration(self.i, cls, "subclass_factory")
                if not route:
                    continue
                route = route.hop(reference, "base_input", cls)
                if storage is not None:
                    route = route.hop(storage, "factory_receiver_field", owner)
                if slot is not None:
                    route = route.hop(slot, "declared_base", owner)
                route = route.hop(site.stmt_id, "base_argument", maker.scope.qualname)
                if lookup is not None:
                    self.i.hops[lookup, cls] = imports
                    route = route.hop(lookup, "conditional_class_lookup", cls)
                route = route.hop(creation, "single_base_type", cls)
                route = route.hop(op.stmt_id, "class_property", u.qualname)
                self.properties[label].append((owner, route, role))

    def _forwards(self, fn, result):
        return (
            isinstance(result, ast.Call)
            and isinstance(result.func, ast.Call)
            and len(result.func.args) == 1
            and named(result.func.args[0], _first(fn))
            and self.i.external(fn, result.func.func)
            and len(result.args) == 1
            and isinstance(result.args[0], ast.Starred)
            and named(result.args[0].value, fn.param_sig.vararg_name)
            and len(result.keywords) == 1
            and result.keywords[0].arg is None
            and named(result.keywords[0].value, fn.param_sig.kwarg_name)
        )

    def _forwarder(self, u, node, site):
        ref = self.i.entry(u, node.func, self.i.functions)
        fn = ref and self.i.units.get(ref[0])
        if not fn or self.i.trees[fn.scope_id].decorator_list:
            return
        if not bind(Member(fn, "function", False), site, None, arguments(site), bound=False):
            return
        returns = self.i.returns.get(fn.scope_id, ())
        if len(returns) != 1:
            return
        result, returned = returns[0]
        if self._forwards(fn, result):
            return fn, returned

    @staticmethod
    def _back_reference(u, node):
        if (
            not node.args
            or not isinstance(node.args[0], ast.Attribute)
            or not named(node.args[0].value, _first(u))
        ):
            return
        names = {k.arg for k in node.keywords if k.arg and named(k.value, _first(u))}
        if len(names) == 1:
            return next(iter(names))

    def _getter(self, u, label, owner, node, op, site):
        label_field = self._back_reference(u, node)
        if label_field is None:
            return
        helper = self._forwarder(u, node, site)
        if not helper:
            return
        fn, returned = helper
        for provider, value, slot in self.i.class_terms(owner, node.args[0].attr):
            found = self._source(provider, value)
            if not found:
                continue
            cls, _ = found
            init = self.i.class_member(cls)
            if not init:
                continue
            pos, kw = arguments(site)
            if not bind(init, site, None, (pos[1:], kw)):
                continue
            store = self._stored(cls, label_field, owner)
            if store is None:
                continue
            steps = (
                Step(slot, "instance_name", cls),
                Step(returned.stmt_id, "forwarding_factory", fn.qualname),
                Step(op.stmt_id, "instance_property", u.qualname),
                Step(store, "back_reference", cls),
            )
            self.getters[label].append((owner, cls, steps))

    def _co_use(self, u, base, provider, label):
        i = self.i
        shared = i.loads.get((u.scope_id, base.id), set()) - {label}
        known = {
            name for c in i.chain.local_order(provider) for name in i.w.index.writes.get(c, ())
        }
        overlap = shared & known
        if not overlap:
            return
        for op in u.stmts:
            if isinstance(op, ir.IRLoadAttr) and op.base_var == base.id and op.attr_name in overlap:
                return op

    def _compatible(self, u, base, provider):
        assigned = self.i.assignment(u, base.id, base)
        if assigned:
            value = assigned[0]
            return isinstance(value, (ast.Attribute, ast.Call, ast.Name, ast.BoolOp)) and (
                not self._contradiction(u, value, provider)
            )
        return u.param_sig and base.id in _parameters(u.param_sig)

    def _role(self, u, base, provider, label, role):
        i = self.i
        owner = i.owned.get(u.scope_id)
        if owner and isinstance(base, ast.Attribute) and named(base.value, _first(u)):
            if not i.method(u) or role != base.attr:
                return
            stored = self._stored(owner, base.attr, provider)
            if stored is not None:
                return Step(stored, "conditional_field_role", provider)
        if not isinstance(base, ast.Name):
            return
        live = self._co_use(u, base, provider, label)
        if live and self._compatible(u, base, provider):
            return Step(live.stmt_id, "conditional_co_use", provider)

    def routes(self, u, base, label):
        choices = [
            row for row in self.properties.get(label, ()) if not self.i.replaced(row[0], label)
        ]
        if not choices:
            return
        owner = self.i.owned.get(u.scope_id)
        if owner and named(base, _first(u)):
            if not self.i.method(u):
                return
            for host, route, _ in choices:
                if host in self.i.chain.local_order(owner) and self.i.chain.member(
                    owner, label
                ) == self.i.chain.member(host, label):
                    yield route
            return
        if len({host for host, _, _ in choices}) == 1:
            yield from self._indirect_routes(u, base, label, choices)

    def _indirect_routes(self, u, base, label, choices):
        for host, route, role in choices:
            if role is None:
                continue
            direct = self._role(u, base, host, label, role)
            if direct:
                yield replace(route, channel="field_factory", steps=(direct, *route.steps))
            if not isinstance(base, ast.Attribute) or not isinstance(base.value, ast.Attribute):
                continue
            for parent, cls, path in self.getters.get(base.attr, ()):
                if cls != host:
                    continue
                prior = self._role(u, base.value, parent, base.attr, role)
                if prior:
                    yield replace(
                        route, channel="instance_factory", steps=(prior, *path, *route.steps)
                    )
