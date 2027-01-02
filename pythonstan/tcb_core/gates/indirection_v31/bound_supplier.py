"""Physical aliases of bound members.

The destination can be a local, a captured cell, a module binding, or an
initializer's field on the same receiver. Keep the receiver class as a
hypothesis when it cannot independently be pinned to a definition.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Step
from pythonstan.tcb_core.gates.indirection_v31.variadic_use import _valid
from pythonstan.tcb_core.gates.ordered_property_v31 import precedes
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import require
from pythonstan.tcb_core.gates.witness_lexical_v31 import Bodies


@dataclass(frozen=True, slots=True)
class Alias:
    owner: object
    value: object
    expr: ast.Attribute
    field: object = None


def _fields(w, u, node, bypos):
    if u.kind is not ir.ScopeKind.FUNCTION or not _valid(w, u):
        return
    cls = w.units.get(u.parent_scope_id)
    if cls is None or cls.kind is not ir.ScopeKind.CLASS or cls.qualname not in w.classes:
        return
    if u.qualname != cls.qualname + ".__init__":
        return
    name = family._first(u)
    m = w.member(cls.qualname, "__init__")
    if not m or m.scope is not u or m.binding != "method":
        return
    if not name or w.binding.get((u.scope_id, name)):
        return
    for n in ast.walk(node):
        if (
            not isinstance(n, ast.Assign)
            or len(n.targets) != 1
            or not isinstance(n.value, ast.Attribute)
        ):
            continue
        dst = n.targets[0]
        if (
            not isinstance(dst, ast.Attribute)
            or not isinstance(dst.value, ast.Name)
            or dst.value.id != name
        ):
            continue
        found = bypos.get((u.scope_id, _span(dst)), ())
        if len(found) != 1:
            continue
        field = found[0]
        val = w.single(u, field.value_var)
        if (
            not isinstance(val, ir.IRLoadAttr)
            or field.attr_name != dst.attr
            or field.base_var != name
        ):
            continue
        if (
            _span(val) != _span(n.value)
            or val.attr_name != n.value.attr
            or not precedes(u, val, field)
        ):
            continue
        yield cls.qualname, dst.attr, Alias(u, val, n.value, field)


def _owner(w, bodies, u, key):
    if key in u.local_vars:
        return u, "local"
    if key in u.free_vars:
        return bodies.source_owner(u, key), "captured"
    if key in u.global_vars:
        choices = w.keys.get(u.module_qualname, ())
        if len(choices) == 1 and choices[0].kind is ir.ScopeKind.MODULE:
            return choices[0], "module"
    return None, None


def _simple(unit, name):
    sig = unit.param_sig
    if not sig:
        return True
    return name not in (
        *sig.posonly_params,
        *sig.pos_or_kw_params,
        *sig.kwonly_params,
        sig.vararg_name,
        sig.kwarg_name,
    )


def _first_class(w, u):
    p = w.units.get(u.parent_scope_id)
    if not p or p.kind is not ir.ScopeKind.CLASS or p.qualname not in w.classes:
        return None
    return p.qualname


class Suppliers:
    def __init__(self, w):
        self.w = w
        self.bodies = Bodies(w, None, family._public)
        self.aliases = defaultdict(list)
        self.fields = defaultdict(list)
        self.writes = defaultdict(list)
        self.calls = defaultdict(list)
        bypos = defaultdict(list)
        for u, st in w.layout.values():
            if isinstance(st, ir.IRStoreAttr) and st.stmt_id not in u.compiler_only_dispatch_ids:
                bypos[u.scope_id, _span(st)].append(st)
                self.writes[u.scope_id, st.base_var, st.attr_name].append(st)
        for name, tree in w.lens.modules.items():
            for n in ast.walk(tree):
                if isinstance(n, ast.Call):
                    self.calls[name, _span(n)].append(n)
                if (
                    isinstance(n, ast.Assign)
                    and len(n.targets) == 1
                    and isinstance(n.targets[0], ast.Name)
                    and isinstance(n.value, ast.Attribute)
                ):
                    self.aliases[name, n.targets[0].id, _span(n.value)].append(n.value)
        for u in w.units.values():
            if not u.qualname.endswith(".__init__") or not _valid(w, u):
                continue
            for cls, label, binding in _fields(w, u, w.lens.defs[u.qualname].node, bypos):
                self.fields[cls, label].append(binding)

    def named(self, u, call):
        w = self.w
        key = call.func_var
        require(key.isidentifier(), "identifier")
        host, kind = _owner(w, self.bodies, u, key)
        require(
            host and (kind == "module" or self.bodies.get(host) is not None) and _simple(host, key),
            "scope",
        )
        load = w.single(host, key)
        require(
            isinstance(load, ir.IRLoadAttr) and load.stmt_id not in host.compiler_only_dispatch_ids,
            "alias",
        )
        if kind == "local":
            require(precedes(u, load, call), "order")
        values = self.aliases[host.module_qualname, key, _span(load)]
        require(len(values) == 1 and values[0].attr == load.attr_name, "assignment")
        return Alias(host, load, values[0]), kind, ()

    def stored(self, u, call, fn):
        w = self.w
        cls = _first_class(w, u)
        require(
            cls and isinstance(fn.value, ast.Name) and fn.value.id == family._first(u), "field-use"
        )
        active = w.member(cls, u.qualname.rsplit(".", 1)[1])
        require(
            active
            and active.scope is u
            and active.binding == "method"
            and not w.binding.get((u.scope_id, fn.value.id)),
            "self",
        )
        load = w.single(u, call.func_var)
        require(
            isinstance(load, ir.IRLoadAttr)
            and _span(load) == _span(fn)
            and load.base_var == fn.value.id
            and load.attr_name == fn.attr
            and precedes(u, load, call),
            "field",
        )
        require(load.stmt_id not in u.compiler_only_dispatch_ids, "compiler")
        init = w.member(cls, "__init__")
        require(init and init.binding == "method", "initializer")
        source = w.units.get(init.scope.parent_scope_id)
        require(source and source.kind is ir.ScopeKind.CLASS, "class")
        candidates = self.fields.get((source.qualname, fn.attr), ())
        require(len(candidates) == 1 and candidates[0].owner is init.scope, "store")
        alias = candidates[0]
        require(
            self.writes[alias.owner.scope_id, alias.field.base_var, fn.attr] == [alias.field],
            "overlap",
        )
        if alias.owner is not u:
            require(not self.writes[u.scope_id, load.base_var, fn.attr], "local-overwrite")
        if alias.owner is u:
            require(precedes(u, alias.field, load), "order")
        return (
            alias,
            "field",
            (
                Step("publish-alias", alias.field.stmt_id, fn.attr),
                Step("read-alias", load.stmt_id, fn.attr),
            ),
        )

    def find(self, u, call):
        mod = u.module_qualname
        xs = self.calls.get((mod, _span(call)), ())
        require(len(xs) == 1, "call-expression")
        expr = xs[0]
        fn = expr.func
        if isinstance(fn, ast.Name) and fn.id == call.func_var:
            a, k, p = self.named(u, call)
        else:
            require(isinstance(fn, ast.Attribute), "operand")
            a, k, p = self.stored(u, call, fn)
        require(
            isinstance(a.expr.value, (ast.Name, ast.Attribute, ast.Call, ast.Subscript)), "producer"
        )
        if isinstance(a.expr.value, ast.Name):
            require(a.expr.value.id == a.value.base_var, "producer-name")
        else:
            direct = self.w.single(a.owner, a.value.base_var)
            require(
                direct
                and _span(direct) == _span(a.expr.value)
                and precedes(a.owner, direct, a.value),
                "producer-span",
            )
            require(
                not (
                    isinstance(a.expr.value, ast.Call)
                    and isinstance(a.expr.value.func, ast.Name)
                    and a.expr.value.func.id == "super"
                ),
                "super",
            )
        return a, k, p, expr
