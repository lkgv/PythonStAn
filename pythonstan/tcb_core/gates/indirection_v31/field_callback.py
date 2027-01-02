"""Signed candidates for callbacks stored by constructors and invoked by a field read."""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.indirection_v31 import deferred_binding as db
from pythonstan.tcb_core.gates.indirection_v31.field_descriptors import Descriptors
from pythonstan.tcb_core.gates.indirection_v31.field_sources import (
    first,
    name,
    one,
    step,
)
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, require
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments
from pythonstan.tcb_core.gates.witness_routes_v31 import identify, symbol


def plain(call):
    return call and isinstance(call, ir.IRCallStmt) and arguments(call) is not None


@dataclass(frozen=True)
class Claim:
    row: object
    target: object

    def export(self, w):
        d, path = identify(w, "carrier", self.row)
        return {
            "h": d.host,
            "t": d.target,
            "z": d.span,
            "f": self.row.family,
            "id": self.row.statement,
            "proof": d.proof,
            "uid": self.target.scope_id,
            "gaps": self.row.gaps,
            "steps": path,
        }


@dataclass(frozen=True)
class Use:
    unit: object
    call: object
    field: object
    via: tuple


@dataclass(frozen=True)
class Capture:
    owner: object
    init: object
    store: object
    attr: str
    formal: str
    key: str | None
    lookup: object | None


