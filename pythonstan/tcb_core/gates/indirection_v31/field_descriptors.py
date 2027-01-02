"""Conditional descriptor installation with explicit declaration and field identities."""

from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.indirection_v31.field_sources import (
    Source,
    first,
    name,
    one,
    step,
)
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import require


class Descriptors(Source):
    def _wrap(self, store):
        init, key = store.init, store.formal
        wrap = self.w.single(init, key)
        require(
            isinstance(wrap, ir.IRCallStmt)
            and wrap.func_var == "classmethod"
            and wrap.pos_args == ((key, False),)
            and not wrap.kw_args
            and wrap.stmt_id < store.store.stmt_id,
            "classmethod",
        )
        self._builtin(init, "classmethod")
        self._builtin(init, "isinstance")
        expr = self._node(init, wrap, ast.Call)
        guard = one(
            (
                n
                for n in self._body(init).body
                if isinstance(n, ast.If)
                and not n.orelse
                and len(n.body) == 1
                and isinstance(n.body[0], ast.Assign)
                and n.body[0].value is expr
            ),
            "wrapper-guard",
        )
        test = guard.test
        require(
            isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And) and len(test.values) == 2,
            "test",
        )
        left, right = test.values
        require(
            isinstance(left, ast.Compare)
            and name(left.left, key)
            and len(left.ops) == 1
            and isinstance(left.ops[0], ast.IsNot)
            and isinstance(left.comparators[0], ast.Constant)
            and left.comparators[0].value is None,
            "nonnull",
        )
        require(
            isinstance(right, ast.UnaryOp) and isinstance(right.op, ast.Not), "conditional-wrapper"
        )
        check = right.operand
        require(
            isinstance(check, ast.Call)
            and name(check.func, "isinstance")
            and len(check.args) == 2
            and not check.keywords
            and name(check.args[0], key)
            and name(check.args[1], "classmethod"),
            "wrapper-input",
        )
        return step("class-binding", wrap, key)

    def _class_role(self, u, call, fn):
        decl = self.decl[fn.scope_id]
        source = self._body(fn)
        raw = decl.target_var
        if decl.decorator_vars == ("classmethod",):
            app = one(
                (
                    x
                    for x in u.stmts
                    if isinstance(x, ir.IRCallStmt)
                    and x.target == raw
                    and x.func_var == "classmethod"
                    and x.pos_args == ((raw, False),)
                ),
                "class-application",
            )
            require(
                len(source.decorator_list) == 1
                and name(source.decorator_list[0], "classmethod")
                and _span(app) == _span(source.decorator_list[0])
                and decl.stmt_id < app.stmt_id < call.stmt_id,
                "class-method",
            )
            self._builtin(u, "classmethod")
            expr = self._node(u, call, ast.Call)
            require(
                any(
                    isinstance(n, ast.Assign)
                    and len(n.targets) == 1
                    and isinstance(n.targets[0], ast.Name)
                    and n.value is expr
                    and self.w.single(u, n.targets[0].id) is call
                    for n in self._body(u).body
                ),
                "descriptor-install",
            )
            require(
                name(expr.func, call.func_var) and any(name(arg, raw) for arg in expr.args),
                "class-reference",
            )
            require(
                {s.stmt_id for s in self.w.binding.get((u.scope_id, raw), ())}
                == {decl.stmt_id, app.stmt_id},
                "class-rebind",
            )
            return (step("class-method", app, raw),)
        require(
            decl.decorator_vars == (call.func_var,)
            and call.target == raw
            and call.pos_args == ((raw, False),)
            and not call.kw_args
            and not call.generator_body,
            "direct-decorator",
        )
        require(
            len(source.decorator_list) == 1
            and name(source.decorator_list[0], call.func_var)
            and _span(call) == _span(source.decorator_list[0]),
            "decorator-name",
        )
        if len(self.methods[u.scope_id, raw]) == 1:
            require(
                {x.stmt_id for x in self.w.binding.get((u.scope_id, raw), ())}
                == {decl.stmt_id, call.stmt_id},
                "descriptor-write",
            )
        return ()

    def _setter_path(self, u, call, owner):
        prior = one(
            (
                v
                for v in self.methods[u.scope_id, call.target]
                if self.decl[v.scope_id].stmt_id < call.stmt_id
            ),
            "earlier-getter",
        )
        self._class_role(u, call, prior)
        attr = one(
            (
                s
                for s in u.stmts
                if isinstance(s, ir.IRLoadAttr)
                and s.base_var == call.target
                and s.attr_name == "setter"
                and s.stmt_id > call.stmt_id
            ),
            "setter-lookup",
        )
        issued = one(
            (
                s
                for s in u.stmts
                if isinstance(s, ir.IRCallStmt)
                and s.func_var == attr.target
                and s.target == call.target
                and s.stmt_id > attr.stmt_id
            ),
            "setter-application",
        )
        fn = one(
            (
                v
                for v in self.methods[u.scope_id, call.target]
                if attr.stmt_id < self.decl[v.scope_id].stmt_id < issued.stmt_id
            ),
            "setter-declaration",
        )
        decl = self.decl[fn.scope_id]
        dec = one(self._body(fn).decorator_list, "setter-decorator")
        require(
            isinstance(dec, ast.Attribute)
            and name(dec.value, call.target)
            and dec.attr == attr.attr_name
            and _span(dec) == _span(attr) == _span(issued)
            and decl.decorator_vars == (attr.target,)
            and issued.pos_args == ((call.target, False),)
            and not issued.kw_args,
            "setter-identity",
        )
        expected = {self.decl[prior.scope_id].stmt_id, call.stmt_id, decl.stmt_id, issued.stmt_id}
        require(
            {s.stmt_id for s in self.w.binding.get((u.scope_id, call.target), ())} == expected,
            "setter-overwrite",
        )
        hook = self._method(owner, attr.attr_name)
        node = self._body(hook)
        require(
            not node.decorator_list
            and len(node.body) == 1
            and isinstance(node.body[0], ast.Return),
            "setter-code",
        )
        retry = one((s for s in hook.stmts if isinstance(s, ir.IRCallStmt)), "setter-call")
        load = self.w.single(hook, retry.func_var)
        require(
            isinstance(load, ir.IRLoadAttr)
            and load.base_var == first(hook)
            and load.attr_name == "__class__"
            and _span(retry) == _span(node.body[0].value),
            "setter-replacement",
        )
        self._bind(hook, issued, True)
        steps = (
            step("setter-hook", attr, hook.qualname),
            step("setter-member", decl, fn.qualname),
            step("setter-call", issued, hook.qualname),
            step("descriptor-new", retry, owner.qualname),
        )
        return fn, hook, retry, steps

    def _dynamic_basis(self, factory, build, ctor, getter, store, use, call, u):
        # Factory returns exactly type(name, (base,), {two local functions}).
        fn = self._body(factory)
        require(
            len(fn.body) == 3 and all(isinstance(x, ast.FunctionDef) for x in fn.body[:2]),
            "factory-code",
        )
        require(
            isinstance(fn.body[-1], ast.Return)
            and fn.body[-1].value is self._node(factory, build, ast.Call),
            "type-return",
        )
        self._builtin(factory, "type")
        bases = self.w.single(factory, build.pos_args[1][0])
        ns = self.w.single(factory, build.pos_args[2][0])
        require(
            isinstance(bases, ir.IRAllocObj)
            and bases.alloc_kind == "tuple"
            and len(bases.elem_vars) == 1
            and len(ns.key_vars) == len(ns.elem_vars) == 2,
            "type-layout",
        )
        require(
            all(
                not self.decl[k.scope_id].decorator_vars
                and self.w.single(factory, self.decl[k.scope_id].target_var)
                is self.decl[k.scope_id]
                for k in (ctor, getter)
            ),
            "local-methods",
        )
        frame = self._bind(factory, call, False)
        arg = frame.get(bases.elem_vars[0])
        require(arg and arg.name in {"str", "bytes", "int", "float", "tuple", "frozenset"}, "base")
        self._builtin(u, arg.name)
        new = self._body(ctor)
        require(
            tuple(type(x) for x in new.body) == (ast.Assign, ast.Assign, ast.Return), "new-body"
        )
        create = self.w.single(ctor, store.base_var)
        require(
            isinstance(create, ir.IRCallStmt)
            and len(create.pos_args) == 2
            and not create.kw_args
            and _span(create) == _span(new.body[0].value)
            and create.stmt_id < store.stmt_id,
            "new-call",
        )
        attr = self.w.single(ctor, create.func_var)
        require(
            isinstance(attr, ir.IRLoadAttr)
            and attr.attr_name == "__new__"
            and attr.base_var == bases.elem_vars[0]
            and create.pos_args[0] == (first(ctor), False),
            "new-receiver",
        )
        for key in (attr.base_var, create.pos_args[1][0]):
            require(not self.w.binding.get((factory.scope_id, key)), "factory-rebind")
            token = dict(factory.cell_bindings).get(key)
            require(
                token is not None and token == dict(ctor.free_bindings).get(key) and frame.get(key),
                "factory-cell",
            )
        require(
            name(new.body[-1].value, store.base_var)
            and name(new.body[1].value, store.value_var)
            and _span(new.body[1].targets[0]) == _span(store)
            and not self.w.binding.get((ctor.scope_id, store.value_var)),
            "capture",
        )
        read = self._body(getter)
        require(
            len(read.body) == 1
            and isinstance(read.body[0], ast.Return)
            and not read.decorator_list,
            "get-body",
        )
        args = (*getter.param_sig.posonly_params, *getter.param_sig.pos_or_kw_params)
        require(
            len(args) >= 2 and use.call.pos_args == ((args[1], False),) and not use.call.kw_args,
            "instance-argument",
        )
        require(
            not any(
                isinstance(z, ast.Attribute) and isinstance(z.ctx, (ast.Store, ast.Del))
                for z in ast.walk(read)
            ),
            "get-mutation",
        )
        return (
            step("namespace", ns, store.attr_name),
            step("type", build, factory.qualname),
            step("factory", call, factory.qualname),
            step("allocate", create, arg.name),
        )
