"""Conditional alias-key witnesses and receiver class defaults at a loader use.

Only a physically identified environment accessor can supply a conditional key.
An alias points at a literal registry value. A selected key is a hypothesis
about an external configuration, never an observation or a receiver fact.
"""

from __future__ import annotations

import ast
from collections import Counter

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.indirection_v31 import importstring_v31 as base
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_binding_v31 import bind
from pythonstan.tcb_core.gates.witness_reaching_v31 import _dead
from pythonstan.tcb_core.gates.witness_search_v31 import first as first_param
from pythonstan.tcb_core.gates.witness_world_v31 import Member

CACHED = frozenset(
    {
        "functools.cached_property",
        "kombu.utils.objects.cached_property",
        "django.utils.functional.cached_property",
    }
)
METADATA = frozenset({"importlib.metadata", "importlib_metadata"})
BLOCKED = frozenset({"existential-arguments", "unknown-unpack", "empty-unpack", "external-packet"})


def normal(op):
    return (
        isinstance(op, ir.IRCallStmt)
        and not any(y for _, y in op.pos_args)
        and all(k is not None for k, _ in op.kw_args)
    )


def named(node, label):
    return isinstance(node, ast.Name) and node.id == label


def body(node):
    items = node.body
    if (
        items
        and isinstance(items[0], ast.Expr)
        and isinstance(items[0].value, ast.Constant)
        and type(items[0].value.value) is str
    ):
        return items[1:]
    return items


def one(items):
    a = iter(items)
    x = next(a, None)
    return x if next(a, None) is None else None


def single_step(p, kind):
    return one(s for s in p.path if s.operation == kind)


def present(p, *kinds):
    return any(s.operation in kinds for s in p.path)


