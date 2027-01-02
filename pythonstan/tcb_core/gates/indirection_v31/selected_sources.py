"""Physical selectors used by the conditional installed-component search.

The supplier of the host's configuration object must be visible. A class
attribute inserted by a generated subclass is a possible receiver, never
an instance fact. A successful match through a first-non-null helper keeps
normal completion and the external input value as conditions.
"""

from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.indirection_v31 import (
    configured_v31 as prior,
    importstring_v31 as base,
)
from pythonstan.tcb_core.gates.proof_index_v31 import _span

one, normal = prior.one, prior.normal
Proof, Value = base.Proof, base.Value


def raw(fn):
    return (*fn.param_sig.posonly_params, *fn.param_sig.pos_or_kw_params)


def returned(fn):
    return one(s for s in fn.stmts if isinstance(s, ir.IRReturnStmt))


def none(x):
    return isinstance(x, ast.Constant) and x.value is None


def named(x, k):
    return isinstance(x, ast.Name) and x.id == k


def known(x, k):
    return (
        isinstance(x, ast.Compare)
        and len(x.ops) == 1
        and isinstance(x.ops[0], ast.IsNot)
        and none(x.comparators[0])
        and named(x.left, k)
    )


def single_return(f):
    body = prior.body(f)
    if len(body) == 1 and isinstance(body[0], ast.Return):
        return body[0].value


