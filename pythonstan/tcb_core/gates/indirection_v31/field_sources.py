"""Signed syntax checks for constructor and descriptor callback transfers."""

from __future__ import annotations

import ast
from collections import defaultdict
from hashlib import sha256

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import demand_names_v31 as names
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Step
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused as Unsupported
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, require


def one(seq, reason):
    seq = tuple(seq)
    require(len(seq) == 1, reason)
    return seq[0]


def first(u):
    sig = u.param_sig
    seq = (*sig.posonly_params, *sig.pos_or_kw_params) if sig else ()
    return seq[0] if seq else None


def step(label, st, symbol):
    return Step(label, st.stmt_id, symbol)


def name(node, raw):
    return isinstance(node, ast.Name) and node.id == raw


class Source:
    def __init__(self, w):
        self.w = w
        self.lens = w.lens
        self._syntax = {}
        self._digest = {}
        self.modules = {
            u.module_qualname: u for u in w.units.values() if u.kind is ir.ScopeKind.MODULE
        }
        self.decl = {}
        self.methods = defaultdict(list)
        for u in w.units.values():
            for op in u.stmts:
                if isinstance(op, (ir.IRClassDef, ir.IRFuncDef)):
                    child = w.units.get(op.child_scope_id)
                    if child:
                        self.decl[child.scope_id] = op
                        self.methods[u.scope_id, op.target_var].append(child)

    def _node(self, u, st, kind):
        mod = u.module_qualname
        require(mod in self.lens.modules and mod not in self.w.tainted, "unsigned")
        require(st and st.stmt_id not in u.compiler_only_dispatch_ids, "generated")
        current, op = self.w.layout[st.stmt_id]
        require(current is u and op is st and u.file_path == st.span.file_path, "identity")
        if mod not in self._syntax:
            index = defaultdict(list)
            for n in ast.walk(self.lens.modules[mod]):
                if hasattr(n, "lineno") and hasattr(n, "end_lineno"):
                    index[_span(n)].append(n)
            self._syntax[mod] = index
        return one(
            (n for n in self._syntax[mod].get(_span(st), ()) if isinstance(n, kind)), "source"
        )

    def _body(self, u):
        if u.kind is ir.ScopeKind.MODULE:
            require(self.modules.get(u.qualname) is u and u.qualname in self.lens.modules, "module")
            return self.lens.modules[u.qualname]
        parent = self.w.units.get(u.parent_scope_id)
        decl = self.decl.get(u.scope_id)
        require(parent and decl and u.module_qualname == parent.module_qualname, "parent")
        node = self._node(
            parent, decl, ast.ClassDef if isinstance(decl, ir.IRClassDef) else ast.FunctionDef
        )
        require(node.name == decl.target_var and node in self._body(parent).body, "placement")
        if isinstance(decl, ir.IRFuncDef):
            require(not decl.is_async and not decl.is_generator and first(u), "function")
            args = node.args
            sig = u.param_sig
            require(
                sig.posonly_params == tuple(a.arg for a in args.posonlyargs)
                and sig.pos_or_kw_params == tuple(a.arg for a in args.args)
                and sig.kwonly_params == tuple(a.arg for a in args.kwonlyargs)
                and sig.vararg_name == (args.vararg.arg if args.vararg else None)
                and sig.kwarg_name == (args.kwarg.arg if args.kwarg else None),
                "signature",
            )
        return node

    def _global(self, u, key):
        imports = self.lens.imports.get(u.module_qualname, {})
        return imports.get(key, u.module_qualname + "." + key)

    def _builtin(self, u, key):
        module = self.modules[u.module_qualname]
        self._stable(module, key)
        require(
            key in u.global_vars
            and key not in u.local_vars | u.free_vars | u.cell_vars
            and not self.w.binding.get((module.scope_id, key)),
            "builtin",
        )

    def _stable(self, unit, raw):
        tree = self._body(unit)
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom):
                require(all(item.name != "*" for item in n.names), "wildcard")
            if isinstance(n, ast.Global):
                require(raw not in n.names, "module-mutation")

    def _symbol(self, u, op, expected):
        raw = op.func_var
        require(
            raw in u.global_vars and raw not in u.local_vars | u.free_vars | u.cell_vars, "shadow"
        )
        module = self.modules[u.module_qualname]
        self._stable(module, raw)
        binding = self.w.single(module, raw)
        require(binding and expected.qualname == self._global(u, raw), "global")
        path = []
        if isinstance(binding, ir.IRImportStmt):
            try:
                home, key = names._import(self, module, binding)
            except Unsupported as exc:
                raise Refused("import") from exc
            require(
                home == expected.module_qualname and key and expected.qualname == home + "." + key,
                "import",
            )
            path.append(step("import", binding, expected.qualname))
        else:
            require(binding is self.decl.get(expected.scope_id), "local-definition")
        decl = self.decl.get(expected.scope_id)
        require(
            decl and self.w.single(self.modules[expected.module_qualname], decl.target_var) is decl,
            "decl",
        )
        require(not decl.decorator_vars and len(self.w.keys[expected.qualname]) == 1, "constructor")
        self._stable(self.modules[expected.module_qualname], decl.target_var)
        self._body(expected)
        return (*path, step("supplier", decl, expected.qualname))

    def _field_use(self, use):
        u, load, call = use.unit, use.field, use.call
        require(len(self.w.keys[u.qualname]) == 1, "caller")
        require(not self.w.binding.get((u.scope_id, first(u))), "reassigned")
        host = self._body(u)
        require(
            not any(name(x, "classmethod") or name(x, "staticmethod") for x in host.decorator_list),
            "class-receiver",
        )
        expr = self._node(u, call, ast.Call)
        attr = self._node(u, load, ast.Attribute)
        require(name(attr.value, first(u)) and attr.attr == load.attr_name, "receiver")
        if use.via:
            method = self.w.layout[use.via[0].site][1]
            binding = self.w.layout[use.via[1].site][1]
            lookup = self._node(u, method, ast.Attribute)
            inner = self._node(u, binding, ast.Call)
            require(
                lookup.value is attr
                and lookup.attr == "__get__"
                and inner.func is lookup
                and expr.func is inner,
                "descriptor",
            )
            require(load.stmt_id < method.stmt_id < binding.stmt_id < call.stmt_id, "order")
            args = u.param_sig.posonly_params + u.param_sig.pos_or_kw_params
            require(
                len(args) >= 2
                and not binding.kw_args
                and not any(s for _, s in binding.pos_args)
                and tuple(n for n, _ in binding.pos_args) in ((args[1],), args[1:3]),
                "bound-lookup",
            )
        else:
            require(expr.func is attr, "field")
        require(
            len(expr.args) == len(call.pos_args) and len(expr.keywords) == len(call.kw_args),
            "arity",
        )

    def _address(self, path):
        modules = {self.w.layout[s.site][0].module_qualname for s in path}
        for mod in modules:
            require(mod in self.lens.modules and mod not in self.w.tainted, "source")
            if mod not in self._digest:
                tree = self.lens.modules[mod]
                self._digest[mod] = sha256(
                    ast.dump(tree, include_attributes=True).encode()
                ).hexdigest()
        stamp = tuple(sorted((norm(m), self._digest[m]) for m in modules))
        return sha256(repr(stamp).encode()).hexdigest()

    def _writer(self, store):
        u, op = store.init, store.store
        method = self._body(u)
        require(
            not method.decorator_list and not self.w.binding.get((u.scope_id, first(u))),
            "constructor",
        )
        label = store.attr
        if isinstance(op, ir.IRStoreAttr):
            attr = self._node(u, op, ast.Attribute)
            require(name(attr.value, first(u)) and attr.attr == label, "store")
            rhs = one(
                (
                    n.value
                    for n in method.body
                    if isinstance(n, ast.Assign) and len(n.targets) == 1 and n.targets[0] is attr
                ),
                "direct-store",
            )
            raw = op.value_var
        else:
            expr = self._node(u, op, ast.Call)
            self._builtin(u, "object")
            require(
                any(isinstance(n, ast.Expr) and n.value is expr for n in method.body),
                "direct-builtin",
            )
            require(
                isinstance(expr.func, ast.Attribute)
                and name(expr.func.value, "object")
                and expr.func.attr == "__setattr__"
                and len(expr.args) == 3
                and isinstance(expr.args[1], ast.Constant)
                and expr.args[1].value == label,
                "object-store",
            )
            rhs = expr.args[2]
            raw = op.pos_args[2][0]
        for n in method.body:
            if _span(n)[0] >= _span(op)[0]:
                break
            require(not isinstance(n, (ast.Return, ast.Raise)), "unreachable")
        if store.lookup:
            # Earlier subscript reads at constant keys are harmless. No other escape is supported.
            for n in ast.walk(method):
                if (
                    not isinstance(n, ast.Name)
                    or n.id != store.formal
                    or _span(n)[:2] >= _span(rhs)[:2]
                ):
                    continue
                require(
                    any(
                        isinstance(s, ast.Subscript)
                        and s.value is n
                        and isinstance(s.ctx, ast.Load)
                        and isinstance(s.slice, ast.Constant)
                        for s in ast.walk(method)
                    ),
                    "mapping-escape",
                )
            require(
                _span(rhs) == _span(store.lookup) and store.lookup.stmt_id < op.stmt_id, "lookup"
            )
            require(not self.w.binding.get((u.scope_id, store.formal)), "keyword-write")
            if isinstance(rhs, ast.Subscript):
                require(name(rhs.value, store.formal), "kwargs")
                key = rhs.slice
            else:
                require(
                    isinstance(rhs, ast.Call)
                    and isinstance(rhs.func, ast.Attribute)
                    and rhs.func.attr == "get"
                    and name(rhs.func.value, store.formal)
                    and len(rhs.args) in (1, 2)
                    and not rhs.keywords,
                    "kwargs",
                )
                key = rhs.args[0]
            require(isinstance(key, ast.Constant) and key.value == store.key, "keyword")
        else:
            require(name(rhs, raw) and raw == store.formal, "source")
        self._competing(store.owner, label, op)
        return (step("keyword", store.lookup, store.key),) if store.lookup else ()

    def _competing(self, owner, label, op):
        if op is not None and label in owner.local_vars:
            default = self.w.single(owner, label)
            require(
                isinstance(default, ir.IRAssignConst) and default.lit_val is None,
                "competing-descriptor",
            )
            require(
                any(
                    isinstance(stmt, ast.Assign)
                    and len(stmt.targets) == 1
                    and name(stmt.targets[0], label)
                    and isinstance(stmt.value, ast.Constant)
                    and stmt.value.value is None
                    for stmt in self._body(owner).body
                ),
                "sentinel",
            )
        for fn in self._body(owner).body:
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            args = fn.args.posonlyargs + fn.args.args
            if not args:
                continue
            for n in ast.walk(fn):
                if (
                    isinstance(n, ast.Attribute)
                    and isinstance(n.ctx, (ast.Store, ast.Del))
                    and n.attr == label
                    and name(n.value, args[0].arg)
                ):
                    require(
                        op and isinstance(op, ir.IRStoreAttr) and _span(op) == _span(n), "replaced"
                    )
                if (
                    isinstance(n, ast.Call)
                    and len(n.args) >= 2
                    and name(n.args[0], args[0].arg)
                    and getattr(n.func, "attr", getattr(n.func, "id", ""))
                    in {"setattr", "delattr", "__setattr__", "__delattr__"}
                ):
                    key = n.args[1]
                    require(
                        isinstance(key, ast.Constant)
                        and (key.value != label or (op and _span(n) == _span(op))),
                        "dynamic-write",
                    )