class Sources(base.Scanner):
    """Use the original operator, declaration and binder indexes."""

    def __init__(self, w):
        self._rows = ()
        self.dead = {}
        self.blocked = {}
        self.changed_fields = None
        self.stats = Counter()
        if not any(
            isinstance(st, ir.IRImportStmt)
            and st.module_qualname
            and base.BY_NAME.startswith(st.module_qualname + ".")
            for u in w.units.values()
            for st in u.stmts
        ):
            return
        super().__init__(w)
        if not self.roots:
            # A real class-valued slot can exist without any string literal.
            base.Index.__init__(self, w, self.limits)
        self.pivots = [p for p in self.pivots if p.handler.data == base.BY_NAME]
        self.by_site = {p.op.stmt_id: p for p in self.pivots}

    def require(self, condition, why):
        if not condition:
            self.reject(why)

    def changed(self, cls, label):
        # Resolve known class writes independently of the declaration being read.
        if self.changed_fields is None:
            self.changed_fields = set()
            for key, writes in self.attrs.items():
                for u, st in writes:
                    value = self.lexical(u, st.base_var, st.stmt_id)
                    if value and value.kind == "class":
                        self.changed_fields.add((value.data, key))
            for u, st in self.calls:
                if st.func_var not in ("setattr", "delattr") or len(st.pos_args) < 2:
                    continue
                target = self.lexical(u, st.pos_args[0][0], st.stmt_id)
                if target and target.kind == "class":
                    attr = base.literal_text(self.defined(u, st.pos_args[1][0]))
                    self.changed_fields.add((target.data, attr))
        return any(
            (q, k) in self.changed_fields
            for q in self.w.order(cls)
            for k in (label, None, "__bases__", "__class__")
        )

    def legal(self, step):
        pair = self.w.layout.get(step.site)
        if not pair:
            return False
        u, st = pair
        if st.stmt_id in u.compiler_only_dispatch_ids or st.span.file_path != u.file_path:
            return False
        if not self.public(u) and (
            step.operation not in ("field-read", "stored-instance")
            or not self._property_boundary(step)
        ):
            return False
        mod = u.module_qualname
        if mod not in self.dead:
            if mod not in self.lens.modules:
                return False
            self.dead[mod] = tuple(_span(n) for n in _dead(self.lens.modules[mod]))
        pos = _span(st)[:2]
        return not any(a[:2] <= pos < a[2:] for a in self.dead[mod])

    def getter(self, cls, label):
        self.require(not self.changed(cls, label), "getter_mutation")
        member = self.w.member(cls, label)
        self.require(member and member.binding == "property", "no_getter")
        u = member.scope
        owner = self.parent_unit(u)
        decl = self.defs.get(u.scope_id)
        self.require(
            owner
            and self.native(owner.qualname) is owner
            and isinstance(decl, ir.IRFuncDef)
            and not decl.is_async
            and not decl.is_generator
            and len(decl.decorator_vars) == 1,
            "getter_owner",
        )
        # Identically named property setters are common. Match the getter by
        # its child scope, AST position, decorator and actual application.
        slots = self.w.binding.get((owner.scope_id, label), ())
        self.require(len(slots) in (2, 4) and slots[0] is decl, "getter_shadow")
        getter = one(
            n
            for n in self.lens.classes[owner.qualname].body
            if isinstance(n, ast.FunctionDef) and n.name == label and _span(n) == _span(decl)
        )
        self.require(
            getter
            and len(getter.decorator_list) == 1
            and first_param(u)
            and bind(Member(u, "method", True), None, None, ((), ())),
            "getter_signature",
        )
        dec = getter.decorator_list[0]
        raw = decl.decorator_vars[0]
        app = slots[1]
        self.require(
            isinstance(dec, ast.Name)
            and isinstance(app, ir.IRCallStmt)
            and app.func_var == raw
            and app.pos_args == ((label, False),)
            and not app.kw_args
            and _span(app) == _span(dec),
            "getter_decoration",
        )
        p = base.Proof().at(decl, "property-getter", u.qualname, "receiver-identity")
        if raw != dec.id:
            copy = self.defined(owner, raw)
            self.require(
                isinstance(copy, ir.IRCopyVar)
                and copy.source == dec.id
                and not copy.may_read_unbound,
                "getter_copy",
            )
            p = p.at(copy, "decorator-reference", dec.id)
        if dec.id == "property":
            mod = self.mods[owner.module_qualname]
            self.require(
                "property" not in mod.local_vars | owner.local_vars
                and (mod.qualname, "property") not in self.unstable,
                "property_shadow",
            )
        else:
            ref = self.lexical(owner, dec.id, decl.stmt_id)
            self.require(
                ref and ref.kind == "import" and ref.data in CACHED and len(slots) == 2,
                "unknown_descriptor",
            )
            p = p.join(ref.p)
        if len(slots) == 4:
            fn, apply = slots[2:]
            self.require(
                isinstance(fn, ir.IRFuncDef)
                and isinstance(apply, ir.IRCallStmt)
                and fn.decorator_vars == (apply.func_var,)
                and apply.pos_args == ((label, False),)
                and not apply.kw_args,
                "setter_shape",
            )
            src = self.defined(owner, apply.func_var)
            self.require(
                isinstance(src, ir.IRLoadAttr)
                and src.base_var == label
                and src.attr_name == "setter"
                and app.stmt_id < src.stmt_id < fn.stmt_id < apply.stmt_id,
                "setter_origin",
            )
            p = p.at(src, "property-setter", label).at(apply, "property-preserved", label)
        return u, getter, p.at(app, "property-application", dec.id, "property-activation")

    def property_at(self, step):
        caller, read = self.w.layout[step.site]
        owner = self.owner(caller)
        self.require(
            isinstance(read, ir.IRLoadAttr)
            and read.attr_name == step.symbol
            and owner
            and read.base_var == first_param(caller)
            and not self.written(caller, read.base_var, step.site),
            "getter_receiver",
        )
        return self.getter(owner, read.attr_name)

    def initial_object(self, read):
        getter, node, p = self.property_at(read)
        statements = body(node)
        self.require(
            1 <= len(statements) <= 2 and isinstance(statements[-1], ast.Return), "field_return"
        )
        term = statements[-1].value
        me = first_param(getter)
        self.require(isinstance(term, ast.Attribute) and named(term.value, me), "field_operand")
        field = term.attr
        if len(statements) == 2:
            branch = statements[0]
            self.require(
                isinstance(branch, ast.If)
                and not branch.orelse
                and isinstance(branch.test, ast.Compare),
                "field_branch",
            )
            test = branch.test
            self.require(
                len(test.ops) == 1
                and isinstance(test.ops[0], ast.Is)
                and isinstance(test.comparators[0], ast.Constant)
                and test.comparators[0].value is None
                and ast.dump(test.left) == ast.dump(term),
                "field_guard",
            )
        load = one(
            z for z in getter.stmts if isinstance(z, ir.IRLoadAttr) and _span(z) == _span(term)
        )
        ret = one(z for z in getter.stmts if isinstance(z, ir.IRReturnStmt))
        self.require(
            load
            and load.base_var == me
            and load.attr_name == field
            and ret
            and ret.value_var == load.target,
            "field_link",
        )
        cls = self.owner(getter)
        init = self.method(cls, "__init__")
        self.require(
            init and not self.written(init, first_param(init)) and not self.changed(cls, field),
            "owner_init",
        )
        store = one(s for u, s in self.selfstores.get((self.owner(init), field), ()) if u is init)
        self.require(store and init.qualname in self.lens.defs, "field_origin")
        direct = one(
            n
            for n in self.lens.defs[init.qualname].node.body
            if isinstance(n, ast.Assign)
            and len(n.targets) == 1
            and isinstance(n.targets[0], ast.Attribute)
            and _span(n.targets[0]) == _span(store)
        )
        self.require(
            direct
            and isinstance(direct.value, ast.Call)
            and named(direct.targets[0].value, first_param(init))
            and direct.targets[0].attr == field,
            "field_declaration",
        )
        call = self.defined(init, store.value_var)
        self.require(normal(call) and call.stmt_id < store.stmt_id, "initializer_shape")
        symbol = self.direct.get(call.stmt_id)
        self.require(symbol and symbol.kind == "class", "field_class")
        ctor, chain = self.initializer(symbol.data)
        frame = self.template(init, owner=cls, initial=True)
        plan = self.complete(
            ctor,
            self.arguments(frame, call),
            chain.join(frame.p, symbol.p),
            call,
            "constructor-bind",
            base.Value("self", symbol.data),
            frame,
        )
        q = (
            plan.p.at(store, "field-write", field, "mutable-field")
            .at(load, "field-read", field)
            .at(ret, "stored-instance", symbol.data)
        )
        return symbol.data, p.join(q)

    def env(self, site):
        u, op = self.w.layout[site]
        symbol = self.direct.get(site)
        self.require(
            normal(op)
            and symbol
            and symbol.kind == "import"
            and symbol.data in {"os.environ.get", "os.getenv"}
            and len(op.pos_args) == 1
            and not op.kw_args,
            "environment_reader",
        )
        name = self.defined(u, op.pos_args[0][0])
        key = base.literal_text(name)
        self.require(key and key.isidentifier() and len(key) <= 128, "environment_key")
        # A same-module replacement invalidates the environment operand.
        mod = u.module_qualname
        if mod not in self.blocked:
            altered = False
            for unit in self.known.values():
                if unit.module_qualname != mod:
                    continue
                for st in unit.stmts:
                    if isinstance(st, (ir.IRStoreAttr, ir.IRStoreSubscr)):
                        source = self.lexical(unit, st.base_var, st.stmt_id)
                        if (
                            source
                            and source.kind == "import"
                            and source.data in ("os", "os.environ")
                        ):
                            altered = True
                    elif isinstance(st, ir.IRCallStmt):
                        source = self.direct.get(st.stmt_id)
                        if (
                            source
                            and source.kind == "import"
                            and source.data
                            in ("os.putenv", "os.unsetenv", "os.environ.update", "os.environ.clear")
                        ):
                            altered = True
            self.blocked[mod] = altered
        self.require(not self.blocked[mod], "changed_environment")
        return symbol.p.at(name, "environment-key", key).at(
            op, "environment-read", symbol.data, "environment"
        )

    def selector(self, x):
        p = x.p
        actual = single_step(p, "external-access")
        if actual and not present(
            p, "external-field", "descriptor-value", "formal", "conditional-fallback"
        ):
            return self.env(actual.site)
        read = single_step(p, "descriptor-value")
        value = single_step(p, "external-field")
        self.require(
            read and value and not present(p, "formal", "external-access"), "unsupported_selector"
        )
        caller, a = self.w.layout[read.site]
        host, b = self.w.layout[value.site]
        self.require(
            caller is host
            and isinstance(a, ir.IRLoadAttr)
            and isinstance(b, ir.IRLoadAttr)
            and a.target == b.base_var
            and self.defined(host, b.base_var) is a
            and b.attr_name == value.symbol,
            "config_access",
        )
        cls, constructed = self.initial_object(read)
        getter, node, q = self.getter(cls, value.symbol)
        lines = body(node)
        self.require(len(lines) == 1 and isinstance(lines[0], ast.Return), "selector_return")
        term = lines[0].value
        if isinstance(term, ast.BoolOp) and isinstance(term.op, ast.Or):
            term = term.values[0]
        self.require(isinstance(term, ast.Call), "selector_term")
        src = one(
            t for t in getter.stmts if isinstance(t, ir.IRCallStmt) and _span(t) == _span(term)
        )
        ret = one(t for t in getter.stmts if isinstance(t, ir.IRReturnStmt))
        self.require(src and ret and ret.value_var == src.target, "selector_receipt")
        return q.join(constructed, self.env(src.stmt_id)).at(
            ret, "configured-property", getter.qualname
        )


