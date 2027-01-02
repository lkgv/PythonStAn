"""Follow a nominal receiver from a signed source operand, never from a member name."""

from __future__ import annotations

import ast
from typing import NamedTuple

from pythonstan.tcb_core.gates.indirection_v31.installation_index import (
    Failure,
    Signed,
    Token,
    _span,
    first,
    ir,
    literals,
    need,
    qlast,
    receipt,
    terminal,
    unique,
)

DEPTH = 14


class Entry(NamedTuple):
    key: str
    declaration: object
    application: object
    operand: Token


class Values(Signed):
    def __init__(self, w):
        super().__init__(w)
        self.ambient = {}
        self.value_work = set()
        self.value_cache = {}

    def literal(self, u, raw, site, frame=None):
        root, _ = self.root(u, raw, site)
        if root and frame:
            need(frame.fn is u, "foreign_literal")
            return frame.get(root)
        source, copies = self.origin(u, raw, site)
        if not isinstance(source, ir.IRAssignConst):
            return None
        token = literals(source.lit_val).hop(
            "literal", source.stmt_id, type(source.lit_val).__name__
        )
        for copy in reversed(copies):
            token = token.hop("copy", copy.stmt_id, copy.target)
        return token

    def decorator(self, decl):
        """Require the physical decorator object and its exact one-argument application."""
        cls = self.classes[decl.owner]
        label = decl.label
        rows = self.writes.get((cls.scope_id, label), ())
        if len(rows) != 2 or rows[0] is not decl.op or not terminal(rows[-1]):
            return None
        application = rows[-1]
        deco = unique(decl.op.decorator_vars)
        if not deco or len(decl.ast.decorator_list) != 1 or application.func_var != deco:
            return None
        if (
            application.target != label
            or application.pos_args != ((label, False),)
            or application.kw_args
        ):
            return None
        if self.builtin(cls, deco, "property"):
            value = Token("builtin", "property")
        else:
            value = self.resolve(cls, deco, decl.op.stmt_id)
        if not value:
            return None
        if (
            value.kind == "external"
            and value.name.rpartition(".")[2] == "cached_property"
            and "." in value.name
        ):
            # Only a qualified, source-backed imported object. Never infer from
            # the local alias. External wrappers retain a distinct gap.
            return Entry("cached", decl, application, value)
        if value.kind == "builtin" and value.name == "property":
            return Entry("property", decl, application, value)
        if value.kind == "class" and self.first_owner(value.name, "__get__")[0]:
            return Entry("descriptor", decl, application, value)
        return None

    def ambient_method(self, u):
        if u.scope_id in self.ambient:
            return self.ambient[u.scope_id]
        parent = self.owner(u)
        need(parent and parent.qualname in self.classes and first(u), "receiver_owner")
        decl = unique(self.declarations.get((parent.qualname, qlast(u.qualname)), ()))
        need(decl and decl.scope is u, "receiver_declaration")
        try:
            mode, method = self.direct(decl)
        except Failure:
            entry = self.decorator(decl)
            need(entry and entry.key in ("property", "cached"), "custom_host")
            mode = "method"
            method = receipt("method", decl.op.stmt_id, u.qualname).via(entry.operand)
            method = method.hop("host-decorator", entry.application.stmt_id, entry.operand.name)
            if entry.key == "cached" and entry.operand.name != "functools.cached_property":
                raise Failure("unknown_lazy_host") from None
        need(
            mode in ("method", "classmethod")
            and decl.label not in ("__new__", "__init_subclass__", "__class_getitem__"),
            "noninstance_host",
        )
        kind = "class" if mode == "classmethod" else "object"
        proof = self.order(parent.qualname).proof
        token = (
            Token(kind, parent.qualname)
            .via(method, proof)
            .hop("host-receiver", decl.op.stmt_id, parent.qualname, "nominal-host")
        )
        self.ambient[u.scope_id] = token
        return token

    def read(self, u, raw, site, frame=None, *, d=DEPTH, carrier=None):
        need(d > 0 and raw and u, "operand_budget")
        root = self.scope(u, raw)
        need(root and self.known.get(root.qualname) is root, "foreign_operand")
        if root is not u:
            need(root.kind is ir.ScopeKind.MODULE, "captured_operand")
            site = None
            frame = None
            u = root
        key = (u.scope_id, raw, site)
        need(key not in self.value_work, "recursive_operand")
        if frame is None and carrier is None and key in self.value_cache:
            return self.value_cache[key]
        self.value_work.add(key)
        try:
            result = self._read(u, raw, site, frame, d, carrier)
        finally:
            self.value_work.remove(key)
        if frame is None and carrier is None and len(self.value_cache) < 40000:
            self.value_cache[key] = result
        return result

    def _read(self, u, raw, site, frame, d, carrier):
        need((u.module_qualname, raw) not in self.unstable, "unstable_operand")
        if raw in self.params[u.scope_id]:
            need(not self.written(u, raw, site), "changed_formal")
            if frame:
                need(frame.fn is u, "foreign_frame")
                item = frame.get(raw)
                need(
                    item and item.kind in {"object", "class", "function", "literal"},
                    "unresolved_formal",
                )
                return item.hop("actual", frame.site, u.qualname + "." + raw)
            need(raw == first(u), "unknown_parameter")
            return self.ambient_method(u)
        result = self.symbol(u, raw, site)
        if result and result.kind in {"class", "function", "module"}:
            return result
        op = self.defined(u, raw)
        need(op and (site is None or self.pos[op.stmt_id] < self.pos[site]), "ambiguous_operand")
        if isinstance(op, ir.IRAssignConst):
            return literals(op.lit_val).hop("literal", op.stmt_id, type(op.lit_val).__name__)
        if isinstance(op, ir.IRCopyVar):
            need(not op.may_read_unbound, "unbound_copy")
            return self.read(u, op.source, op.stmt_id, frame, d=d - 1, carrier=carrier).hop(
                "copy", op.stmt_id, op.target
            )
        if isinstance(op, ir.IRLoadAttr):
            if op.attr_name == "__class__":
                item = self.read(u, op.base_var, op.stmt_id, frame, d=d - 1)
                need(
                    item.kind == "object"
                    and not self.first_owner(item.name, "__getattribute__")[0],
                    "custom_class_attribute",
                )
                return (
                    Token("class", item.name).via(item).hop("runtime-class", op.stmt_id, item.name)
                )
            # A function retrieved from an ordinary class is unbound. A
            # descriptor retrieved from the class may execute __get__ and is
            # never silently reused as the descriptor object.
            base = self.symbol(u, op.base_var, op.stmt_id)
            need(base and base.kind == "class", "nonclass_member")
            m = self.member(base.name, op.attr_name)
            need(m and m.binding == "method", "unknown_attribute")
            return (
                Token("function", m.fn.qualname)
                .via(m.proof, base)
                .hop("method-reference", op.stmt_id, m.fn.qualname)
            )
        need(terminal(op), "unsupported_operand")
        return self.result(u, op, frame, d=d - 1, carrier=carrier)

    def result(self, u, op, frame=None, *, d=DEPTH, carrier=None):
        need(
            d > 0
            and terminal(op)
            and self.call(u, op)
            and op.stmt_id not in u.compiler_only_dispatch_ids,
            "noncall_operand",
        )
        if self.builtin(u, op.func_var, "type"):
            need(len(op.pos_args) == 1 and not op.pos_args[0][1] and not op.kw_args, "dynamic_type")
            actor = self.read(u, op.pos_args[0][0], op.stmt_id, frame, d=d - 1)
            need(actor.kind == "object", "type_target")
            return (
                Token("class", actor.name).via(actor).hop("runtime-class", op.stmt_id, actor.name)
            )
        if self.builtin(u, op.func_var, "property"):
            return self.property_value(u, op, frame)
        for mode in ("staticmethod", "classmethod"):
            if self.builtin(u, op.func_var, mode):
                need(
                    len(op.pos_args) == 1 and not op.pos_args[0][1] and not op.kw_args,
                    "method_shape",
                )
                fn = self.read(u, op.pos_args[0][0], op.stmt_id, frame, d=d - 1)
                need(fn.kind == "function" and fn.data is None, "wrapped_method")
                return Token(mode, fn.name).via(fn).hop("wrap-method", op.stmt_id, mode)
        callee = self.read(u, op.func_var, op.stmt_id, frame, d=d - 1)
        need(callee.kind in ("class", "function"), "indeterminate_factory")
        shape = self.shape(u, op, frame)
        need(not shape.open, "open_producer")
        if callee.kind == "class":
            if carrier:
                actual = frame.get(first(u)) if frame else None
                need(actual is carrier, "foreign_carrier")
                if shape.pos and not self.member(callee.name, "__init__"):
                    need(
                        len(op.pos_args) == 1
                        and not op.pos_args[0][1]
                        and self.root(u, op.pos_args[0][0], op.stmt_id)[0] == first(u),
                        "unlinked_carrier",
                    )
            return self.construct(callee, shape, op.stmt_id, carrier=carrier)
        return self.factory(callee, shape, op.stmt_id, d - 1)

    def _factory_branch(self, fn, op):
        if fn.scope_id not in self.controlled:
            return Token("proof", "straight")
        decl = self.declaration.get(fn.qualname)
        node = unique(self.func_spans.get((fn.module_qualname, _span(decl)), ())) if decl else None
        need(node, "factory_ast")
        for stmt in node.body:
            if not isinstance(stmt, ast.If) or not isinstance(stmt.test, ast.Attribute):
                continue
            if not any(
                isinstance(item, ast.Return) and item.value and _span(item.value) == _span(op)
                for item in (*stmt.body, *stmt.orelse)
            ):
                continue
            root = stmt.test
            while isinstance(root, ast.Attribute):
                root = root.value
            need(
                isinstance(root, ast.Name)
                and root.id not in fn.local_vars
                and root.id not in self.params[fn.scope_id],
                "argument_guard",
            )
            origin = self.mods.get(fn.module_qualname)
            imp = self.defined(origin, root.id)
            need(
                isinstance(imp, ir.IRImportStmt)
                and imp.imported_symbol != "*"
                and self.relative(origin, imp) not in ("typing", "typing_extensions"),
                "unknown_factory_guard",
            )
            cond = unique(
                [o for o in fn.stmts if isinstance(o, ir.IRJumpCond) and _span(o) == _span(stmt)]
            )
            need(cond, "unlinked_factory_guard")
            return receipt("guard-root", imp.stmt_id, self.relative(origin, imp)).hop(
                "factory-branch", cond.stmt_id, ast.unparse(stmt.test), "factory-branch"
            )
        raise Failure("unsupported_factory_branch")

    def factory(self, callee, shape, site, d):
        fn = self.known.get(callee.name)
        decl = self.declaration.get(callee.name)
        need(
            d > 0
            and fn
            and isinstance(decl, ir.IRFuncDef)
            and not decl.is_generator
            and not decl.is_async
            and len(self.returns.get(fn.scope_id, ())) <= 8,
            "indirect_factory",
        )
        choices = []
        frame = self.bind(fn, callee.data, shape, site)
        for ret in self.returns.get(fn.scope_id, ()):
            op, copies = self.origin(fn, ret.value_var, ret.stmt_id)
            if not terminal(op):
                continue
            formal, proof = self.root(fn, op.func_var, op.stmt_id)
            if formal:
                target = frame.get(formal)
                if not target or target.kind != "class":
                    continue
                target = target.via(proof).hop("actual", site, fn.qualname + "." + formal)
            else:
                if fn.scope_id in self.controlled:
                    continue
                target = self.symbol(fn, op.func_var, op.stmt_id)
                if not target or target.kind != "class":
                    continue
            need(not copies, "indirect_return")
            branch = self._factory_branch(fn, op)
            packet = self.shape(fn, op, frame)
            value = self.construct(target, packet, op.stmt_id)
            choices.append(
                value.via(callee, frame.proof, branch).hop(
                    "factory-return", ret.stmt_id, target.name, "factory-return"
                )
            )
        item = unique(choices)
        need(item, "no_unique_factory_choice")
        return item

    def property_value(self, u, op, frame):
        shape = self.shape(u, op, frame)
        names = ("fget", "fset", "fdel", "doc")
        need(
            not shape.open
            and len(shape.pos) <= 4
            and shape.kw.names.issubset(names)
            and not shape.kw.names.intersection(names[: len(shape.pos)]),
            "property_shape",
        )
        values = dict(zip(names, shape.pos, strict=False))
        values.update(shape.kw.items)
        links = tuple(values.get(key) for key in ("fget", "fset"))
        need(any(x and x.kind == "function" and x.data is None for x in links), "unsigned_property")
        return (
            Token("property", "builtins.property", data=links)
            .via(shape.proof)
            .hop("make-property", op.stmt_id, "builtins.property")
        )