class Scanner(Descriptors):
    def __init__(self, w):
        super().__init__(w)
        self.stats = Counter()
        self.binder = db.Binder(self.stats)
        self.calls = defaultdict(list)
        self.uses = defaultdict(list)
        self.results = {}
        for u in w.units.values():
            if u.module_qualname in w.tainted:
                continue
            for st in u.stmts:
                if isinstance(st, ir.IRCallStmt) and st.stmt_id not in u.compiler_only_dispatch_ids:
                    if st.func_var.isidentifier():
                        self.calls[self._global(u, st.func_var)].append((u, st))
                    if u.kind is ir.ScopeKind.FUNCTION:
                        a = self._use(u, st)
                        if a:
                            self.uses[u.scope_id].append(a)

    def _method(self, cls, label):
        child = one(self.methods[cls.scope_id, label], "method")
        require(child.kind is ir.ScopeKind.FUNCTION and child.param_sig, "signature")
        return child

    def _use(self, u, st):
        load = self.w.single(u, st.func_var)
        via = ()
        if isinstance(load, ir.IRCallStmt) and plain(load):
            nested = self.w.single(u, load.func_var)
            if not isinstance(nested, ir.IRLoadAttr) or nested.attr_name != "__get__":
                return
            via = (
                step("descriptor", nested, nested.attr_name),
                step("descriptor-bind", load, nested.attr_name),
            )
            load = self.w.single(u, nested.base_var)
        if (
            isinstance(load, ir.IRLoadAttr)
            and load.base_var == first(u)
            and load.stmt_id < st.stmt_id
        ):
            return Use(u, st, load, via)

    def _shape(self, call, forward=None):
        if plain(call):
            pos, kw = arguments(call)
            return db.Shape(
                tuple(db.scalar(n) for n in pos),
                db.Keywords(tuple((k, db.scalar(n)) for k, n in kw)),
            )
        require(forward and forward.param_sig and isinstance(call, ir.IRCallStmt), "unpack")
        sig = forward.param_sig
        require(
            sig.vararg_name
            and sig.kwarg_name
            and call.pos_args == ((sig.vararg_name, True),)
            and call.kw_args == ((None, sig.kwarg_name),),
            "open-shape",
        )
        require(
            not self.w.binding.get((forward.scope_id, sig.vararg_name))
            and not self.w.binding.get((forward.scope_id, sig.kwarg_name)),
            "pack-write",
        )
        require(
            len(sig.posonly_params) + len(sig.pos_or_kw_params) == 1 and not sig.kwonly_params,
            "named-arguments",
        )
        node = self._node(forward, call, ast.Call)
        body = self._body(forward)
        require(
            len(body.body) == 1
            and isinstance(body.body[0], ast.Return)
            and body.body[0].value is node,
            "pack-escape",
        )
        return db.Shape((None,), db.Keywords(unknown=True))

    def _bind(self, fn, call, bound, forward=None):
        shape = self._shape(call, forward)
        self.stats["binds"] += 1
        target = db.Function(fn, db.scalar("bound") if bound else None)
        if shape.open:
            outer = db.Function(forward, db.scalar("receiver"))
            return self.binder.fit((outer, target), shape, call.stmt_id)[1]
        return self.binder.bind(target, shape, call.stmt_id)

    def _captures(self, owner, init):
        firstarg = first(init)
        sig = init.param_sig
        formal = {*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params} - {firstarg}
        for st in init.stmts:
            if isinstance(st, ir.IRStoreAttr) and st.base_var == firstarg:
                key, value = st.attr_name, st.value_var
            elif (
                plain(st)
                and len(st.pos_args) == 3
                and not st.kw_args
                and st.pos_args[0][0] == firstarg
            ):
                attr = self.w.single(init, st.func_var)
                label = self.w.single(init, st.pos_args[1][0])
                if (
                    not isinstance(attr, ir.IRLoadAttr)
                    or attr.attr_name != "__setattr__"
                    or attr.base_var != "object"
                ):
                    continue
                if not isinstance(label, ir.IRAssignConst) or type(label.lit_val) is not str:
                    continue
                key, value = label.lit_val, st.pos_args[2][0]
            else:
                continue
            if value in formal:
                yield Capture(owner, init, st, key, value, None, None)
            elif sig.kwarg_name:
                load = self.w.single(init, value)
                if isinstance(load, ir.IRLoadSubscr) and load.base_var == sig.kwarg_name:
                    slot = load.index_var
                elif plain(load) and load.pos_args and not load.kw_args:
                    method = self.w.single(init, load.func_var)
                    if (
                        not isinstance(method, ir.IRLoadAttr)
                        or method.attr_name != "get"
                        or method.base_var != sig.kwarg_name
                    ):
                        continue
                    slot = load.pos_args[0][0]
                else:
                    continue
                marker = self.w.single(init, slot)
                if isinstance(marker, ir.IRAssignConst) and type(marker.lit_val) is str:
                    yield Capture(owner, init, st, key, sig.kwarg_name, marker.lit_val, load)

    def _actual(self, frame, store):
        val = frame.get(store.formal)
        require(val, "form")
        if store.key is not None:
            require(val.kind == "mapping", "mapping")
            val = dict(val.data.items).get(store.key)
        require(val and val.kind == "value" and val.name != "default", "missing-arg")
        return val.name

    def _ordinary_member(self, fn):
        decl = self.decl[fn.scope_id]
        owner = self.w.units[fn.parent_scope_id]
        require(
            not decl.decorator_vars and self.w.single(owner, decl.target_var) is decl,
            "wrapped-member",
        )
        self._body(fn)
        require(not self.w.binding.get((fn.scope_id, first(fn))), "receiver-write")

    def _member(self, producer, raw, call):
        owner = self.w.units.get(producer.parent_scope_id)
        require(owner and owner.kind is ir.ScopeKind.CLASS and first(producer), "method-root")
        self._ordinary_member(producer)
        load = self.w.single(producer, raw)
        require(isinstance(load, ir.IRLoadAttr) and load.stmt_id < call.stmt_id, "member-operand")
        member = self._node(producer, load, ast.Attribute)
        expr = self._node(producer, call, ast.Call)
        require(
            name(expr.func, call.func_var)
            and member.attr == load.attr_name
            and (member in expr.args or any(x.value is member for x in expr.keywords)),
            "call-member",
        )
        trail = []
        if load.base_var != first(producer):
            bridge = self.w.single(producer, load.base_var)
            require(
                isinstance(bridge, ir.IRLoadAttr)
                and bridge.base_var == first(producer)
                and bridge.stmt_id < load.stmt_id,
                "member-root",
            )
            read = self._node(producer, bridge, ast.Attribute)
            require(
                member.value is read
                and name(read.value, first(producer))
                and read.attr == bridge.attr_name,
                "member-object",
            )
            make = self._method(owner, "__init__")
            self._ordinary_member(make)
            store = one(
                (
                    s
                    for s in make.stmts
                    if isinstance(s, ir.IRStoreAttr)
                    and s.base_var == first(make)
                    and s.attr_name == bridge.attr_name
                ),
                "member-store",
            )
            allocated = self.w.single(make, store.value_var)
            require(plain(allocated) and allocated.stmt_id < store.stmt_id, "member-created")
            attr = self._node(make, store, ast.Attribute)
            new = self._node(make, allocated, ast.Call)
            require(
                name(attr.value, first(make))
                and name(new.func, allocated.func_var)
                and any(
                    isinstance(a, ast.Assign) and a.targets == [attr] and a.value is new
                    for a in self._body(make).body
                ),
                "new-field",
            )
            self._competing(owner, store.attr_name, store)
            require(
                producer is not make or store.stmt_id < bridge.stmt_id, "uninitialized-receiver"
            )
            owner = self.w.classes.get(self._global(make, allocated.func_var))
            require(owner, "member-type")
            trail.extend(self._symbol(make, allocated, owner))
            init = self._method(owner, "__init__")
            self._ordinary_member(init)
            self._bind(init, allocated, True)
            trail.extend(
                (
                    step("allocate", allocated, owner.qualname),
                    step("receiver-write", store, store.attr_name),
                    step("receiver-read", bridge, bridge.attr_name),
                )
            )
        else:
            require(name(member.value, first(producer)), "receiver")
        fn = self._method(owner, load.attr_name)
        self._ordinary_member(fn)
        self._competing(owner, load.attr_name, None)
        return fn, (*trail, step("bound-member", load, fn.qualname))

    def _record(self, host, call, target, path, role, gaps):
        require(symbol(norm(host.qualname)) and symbol(norm(target.qualname)), "foreign-name")
        self._body(target)
        require(
            len(self.w.keys[host.qualname]) == 1 and host.qualname not in self.lens.ambiguous,
            "host",
        )
        unique = (
            len(self.w.keys[target.qualname]) == 1 and target.qualname not in self.lens.ambiguous
        )
        paired = role in {"descriptor", "setter"} and any(
            x.operation == "setter-member" for x in path
        )
        require(unique or (paired and len(self.w.keys[target.qualname]) == 2), "target")
        path = (*path, step("callback-declaration", self.decl[target.scope_id], target.qualname))
        path = (
            *path,
            step("source-sha256", call, self._address(path)),
            step("bind", call, target.qualname),
        )
        row = Candidate(
            host.qualname,
            target.qualname,
            _span(call),
            call.stmt_id,
            "carrier." + role,
            "conditional",
            path,
            gaps,
        )
        self.results.setdefault((call.stmt_id, target.scope_id), Claim(row, target))

    def _candidate(self, use, target, bound, path, role, *extra):
        host, call = use.unit, use.call
        self._field_use(use)
        native = self._bind(target, call, bound, host)
        self.stats["normal"] += 1
        gaps = ("caller-entry", "callback-instance", "storage-current", *extra)
        if native.open:
            gaps += ("existential-arguments", "open-positional", "open-keywords")
        path = (*path, step("callback-read", use.field, use.field.attr_name), *use.via)
        self._record(host, call, target, path, role, gaps)

    def _capture_path(self, u, call, store, use):
        path = self._symbol(u, call, store.owner)
        cls = self.decl[store.owner.scope_id]
        hooks = {"__new__", "__getattribute__"}
        if isinstance(store.store, ir.IRStoreAttr):
            hooks.add("__setattr__")
        require(
            cls.metaclass_var is None and store.owner.local_vars.isdisjoint(hooks), "custom-holder"
        )
        writes = self._writer(store)
        self._ordinary_member(store.init)
        frame = self._bind(store.init, call, True)
        if use.via:
            require(u.kind is ir.ScopeKind.CLASS, "descriptor-creation")
            writes = (*writes, self._wrap(store))
        else:
            require(
                not self.w.binding.get((store.init.scope_id, store.formal)), "overwritten-input"
            )
        return (
            frame,
            path,
            (
                step("construct", call, store.owner.qualname),
                *writes,
                step("store", store.store, store.attr),
            ),
        )

    def _flow(self, u, call, store, use):
        frame, supply, install = self._capture_path(u, call, store, use)
        actual = self._actual(frame, store)
        if use.via:
            fn = one(
                (
                    v
                    for v in self.methods[u.scope_id, actual]
                    if self.decl[v.scope_id].stmt_id < call.stmt_id
                ),
                "descriptor-fn",
            )
            origin = self._class_role(u, call, fn)
            role = "descriptor"
            if len(self.methods[u.scope_id, actual]) > 1:
                _, hook, retry, extra = self._setter_path(u, call, store.owner)
                rebind = self._bind(store.init, retry, True)
                carried = self.w.single(hook, self._actual(rebind, store))
                require(
                    isinstance(carried, ir.IRLoadAttr)
                    and carried.base_var == first(hook)
                    and carried.attr_name == store.attr
                    and carried.stmt_id < retry.stmt_id,
                    "getter-preserved",
                )
                install = (*install, *extra, step("carried", carried, store.attr))
        else:
            fn, origin = self._member(u, actual, call)
            role = "bound"
        self._candidate(use, fn, True, (*supply, *origin, *install), role, "lookup-state")

    def _setter(self, u, call, store, use):
        require(u.kind is ir.ScopeKind.CLASS and use.via and len(call.pos_args) == 1, "setter")
        _, supply, install = self._capture_path(u, call, store, use)
        fn, hook, retry, extra = self._setter_path(u, call, store.owner)
        frame = self._bind(store.init, retry, True)
        args = (*hook.param_sig.posonly_params, *hook.param_sig.pos_or_kw_params)
        require(
            len(args) == 2
            and self._actual(frame, store) == args[1]
            and not self.w.binding.get((hook.scope_id, args[1])),
            "setter-role",
        )
        self._candidate(
            use, fn, True, (*supply, install[0], *extra, *install[1:]), "setter", "descriptor-state"
        )

    def _dynamic(self, factory, build):
        require(plain(build) and len(build.pos_args) == 3 and not build.kw_args, "type-call")
        ns = self.w.single(factory, build.pos_args[2][0])
        require(isinstance(ns, ir.IRAllocObj) and ns.alloc_kind == "dict", "namespace")
        keys = {}
        require(len(ns.key_vars) == len(ns.elem_vars) == 2, "namespace-size")
        for label, raw in zip(ns.key_vars, ns.elem_vars, strict=True):
            key = self.w.single(factory, label)
            require(isinstance(key, ir.IRAssignConst) and type(key.lit_val) is str, "field")
            keys[key.lit_val] = raw
        require("__new__" in keys and "__get__" in keys, "members")
        ctor = self._method(factory, keys["__new__"])
        getter = self._method(factory, keys["__get__"])
        require(
            any(
                isinstance(z, ir.IRReturnStmt) and z.value_var == build.target
                for z in factory.stmts
            ),
            "type-result",
        )
        for use in self.uses.get(getter.scope_id, ()):
            if use.via:
                continue
            store = one(
                (
                    s
                    for s in ctor.stmts
                    if isinstance(s, ir.IRStoreAttr) and s.attr_name == use.field.attr_name
                ),
                "factory-store",
            )
            require(
                any(
                    isinstance(s, ir.IRReturnStmt) and s.value_var == store.base_var
                    for s in ctor.stmts
                ),
                "instance",
            )
            for u, call in self.calls.get(factory.qualname, ()):
                if u.kind is not ir.ScopeKind.CLASS:
                    continue
                self._attempt(self._decorate, u, call, factory, build, ctor, store, use)

    def _decorate(self, u, call, factory, build, ctor, store, use):
        basis = self._symbol(u, call, factory)
        shape = self._dynamic_basis(factory, build, ctor, use.unit, store, use, call, u)
        decl = one(
            (
                s
                for s in u.stmts
                if isinstance(s, ir.IRFuncDef) and s.decorator_vars == (call.target,)
            ),
            "factory-decorator",
        )
        issued = one(
            (
                s
                for s in u.stmts
                if plain(s)
                and s.func_var == call.target
                and s.target == decl.target_var
                and s.stmt_id > decl.stmt_id
            ),
            "factory-apply",
        )
        target = self.w.units[decl.child_scope_id]
        match = self._bind(ctor, issued, True)
        require(
            match.get(store.value_var) and match.get(store.value_var).name == decl.target_var,
            "new-argument",
        )
        dec = one(self._body(target).decorator_list, "factory-decoration")
        require(
            isinstance(dec, ast.Call)
            and name(dec.func, call.func_var)
            and _span(dec) == _span(issued) == _span(call)
            and issued.pos_args == ((decl.target_var, False),)
            and not issued.kw_args
            and call.stmt_id < decl.stmt_id < issued.stmt_id,
            "application",
        )
        require(
            {s.stmt_id for s in self.w.binding.get((u.scope_id, decl.target_var), ())}
            == {decl.stmt_id, issued.stmt_id},
            "decorator-shadow",
        )
        path = (*basis, *shape, step("decorated", decl, target.qualname))
        self._candidate(
            use,
            target,
            False,
            (
                *path,
                step("instantiate", issued, ctor.qualname),
                step("store", store, store.attr_name),
            ),
            "dynamic",
            "dynamic-class",
            "descriptor-state",
        )
        self._record(u, issued, ctor, path, "new", ("class-entry", "dynamic-class"))

    def _attempt(self, func, *args):
        try:
            func(*args)
        except Refused as err:
            self.stats["refused_" + str(err)] += 1
        except db.Failure as err:
            self.stats["refused_" + err.reason] += 1

    def _scan_stores(self):
        for owner in self.w.classes.values():
            init = self.methods.get((owner.scope_id, "__init__"), ())
            if len(init) != 1 or not init[0].param_sig:
                continue
            captures = list(self._captures(owner, init[0]))
            for m in owner.stmts:
                if not isinstance(m, ir.IRFuncDef):
                    continue
                for use in self.uses.get(m.child_scope_id, ()):
                    for store in captures:
                        if use.field.attr_name != store.attr:
                            continue
                        self.stats["chains"] += 1
                        for u, call in self.calls.get(owner.qualname, ()):
                            self.stats["considered"] += 1
                            self._attempt(self._flow, u, call, store, use)
                            if use.via:
                                self._attempt(self._setter, u, call, store, use)

    def scan(self):
        self._scan_stores()
        for mod in self.modules:
            for factory, call in self.calls.get(mod + ".type", ()):
                if factory.kind is ir.ScopeKind.FUNCTION:
                    self._attempt(self._dynamic, factory, call)
        return tuple(self.results[k] for k in sorted(self.results))