class Overlays(Sources):
    """A registry copy must have an independently supported overlay shape."""

    def registered(self, f, source):
        self.require(normal(source), "overlay_call")
        h = self.direct.get(source.stmt_id)
        self.require(h and h.kind == "function", "overlay_entry")
        producer = self.native(h.data)
        self.require(
            producer
            and self.defs[producer.scope_id].is_generator
            and not self.defs[producer.scope_id].is_async,
            "overlay_generator",
        )
        frame = self.complete(producer, self.arguments(f, source), h.p, source, "overlay-bind")
        # Only a direct pair of the selected entry point's name and value.
        out = one(z for z in producer.stmts if isinstance(z, ir.IRYieldStmt))
        self.require(out and not out.is_yield_from, "overlay_yield")
        pair = self.defined(producer, out.yielded_var)
        self.require(
            isinstance(pair, ir.IRAllocObj)
            and pair.alloc_kind == "tuple"
            and len(pair.elem_vars) == 2,
            "overlay_pair",
        )
        key, value = [self.defined(producer, v) for v in pair.elem_vars]
        self.require(
            isinstance(key, ir.IRLoadAttr)
            and isinstance(value, ir.IRLoadAttr)
            and key.base_var == value.base_var
            and (key.attr_name, value.attr_name) == ("name", "value"),
            "overlay_values",
        )
        group = first_param(producer)
        node = self.lens.defs.get(h.data)
        self.require(node and group, "overlay_declaration")
        loop = one(
            n
            for n in ast.walk(node.node)
            if isinstance(n, ast.For)
            and named(n.target, key.base_var)
            and isinstance(n.iter, ast.Name)
            and len(n.body) == 1
            and isinstance(n.body[0], ast.Expr)
            and isinstance(n.body[0].value, ast.Yield)
            and _span(n.body[0].value) == _span(out)
        )
        lines = body(node.node)
        self.require(loop and len(lines) == 2 and lines[-1] is loop, "overlay_iteration")
        branch = lines[0]
        if isinstance(branch, ast.If):
            test = branch.test
            self.require(
                isinstance(test, ast.Compare)
                and isinstance(test.left, ast.Attribute)
                and test.left.attr == "version_info"
                and isinstance(test.left.value, ast.Name)
                and len(test.ops) == 1
                and isinstance(test.ops[0], (ast.GtE, ast.Gt))
                and isinstance(test.comparators[0], ast.Tuple)
                and len(branch.body) == 1,
                "metadata_branch",
            )
            system = self.lexical(producer, test.left.value.id)
            self.require(
                system and system.kind == "import" and system.data == "sys", "metadata_source"
            )
            branch = branch.body[0]
        self.require(
            isinstance(branch, ast.Assign)
            and len(branch.targets) == 1
            and named(branch.targets[0], loop.iter.id)
            and isinstance(branch.value, ast.Call),
            "metadata_placement",
        )
        # We witness the direct grouped entry-point branch. No membership of a
        # particular extension is asserted. Its absence at this key is a gap.
        data = loop.iter.id
        start = one(
            s
            for s in producer.stmts
            if isinstance(s, ir.IRCallStmt)
            and s.target == data
            and not s.pos_args
            and s.kw_args == (("group", group),)
            and s.func_var.isidentifier()
        )
        self.require(
            start
            and _span(start) == _span(branch.value)
            and self.origin(producer, start.func_var) is self.mods[producer.module_qualname],
            "overlay_source",
        )
        imports = self.writes.get(
            (self.mods[producer.module_qualname].scope_id, start.func_var), ()
        )
        self.require(
            imports
            and all(
                isinstance(s, ir.IRImportStmt)
                and not s.relative_level
                and s.module_qualname in METADATA
                and s.imported_symbol == "entry_points"
                for s in imports
            ),
            "overlay_import",
        )
        p = frame.p
        for imp in imports:
            p = p.at(imp, "metadata-import", imp.module_qualname)
        return p.at(start, "metadata-select", group, "metadata-choice").at(
            out, "metadata-pair", h.data, "external-registry"
        )

    def provider(self, edge):
        getter, node, p = self.property_at(edge)
        owner = self.owner(getter)
        ret = one(z for z in getter.stmts if isinstance(z, ir.IRReturnStmt))
        self.require(
            ret and len(body(node)) == 1 and isinstance(body(node)[0], ast.Return),
            "provider_result",
        )
        construct = self.defined(getter, ret.value_var)
        self.require(normal(construct), "provider_construction")
        factory = self.defined(getter, construct.func_var)
        self.require(normal(factory), "provider_helper")
        link = self.direct.get(factory.stmt_id)
        self.require(link and link.kind == "function", "provider_symbol")
        host = self.template(getter, owner=owner)
        helper = self.invoke(host, factory, link)
        output = one(self.returns.get(helper.u.scope_id, ()))
        self.require(output, "provider_output")
        load = self.defined(helper.u, output.value_var)
        pivot = load and self.by_site.get(load.stmt_id)
        self.require(pivot, "provider_loader")
        choices = [
            m
            for m in base.Load.dispatch(self, helper, pivot)
            if m.kind == "symbol" and not BLOCKED.intersection(m.p.gaps) and present(m.p, "literal")
        ]
        selected = one(choices)
        self.require(selected and self.native(selected.q), "provider_choice")
        init, ctor = self.initializer(selected.q)
        steps = selected.p.join(ctor).at(output, "selected-return", helper.u.qualname)
        plan = self.complete(
            init,
            self.arguments(host, construct),
            steps,
            construct,
            "constructor-bind",
            base.Value("self", selected.q),
            host,
        )
        return selected.q, p.join(plan.p).at(ret, "configured-provider", selected.q)

    def expansion(self, f, load):
        self.require(isinstance(load, ir.IRLoadAttr), "overlay_mapping")
        vals = self.read(f, load.base_var, load.stmt_id, self.limits.depth)
        obj = one(
            v
            for v in vals
            if v.kind == "selector"
            and single_step(v.p, "descriptor-value")
            and not present(v.p, "external-field", "formal", "external-access")
        )
        self.require(
            obj and all(base.test_bool(test, name, True) is need for test, name, need in obj.data),
            "overlay_receiver",
        )
        cls, p = self.provider(single_step(obj.p, "descriptor-value"))
        label = load.attr_name
        owner = next(
            (self.classes[q] for q in self.w.order(cls) if label in self.w.index.writes.get(q, ())),
            None,
        )
        self.require(owner and not self.changed(cls, label), "overlay_field")
        table = self.defined(owner, label)
        self.require(
            isinstance(table, ir.IRAllocObj)
            and table.alloc_kind == "dict"
            and len(table.key_vars) == len(table.elem_vars)
            and not table.key_vars,
            "overlay_default",
        )
        if any(
            base.key(fn.qualname) == "__init__"
            for c in self.w.order(cls)
            for fn, _ in self.selfstores.get((c, label), ())
        ):
            self.reject("overlay_replaced")
        self.no_known_mutation(owner, label)
        return (
            p.join(obj.p)
            .at(table, "overlay-class-default", owner.qualname + "." + label, "overlay-default")
            .at(load, "overlay-field", label)
        )

    def conditional_table(self, f, table):
        p = base.Proof()
        for s in table.p.path:
            if s.operation not in ("registry-copy", "registry-update"):
                continue
            owner, op = self.w.layout[s.site]
            self.require(owner is f.u and isinstance(op, ir.IRCallStmt), "table_origin")
            if s.operation == "registry-copy":
                self.require(len(op.kw_args) <= 1, "overlay_count")
                for name, raw in op.kw_args:
                    self.require(name is None, "overlay_named")
                    p = p.join(self.expansion(f, self.defined(owner, raw)))
            else:
                self.require(
                    normal(op) and len(op.pos_args) == 1 and not op.kw_args, "registry_update"
                )
                src = self.defined(owner, op.pos_args[0][0])
                p = p.join(self.registered(f, src), gaps=("registry-key-preserved",))
        return p