class Selector:
    def src(self, u, expr, kind=ir.IRCallStmt):
        op = one(st for st in u.stmts if isinstance(st, kind) and _span(st) == _span(expr))
        self.require(op and (kind is not ir.IRCallStmt or normal(op)), "selector_ast_link")
        return op

    def declared_function(self, u, op):
        fn = self.direct.get(op.stmt_id)
        self.require(fn and fn.kind == "function", "selector_helper")
        native = self.native(fn.data)
        self.require(native and not self.defs[native.scope_id].is_async, "selector_native")
        return native, fn.p

    def ordinary_generator(self, u, op):
        helper, p = self.declared_function(u, op)
        self.require(
            len(raw(helper)) == 1
            and not helper.param_sig.vararg_name
            and self.defs[helper.scope_id].is_generator,
            "selector_iteration",
        )
        node = self.lens.defs[helper.qualname].node
        statements = prior.body(node)
        self.require(len(statements) == 1 and isinstance(statements[0], ast.For), "selector_loop")
        loop = statements[0]
        self.require(
            named(loop.iter, raw(helper)[0])
            and isinstance(loop.target, ast.Name)
            and not loop.orelse
            and len(loop.body) in (1, 2),
            "selector_source",
        )
        name = loop.target.id
        y = loop.body[-1]
        self.require(
            isinstance(y, ast.Expr)
            and isinstance(y.value, ast.Yield)
            and named(y.value.value, name),
            "selector_yield",
        )
        if len(loop.body) == 2:
            cond = loop.body[0]
            self.require(
                isinstance(cond, ast.If)
                and not cond.orelse
                and len(cond.body) == 1
                and isinstance(cond.test, ast.Call),
                "selector_guard",
            )
            guard = cond.test
            self.require(
                named(guard.func, "isinstance")
                and not guard.keywords
                and len(guard.args) == 2
                and named(guard.args[0], name)
                and self.comp.index.builtin(helper, "isinstance"),
                "selector_guard_type",
            )
            self.require(isinstance(guard.args[1], ast.Name), "selector_guard_symbol")
            check = self.src(helper, guard)
            t = self.lexical(helper, guard.args[1].id, check.stmt_id)
            self.require(
                t and t.kind == "import" and t.data and not t.data.startswith("builtins."),
                "external_guard_type",
            )
            p = p.join(t.p).at(check, "ordinary-value", t.data, "external-instance-test")
        yield_st = one(st for st in helper.stmts if isinstance(st, ir.IRYieldStmt))
        self.require(yield_st and yield_st.yielded_var == name, "selector_yield_ir")
        return p.at(op, "iterate-values", helper.qualname).at(
            yield_st, "yield-ordinary-value", name
        )

    def first_value(self, frame, expr, p):
        u = frame.u
        self.require(
            isinstance(expr, ast.Call)
            and not expr.keywords
            and len(expr.args) == 2
            and none(expr.args[0]),
            "selector_call",
        )
        op = self.src(u, expr)
        fn, links = self.declared_function(u, op)
        self.require(
            len(raw(fn)) == 2
            and not fn.param_sig.vararg_name
            and not self.defs[fn.scope_id].is_generator,
            "selector_helper_shape",
        )
        parent = self.complete(fn, self.arguments(frame, op), p.join(links), op, "source-bind")
        predicate, sequence = raw(fn)
        node = single_return(self.lens.defs[fn.qualname].node)
        self.require(
            isinstance(node, ast.Call)
            and named(node.func, "next")
            and self.comp.index.builtin(fn, "next")
            and len(node.args) == 2
            and none(node.args[1])
            and not node.keywords,
            "selector_iteration",
        )
        source = node.args[0]
        self.require(
            isinstance(source, ast.GeneratorExp)
            and len(source.generators) == 1
            and isinstance(source.elt, ast.Name),
            "selector_generator",
        )
        loop = source.generators[0]
        item = source.elt.id
        self.require(
            named(loop.target, item)
            and not loop.is_async
            and len(loop.ifs) == 1
            and item not in (predicate, sequence),
            "selector_filter",
        )
        cond = loop.ifs[0]
        if isinstance(cond, ast.IfExp):
            self.require(known(cond.test, predicate), "selector_predicate")
            cond = cond.orelse
        self.require(known(cond, item), "selector_match")
        if not named(loop.iter, sequence):
            expr_iter = loop.iter
            self.require(
                isinstance(expr_iter, ast.Call)
                and len(expr_iter.args) == 1
                and named(expr_iter.args[0], sequence)
                and not expr_iter.keywords,
                "selector_iterator",
            )
            generator = self.src(fn, expr_iter)
            helper, _ = self.declared_function(fn, generator)
            p = self.complete(
                helper, self.arguments(parent, generator), p, generator, "source-bind"
            ).p
            p = p.join(self.ordinary_generator(fn, generator))
        p = p.join(parent.p)
        # Only this first, non-None member is consumed. No other element
        # or possible fallback is propagated.
        ret = returned(fn)
        self.require(ret and self.src(fn, node).target == ret.value_var, "selector_next")
        return p.at(ret, "non-null-first", fn.qualname, "normal-completion")

    def passthrough(self, owner, method, frame, op):
        fn = self.method(owner, method)
        self.require(
            fn and not self.changed(owner, method) and not self.selfstores.get((owner, method)),
            "selector_member",
        )
        invocation = self.complete(
            fn, self.arguments(frame, op), Proof(), op, "source-bind", Value("self", owner)
        )
        node = single_return(self.lens.defs[fn.qualname].node)
        p = invocation.p
        ret = returned(fn)
        self.require(node and ret and len(raw(fn)) >= 2, "selector_body")
        if len(raw(fn)) > 2:
            self.require(named(node, raw(fn)[2]) and ret.value_var == node.id, "selector_parameter")
        else:
            packed = fn.param_sig.vararg_name
            self.require(packed and invocation.values[packed].data, "selector_variadic")
            if isinstance(node, ast.Subscript):
                self.require(
                    named(node.value, packed)
                    and isinstance(node.slice, ast.Constant)
                    and type(node.slice.value) is int
                    and node.slice.value == 0,
                    "selector_index",
                )
                self.require(
                    self.src(fn, node, ir.IRLoadSubscr).target == ret.value_var, "selector_index_ir"
                )
            else:
                self.require(
                    isinstance(node, ast.Call)
                    and len(node.args) == 2
                    and isinstance(node.args[1], (ast.Tuple, ast.List))
                    and len(node.args[1].elts) == 2,
                    "selector_fallback",
                )
                inner = node.args[1].elts[0]
                self.require(
                    isinstance(inner, ast.Call)
                    and len(inner.args) == 2
                    and named(inner.args[1], packed),
                    "selector_preference",
                )
                p = self.first_value(invocation, inner, p)
                p = self.first_value(invocation, node, p)
                self.require(self.src(fn, node).target == ret.value_var, "selector_return")
        return p.at(ret, "selected-argument", fn.qualname, "value-supplied")

    def provider(self, host, attr, method, frame, op, seed):
        init = seed.u
        stores = [t for c in self.w.order(host) for t in self.selfstores.get((c, attr), ())]
        pair = one(stores)
        self.require(
            pair
            and pair[0] is init
            and not self.changed(host, attr)
            and self.pos[pair[1].stmt_id] < self.pos[frame.call.stmt_id],
            "provider_store",
        )
        _, write = pair
        source = self.defined(init, write.value_var)
        if normal(source):
            ctor = self.direct.get(source.stmt_id)
            self.require(ctor and ctor.kind == "class", "provider_allocation")
            fn, q = self.initializer(ctor.data)
            linked = self.complete(
                fn,
                self.arguments(seed, source),
                q.join(ctor.p),
                source,
                "source-bind",
                Value("self", ctor.data),
            )
            owner = ctor.data
            p = linked.p
        else:
            # A declared subclass factory explicitly installs its own receiver
            # into the namespace of a one-base class returned to the caller.
            p = self.fallback(seed, write)
            candidates = []
            for pivot in self.loaders:
                owner = self.owner(pivot.u)
                if (
                    not owner
                    or not self.method(owner, method)
                    or self.changed(owner, base.key(pivot.u.qualname))
                ):
                    continue
                for edge in self.incoming.get(pivot.u.qualname, ()):
                    if (
                        self.owner(edge.u) != owner
                        or not normal(edge.op)
                        or len(edge.op.pos_args) != 1
                        or edge.op.kw_args
                    ):
                        continue
                    text = base.literal_text(self.defined(edge.u, edge.op.pos_args[0][0]))
                    if not text:
                        continue
                    try:
                        ref = self.class_name(text)
                        if ref.data != host:
                            continue
                        supported = self.dynamic_owner(pivot, edge, ref, attr)
                    except base.Refusal:
                        continue
                    candidates.append((owner, supported))
            chosen = one(candidates)
            self.require(chosen, "provider_origin")
            owner, q = chosen
            p = p.join(q)
        return p.at(write, "provider-role", owner, "provider-identity").join(
            self.passthrough(owner, method, frame, op)
        )

    def fallback(self, seed, write):
        init = seed.u
        name = base.first(init)
        stmt = one(
            st
            for st in prior.body(self.lens.defs[init.qualname].node)
            if isinstance(st, ast.Assign)
            and len(st.targets) == 1
            and isinstance(st.targets[0], ast.Attribute)
            and named(st.targets[0].value, name)
            and st.targets[0].attr == write.attr_name
        )
        self.require(
            stmt
            and isinstance(stmt.value, ast.BoolOp)
            and isinstance(stmt.value.op, ast.Or)
            and len(stmt.value.values) == 2,
            "provider_fallback",
        )
        arg, value = stmt.value.values
        self.require(
            isinstance(arg, ast.Name)
            and isinstance(value, ast.Attribute)
            and value.attr == write.attr_name
            and named(value.value, name),
            "provider_fallback_operands",
        )
        data = seed.values.get(arg.id)
        self.require(
            data
            and prior.present(data.p, "formal-default")
            and not self.written(init, arg.id, write.stmt_id),
            "provider_default",
        )
        ref = data.data
        default = self.defined(ref.frame.u, ref.raw)
        self.require(
            isinstance(default, ir.IRAssignConst) and default.lit_val is None,
            "provider_default_null",
        )
        read = self.src(init, value, ir.IRLoadAttr)
        self.require(read.base_var == name and read.target == write.value_var, "provider_read")
        return data.p.at(default, "provider-default", arg.id).at(
            read, "class-fallback", write.attr_name
        )

    def dynamic_owner(self, pivot, edge, ref, attr):
        u, op = pivot.u, pivot.op
        self.require(
            len(raw(u)) >= 2
            and self.protocol(op, base.BY_NAME) == (raw(u)[1], None, None)
            and op.target == raw(u)[1]
            and self.defined(u, op.target) is op,
            "provider_base",
        )
        prop, node, p = self.getter(self.owner(u), base.key(edge.u.qualname))
        ret = returned(prop)
        self.require(
            prop is edge.u
            and ret
            and ret.value_var == edge.op.target
            and single_return(node)
            and _span(single_return(node)) == _span(edge.op),
            "provider_getter",
        )
        f = self.invoke(self.template(prop), edge.op, edge.handler)
        self.require(not prior.BLOCKED.intersection(f.p.gaps), "provider_packet")
        last = returned(u)
        self.require(last and self.comp.index.builtin(u, "type"), "provider_builtin")
        make = self.defined(u, last.value_var)
        self.require(normal(make) and len(make.pos_args) == 3 and not make.kw_args, "provider_type")
        expr = self.call(u, make)
        self.require(expr and named(expr.func, "type"), "provider_type_name")
        bases = self.defined(u, make.pos_args[1][0])
        self.require(
            isinstance(bases, ir.IRAllocObj)
            and bases.alloc_kind == "tuple"
            and bases.elem_vars == (op.target,)
            and self.pos[op.stmt_id] < self.pos[bases.stmt_id],
            "provider_bases",
        )
        alias = self.defined(u, make.pos_args[2][0])
        basevar = alias.source if isinstance(alias, ir.IRCopyVar) else make.pos_args[2][0]
        ns = self.defined(u, basevar)
        self.require(
            isinstance(ns, ir.IRCallStmt)
            and len(ns.pos_args) == 1
            and not ns.pos_args[0][1]
            and self.comp.index.builtin(u, "dict")
            and ns.func_var == "dict",
            "provider_namespace",
        )
        mapping = self.defined(u, ns.pos_args[0][0])
        self.require(
            isinstance(mapping, ir.IRAllocObj)
            and mapping.alloc_kind == "dict"
            and mapping.elem_vars == (base.first(u),)
            and len(mapping.key_vars) == 1,
            "provider_injection",
        )
        values = self.read(f, mapping.key_vars[0], mapping.stmt_id, self.limits.depth)
        label = one(values)
        self.require(
            label
            and label.kind == "literal"
            and label.data == attr
            and prior.present(label.p, "formal-default"),
            "provider_key",
        )
        for key, rawval in ns.kw_args:
            if key is None:
                self.require(
                    rawval == u.param_sig.kwarg_name and not self.unpack(f, ns, rawval, "map").data,
                    "provider_extras",
                )
            else:
                self.require(key in ("__module__", "__doc__"), "provider_metadata")
        for use in self.uses[u.scope_id, basevar]:
            if use is alias or use is make:
                continue
            self.require(
                isinstance(use, ir.IRStoreSubscr)
                and base.literal_text(self.defined(u, use.index_var)) == "__reduce__",
                "provider_mutation",
            )
        return (
            p.join(f.p, ref.p, label.p, pivot.handler.p)
            .at(op, "base-lookup", ref.data, "external-loader")
            .at(mapping, "namespace-entry", attr)
            .at(ns, "namespace-copy", attr)
            .at(bases, "single-base", ref.data)
            .at(make, "dynamic-subclass", ref.data, "subclass-condition")
            .at(last, "class-result", u.qualname)
        )
