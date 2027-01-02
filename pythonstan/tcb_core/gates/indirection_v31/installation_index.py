"""Unique signed scopes and nominal order for installed-member hypotheses.

Only the projection of external bases can be inspected. Unknown bases require
a qualified import and remain conditional. All terminal methods are internal.
"""

from __future__ import annotations

import ast
import json
from collections import Counter, defaultdict
from typing import NamedTuple

from pythonstan.tcb_core.gates.indirection_v31.deferred_binding import (
    Binder,
    Failure,
    Frame,
    Function,
    Shape,
    need,
    receipt,
)
from pythonstan.tcb_core.gates.indirection_v31.deferred_index import (
    Index,
    Method,
    Order,
    merge_c3,
)
from pythonstan.tcb_core.gates.indirection_v31.deferred_shapes import Local
from pythonstan.tcb_core.gates.indirection_v31.p03_support import (
    Token,
    _span,
    first,
    ir,
    terminal,
    unique,
)
from pythonstan.tcb_core.gates.indirection_v31.p03_support import qlast as qlast

BASIC = frozenset({"object", "dict", "tuple", "list", "type"})
SIMPLE = frozenset("builtins." + k for k in BASIC)
LIMIT = 32


def join(*pieces):
    return Token("proof", "evidence").via(*pieces)


def contains(outer, inner):
    a, b, c, d = _span(outer)
    e, f, g, h = _span(inner)
    return (a, b) <= (e, f) and (g, h) <= (c, d)


def literals(name):
    return Token("literal", type(name).__name__, data=name)


def formals(u):
    return (
        tuple((*u.param_sig.posonly_params, *u.param_sig.pos_or_kw_params)) if u.param_sig else ()
    )


class Definition(NamedTuple):
    owner: str
    label: str
    op: object
    scope: object
    ast: object


