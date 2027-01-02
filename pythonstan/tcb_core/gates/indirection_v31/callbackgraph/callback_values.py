"""Resolve only the selected callback role, under the current lexical activation."""

from __future__ import annotations

import ast
from types import MappingProxyType

from pythonstan.tcb_core.gates.indirection_v31.callbackgraph.callback_index import (
    MAX_ACTIVE,
    MAX_SOURCES,
    Application,
    Code,
    Creation,
    Failure,
    Shape,
    SourceCall,
    Token,
    _span,
    first,
    ir,
    literal,
    need,
    possible,
    qlast,
    terminal,
    unique,
)
from pythonstan.tcb_core.gates.indirection_v31.callbackgraph.callback_packets import (
    Operands,
    Packets,
)

STDLIB = frozenset({"functools", "typing", "weakref", "collections"})
IDENTITY = MappingProxyType({"typing.cast": 1, "functools.update_wrapper": 0})


class Values(Packets):
    def __init__(self, w):
        super().__init__(w)
        self._resolved = {}
        self._sources = {}
        self._objects = {}
        self._applied = {}
        self._entries = {}

    def force(self, v):
        if v.kind != "place":
            return v
        p = v.data
        return self.read(p.host, v.name, p.before).via(v)

    def archived_decorator(self, env, raw, before):
        # Class bodies execute before the following module-level deletion.
        # Only an actual signed application captures the earlier definition.
        u = env.unit
        if u.kind is not ir.ScopeKind.CLASS or before is None or raw not in u.global_vars:
            return None
        parent = self.owner(u)
        if not parent or parent.kind is not ir.ScopeKind.MODULE:
            return None
        rows = self.writes.get((parent.scope_id, raw), ())
        if len(rows) != 2 or not isinstance(rows[0], ir.IRFuncDef) or rows[0].decorator_vars:
            return None
        definition, later = rows
        if (
            not terminal(later)
            or later.func_var != "$opaque_Delete"
            or later.pos_args
            or later.kw_args
        ):
            return None
        klass = self.declaration.get(u.qualname)
        if (
            not klass
            or not self.pos[definition.stmt_id] < self.pos[klass.stmt_id] < self.pos[later.stmt_id]
        ):
            return None
        _, op = self.w.layout[before]
        if not isinstance(op, ir.IRFuncDef) or raw not in op.decorator_vars:
            return None
        tree = self.lens.modules.get(parent.qualname)
        if not tree or parent.qualname in self.star:
            return None
        if not any(
            isinstance(n, ast.Delete)
            and len(n.targets) == 1
            and isinstance(n.targets[0], ast.Name)
            and n.targets[0].id == raw
            and (_span(n) == _span(later) or _span(n.targets[0]) == _span(later))
            for n in tree.body
        ):
            return None
        if not any(
            isinstance(n, ast.FunctionDef) and _span(n) == _span(definition) for n in tree.body
        ):
            return None
        return (
            self.declared(self.source_ref(parent), definition)
            .hop("capture-in-class", klass.stmt_id, u.qualname)
            .hop("delete-after-application", later.stmt_id, raw)
        )

    def read(self, env, raw, before):
        need(raw, "no_operand")
        previous = self.archived_decorator(env, raw, before)
        if previous:
            return previous
        env, before = self.lexical(env, raw, before)
        key = env, raw, before
        if key in self._resolved:
            return self._resolved[key]
        need(
            len(self._active_relations) < MAX_ACTIVE and key not in self._active_relations,
            "place_cycle",
        )
        self._active_relations.add(key)
        try:
            value = self._read(env, raw, before)
            need(value is not None, "empty_operand")
        finally:
            self._active_relations.remove(key)
        if len(self._resolved) < 32000:
            self._resolved[key] = value
        return value

    def _read(self, env, raw, before):
        u = env.unit
        if raw in self.params.get(u.scope_id, ()):
            if env.frame:
                return self.force(self.formal(env, raw, before))
            if raw == first(u) and not self.written(u, raw):
                return self.lexical_receiver(env)
            raise Failure("ungrounded_formal")
        rows = self.writes.get((u.scope_id, raw), ())
        if (
            len(rows) == 2
            and isinstance(rows[0], ir.IRClassDef)
            and (before is None or self.pos[rows[-1].stmt_id] < self.pos[before])
        ):
            cls = self.ordered_class(u, rows[0])
            if cls:
                return cls
        if len(rows) > 1 and isinstance(rows[0], ir.IRFuncDef):
            return self.decorated(env, rows[0], before)
        op = self.rooted(u, raw, before)
        if isinstance(op, ir.IRAssignConst):
            return literal(op.lit_val).hop("literal", op.stmt_id, type(op.lit_val).__name__)
        if isinstance(op, ir.IRCopyVar):
            if op.may_read_unbound:
                need(
                    op.source in self.params[u.scope_id]
                    and not self.written(u, op.source, op.stmt_id),
                    "uncertain_copy",
                )
            value = self.read(env, op.source, op.stmt_id)
            return value.hop("copy", op.stmt_id, op.target)
        if isinstance(op, ir.IRClassDef):
            c = self.w.units.get(op.child_scope_id)
            need(c and c.qualname in self.classes and not op.decorator_vars, "unknown_class")
            return Token("class", c.qualname).hop("declaration", op.stmt_id, c.qualname)
        if isinstance(op, ir.IRFuncDef):
            if op.decorator_vars:
                return self.decorated(env, op, before)
            return self.declared(env, op)
        if isinstance(op, ir.IRImportStmt):
            return self.import_value(env, op)
        if isinstance(op, ir.IRLoadAttr):
            base = self.read(env, op.base_var, op.stmt_id)
            return self.attribute(base, op, u)
        if isinstance(op, ir.IRLoadSubscr):
            return self.indexed(env, op)
        if (
            isinstance(op, ir.IRAllocObj)
            and op.alloc_kind in ("dict", "tuple", "list")
            and before is not None
        ):
            return Operands(self, env).value(raw, before, True)
        if terminal(op):
            need(self.call(u, op) and op.stmt_id not in self.app_sites, "generated_call")
            access = self.defined(u, op.func_var)
            if (
                isinstance(access, ir.IRLoadAttr)
                and access.attr_name in ("get", "pop")
                and access.base_var in self.params[u.scope_id]
            ):
                return self.mapping_item(env, op, access)
            fn = self.read(env, op.func_var, op.stmt_id)
            return self.call_value(env, fn, op)
        raise Failure("noncallable_origin")

    def import_value(self, env, op):
        u = env.unit
        base = self.relative(u, op)
        key = op.imported_symbol
        need(base and key != "*", "unknown_import")
        if not key and op.target_var == base.partition(".")[0]:
            base = op.target_var
        mod = self.module(base)
        if mod:
            value = self.module_value(mod, key) if key else Token("module", mod.qualname)
        elif key and self.module(base + "." + key):
            value = Token("module", self.module(base + "." + key).qualname)
        else:
            need(
                base in STDLIB and not op.relative_level and not self.module_names.get(base),
                "external_symbol",
            )
            value = Token("stdlib", base + ("." + key if key else "")).uncertain("stdlib-identity")
        return value.hop("import", op.stmt_id, base + ("." + key if key else ""))

    def module_value(self, mod, key):
        need(mod and self.known.get(mod.qualname) is mod, "unknown_module")
        if self.writes.get((mod.scope_id, key)):
            return self.read(self.source_ref(mod), key, None)
        need(mod.qualname not in self.star, "wildcard_projection")
        child = self.module(mod.qualname + "." + key)
        need(child, "missing_export")
        return Token("module", child.qualname)

    def declared(self, env, op):
        child = self.w.units.get(op.child_scope_id)
        need(
            child
            and child.parent_scope_id == env.unit.scope_id
            and self.body(child.qualname) is child,
            "foreign_declaration",
        )
        return Token("function", child.qualname, data=Code(env)).hop(
            "definition", op.stmt_id, child.qualname
        )

    def lexical_receiver(self, env):
        if env.hint:
            return env.hint
        u = env.unit
        c = self.owner(u)
        need(c and c.kind is ir.ScopeKind.CLASS and c.qualname in self.classes, "not_method")
        decl = self.declaration[u.qualname]
        if decl.is_generator and not decl.is_async:
            # The generator is the active host, never an assumed returned value.
            need(
                not decl.decorator_vars and self.defined(c, decl.target_var) is decl,
                "generator_descriptor",
            )
            match = self.w.index.direct(c.qualname, decl.target_var)
            need(match and match.binding == "method" and match.target is u, "generator_owner")
            return (
                Token("instance", c.qualname)
                .via(self.order(c.qualname).proof)
                .hop(
                    "generator-entry",
                    decl.stmt_id,
                    u.qualname,
                    "receiver-entry",
                    "generator-resumed",
                )
            )
        binding = self.member(c.qualname, qlast(u.qualname))
        need(
            binding and binding.fn is u and binding.binding in ("method", "classmethod"),
            "unverified_receiver",
        )
        kind = "class" if binding.binding == "classmethod" else "instance"
        return (
            Token(kind, c.qualname)
            .via(binding.proof)
            .hop("method-entry", self.declaration[u.qualname].stmt_id, c.qualname, "receiver-entry")
        )

    def method(self, base, item, site):
        need(
            item and item.binding in ("method", "classmethod", "staticmethod"),
            "unsupported_binding",
        )
        if item.binding in ("classmethod", "staticmethod"):
            owner = self.classes[item.owner]
            definition = self.declaration[item.fn.qualname]
            need(
                definition.decorator_vars == (item.binding,) and self.builtin(owner, item.binding),
                "shadowed_method_decorator",
            )
            need(len(self.decorations(owner, definition)) == 1, "method_decorator_application")
        receiver = None
        if item.binding == "classmethod":
            receiver = Token("class", base.name).via(base)
        if item.binding == "method" and base.kind == "instance":
            receiver = base
        code = Code(self.source_ref(self.classes[item.owner]), receiver)
        target = item.fn.qualname
        return (
            Token("function", target, data=code)
            .via(base, item.proof)
            .hop("member-read", site, target, "member-interference")
        )

    def wrapper_member(self, base, op, order):
        for cls in order.names:
            if op.attr_name not in self.w.index.writes.get(cls, ()):
                continue
            unit = self.classes.get(cls)
            if not unit:
                return None
            known = self.w.index.direct(cls, op.attr_name)
            if known and known.binding != "unknown":
                return None
            rows = self.writes.get((unit.scope_id, op.attr_name), ())
            if (
                len(rows) != 2
                or not isinstance(rows[0], ir.IRFuncDef)
                or not rows[0].decorator_vars
            ):
                return None
            item = self.decorated(self.source_ref(unit), rows[0], None)
            need(
                item.kind == "function"
                and item.data.lexical
                and item.data.lexical.frame
                and not item.data.prefix,
                "unsupported_wrapper",
            )
            if base.kind == "instance":
                need(item.data.receiver is None, "already_bound_wrapper")
                item = item._replace(data=item.data._replace(receiver=base))
            return item.via(base, order.proof).hop(
                "wrapper-member", op.stmt_id, item.name, "member-interference"
            )

    def field_stores(self, name, key):
        return tuple(x for c in self.order(name).names for x in self.selfstores.get((c, key), ()))

    def attribute(self, base, op, u):
        key = op.attr_name
        if base.kind in ("module", "class", "stdlib") or op.base_var != first(u):
            need(
                key not in self.rebound_attrs.get((u.module_qualname, op.base_var), ()),
                "attribute_reassignment",
            )
        if base.kind == "module":
            result = self.module_value(self.mods.get(base.name), key)
            return result.via(base).hop("qualified", op.stmt_id, base.name + "." + key)
        if base.kind == "stdlib":
            need(base.name in STDLIB, "external_member")
            name = base.name + "." + key
            return Token("stdlib", name).via(base).hop("stdlib-member", op.stmt_id, name)
        need(base.kind in ("instance", "class"), "unverified_owner")
        cls = base.name
        order = self.order(cls)
        if base.kind == "instance":
            need(
                not any("__getattribute__" in self.w.index.writes.get(c, ()) for c in order.names),
                "intercepted_member",
            )
            stores = self.field_stores(cls, key)
            if stores:
                return self.stored(base, stores, op)
        wrapped = self.wrapper_member(base, op, order)
        if wrapped:
            return wrapped
        item = self.member(cls, key)
        need(item, "member_not_found")
        return self.method(base, item, op.stmt_id)

    def stored(self, base, stores, op):
        need(isinstance(base.data, Creation) and base.data.ctor, "carrier_not_instantiated")
        ctor = base.data.ctor
        need(len(stores) == 1, "reassigned_field")
        u, write = stores[0]
        need(
            u is ctor.unit and first(u) == write.base_var and not self.written(u, write.base_var),
            "foreign_carrier",
        )
        order = self.order(base.name)
        for c in order.names:
            need("__setattr__" not in self.w.index.writes.get(c, ()), "custom_store")
            if op.attr_name in self.w.index.writes.get(c, ()):
                cls = self.classes.get(c)
                default = self.defined(cls, op.attr_name) if cls else None
                need(
                    isinstance(default, ir.IRAssignConst) and default.lit_val is None,
                    "competing_class_member",
                )
        need(op.attr_name == write.attr_name, "foreign_field")
        created = base.data
        if created.op.target:
            need(
                op.attr_name
                not in self.rebound_attrs.get(
                    (created.host.unit.module_qualname, created.op.target), ()
                ),
                "external_field_replacement",
            )
        callback = self.read(ctor, write.value_var, write.stmt_id)
        need(callback.kind == "function", "stored_nonfunction")
        return (
            callback.via(base, ctor.proof)
            .hop(
                "retain-field",
                write.stmt_id,
                write.attr_name,
                "field-retained",
                "member-interference",
            )
            .hop("read-field", op.stmt_id, write.attr_name)
        )

    def indexed(self, env, op):
        value = Operands(self, env).value(op.base_var, op.stmt_id, True)
        k = self.read(env, op.index_var, op.stmt_id)
        need(k.kind == "literal", "nonliteral_index")
        if value.kind == "tuple":
            need(type(k.data) is int and None not in value.data, "unknown_index")
            possible(-len(value.data) <= k.data < len(value.data), "absent_position")
            picked = value.data[k.data]
        else:
            need(value.kind == "mapping" and type(k.data) is str, "nonliteral_mapping")
            possible(value.data.state(k.data) is True, "absent_key")
            picked = dict(value.data.items)[k.data]
        return self.force(picked).via(value, k).hop("captured-item", op.stmt_id, repr(k.data))

    def mapping_item(self, env, op, access):
        need(
            len(op.pos_args) == 1 and not op.pos_args[0][1] and not op.kw_args, "mapping_extraction"
        )
        context = Operands(self, env)
        base = context.value(access.base_var, access.stmt_id, True)
        key, token = context.key(op.pos_args[0][0], op.stmt_id, 8)
        need(base.kind == "mapping" and not base.data.unknown, "unproved_mapping_access")
        possible(base.data.state(key) is True, "absent_callback_key")
        value = self.force(dict(base.data.items)[key])
        return (
            value.via(base, token)
            .hop("mapping-method", access.stmt_id, access.attr_name)
            .hop("take-key", op.stmt_id, key)
        )

    def create(self, env, cls, op, shape):
        need(cls.kind == "class" and not shape.open, "unproved_constructor")
        order = self.order(cls.name)
        need(
            not any("__new__" in self.w.index.writes.get(c, ()) for c in order.names),
            "custom_carrier",
        )
        init = self.member(cls.name, "__init__")
        obj = Token("instance", cls.name).via(cls, order.proof)
        entry = None
        if init:
            need(init.binding == "method", "invalid_initializer")
            method = self.method(obj, init, op.stmt_id)
            entry = self.enter(method, shape, op.stmt_id)
            obj = obj.via(entry.proof)
        else:
            possible(not shape.pos and not shape.kw.items, "default_ctor_arity")
            obj = obj.via(shape.proof).hop("object-creation", op.stmt_id, cls.name)
        return obj._replace(data=Creation(env, op, entry)).hop(
            "new-carrier", op.stmt_id, cls.name, "constructor-state"
        )

    def call_value(self, env, fn, op):
        self.check(env, op)
        shape = self.shape(env, op)
        need(not shape.open, "unresolved_factory_shape")
        if fn.kind == "class":
            return self.create(env, fn, op, shape)
        if fn.kind == "stdlib":
            if fn.name == "functools.partial":
                possible(shape.pos, "partial_arity")
                bound = self.force(shape.pos[0])
                need(bound.kind == "function" and not bound.data.prefix, "invalid_partial")
                prefix = Shape(shape.pos[1:], shape.kw, shape.proof)
                result = bound._replace(data=bound.data._replace(prefix=prefix))
                return result.via(fn, shape.proof).hop(
                    "partial", op.stmt_id, bound.name, "partial-state"
                )
            if fn.name == "functools.wraps":
                need(len(shape.pos) == 1 and not shape.kw.items, "wraps_arity")
                original = self.force(shape.pos[0])
                need(original.kind == "function", "wraps_unlinked")
                return (
                    Token("wraps", fn.name, data=original)
                    .via(fn, shape.proof, original)
                    .hop("metadata-wrapper", op.stmt_id, original.name)
                )
            if fn.name in IDENTITY:
                need(len(shape.pos) == 2 and not shape.kw.items, "identity_arity")
                result = self.force(shape.pos[IDENTITY[fn.name]])
                need(result.kind == "function", "identity_target")
                if fn.name == "functools.update_wrapper":
                    source = self.force(shape.pos[1])
                    need(source.kind == "function", "update_unlinked")
                    result = result.via(source)
                return result.via(fn, shape.proof).hop("identity", op.stmt_id, fn.name)
            raise Failure("unsupported_stdlib")
        need(fn.kind == "function", "factory_not_function")
        host = self.enter(fn, shape, op.stmt_id)
        return self.returned(host)

    def returned(self, host):
        decl = self.declaration[host.unit.qualname]
        need(not decl.is_async and not decl.is_generator, "deferred_factory")
        ret = unique(self.returns.get(host.unit.scope_id, ()))
        need(ret and ret.value_var, "ambiguous_factory_return")
        result = self.read(host, ret.value_var, ret.stmt_id)
        need(result.kind in ("function", "instance"), "factory_noncallable")
        return result.via(host.proof).hop("release", ret.stmt_id, result.name, "factory-return")

    def apply(self, env, decl, raw, op, remaining):
        fn = self.read(env, op.func_var, decl.stmt_id)
        if fn.kind == "wraps":
            return raw.via(fn).hop("wrapped-metadata", op.stmt_id, raw.name)
        need(fn.kind == "function", "unknown_decorator")
        entry = self.enter(
            fn, Shape((raw,), proof=raw.hop("decorator-operand", op.stmt_id, raw.name)), op.stmt_id
        )
        out = self.returned(entry)
        need(out.kind == "function", "unbound_decorator_result")
        out = out.hop("decorator-result", op.stmt_id, out.name)
        self.applications.append(Application(entry, fn, op, out, raw, remaining))
        return out

    def decorated(self, env, decl, before):
        key = env, decl.stmt_id
        u = env.unit
        apps = self.decorations(u, decl)
        need(
            apps and (before is None or self.pos[apps[-1].stmt_id] < self.pos[before]),
            "stale_decorator",
        )
        stores = self.writes.get((u.scope_id, decl.target_var), ())
        need(len(stores) == 2 and stores[0] is decl and stores[1] is apps[-1], "decorator_replaced")
        if key in self._applied:
            val = self._applied[key]
            need(val, "unresolved_decorator")
            return val
        self._applied[key] = None
        result = self.declared(env, decl)
        last = None
        for i, op in enumerate(apps):
            initial = len(self.applications)
            try:
                if i:
                    try:
                        self.read(env, op.func_var, decl.stmt_id)
                    except Failure as ex:
                        if last and ex.reason in (
                            "external_symbol",
                            "missing_export",
                            "external_member",
                            "unknown_module",
                        ):
                            self.deliveries.append((last, op))
                        raise
                result = self.apply(env, decl, result, op, len(apps) - 1 - i)
            except Failure:
                raise
            if len(self.applications) > initial and self.applications[-1].op is op:
                last = self.applications[-1]
        if last:
            self.deliveries.append((last, None))
        self._applied[key] = result
        return result

    def sources(self, u):
        if u.scope_id in self._sources:
            return self._sources[u.scope_id]
        rows = []
        for host, op in self.possible_calls(qlast(u.qualname)):
            if len(rows) >= MAX_SOURCES:
                self.stats["source_limit"] += 1
                break
            try:
                env = self.source_ref(host)
                fn = self.read(env, op.func_var, op.stmt_id)
                if fn.kind == "function" and fn.name == u.qualname:
                    rows.append(SourceCall(env, op, fn))
            except Failure as exc:
                self.block("source", exc)
        self._sources[u.scope_id] = tuple(rows)
        return tuple(rows)

    def objects(self, cls):
        if cls in self._objects:
            return self._objects[cls]
        instances = []
        for u, op in self.possible_calls(qlast(cls)):
            if len(instances) >= MAX_SOURCES:
                self.stats["source_limit"] += 1
                break
            try:
                env = self.source_ref(u)
                fn = self.read(env, op.func_var, op.stmt_id)
                if fn.kind == "class" and fn.name == cls:
                    instances.append(self.create(env, fn, op, self.shape(env, op)))
            except Failure as exc:
                self.block("creation", exc)
        self._objects[cls] = tuple(instances)
        return tuple(instances)

    def exposed(self, inst):
        creation = inst.data
        host = creation.host.unit
        raw = creation.op.target
        if not raw:
            return None
        if self.defined(host, raw) is not creation.op:
            return None
        if host.kind in (ir.ScopeKind.MODULE, ir.ScopeKind.CLASS) and not raw.startswith("$"):
            return inst.hop("export-carrier", creation.op.stmt_id, inst.name, "carrier-export")
        for use in self.uses.get((host.scope_id, raw), ()):
            if self.pos[use.stmt_id] <= self.pos[creation.op.stmt_id]:
                continue
            if isinstance(use, (ir.IRReturnStmt, ir.IRStoreAttr)) and use.value_var == raw:
                return inst.hop("release-carrier", use.stmt_id, inst.name, "carrier-export")
        return None
