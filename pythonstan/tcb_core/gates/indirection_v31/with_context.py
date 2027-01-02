"""Signed context-manager protocols at a typed with instruction.

An input method choice is a required premise of the method branch. No prior
heuristic event or adjacent slot value supplies receiver authority.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256

from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.gates.indirection_v31.importstring_v31 import EXTERNAL, STANDARD
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, require
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_constructor_paths_v31 import Catalog
from pythonstan.tcb_core.gates.witness_constructor_shape_v31 import Shapes
from pythonstan.tcb_core.gates.witness_constructor_source_v31 import defaults, literal, named
from pythonstan.tcb_core.gates.witness_family_v31 import _first
from pythonstan.tcb_core.gates.witness_routes_v31 import symbol

SPECIAL = frozenset({"__enter__", "__exit__", "__init__", "__new__", "__bases__", "__class__"})


def one(seq, reason):
    items = tuple(seq)
    require(len(items) == 1, reason)
    return items[0]


def link(op, stmt, label):
    return Step(op, stmt.stmt_id, label)


@dataclass(frozen=True, slots=True)
class Use:
    unit: object
    call: object
    enter: object
    exit: object
    expr: object


@dataclass(frozen=True, slots=True)
class Claim:
    row: Candidate
    use: Use
    cls: str
    method: str | None


def _closed_form(body):
    """Choose the cleanup generated on return, never a dead lexical fallthrough."""
    top = body[-1] if isinstance(body[-1], ast.Return) else None
    for stmt in body:
        if stmt is top:
            continue
        require(
            not any(
                isinstance(n, (ast.Break, ast.Continue, ast.Return, ast.Raise))
                for n in ast.walk(stmt)
            ),
            "complex-exit",
        )
    return top


class Scanner:
    def __init__(self, w):
        self.cat = Catalog(w)
        self.i = self.cat.i
        self.w = w
        self.stats = Counter()
        self.factory = defaultdict(list)
        self.rows = {}
        for uid, owner in self.i.owned.items():
            body = self.i.trees[uid]
            if not isinstance(body, ast.FunctionDef) or body.decorator_list:
                continue
            tail = body.body[-1]
            if isinstance(tail, ast.Return) and isinstance(tail.value, ast.Call):
                self.factory[body.name].append((owner, self.w.units[uid]))

    def _use(self, u, enter):
        require(not enter.is_async and self.cat._live(u, enter), "async")
        st = self.w.single(u, enter.ctx_var)
        require(
            isinstance(st, ir.IRCallStmt)
            and st.stmt_id < enter.stmt_id
            and _span(st) == _span(enter)
            and arguments(st) is not None,
            "producer",
        )
        expr = self.i.sites.get(st.stmt_id)
        require(expr and isinstance(expr.func, ast.Attribute), "factory")
        load = self.w.single(u, st.func_var)
        require(
            isinstance(load, ir.IRLoadAttr)
            and load.stmt_id < st.stmt_id
            and load.attr_name == expr.func.attr
            and _span(load) == _span(expr.func),
            "factory-load",
        )
        node = one(
            (
                n
                for n in ast.walk(self.i.trees[u.scope_id])
                if isinstance(n, ast.With) and len(n.items) == 1 and n.items[0].context_expr is expr
            ),
            "with-expression",
        )
        top = _closed_form(node.body)
        exit_site = one(
            (
                s
                for s in u.stmts
                if isinstance(s, ops.IRWithExit)
                and not s.is_async
                and s.ctx_var == enter.ctx_var
                and s.exc_var is None
                and _span(s) == _span(top or node)
            ),
            "exit",
        )
        require(enter.stmt_id < exit_site.stmt_id and self.cat._live(u, exit_site), "cleanup")
        if top:
            ret = self.i.find(u, top, ir.IRReturnStmt)
            require(ret and exit_site.stmt_id < ret.stmt_id, "return-cleanup")
        return Use(u, st, enter, exit_site, expr)

    def _bind(self, member, statement, packet=None):
        self.stats["native_binds"] += 1
        vals = arguments(statement) if packet is None else packet
        if bind(member, statement, None, vals, bound=True) is None:
            self.stats["rejected_arity"] += 1
            raise Refused("arity")

    def _regular(self, cls, key):
        m = self.i.chain.member(cls, key)
        require(m and m.binding == "method" and not self.i.replaced(cls, key), "member")
        scope = self.w.classes.get(cls)
        require(
            scope and m.scope.parent_scope_id == scope.scope_id and self.cat._scope(m.scope),
            "owner",
        )
        decl = self.w.single(scope, key)
        require(
            isinstance(decl, ir.IRFuncDef)
            and decl.child_scope_id == m.scope.scope_id
            and not decl.decorator_vars
            and not decl.is_generator
            and not decl.is_async,
            "function",
        )
        return m, decl

    def _protocol(self, use, cls, path, method):
        pairs = []
        for op, member, args in (
            (use.enter, "__enter__", ()),
            (use.exit, "__exit__", ("type", "value", "traceback")),
        ):
            m, decl = self._regular(cls, member)
            self._bind(m, op, (args, ()))
            pairs.append((op, m.scope, link("protocol-member", decl, m.scope.qualname)))
        path = (*path, link("enter-manager", use.enter, cls), *(d for _, _, d in pairs))
        file_keys = set()
        for edge in path:
            body, stmt = self.w.layout[edge.site]
            require(self.cat._live(body, stmt), "link")
            key = self.cat._file(body)
            require(key, "file")
            file_keys.add(key)
        stamp = sha256(repr(sorted(file_keys)).encode()).hexdigest()
        path = (*path, link("context-source", use.call, stamp))
        family = "with.method" if method else "with.subclass"
        gaps = ("caller-entry", "factory-result", "context-completion")
        gaps += ("conditional-method",) if method else ("class-lookup", "dynamic-subclass")
        require(symbol(norm(use.unit.qualname)) and len(path) < 64, "host")
        for op, fn, _ in pairs:
            require(symbol(norm(fn.qualname)), "target")
            proof = (*path, link("bind", op, fn.qualname))
            row = Candidate(
                use.unit.qualname,
                fn.qualname,
                _span(op),
                op.stmt_id,
                family,
                "conditional",
                proof,
                gaps,
            )
            self.rows[op.stmt_id, fn.scope_id, method or ""] = Claim(row, use, cls, method)

    def _assignment(self, u, raw, use):
        node = self.i.assignment(u, raw, use)
        require(node, "assignment")
        expr, sid = node
        stmt = one(
            (
                x
                for x in self.i.trees[u.scope_id].body
                if isinstance(x, ast.Assign)
                and len(x.targets) == 1
                and named(x.targets[0], raw)
                and x.value is expr
            ),
            "direct-assignment",
        )
        target = self.w.single(u, raw)
        require(target and target.stmt_id == sid and _span(stmt)[2:] <= _span(use)[:2], "before")
        return expr, target

    def _receiver(self, use):
        """Require an actual field-to-local chain or formal-or-field fallback."""
        u = use.unit
        base = use.expr.func.value
        require(
            isinstance(base, ast.Name) and u.scope_id in self.i.owned and self.i.method(u),
            "receiver",
        )
        first = _first(u)
        require(base.id != first and not self.w.binding.get((u.scope_id, first)), "self")
        load = self.w.single(u, use.call.func_var)
        require(isinstance(load, ir.IRLoadAttr) and load.base_var == base.id, "lookup")
        expr, op = self._assignment(u, base.id, use.expr)
        path = []
        if isinstance(expr, ast.BoolOp):
            sig = u.param_sig
            formal = (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params)
            require(
                base.id in formal
                and isinstance(expr.op, ast.Or)
                and len(expr.values) == 2
                and named(expr.values[0], base.id)
                and isinstance(op, ir.IRCopyVar)
                and not op.may_read_unbound,
                "fallback",
            )
            writes = self.w.binding.get((u.scope_id, op.source), ())
            require(
                len(writes) == 2
                and isinstance(writes[0], ir.IRCopyVar)
                and writes[0].source == base.id
                and not writes[0].may_read_unbound
                and _span(writes[0]) == _span(expr.values[0]),
                "fallback-input",
            )
            path.extend((link("primary", writes[0], base.id), link("branch-copy", op, base.id)))
            op = writes[1]
            expr = expr.values[1]
        require(
            isinstance(expr, ast.Attribute)
            and isinstance(expr.value, ast.Name)
            and isinstance(op, ir.IRLoadAttr)
            and expr.attr == op.attr_name
            and expr.value.id == op.base_var
            and _span(expr) == _span(op),
            "field-origin",
        )
        reads = [op, load]
        if op.base_var != first:
            prior, read = self._assignment(u, op.base_var, expr)
            require(
                isinstance(prior, ast.Attribute)
                and named(prior.value, first)
                and isinstance(read, ir.IRLoadAttr)
                and read.attr_name == prior.attr
                and read.base_var == first
                and _span(prior) == _span(read),
                "field-root",
            )
            path.append(link("holder-field", read, prior.attr))
            reads.append(read)
        for used in reads:
            require(
                not any(
                    isinstance(x, ir.IRStoreAttr)
                    and x.base_var == used.base_var
                    and x.attr_name == used.attr_name
                    and x.stmt_id < used.stmt_id
                    for x in u.stmts
                ),
                "receiver-write",
            )
        return (
            *path,
            link("receiver-field", op, expr.attr),
            link("method-read", load, load.attr_name),
        )

    def _method(self, use):
        begin = self._receiver(use)
        label = use.expr.func.attr
        cls, fn = one(self.factory.get(label, ()), "unique-method")
        method, decl = self._regular(cls, label)
        require(method.scope is fn and self.i.method(fn) == method, "method")
        self._bind(method, use.call)
        node = self.i.trees[fn.scope_id]
        code = node.body[1:] if ast.get_docstring(node) is not None else node.body
        require(len(code) == 1 and isinstance(code[0], ast.Return), "straight-return")
        expr, ret = one(self.i.returns[fn.scope_id], "factory-return")
        st = self.i.find(fn, expr, ir.IRCallStmt)
        require(
            st
            and self.i.sites.get(st.stmt_id) is expr
            and ret.value_var == st.target
            and self.w.single(fn, st.target) is st
            and st.stmt_id < ret.stmt_id,
            "direct-constructor",
        )
        route = one(self.cat.flow.resolve(fn, expr.func), "class-reference")
        require(
            route.channel == "direct" and not route.inputs and not route.partial, "factory-class"
        )
        init = self.i.class_member(route.cls)
        require(
            init
            and self.cat._scope(init.scope)
            and not self.i.trees[self.w.classes[route.cls].scope_id].decorator_list,
            "init",
        )
        self._bind(init, st)
        path = tuple(
            Step(e.operation, e.site, e.symbol) for e in self.cat._steps(route, init.scope, st)
        )
        path = (
            *begin,
            link("method-body", decl, fn.qualname),
            link("method-use", use.call, fn.qualname),
            *path,
            link("return-object", ret, route.cls),
        )
        self._protocol(use, route.cls, path, fn.qualname)

    def _subclass(self, use):
        route = one(self.cat.flow.resolve(use.unit, use.expr.func), "direct-class")
        require(
            route.channel == "subclass_factory" and not route.partial and not route.inputs,
            "class-channel",
        )
        role = self.cat._offer(use.unit, use.call, use.expr, route)
        require(role and role.direction.shape == "direct", "class-shape")
        require(not self.i.trees[self.w.classes[route.cls].scope_id].decorator_list, "decorated")
        self.stats["class_offers"] += 1
        path = tuple(Step(e.operation, e.site, e.symbol) for e in role.event.proof.path)
        self._namespace(path)
        self._protocol(use, route.cls, path, None)

    def _namespace(self, path):
        """Check that the known one-base type mapping cannot install replacement hooks."""
        steps = {p.operation: p.site for p in path}
        require("single_base_type" in steps and "base_argument" in steps, "type")
        builder, create = self.w.layout[steps["single_base_type"]]
        caller, supply = self.w.layout[steps["base_argument"]]
        call = self.i.sites[supply.stmt_id]
        method = self.i.method(builder)
        require(method and arguments(supply) is not None, "type-input")
        packet = Shapes(self.i, caller).feed(
            method, call.args, tuple((k.arg, k.value) for k in call.keywords), bound=True
        )
        require(packet and all(k.arg not in SPECIAL for k in call.keywords), "class-arguments")
        body = self.i.trees[builder.scope_id]
        params = defaults(body)
        params.update({k: x for _, k, x in packet})
        mapping = self.i.sites[create.stmt_id].args[2]
        if isinstance(mapping, ast.Name):
            row = self.i.assignment(builder, mapping.id, mapping)
            require(row, "mapping")
            _mapping_reads(body, mapping.id, mapping)
            mapping = row[0]
        if isinstance(mapping, ast.Call):
            require(named(mapping.func, "dict") and len(mapping.args) == 1, "dict")
            for kw in mapping.keywords:
                if kw.arg is None:
                    require(
                        named(kw.value, builder.param_sig.kwarg_name)
                        and sum(named(z, kw.value.id) for z in ast.walk(body)) == 1,
                        "kw-mutation",
                    )
                else:
                    require(kw.arg not in SPECIAL, "override")
            mapping = mapping.args[0]
        require(isinstance(mapping, ast.Dict), "namespace")
        for key in mapping.keys:
            if isinstance(key, ast.Name):
                require(not self.w.binding.get((builder.scope_id, key.id)), "key-write")
                key = params.get(key.id)
            require(literal(key) and literal(key) not in SPECIAL, "override")
        _no_override(body)
        if "conditional_class_lookup" in steps:
            self._loader(builder, steps)

    def _loader(self, builder, steps):
        node = self.i.sites[steps["conditional_class_lookup"]]
        name = self.i.external(builder, node.func)
        require(name in STANDARD | EXTERNAL and "declared_base" in steps, "loader")
        _, arg = self.w.layout[steps["declared_base"]]
        require(isinstance(arg, ir.IRAssignConst) and isinstance(arg.lit_val, str), "base-literal")
        if ":" in arg.lit_val:
            require(
                name
                in {
                    "pkgutil.resolve_name",
                    "kombu.utils.imports.symbol_by_name",
                    "werkzeug.utils.import_string",
                },
                "colon",
            )

    def scan(self):
        for u in self.i.units.values():
            if u.kind is not ir.ScopeKind.FUNCTION:
                continue
            for enter in u.stmts:
                if not isinstance(enter, ops.IRWithEnter):
                    continue
                self.stats["contexts"] += 1
                try:
                    use = self._use(u, enter)
                except Refused as exc:
                    self.stats["refused_" + str(exc)] += 1
                    continue
                for rule in (self._method, self._subclass):
                    self.stats["considered"] += 1
                    try:
                        rule(use)
                    except Refused as exc:
                        self.stats["refused_" + str(exc)] += 1
        return tuple(self.rows[k] for k in sorted(self.rows))


def _mapping_reads(body, key, last):
    for node in ast.walk(body):
        for val in ast.iter_child_nodes(node):
            if not named(val, key) or val is last or not isinstance(val.ctx, ast.Load):
                continue
            require(
                isinstance(node, ast.Subscript)
                and node.value is val
                and isinstance(node.ctx, ast.Store)
                and literal(node.slice)
                and literal(node.slice) not in SPECIAL,
                "mutation",
            )


def _no_override(body):
    for n in ast.walk(body):
        if isinstance(n, ast.Attribute) and not isinstance(n.ctx, ast.Load):
            require(n.attr not in SPECIAL, "override")
        if isinstance(n, ast.Call):
            require(not named(n.func, "setattr") and not named(n.func, "delattr"), "mutation")