class Signed(Index):
    def __init__(self, w):
        super().__init__(w)
        self.engine = Binder(self.stats)
        self.nodes = {q: self.lens.classes[q] for q in self.classes}
        self.conditional = {}
        self.replacements = {}
        self.decoration_cache = {}
        self.func_spans = defaultdict(list)
        self.attrs_ast = defaultdict(list)
        self.assignments = defaultdict(list)
        self.declarations = defaultdict(list)
        self.meta_edits = {}
        self.local_roots = {m.removeprefix("src.").partition(".")[0] for m in self.mods}
        self.reasons = Counter()
        self.mro_work = set()
        self.external_origins = {}
        self._install_symbols()

    def _install_symbols(self):
        for mod, tree in self.lens.modules.items():
            for n in ast.walk(tree):
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.func_spans[mod, _span(n)].append(n)
                elif isinstance(n, ast.Attribute):
                    self.attrs_ast[mod, _span(n)].append(n)
        # Lens intentionally indexes only unconditional top-level class nodes.
        # Also accept a unique local class under a physical module branch.
        for key, u in self.known.items():
            if key in self.classes or u.kind is not ir.ScopeKind.CLASS:
                continue
            decl = self.declaration.get(key)
            mod = self.owner(u)
            if (
                not isinstance(decl, ir.IRClassDef)
                or not mod
                or mod.kind is not ir.ScopeKind.MODULE
            ):
                continue
            n = unique(self.class_spans.get((u.module_qualname, _span(decl)), ()))
            if not n or decl.target_var != n.name or key != mod.qualname + "." + n.name:
                continue
            rows = self.writes.get((mod.scope_id, n.name), ())
            if not rows or rows[-1] is not decl or mod.qualname in self.star:
                continue
            if (mod.module_qualname, n.name) in self.unstable:
                continue
            tree = self.lens.modules.get(mod.module_qualname)
            if not tree:
                continue
            marker = Token("proof", "unconditional")
            if n not in tree.body:
                marker = self.guard(mod, tree, n)
                if not marker:
                    continue
            if self.defined(mod, n.name) is not decl:
                # Rebinding an imported class to a local subclass of that very
                # import. Only the pre-declaration use resolves to the import.
                if len(rows) != 2 or not isinstance(rows[0], ir.IRImportStmt):
                    continue
                origin = rows[0]
                if not any(
                    isinstance(item, (ast.Import, ast.ImportFrom)) and _span(item) == _span(origin)
                    for item in tree.body
                ):
                    continue
                if not origin.imported_symbol or origin.relative_level:
                    continue
                if (
                    len(n.bases) != 1
                    or not isinstance(n.bases[0], ast.Name)
                    or n.bases[0].id != n.name
                ):
                    continue
                target = self.relative(mod, origin)
                if (
                    not target
                    or self.module(target)
                    or target.partition(".")[0] in self.local_roots
                ):
                    continue
                previous = target + "." + origin.imported_symbol
                self.replacements[mod.scope_id, n.name] = (origin, decl, previous)
                marker = marker.hop("class-replacement", decl.stmt_id, key)
            self.classes[key] = u
            self.nodes[key] = n
            self.conditional[key] = marker
        for cls, unit in self.classes.items():
            for stmt in self.nodes[cls].body:
                if isinstance(stmt, ast.Assign):
                    for name in stmt.targets:
                        if isinstance(name, ast.Name):
                            self.assignments[cls, name.id].append((stmt, stmt.value))
                elif (
                    isinstance(stmt, ast.AnnAssign)
                    and isinstance(stmt.target, ast.Name)
                    and stmt.value
                ):
                    self.assignments[cls, stmt.target.id].append((stmt, stmt.value))
            for op in unit.stmts:
                if not isinstance(op, ir.IRFuncDef):
                    continue
                child = self.w.units.get(op.child_scope_id)
                node = unique(self.func_spans.get((unit.module_qualname, _span(op)), ()))
                if not child or not node or node.name != op.target_var:
                    continue
                if child.parent_scope_id != unit.scope_id or not child.param_sig:
                    continue
                self.declarations[cls, op.target_var].append(
                    Definition(cls, op.target_var, op, child, node)
                )
        self.stats["class_scopes"] = len(self.classes)
        self.stats["guarded_classes"] = len(self.conditional)

    def guard(self, mod, tree, n):
        cond = unique([x for x in tree.body if isinstance(x, ast.If) and n in x.body])
        if not cond:
            return None
        op = unique(
            [o for o in mod.stmts if isinstance(o, ir.IRJumpCond) and _span(o) == _span(cond)]
        )
        if not op:
            return None
        e = cond.test
        if isinstance(e, ast.Compare) and len(e.comparators) == 1:
            try:
                ast.literal_eval(e.comparators[0])
            except (ValueError, TypeError):
                return None
            e = e.left
        if not isinstance(e, ast.Attribute):
            return None
        while isinstance(e, ast.Attribute):
            e = e.value
        if not isinstance(e, ast.Name):
            return None
        candidate = self.external(mod, e.id, op.stmt_id)
        if not candidate or candidate.name.partition(".")[0] in {"typing", "typing_extensions"}:
            return None
        return candidate.hop(
            "conditional-class", op.stmt_id, ast.unparse(cond.test), "conditional-class"
        )

    def _symbol(self, u, raw, before, d):
        match = self.replacements.get((u.scope_id, raw))
        if match:
            origin, decl, old = match
            if before is not None and self.pos[before] <= self.pos[decl.stmt_id]:
                if self.pos[origin.stmt_id] >= self.pos[before]:
                    return None
                return Token("external", old).hop(
                    "external-import", origin.stmt_id, old, "external-identity"
                )
            key = self.w.units[decl.child_scope_id].qualname
            return (
                Token("class", key).via(self.conditional[key]).hop("declaration", decl.stmt_id, key)
            )
        rows = self.writes.get((u.scope_id, raw), ())
        if len(rows) == 2 and isinstance(rows[0], ir.IRClassDef) and terminal(rows[1]):
            if before is not None and self.pos[rows[-1].stmt_id] >= self.pos[before]:
                return None
            key = self.w.units[rows[0].child_scope_id].qualname
            if key not in self.classes or u.kind is not ir.ScopeKind.MODULE:
                return None
            return self.class_identity(key)
        return super()._symbol(u, raw, before, d)

    def _unique_return(self, fn):
        need(fn and self.known.get(fn.qualname) is fn and fn.param_sig, "unknown_decorator")
        dec = self.declaration.get(fn.qualname)
        need(
            isinstance(dec, ir.IRFuncDef) and not dec.is_generator and not dec.is_async,
            "nonroutine_decorator",
        )
        ret = unique(self.returns.get(fn.scope_id, ()))
        need(ret, "decorator_exit")
        return ret

    def class_identity(self, c):
        if c in self.decoration_cache:
            result = self.decoration_cache[c]
            need(result, "cyclic_decoration")
            return result
        self.decoration_cache[c] = None
        decl = self.declaration.get(c)
        node = self.nodes[c]
        mod = self.owner(self.classes[c])
        label = decl.target_var
        need(
            mod
            and mod.kind is ir.ScopeKind.MODULE
            and mod.qualname not in self.star
            and (mod.module_qualname, label) not in self.unstable,
            "mutable_class",
        )
        rows = self.writes.get((mod.scope_id, label), ())
        need(len(rows) == 2 and rows[0] is decl and len(node.decorator_list) == 1, "changed_class")
        apply = rows[1]
        deco = unique(decl.decorator_vars)
        need(
            terminal(apply)
            and apply.func_var == deco
            and apply.target == label
            and apply.pos_args == ((label, False),)
            and not apply.kw_args,
            "class_decorator_layout",
        )
        operand = self.defined(mod, deco)
        if terminal(operand):
            factory = self.symbol(mod, operand.func_var, operand.stmt_id)
            need(factory and factory.kind == "function", "decorator_factory")
            host = self.known.get(factory.name)
            returned = self._unique_return(host)
            outer = self.bind(host, factory.data, self.shape(mod, operand), operand.stmt_id)
            nested, _ = self.origin(host, returned.value_var, returned.stmt_id)
            need(
                isinstance(nested, ir.IRFuncDef) and not nested.decorator_vars,
                "decorator_factory_exit",
            )
            fn = self.w.units[nested.child_scope_id]
            need(fn.parent_scope_id == host.scope_id, "decorator_closure")
            function = Token("function", fn.qualname).via(factory, outer.proof)
            function = function.hop("decorator-definition", nested.stmt_id, fn.qualname).hop(
                "decorator-return", returned.stmt_id, fn.qualname, "factory-return"
            )
        else:
            function = self.symbol(mod, deco, decl.stmt_id)
            need(function and function.kind == "function", "class_decorator")
            fn = self.known.get(function.name)
        ret = self._unique_return(fn)
        cls = Token("class", c).hop("declaration", decl.stmt_id, c)
        frame = self.bind(fn, function.data, Shape((cls,)), apply.stmt_id)
        arg, copies = self.root(fn, ret.value_var, ret.stmt_id)
        need(arg and frame.get(arg) is cls, "class_replaced_by_decorator")
        need(
            not any(
                (isinstance(o, ir.IRStoreAttr) and self.root(fn, o.base_var, o.stmt_id)[0] == arg)
                or (terminal(o) and o.func_var in ("setattr", "delattr"))
                for o in fn.stmts
            ),
            "decorator_mutation",
        )
        token = cls.via(function, frame.proof, copies).hop(
            "class-identity", ret.stmt_id, c, "registration-effects"
        )
        self.decoration_cache[c] = token
        return token

    def record(self, reason):
        if isinstance(reason, Failure):
            key = reason.reason
            self.stats["contradiction" if reason.contradiction else "unsupported"] += 1
        else:
            key = reason
        self.reasons[key] += 1

    def scope(self, u, raw):
        host = super().scope(u, raw)
        if (
            host is u
            and u
            and u.kind is ir.ScopeKind.CLASS
            and raw
            and raw.isidentifier()
            and raw not in u.local_vars
            and raw not in u.free_vars
            and not self.writes.get((u.scope_id, raw))
        ):
            owner = self.owner(u)
            if owner and owner.kind is ir.ScopeKind.MODULE:
                return owner
        return host

    def builtin(self, u, raw, name):
        if raw != name:
            return False
        host = self.scope(u, raw)
        return bool(
            host
            and host.kind is ir.ScopeKind.MODULE
            and host.qualname not in self.star
            and not self.writes.get((host.scope_id, raw))
            and (host.module_qualname, raw) not in self.unstable
        )

    def attr(self, u, op):
        node = unique(self.attrs_ast.get((u.module_qualname, _span(op)), ()))
        if not node or node.attr != op.attr_name:
            return None
        load = isinstance(op, ir.IRLoadAttr)
        if load != isinstance(node.ctx, ast.Load):
            return None
        return node

    def root(self, u, raw, site, *, limit=10):
        """Return one unchanged lexical parameter and its dominating copy steps."""
        proof = Token("proof", "formal")
        for _ in range(limit):
            if raw in self.params.get(u.scope_id, ()) and not self.written(u, raw, site):
                return raw, proof
            op = self.defined(u, raw)
            if not isinstance(op, ir.IRCopyVar) or op.may_read_unbound:
                break
            if self.pos[op.stmt_id] >= self.pos[site]:
                break
            proof = proof.hop("copy", op.stmt_id, op.target)
            site = op.stmt_id
            raw = op.source
        return None, None

    def external(self, u, raw, before=None, d=10):
        if not raw or d < 1:
            return None
        host = self.scope(u, raw)
        if not host or host.qualname not in self.known:
            return None
        if (
            raw in self.params.get(host.scope_id, ())
            or (host.module_qualname, raw) in self.unstable
        ):
            return None
        if host.qualname in self.star:
            return None
        if u is not host:
            before = None
        k = (host.scope_id, raw, before, d)
        if k in self.external_origins:
            return self.external_origins[k]
        op = self.defined(host, raw)
        if not op or (before is not None and self.pos[op.stmt_id] >= self.pos[before]):
            return None
        out = None
        if isinstance(op, ir.IRImportStmt):
            mod = self.relative(host, op)
            if not mod or op.imported_symbol == "*":
                return None
            origin = self.module(mod)
            if origin:
                if op.imported_symbol and not self.module(mod + "." + op.imported_symbol):
                    value = self.external(origin, op.imported_symbol, None, d - 1)
                    if value:
                        out = value.hop(
                            "import", op.stmt_id, mod + "." + op.imported_symbol, "module-export"
                        )
            else:
                if op.relative_level or mod.partition(".")[0] in self.local_roots:
                    return None
                if op.imported_symbol:
                    mod += "." + op.imported_symbol
                elif op.target_var == mod.partition(".")[0]:
                    mod = op.target_var
                out = Token("external", mod).hop(
                    "external-import", op.stmt_id, mod, "external-identity"
                )
        elif isinstance(op, ir.IRLoadAttr):
            obj = self.external(host, op.base_var, op.stmt_id, d - 1)
            if obj:
                key = obj.name + "." + op.attr_name
                out = Token("external", key).via(obj).hop("external-member", op.stmt_id, key)
        elif isinstance(op, ir.IRCopyVar) and not op.may_read_unbound:
            obj = self.external(host, op.source, op.stmt_id, d - 1)
            if obj:
                out = obj.hop("alias", op.stmt_id, host.qualname + "." + raw)
        self.external_origins[k] = out
        return out

    def resolve(self, u, raw, before):
        return self.symbol(u, raw, before) or self.external(u, raw, before)

    def metaclass(self, meta):
        """Check explicit local __new__ forwarding and namespace edits. No call
        is manufactured for class creation or for the external super endpoint.
        """
        if meta in self.meta_edits:
            return self.meta_edits[meta]
        for bad in ("mro", "__prepare__", "__getattribute__", "__init__", "__setattr__"):
            need(not self.first_owner(meta, bad)[0], "metaclass_intercept")
        ctor = self.member(meta, "__new__")
        writes = set()
        if ctor:
            need(ctor.binding == "method" and len(formals(ctor.fn)) == 4, "metaclass_signature")
            fn = ctor.fn
            decl = self.declaration[fn.qualname]
            roles = formals(fn)
            ns = roles[-1]
            need(not self.member(meta, "__new__", after=ctor.owner), "multiple_metaclass_new")
            need(
                not any(self.writes.get((fn.scope_id, param)) for param in roles),
                "replaced_meta_argument",
            )
            shape = Shape(
                (
                    Token("class", meta),
                    Token("value", "class-name"),
                    Token("tuple", "bases"),
                    Token("mapping", "namespace"),
                )
            )
            self.bind(fn, None, shape, decl.stmt_id)
            ret = unique(self.returns.get(fn.scope_id, ()))
            need(ret, "ambiguous_metaclass_return")
            call, copies = self.origin(fn, ret.value_var, ret.stmt_id)
            need(
                terminal(call)
                and not copies
                and self.call(fn, call)
                and not call.kw_args
                and len(call.pos_args) == 4
                and not any(star for _, star in call.pos_args),
                "metaclass_return",
            )
            need(
                tuple(self.root(fn, x, call.stmt_id)[0] for x, _ in call.pos_args) == roles,
                "metaclass_packet",
            )
            member = self.defined(fn, call.func_var)
            need(
                isinstance(member, ir.IRLoadAttr)
                and member.attr_name == "__new__"
                and self.attr(fn, member),
                "metaclass_constructor",
            )
            sup = self.defined(fn, member.base_var)
            need(
                terminal(sup)
                and not sup.pos_args
                and not sup.kw_args
                and self.builtin(fn, sup.func_var, "super")
                and self.call(fn, sup)
                and self.pos[sup.stmt_id] < self.pos[member.stmt_id] < self.pos[call.stmt_id],
                "metaclass_super",
            )
            node = unique(self.func_spans.get((fn.module_qualname, _span(decl)), ()))
            need(node, "metaclass_source")
            for expr in ast.walk(node):
                if (
                    isinstance(expr, ast.Subscript)
                    and isinstance(expr.value, ast.Name)
                    and expr.value.id == ns
                    and isinstance(expr.ctx, (ast.Store, ast.Del))
                ):
                    need(
                        isinstance(expr.slice, ast.Constant) and type(expr.slice.value) is str,
                        "dynamic_namespace",
                    )
                    writes.add(expr.slice.value)
                if (
                    isinstance(expr, ast.Attribute)
                    and isinstance(expr.value, ast.Name)
                    and expr.value.id == ns
                ):
                    need(expr.attr == "get" and isinstance(expr.ctx, ast.Load), "namespace_effect")
                if isinstance(expr, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and isinstance(
                    expr.value, ast.Name
                ):
                    need(expr.value.id != ns, "escaped_namespace")
                if isinstance(expr, ast.Call) and _span(expr) != _span(call):
                    need(
                        not any(
                            isinstance(x, ast.Name) and x.id == ns
                            for x in (*expr.args, *(kw.value for kw in expr.keywords))
                        ),
                        "escaped_namespace",
                    )
            proof = receipt("metaclass-shape", decl.stmt_id, fn.qualname)
            proof = proof.hop("metaclass-forward", call.stmt_id, fn.qualname, "metaclass-super")
        else:
            proof = Token("proof", "standard-metaclass")
        self.meta_edits[meta] = proof, frozenset(writes)
        return self.meta_edits[meta]

    def order(self, c, stack=()):
        if c in self.mro:
            need(self.mro[c], "unknown_order")
            return self.mro[c]
        need(c in self.classes and c not in self.mro_work and len(stack) < 24, "unknown_order")
        self.mro_work.add(c)
        try:
            u = self.classes[c]
            host = self.owner(u)
            decl = self.declaration.get(c)
            node = self.nodes[c]
            need(host and isinstance(decl, ir.IRClassDef), "unsigned_class")
            identity = None
            if decl.decorator_vars or node.decorator_list:
                identity = self.class_identity(c)
            else:
                need(
                    self.defined(host, decl.target_var) is decl
                    or (host.scope_id, decl.target_var) in self.replacements,
                    "ambiguous_class",
                )
            need(len(decl.base_vars) == len(node.bases), "mismatched_bases")
            options = (("metaclass", decl.metaclass_var),) if decl.metaclass_var else ()
            need(
                decl.keyword_vars == options
                and len(options) == len(node.keywords)
                and all(k.arg == "metaclass" for k in node.keywords),
                "class_options",
            )
            proof = receipt("receiver-c3", decl.stmt_id, c).via(identity)
            if c in self.conditional:
                proof = proof.via(self.conditional[c])
            if decl.metaclass_var:
                meta = self.resolve(host, decl.metaclass_var, decl.stmt_id)
                need(meta and meta.kind in ("class", "external", "builtin"), "unknown_metaclass")
                if meta.kind == "class":
                    mro = self.order(meta.name, (*stack, c))
                    info, _ = self.metaclass(meta.name)
                    proof = proof.via(info)
                proof = proof.via(meta, mro.proof if meta.kind == "class" else None).hop(
                    "metaclass", decl.stmt_id, meta.name, "metaclass-construction"
                )
            bases = []
            parents = []
            for raw, expr in zip(decl.base_vars, node.bases, strict=True):
                need(isinstance(expr, (ast.Name, ast.Attribute)), "dynamic_base")
                edge = self.resolve(host, raw, decl.stmt_id)
                need(edge and edge.kind in ("class", "builtin", "external"), "unknown_base")
                key = edge.name
                if edge.kind == "class":
                    parent = self.order(key, (*stack, c))
                    names = parent.names
                    proof = proof.via(edge, parent.proof)
                elif edge.kind == "builtin":
                    need(key in BASIC, "unsupported_builtin")
                    key = "builtins." + key
                    names = (
                        ("builtins.object",)
                        if key == "builtins.object"
                        else (key, "builtins.object")
                    )
                    proof = proof.via(edge)
                else:
                    need("." in key and key not in self.known, "unqualified_base")
                    names = (key, "builtins.object")
                    proof = proof.via(edge).uncertain("external-order", "metaclass-construction")
                need(key not in bases, "duplicate_base")
                parents.append(names)
                bases.append(key)
                proof = proof.hop("base", decl.stmt_id, key)
            if not bases:
                bases = ["builtins.object"]
            order = (c, *merge_c3((*parents, tuple(bases))))
            need(len(order) <= LIMIT and order[-1] == "builtins.object", "order_bound")
            if (
                not set(order[:-1]) - self.classes.keys()
                and c not in self.conditional
                and self.w.lineage_ok(c)
            ):
                need(tuple(self.w.order(c)) == order[:-1], "order_disagreement")
            self.mro[c] = Order(order, proof)
            return self.mro[c]
        except Failure:
            self.mro[c] = None
            raise
        finally:
            self.mro_work.remove(c)

    def first_owner(self, c, label):
        unknown = False
        for name in self.order(c).names:
            if name in SIMPLE:
                continue
            if name not in self.classes:
                unknown = True
                continue
            unit = self.classes[name]
            if self.writes.get((unit.scope_id, label)) or (name, label) in self.declarations:
                return name, unknown
        return None, unknown

    def direct(self, decl):
        fn = decl.scope
        op = decl.op
        need(
            self.known.get(fn.qualname) is fn
            and isinstance(decl.ast, ast.FunctionDef)
            and not op.is_async
            and not op.is_generator,
            "unknown_function",
        )
        rows = self.writes[self.classes[decl.owner].scope_id, decl.label]
        need(rows and rows[0] is op, "wrong_declaration")
        value = receipt("method", op.stmt_id, fn.qualname)
        if not op.decorator_vars:
            need(len(rows) == 1 and not decl.ast.decorator_list, "changed_method")
            return "method", value
        raw = unique(op.decorator_vars)
        resolved = self.symbol(self.classes[decl.owner], raw, op.stmt_id)
        need(
            resolved
            and resolved.kind == "builtin"
            and resolved.name in ("classmethod", "staticmethod"),
            "custom_descriptor",
        )
        name = resolved.name
        value = value.via(resolved)
        need(
            len(rows) == 2
            and terminal(rows[1])
            and rows[1].target == decl.label
            and rows[1].func_var == raw
            and rows[1].pos_args == ((decl.label, False),)
            and not rows[1].kw_args,
            "decorator_layout",
        )
        return name, value.hop("method-decorator", rows[1].stmt_id, name)

    def member(self, c, label, *, after=None):
        key = (c, label, after)
        if key in self.methods:
            return self.methods[key]
        plan = self.order(c)
        order = plan.names
        if after:
            need(after in order, "foreign_super")
            order = order[order.index(after) + 1 :]
        uncertain = False
        for owner in order:
            if owner in SIMPLE:
                continue
            if owner not in self.classes:
                uncertain = True
                continue
            if not self.writes.get((self.classes[owner].scope_id, label)):
                continue
            decl = unique(self.declarations.get((owner, label), ()))
            need(decl, "shadowed_member")
            kind, verified = self.direct(decl)
            proof = join(plan.proof, verified)
            if uncertain:
                proof = proof.uncertain("external-lookup")
            m = Method(owner, label, decl.scope, kind, proof)
            self.methods[key] = m
            return m
        self.methods[key] = None
        return None

    def shape(self, u, op, frame=None):
        return Local(self, u, frame).shape(op)

    def bind(self, fn, recv, shape, site, *, allow_open=False):
        target = Function(fn, recv)
        frame = self.engine.bind(target, shape, site)
        if not frame.open:
            return frame
        need(allow_open, "open_internal_packet")
        value = json.dumps(frame.completion, separators=(",", ":"))
        proof = frame.proof.hop("argument-completion", site, value, "existential-arguments").hop(
            "bind", site, target.name
        )
        return Frame(fn, site, frame.entries, proof, True, frame.completion)

    def method_frame(self, m, actor, shape, site, *, allow_open=False):
        if m.binding == "staticmethod":
            self_arg = None
        elif m.binding == "classmethod":
            self_arg = Token("class", actor.name)
        else:
            self_arg = actor
        return self.bind(m.fn, self_arg, shape, site, allow_open=allow_open)

    def construct(self, cls, shape, site, *, carrier=None):
        c = cls.name
        plan = self.order(c)
        need(not self.first_owner(c, "__new__")[0], "custom_allocation")
        for step in plan.proof.path:
            if step.operation == "metaclass" and step.symbol in self.classes:
                need(not self.first_owner(step.symbol, "__call__")[0], "custom_metaclass_call")
        ctor = self.member(c, "__init__")
        item = Token("object", c)
        if ctor:
            need(ctor.binding == "method" and first(ctor.fn), "constructor_role")
            frame = self.method_frame(ctor, item, shape, site)
            proof = join(cls, plan.proof, ctor.proof, frame.proof)
        elif any(n not in self.classes and n != "builtins.object" for n in plan.names):
            need(not shape.kw.items and not shape.open, "opaque_ctor_arguments")
            gap = "external-initializer"
            if shape.pos:
                need(
                    carrier
                    and len(shape.pos) == 1
                    and shape.pos[0].kind == "object"
                    and carrier.name == shape.pos[0].name
                    and carrier.data is shape.pos[0].data,
                    "opaque_ctor_arguments",
                )
                gap = "external-carrier-initializer"
            frame = None
            proof = join(cls, plan.proof, shape.proof).uncertain(gap)
        else:
            frame = self.bind(None, None, shape, site)
            proof = join(cls, plan.proof, frame.proof)
        return (
            Token("object", c, data=frame).via(proof).hop("allocate", site, c, "constructor-return")
        )