class Scanner(Overlays):
    """Return candidate H call receipts, using the ordinary loader transport."""

    def dispatch(self, f, pivot):
        op = pivot.op
        name, aliases, importer = self.protocol(op, base.BY_NAME)
        p = f.p.join(pivot.handler.p).at(op, "loader", base.BY_NAME, "external-loader")
        if importer:
            p = self.importer(f, op, importer, p)
        for x in self.read(f, name, op.stmt_id, self.limits.depth):
            if x.kind == "class" and present(x.p, "class-default"):
                yield from self.pass_class(f, op, p, x, aliases)
            elif x.kind == "selector" and aliases:
                yield from self.choose(f, op, p, x, aliases)

    def pass_class(self, f, op, p, x, aliases):
        cls = self.native(x.data)
        self.require(
            cls and cls.kind is ir.ScopeKind.CLASS and present(x.p, "declaration"), "class_slot"
        )
        for step in x.p.path:
            if step.operation in ("class-default", "field-read"):
                name, _, label = step.symbol.rpartition(".")
                self.require(name in self.classes and not self.changed(name, label), "changed_slot")
        if aliases:
            alloc = self.defined(f.u, aliases)
            if isinstance(alloc, ir.IRCallStmt):
                fn = self.direct.get(alloc.stmt_id)
                self.require(
                    normal(alloc)
                    and fn
                    and fn.kind == "builtin"
                    and fn.data == "dict"
                    and len(alloc.pos_args) == 1
                    and not alloc.kw_args,
                    "slot_registry",
                )
                src = self.defined(f.u, alloc.pos_args[0][0])
                p = p.join(self.registered(f, src)).at(alloc, "registry-copy", "dict")
            else:
                table = one(
                    t
                    for t in self.read(f, aliases, op.stmt_id, self.limits.depth)
                    if t.kind == "table"
                )
                self.require(table, "slot_registry")
                p = p.join(table.p, self.conditional_table(f, table))
        p = p.join(x.p).at(op, "class-pass", cls.qualname, "nonstring-identity")
        yield base.Marker(cls.qualname, p)

    def choose(self, f, op, p, x, aliases):
        try:
            origin = self.selector(x)
        except base.Refusal:
            return
        for table in self.read(f, aliases, op.stmt_id, self.limits.depth):
            if table.kind != "table":
                continue
            overlay = self.conditional_table(f, table)
            for label in table.data:
                if not label.isidentifier() or len(label) > 96:
                    continue
                if not all(base.test_bool(expr, var, label) is need for expr, var, need in x.data):
                    self.stats["guard_refused"] += 1
                    continue
                q = x.p.join(origin, overlay).at(
                    op, "conditional-alias", label, "external-key-condition"
                )
                test = base.Value("literal", label, q)
                for v in self.select(table, test, op, self.limits.depth):
                    if v.kind != "literal" or not present(v.p, "entry-key"):
                        continue
                    yield from self.root(f, op, base.BY_NAME, v, p)

    def record(self, f, op, target, p):
        self.require(normal(op) and not BLOCKED.intersection(p.gaps), "configured_shape")
        self.require(all(self.legal(z) for z in p.path), "configured_origin")
        selected = one(
            s for s in reversed(p.path) if s.operation == "bind" and s.site == op.stmt_id
        )
        self.require(selected and selected.symbol == target.qualname, "configured_target")
        for step in p.path:
            if step.operation == "constructor":
                self.require(
                    not self.changed(step.symbol, "__init__")
                    and not self.changed(step.symbol, "__new__"),
                    "changed_target",
                )
        self.require(
            not present(p, "forward-keywords", "forward-positional"), "configured_expansion"
        )
        slot = present(p, "class-pass")
        root = "class-default" if slot else "entry-key"
        support = tuple(s.site for s in p.path if s.operation == root)
        self.require(
            support and (slot or (present(p, "environment-key") and present(p, "resolve-string"))),
            "configured_source",
        )
        steps = self.summary(p.path)
        row = Candidate(
            f.u.qualname,
            target.qualname,
            _span(op),
            op.stmt_id,
            "configured.class" if slot else "configured.alias",
            "structural",
            steps,
            p.gaps,
        )
        self.full[row] = p.path
        self.support[row] = support

    def _property_boundary(self, step):
        if step.site not in self.w.layout:
            return False
        u, _ = self.w.layout[step.site]
        m = self.w.member(self.owner(u), base.key(u.qualname))
        return (
            m
            and m.scope is u
            and m.binding == "property"
            and u.module_qualname not in self.w.tainted
        )

    def summary(self, path):
        if len(path) <= self.limits.path:
            return path
        kept = {
            "entry-key",
            "environment-key",
            "environment-read",
            "conditional-alias",
            "class-pass",
            "class-default",
            "configured-property",
            "property-getter",
            "stored-instance",
            "configured-provider",
            "overlay-class-default",
            "overlay-field",
            "metadata-select",
            "metadata-pair",
            "registry-update",
            "registry-copy",
            "select-key",
            "constructor-bind",
            "helper-bind",
            "overlay-bind",
            "resolve-string",
            "selected-return",
            "selected-result",
            "pack-selection",
            "unpack-selection",
            "unpack-tuple",
            "initializer",
            "bind",
        }
        steps = tuple(x for x in path if x.operation in kept)
        self.require(steps and len(steps) + 1 <= self.limits.path, "path_limit")
        return (
            *steps[:-1],
            Step("full-path", path[0].site, base.checksum(self.w, path)),
            steps[-1],
        )

    def request_packets(self, *args):
        # Unknown or invented starred arguments cannot support this family.
        self.stats["configured_shape"] += 1
