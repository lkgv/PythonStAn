"""Index signed classes with a local forwarding hook and a compatible allocation.

The result describes a possible receiver, never a transfer between
unrelated frames. Open input identity remains an explicit assumption.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.ordered_property_v31 import precedes
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_routes_v31 import symbol


@dataclass(frozen=True, slots=True)
class Supply:
    cls: str
    source: int
    layout: int
    channel: str
    role: str
    keys: tuple[str, ...]
    getter: str
    lookup: int
    ret: int
    resolver: str = ""


def positional(u):
    s = u.param_sig
    return (*s.posonly_params, *s.pos_or_kw_params) if s else ()


def unshadowed(w, u, name):
    if name in u.local_vars | u.free_vars:
        return False
    mod = u.module_qualname
    if name in w.lens.imports.get(mod, {}):
        return False
    return not any(
        w.binding.get((unit.scope_id, name))
        for unit in w.keys.get(mod, ())
        if unit.kind is ir.ScopeKind.MODULE
    )


class Index:
    def __init__(self, w, stats: Counter):
        self.w = w
        self.stats = stats
        self.syntax = {}
        self.parents: dict[ast.AST, ast.AST] = {}
        self.lookup = {}
        self.sites = defaultdict(list)
        self.menus = defaultdict(list)

    def module(self, mod):
        if mod in self.syntax:
            return
        tree = self.w.lens.modules.get(mod)
        require(tree is not None, "tree")
        nodes = defaultdict(list)
        for n in ast.walk(tree):
            if isinstance(n, (ast.Attribute, ast.Call, ast.Subscript, ast.Return)):
                nodes[type(n), _span(n)].append(n)
            for child in ast.iter_child_nodes(n):
                if isinstance(child, (ast.expr, ast.stmt, ast.keyword)):
                    self.parents[child] = n
        self.syntax[mod] = nodes

    def expression(self, u, st, typ):
        mod = u.module_qualname
        self.module(mod)
        pool = self.syntax[mod].get((typ, _span(st)), ())
        require(len(pool) == 1, "syntax")
        return pool[0]

    def _hook(self, cls):
        w = self.w
        hook = w.member(cls, "__getattr__")
        require(
            hook and hook.binding == "method" and not w.member(cls, "__getattribute__"), "override"
        )
        u = hook.scope
        require(symbol(u.qualname) and len(w.keys[u.qualname]) == 1, "getter")
        require(len(positional(u)) == 2, "getter-arity")
        obj, key = positional(u)
        require(not any(w.binding.get((u.scope_id, p)) for p in (obj, key)), "getter-rebind")
        for ret in u.stmts:
            if not isinstance(ret, ir.IRReturnStmt) or not ret.value_var:
                continue
            st = w.single(u, ret.value_var)
            if not st or st.stmt_id in u.compiler_only_dispatch_ids or not precedes(u, st, ret):
                continue
            if isinstance(st, ir.IRLoadSubscr) and st.base_var == obj and st.index_var == key:
                node = self.expression(u, st, ast.Subscript)
                require(
                    isinstance(node.value, ast.Name)
                    and node.value.id == obj
                    and isinstance(node.slice, ast.Name)
                    and node.slice.id == key,
                    "key",
                )
                require(
                    not w.member(cls, "__getitem__") and not w.member(cls, "__init__"),
                    "key-methods",
                )
                require(self._simple_dict(cls), "mapping")
                return "mapping", u.qualname, st.stmt_id, ret.stmt_id, ""
            if isinstance(st, ir.IRCallStmt) and st.func_var == "getattr" and len(st.pos_args) == 2:
                return self._proxy(cls, u, st, ret, obj, key)
        raise Refused("hook-body")

    def _simple_dict(self, cls):
        w = self.w
        for owner in w.order(cls):
            c = w.lens.classes.get(owner)
            if c is None or c.decorator_list or c.keywords:
                return False
        c = w.lens.classes[cls]
        unit = w.classes[cls]
        return bool(
            any(isinstance(b, ast.Name) and b.id == "dict" for b in c.bases)
            and unshadowed(w, unit, "dict")
        )

    def _proxy(self, cls, u, st, ret, obj, key):
        w = self.w
        require(
            unshadowed(w, u, "getattr") and not st.kw_args and st.pos_args[1] == (key, False),
            "getattr",
        )
        require(not st.pos_args[0][1], "starred")
        node = self.expression(u, st, ast.Call)
        require(
            isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
            and len(node.args) == 2
            and isinstance(node.args[1], ast.Name)
            and node.args[1].id == key,
            "argument",
        )
        call = w.single(u, st.pos_args[0][0])
        require(
            isinstance(call, ir.IRCallStmt)
            and precedes(u, call, st)
            and not call.pos_args
            and not call.kw_args
            and _span(node.args[0]) == _span(call),
            "resolver",
        )
        get = w.single(u, call.func_var)
        require(
            isinstance(get, ir.IRLoadAttr) and get.base_var == obj and precedes(u, get, call),
            "resolver-operand",
        )
        method = w.member(cls, get.attr_name)
        require(
            method
            and method.binding == "method"
            and bind(method, call, None, arguments(call)) is not None,
            "resolver-bind",
        )
        return "proxy", u.qualname, st.stmt_id, ret.stmt_id, method.scope.qualname

    def hook(self, cls):
        if cls not in self.lookup:
            try:
                self.lookup[cls] = self._hook(cls)
            except Refused as e:
                self.stats["skip_" + str(e)] += 1
                self.lookup[cls] = None
        return self.lookup[cls]

    def _callee(self, u, call, node):
        require(isinstance(node.func, ast.Name), "indirect")
        name = node.func.id
        require(name not in u.local_vars | u.free_vars, "shadowed")
        if call.func_var != name:
            step = self.w.single(u, call.func_var)
            require(
                isinstance(step, ir.IRCopyVar)
                and step.source == name
                and precedes(u, step, call)
                and _span(step) == _span(node.func),
                "copy",
            )
        cls = self.w.symbol(u.module_qualname, node.func, self.w.classes)
        require(
            cls in self.lookup and self.lookup[cls] and not self.w.member(cls, "__new__"), "factory"
        )
        require(len(self.w.keys[cls]) == 1 and cls not in self.w.lens.ambiguous, "ambiguous")
        return cls

    def _mapping(self, u, call, node):
        require(not call.pos_args and call.kw_args and all(k for k, _ in call.kw_args), "layout")
        keys = tuple(k for k, _ in call.kw_args)
        require(keys == tuple(k.arg for k in node.keywords) and len(set(keys)) == len(keys), "keys")
        kw = self.parents.get(node)
        frame = self.parents.get(kw)
        require(
            isinstance(kw, ast.keyword) and kw.arg and isinstance(frame, ast.Call), "keyword-port"
        )
        candidates = [
            z for z in u.stmts if isinstance(z, ir.IRCallStmt) and _span(z) == _span(frame)
        ]
        require(len(candidates) == 1, "outer-call")
        other = candidates[0]
        require(
            precedes(u, call, other)
            and (kw.arg, call.target) in other.kw_args
            and other.stmt_id not in u.compiler_only_dispatch_ids,
            "outer-operand",
        )
        return other.stmt_id, kw.arg, keys

    def _coherent(self, u, call, direct, provider):
        # A dynamic pack here is context for the receiver hypothesis. It
        # must be the *same* argument dictionary in both branches. Check
        # arity with its empty specialization, keeping all other shapes open.
        args = arguments(direct)
        if args is None:
            require(len(direct.kw_args) == 1 and direct.kw_args[0][0] is None, "unknown-pack")
            require(len(call.pos_args) == 3 and direct.kw_args[0][1] == call.pos_args[2][0], "pack")
            raw = direct.kw_args[0][1]
            while u and u.kind is ir.ScopeKind.FUNCTION:
                require(not self.w.binding.get((u.scope_id, raw)), "pack-write")
                if raw in u.local_vars:
                    break
                require(raw in u.free_vars, "pack-owner")
                u = self.w.units.get(u.parent_scope_id)
            require(u and u.param_sig and raw == u.param_sig.kwarg_name, "kwargs")
            require(provider.scope.param_sig and provider.scope.param_sig.kwarg_name, "variadic")
            args = (tuple(v for v, _ in direct.pos_args), ())
        else:
            require(not direct.kw_args and len(call.pos_args) == 2, "extra")
        require(bind(provider, direct, None, args) is not None, "provider-arity")

    def _lazy(self, cls, u, call, node):
        w = self.w
        init = w.member(cls, "__init__")
        require(
            init
            and init.binding == "method"
            and bind(init, call, None, arguments(call)) is not None,
            "initializer-bind",
        )
        require(
            call.target
            and len(node.args) >= 2
            and isinstance(node.args[0], ast.Attribute)
            and isinstance(node.args[1], ast.Tuple),
            "capture",
        )
        op = node.args[0]
        require(isinstance(op.value, ast.Name), "actor")
        callee = w.single(u, call.pos_args[0][0])
        require(
            isinstance(callee, ir.IRLoadAttr)
            and callee.attr_name == op.attr
            and callee.base_var == op.value.id
            and _span(callee) == _span(op)
            and precedes(u, callee, call),
            "captured-method",
        )
        pack = w.single(u, call.pos_args[1][0])
        require(
            isinstance(pack, ir.IRAllocObj)
            and pack.alloc_kind == "tuple"
            and pack.elem_vars
            and precedes(u, pack, call),
            "captured-args",
        )
        rows = w.binding.get((u.scope_id, call.target), ())
        require(len(rows) == 2 and call in rows, "other-definition")
        direct = next(z for z in rows if z is not call)
        require(
            isinstance(direct, ir.IRCallStmt)
            and direct.stmt_id not in u.compiler_only_dispatch_ids,
            "eager-call",
        )
        other = w.single(u, direct.func_var)
        require(
            isinstance(other, ir.IRLoadAttr)
            and (other.base_var, other.attr_name) == (callee.base_var, callee.attr_name)
            and precedes(u, other, direct),
            "parallel",
        )
        require(direct.pos_args == tuple((x, False) for x in pack.elem_vars), "eager-args")
        require(
            any(
                isinstance(z, ir.IRReturnStmt)
                and z.value_var == call.target
                and precedes(u, call, z)
                and precedes(u, direct, z)
                for z in u.stmts
            ),
            "escape",
        )
        host = u
        while host.kind is ir.ScopeKind.FUNCTION:
            require(not w.binding.get((host.scope_id, callee.base_var)), "receiver-write")
            parent = w.units.get(host.parent_scope_id)
            require(parent is not None, "owner")
            if parent.kind is ir.ScopeKind.CLASS:
                break
            require(callee.base_var in host.free_vars, "uncaptured")
            host = parent
        require(
            host.kind is ir.ScopeKind.FUNCTION
            and positional(host)
            and positional(host)[0] == callee.base_var,
            "receiver",
        )
        provider = w.member(parent.qualname, callee.attr_name)
        require(provider and provider.binding == "method", "eager-method")
        self._coherent(u, call, direct, provider)
        roles = {
            z.value_var
            for z in provider.scope.stmts
            if isinstance(z, ir.IRReturnStmt) and z.value_var and z.value_var.isidentifier()
        }
        require(len(roles) == 1, "provider-return")
        return direct.stmt_id, next(iter(roles)), ()

    def identify(self, u, st):
        n = self.expression(u, st, ast.Call)
        cls = self._callee(u, st, n)
        mode, getter, lookup, ret, resolver = self.lookup[cls]
        if mode == "mapping":
            layout, role, keys = self._mapping(u, st, n)
        else:
            layout, role, keys = self._lazy(cls, u, st, n)
        return Supply(cls, st.stmt_id, layout, mode, role, keys, getter, lookup, ret, resolver)

    def populate(self):
        candidates = set()
        for cls in self.w.classes:
            if self.w.member(cls, "__getattr__") and self.hook(cls):
                candidates.add(cls.rpartition(".")[2])
                self.stats["class_" + self.lookup[cls][0]] += 1
        for mod, bindings in self.w.lens.imports.items():
            for local, symbol_id in bindings.items():
                if (
                    isinstance(symbol_id, str)
                    and symbol_id in self.lookup
                    and self.lookup[symbol_id]
                ):
                    candidates.add(local)
        for u, st in self.w.layout.values():
            if (
                u.kind is not ir.ScopeKind.FUNCTION
                or not isinstance(st, ir.IRCallStmt)
                or st.stmt_id in u.compiler_only_dispatch_ids
            ):
                continue
            symbol_id = st.func_var
            if symbol_id not in candidates:
                copy = self.w.single(u, symbol_id)
                if not isinstance(copy, ir.IRCopyVar) or copy.source not in candidates:
                    continue
            try:
                value = self.identify(u, st)
            except Refused as e:
                self.stats["supplier_" + str(e)] += 1
            else:
                self.menus[value.role].append(value)
                self.stats["supplier_" + value.channel] += 1
        return self
