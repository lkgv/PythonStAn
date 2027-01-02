"""Conditional initializer selection on a registered component host.

A member from a concrete installation transports its host into a factory.
One declared option or alias supplies an explicit possible input. A shared
keyword packet must reach setup, installation and step initialization.
The terminal packet comes from the actual factory call. No unknown
variadic defaults are consumed. This module cannot issue Exact evidence.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict

from pythonstan.tcb_core import ir_nodes as ir, ir_ops
from pythonstan.tcb_core.gates.indirection_v31 import (
    components_v31 as components,
    configured_v31 as prior,
    importstring_v31 as base,
)
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.indirection_v31.selected_sources import Selector
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import require
from pythonstan.tcb_core.gates.witness_table_v31 import var

CHANNEL = "selected"
BRIDGES = frozenset({"bind", "helper-bind", "component-entry", "source-bind"})

one, normal = prior.one, prior.normal
Proof, Value = base.Proof, base.Value


def raw(fn):
    return (*fn.param_sig.posonly_params, *fn.param_sig.pos_or_kw_params)


def returned(fn):
    return one(s for s in fn.stmts if isinstance(s, ir.IRReturnStmt))


def comprehension(w, owner, site):
    """Keep the implicit iteration and the generated function call distinct."""
    if (
        not isinstance(site, ir.IRCallStmt)
        or site.kw_args
        or len(site.pos_args) != 1
        or site.pos_args[0][1]
    ):
        return None
    declaration = w.single(owner, site.func_var)
    if (
        not isinstance(declaration, ir.IRFuncDef)
        or _span(declaration) != _span(site)
        or not declaration.target_var.startswith("$")
    ):
        return None
    child = w.units.get(declaration.child_scope_id)
    if not child or child.parent_scope_id != owner.scope_id or not child.param_sig:
        return None
    sig = child.param_sig
    if (
        len(raw(child)) != 1
        or sig.vararg_name
        or sig.kwarg_name
        or sig.kwonly_params
        or sig.default_init_vars
    ):
        return None
    name = raw(child)[0]
    argument = site.pos_args[0][0]
    if name == ".0":
        # An eager form creates the iterator and passes it to the child.
        init = w.single(owner, argument)
        if not initial(init):
            return None
        argument = init.operand_var
    elif name.startswith("$"):
        # A lowered helper accepts the iterable and creates its own iterator.
        init = one(s for s in child.stmts if initial(s) and s.operand_var == name)
        if not init or w.binding.get((child.scope_id, name)):
            return None
    else:
        return None
    if not matching_source(w, owner, site, argument):
        return None
    return child, init


def initial(op):
    return (
        isinstance(op, ir_ops.IRUnaryOp)
        and op.op is ir_ops.UnaryOpKind.ITER_INIT
        and not op.is_async_iteration
    )


def matching_source(w, owner, site, argument):
    body = w.lens.defs.get(owner.qualname)
    if not body:
        return False
    expr = one(
        n
        for n in ast.walk(body.node)
        if isinstance(n, (ast.ListComp, ast.SetComp)) and _span(n) == _span(site)
    )
    if not expr or len(expr.generators) != 1 or expr.generators[0].is_async:
        return False
    source = expr.generators[0].iter
    if not isinstance(source, ast.Name):
        return False
    if source.id == argument:
        return True
    alias = w.single(owner, argument)
    return isinstance(alias, ir.IRCopyVar) and alias.source == source.id


class Trial(components.Trial):
    """Capture the actual host role. Co-occurrence in a module is insufficient."""

    def __init__(self, *args):
        super().__init__(*args)
        self.frames = defaultdict(list)

    def iterable(self, f, v, site):
        # The compiler emits iter(source) followed by a call to a generated
        # function. Check both operations, each at its own source coordinate.
        if v.kind == "graph" and isinstance(site, ir.IRCallStmt):
            split = comprehension(self.w, f.unit, site)
            if not split:
                self.count["unlinked_iteration"] += 1
                return ()
            child, init = split
            value = components.V("iterator", init.target) if raw(child) == (".0",) else v
            packet = components.Arguments((value,), ())
            if not self.bind(child, packet, None, site, v.proof):
                return ()
            v = v.at(site, "comprehension-call", "iteration").at(init, "iterate-source", v.data.cls)
            site = init
        return super().iterable(f, v, site)

    def at_call(self, f, site, member, args, receiver, reason=None):
        child = super().at_call(f, site, member, args, receiver, reason)
        if child and receiver.kind == "item" and receiver.data.cls == self.root.cls:
            for name, v in child.env.items():
                if v.kind == "host" and v.data.cls == self.install.host:
                    self.frames[child.unit.scope_id, name].append(
                        base.Proof(child.proof.path, child.proof.gaps)
                    )
        return child


class Scanner(Selector, prior.Scanner):
    """Search a read-only source World. Passing focus only filters final rows."""

    def __init__(self, w):
        self.stats = Counter()
        self._rows = ()
        self.full = {}
        self.support = {}
        signatures = set()
        for u in w.units.values():
            sig = u.param_sig
            if not sig or not sig.vararg_name or not sig.kwarg_name:
                continue
            for op in u.stmts:
                if (
                    isinstance(op, ir.IRCallStmt)
                    and op.pos_args == ((sig.vararg_name, True),)
                    and op.kw_args == ((None, sig.kwarg_name),)
                ):
                    signatures.add((u.scope_id, op.func_var))
        if not signatures:
            return
        super().__init__(w)
        self.loaders = getattr(self, "pivots", [])
        self.pivots = [x for x in self.loaders if (x.u.scope_id, x.op.target) in signatures]
        self.by_cls = defaultdict(list)
        self.comp = None
        self.trials = {}
        self.sources = {}

    def available(self):
        if self.comp is not None:
            return
        self.comp = components.Scanner(self.w, components.DISCOVERY)
        for x in self.comp.index.roots():
            for install in self.comp.index.starts(x):
                if install.name:
                    self.by_cls[x.cls].append((x, install))

    def component_trial(self, root, install, packet):
        stamp = (root, install, packet)
        if stamp not in self.trials:
            self.require(len(self.trials) < self.limits.contexts, "trial_limit")
            trial = Trial(self.comp, root, install)
            self.trials[stamp] = {}
            try:
                rows = trial.launch(packet)
                self.stats["trials"] += 1
                if rows:
                    self.trials[stamp] = trial.frames
            except components.Stop:
                pass
            finally:
                self.stats["component_operations"] += trial.operations
        return self.trials[stamp]

    def active_role(self, root, install, packet, unit, field):
        frames = self.component_trial(root, install, packet)
        entries = frames.get((unit.scope_id, field), ())
        self.require(entries, "missing_host_pass")
        path = entries[0]
        self.require(
            any(
                s.operation == "keyword-witness" and s.symbol == "{" + ",".join(packet) + "}"
                for s in path.path
            ),
            "missing_keyword_witness",
        )
        self.require(
            all(
                s.symbol != "0"
                for s in path.path
                if s.operation in ("mapping-expansion", "tuple-expansion")
            ),
            "unsafe_empty",
        )
        return path

    def enablement(self, root, install, formal, unit, field):
        path = self.active_role(root, install, (formal,), unit, field)
        site = path.path[-1]
        self.require(site.operation == "bind" and site.symbol == unit.qualname, "role_receiver")
        parent, call = self.w.layout[site.site]
        expression = self.call(parent, call)
        self.require(expression, "role_call")
        tests = [
            n
            for n in ast.walk(self.lens.defs[parent.qualname].node)
            if isinstance(n, ast.If) and any(expression is k for b in n.body for k in ast.walk(b))
        ]
        for gate in tests:
            test = gate.test
            if not (
                isinstance(test, ast.Call)
                and isinstance(test.func, ast.Attribute)
                and prior.named(test.func.value, base.first(parent))
            ):
                continue
            fn = self.method(root.cls, test.func.attr)
            self.require(fn and not self.changed(root.cls, test.func.attr), "guard_member")
            probe = self.src(parent, test)
            self.require(
                len(probe.pos_args) == 1
                and not probe.kw_args
                and probe.pos_args == call.pos_args
                and not call.kw_args,
                "guard_argument",
            )
            support = self.complete(
                fn,
                base.Packet((Value("self", install.host),)),
                Proof(),
                probe,
                "source-bind",
                Value("self", root.cls),
            ).p
            ret = returned(fn)
            source = self.defined(fn, ret.value_var) if ret else None
            self.require(
                isinstance(source, ir.IRLoadAttr) and source.base_var == base.first(fn),
                "guard_return",
            )
            flag = source.attr_name
            support = support.at(source, "guard-field", flag, "enablement-condition")
            stores = [s for c in self.w.order(root.cls) for s in self.selfstores.get((c, flag), ())]
            self.require(not self.changed(root.cls, flag), "guard_changed")
            if not stores:
                value = next(
                    (
                        self.defined(self.classes[c], flag)
                        for c in self.w.order(root.cls)
                        if self.writes.get((self.classes[c].scope_id, flag))
                    ),
                    None,
                )
                self.require(
                    isinstance(value, ir.IRAssignConst) and value.lit_val is True, "guard_disabled"
                )
                return (), path.join(support.at(value, "enabled-default", flag))
            pair = one(stores)
            self.require(pair and pair[0] is self.method(root.cls, "__init__"), "guard_assignment")
            init, write = pair
            read = self.defined(init, write.value_var)
            self.require(
                isinstance(read, ir.IRLoadAttr)
                and len(raw(init)) >= 2
                and read.base_var == raw(init)[1]
                and not self.written(init, read.base_var, read.stmt_id),
                "guard_host",
            )
            linked = support.at(read, "enable-field", read.attr_name).at(write, "enabled-by", flag)
            key, activation = self.dependency(root, install, formal, read.attr_name)
            path = self.active_role(root, install, (formal, key), unit, field)
            return (key,), path.join(linked, activation)
        return (), path

    def dependency(self, root, install, formal, label):
        # Require the supplying component to be explicitly declared on the
        # consumer and registered in the same collection. The activation
        # packet must also bind when passed to the supplying component.
        owner = self.classes[root.cls]
        matches = []
        for st in owner.stmts:
            if (
                not isinstance(st, ir.IRAllocObj)
                or st.alloc_kind not in ("list", "tuple")
                or self.defined(owner, st.target) is not st
            ):
                continue
            for value in st.elem_vars:
                ref = self.lexical(owner, value, st.stmt_id)
                if not ref or ref.kind != "class":
                    continue
                same = one(
                    x
                    for x, origin in self.by_cls[ref.data]
                    if origin == install and x.owner == root.owner and x.field == root.field
                )
                initializer = self.method(ref.data, "__init__")
                if not same or not initializer or len(raw(initializer)) < 2:
                    continue
                receiver = raw(initializer)[1]
                write = one(
                    s
                    for s in initializer.stmts
                    if isinstance(s, ir.IRStoreAttr)
                    and s.base_var == receiver
                    and s.attr_name == label
                )
                if not write or write.value_var not in raw(initializer)[2:]:
                    continue
                key = write.value_var
                if key == formal or self.written(initializer, receiver, write.stmt_id):
                    continue
                # A conditional conversion must have an unmodified branch.
                if self.written(
                    initializer, key, write.stmt_id
                ) and not self.conditionally_untouched(initializer, key, write):
                    continue
                frames = self.component_trial(same, install, (formal, key))
                paths = frames.get((initializer.scope_id, receiver), ())
                if not paths:
                    continue
                p = paths[0]
                matches.append(
                    (
                        key,
                        p.join(ref.p)
                        .at(st, "declared-dependency", ref.data, "dependency-order")
                        .at(write, "enable-input", key, "truthy-input"),
                    )
                )
        result = one(matches)
        self.require(result, "guard_dependency")
        return result

    def conditionally_untouched(self, u, key, write):
        node = self.lens.defs[u.qualname].node
        writes = self.written(u, key, write.stmt_id)
        for branch in prior.body(node):
            if not isinstance(branch, ast.If) or branch.orelse:
                continue
            test = branch.test
            if not (
                isinstance(test, ast.Call)
                and prior.named(test.func, "isinstance")
                and len(test.args) == 2
                and prior.named(test.args[0], key)
                and prior.named(test.args[1], "str")
            ):
                continue
            if not all(self.comp.index.builtin(u, name) for name in ("str", "isinstance")):
                continue
            if all(branch.lineno <= _span(s)[0] <= branch.end_lineno for s in writes):
                return True
        return False

    def class_name(self, text):
        self.require(
            text and len(text) <= 300 and base.QUALIFIED.fullmatch(text), "foreign_reference"
        )
        module, _, name = text.replace(":", ".").rpartition(".")
        home = self.names.get(module)
        self.require(
            home and home.kind is ir.ScopeKind.MODULE and not name.startswith("_"), "unknown_module"
        )
        x = self.lexical(home, name)
        self.require(x and x.kind == "class" and self.native(x.data), "unknown_class")
        return x

    def projection(self, unit, read):
        writes = [
            s
            for s in unit.stmts
            if isinstance(s, ir.IRStoreAttr)
            and s.attr_name == read.attr_name
            and s.base_var == read.base_var
        ]
        if not writes:
            return read.attr_name, None, Proof()
        write = one(writes)
        self.require(write and self.pos[write.stmt_id] < self.pos[read.stmt_id], "multiple_local")
        nested = self.defined(unit, write.value_var)
        source = self.defined(unit, nested.base_var) if isinstance(nested, ir.IRLoadAttr) else None
        self.require(
            isinstance(source, ir.IRLoadAttr)
            and source.base_var == read.base_var
            and source.attr_name != read.attr_name
            and not self.written(unit, read.base_var, read.stmt_id),
            "context_transform",
        )
        return (
            source.attr_name,
            nested.attr_name,
            Proof()
            .at(source, "host-field", source.attr_name)
            .at(nested, "class-slot", nested.attr_name)
            .at(write, "slot-fallback", read.attr_name, "conditional-fallback"),
        )

    def derive(self, root, install, entry, read):
        unit = entry.u
        host = install.host
        field, slot, proof = self.projection(unit, read)
        stores = [z for c in self.w.order(host) for z in self.selfstores.get((c, field), ())]
        self.require(1 <= len(stores) <= 2, "host_writes")
        writer = one((u, s) for u, s in stores if u.qualname != install.entry)
        self.require(writer, "no_setter")
        setup, store = writer
        setter = self.defined(setup, store.value_var)
        self.require(
            normal(setter)
            and self.verified_call(setup, setter)
            and len(setter.pos_args) >= 2
            and not setter.kw_args,
            "setter",
        )
        lookup = self.defined(setup, setter.func_var)
        obj = self.defined(setup, lookup.base_var) if isinstance(lookup, ir.IRLoadAttr) else None
        self.require(
            isinstance(obj, ir.IRLoadAttr) and obj.base_var == base.first(setup), "setter_method"
        )
        key = base.literal_text(self.defined(setup, setter.pos_args[0][0]))
        formal = setter.pos_args[1][0]
        self.require(
            key and formal in raw(setup)[1:] and not self.written(setup, formal, setter.stmt_id),
            "not_keyed_formal",
        )
        proof = (
            proof.at(obj, "config-owner", obj.attr_name, "provider-identity")
            .at(lookup, "selector", lookup.attr_name, "selector-branch")
            .at(setter, "config-key", key)
            .at(store, "host-store", host + "." + field, "private-field-unchanged")
        )
        self.require(self.owner(setup) == host, "inherited_setter")
        origin = self.native(install.entry)
        self.require(origin and self.owner(origin) == host, "bad_install")
        self.require(not self.changed(host, field), "changed_host")
        extra, live = self.enablement(root, install, formal, unit, read.base_var)
        proof = (
            proof.join(live)
            .at(read, "typed-host", host, "host-preserved")
            .at(read, "field-input", read.attr_name)
        )
        if len(stores) == 2:
            other = one((u, s) for u, s in stores if u is origin)
            self.require(other, "bad_replacement")
            candidates = self.aliases(host, origin, other[1], field, slot, proof, install)
        elif not slot:
            candidates = self.references(key, proof)
        else:
            return
        for cls, source, text in candidates:
            order, bound, seed = self.program(host, setup, origin, formal, extra, text)
            selected = self.provider(host, obj.attr_name, lookup.attr_name, bound, setter, seed)
            yield cls, source.join(order, selected)

    def references(self, key, proof):
        for loc, text, p in self.declared(key):
            try:
                cls = self.class_name(text)
                yield (
                    cls,
                    proof.join(p, cls.p).at(
                        loc, "registered-class", text, "registered-value-supplied"
                    ),
                    text,
                )
            except base.Refusal:
                pass

    def program(self, host, setup, origin, key, extra, text):
        init, _ = self.initializer(host)
        self.require(
            not self.changed(host, "__init__") and not self.changed(host, "__new__"),
            "changed_constructor",
        )
        self.require(
            all(not self.changed(host, base.key(u.qualname)) for u in (origin, setup)),
            "changed_setup",
        )
        self.require(
            not any(
                self.selfstores.get((c, base.key(u.qualname)), ())
                for c in self.w.order(host)
                for u in (origin, setup)
            ),
            "masked_setup",
        )

        def method_at(u):
            return one(
                s
                for s in init.stmts
                if isinstance(s, ir.IRCallStmt)
                and self.direct.get(s.stmt_id)
                and self.direct[s.stmt_id].kind == "method"
                and self.direct[s.stmt_id].data == u.qualname
            )

        before = method_at(setup)
        after = method_at(origin)
        kw = init.param_sig.kwarg_name
        self.require(
            kw
            and before
            and after
            and before.kw_args == ((None, kw),)
            and not before.pos_args
            and not after.pos_args
            and len(after.kw_args) == 1
            and after.kw_args[0][0] is None
            and self.pos[before.stmt_id] < self.pos[after.stmt_id],
            "constructor_order",
        )
        src = self.defined(init, after.kw_args[0][1])
        handler = self.direct.get(src.stmt_id) if isinstance(src, ir.IRCallStmt) else None
        self.require(
            handler
            and handler.kind == "method"
            and src.kw_args == ((None, kw),)
            and not src.pos_args,
            "forward_map",
        )
        passthrough = self.native(handler.data)
        ret = returned(passthrough) if passthrough else None
        self.require(
            ret
            and passthrough.param_sig.kwarg_name == ret.value_var
            and len(prior.body(self.lens.defs[handler.data].node)) == 1,
            "forward_return",
        )
        p = Proof().at(self.defs[init.scope_id], "conditional-keyword", key, "explicit-entry-key")
        p = p.at(self.defs[init.scope_id], "entry-value", text, "declared-input")
        arg = Value("literal", text)
        entries = ((key, arg), *((k, Value("unknown", k)) for k in extra))
        initial = self.complete(
            init,
            base.Packet((), entries),
            p,
            self.defs[init.scope_id],
            "caller-shape",
            Value("self", host),
        )
        self.require(initial.values[kw].data == entries, "captured_entry_key")
        bound = self.invoke(initial, before, self.direct[before.stmt_id])
        passed = self.invoke(initial, src, handler)
        contents = passed.values[ret.value_var]
        self.require(bound.values.get(key) is arg and contents.data == entries, "lost_key")
        q = bound.p.join(passed.p).at(ret, "return-packet", key)
        last = self.complete(
            origin,
            base.Packet((), ((None, contents),)),
            q,
            after,
            "component-entry",
            Value("self", host),
        )
        self.require(
            origin.param_sig.kwarg_name
            and last.values[origin.param_sig.kwarg_name].data == entries,
            "consumed_key",
        )
        return last.p, bound, initial

    def entries(self, home, name, op):
        self.stable_table(home, name, op)
        source = self.defined(home, name)
        self.require(
            isinstance(source, ir.IRAllocObj)
            and source.alloc_kind == "dict"
            and len(source.key_vars) == len(source.elem_vars),
            "alias_source",
        )
        records = [
            (key, value, source)
            for key, value in zip(source.key_vars, source.elem_vars, strict=True)
        ]
        for write in self.local_changes[home.scope_id, name]:
            records.append((write.index_var, write.value_var, write))
        labels = [base.literal_text(self.defined(home, key)) for key, _, _ in records]
        self.require(
            all(k and k.isidentifier() and len(k) <= 96 for k in labels)
            and len(set(labels)) == len(labels),
            "key_replaced",
        )
        for label, (key, value, at) in zip(labels, records, strict=True):
            clause = self.defined(home, value)
            text = base.literal_text(clause)
            if not text:
                continue
            p = (
                Proof()
                .at(source, "registry", name, "mutable-table")
                .at(self.defined(home, key), "selected-key", label, "alias-supplied")
                .at(clause, "qualified-name", text)
            )
            if at is not source:
                p = p.at(at, "registry-extension", label, "conditional-assignment")
            yield label, text, p

    def aliases(self, host, u, store, field, slot, p, install):
        op = self.defined(u, store.value_var)
        self.require(
            normal(op)
            and len(op.pos_args) == 1
            and not op.kw_args
            and self.pos[store.stmt_id] < self.pos[install.statement],
            "replacement",
        )
        arg = self.defined(u, op.pos_args[0][0])
        self.require(
            isinstance(arg, ir.IRLoadAttr)
            and arg.base_var == base.first(u)
            and arg.attr_name == field,
            "wrong_field",
        )
        fn = self.direct.get(op.stmt_id)
        self.require(fn and fn.kind == "function" and self.verified_call(u, op), "bad_resolver")
        helper = self.native(fn.data)
        pivot = one(k for k in self.loaders if k.u is helper)
        self.require(pivot and self.verified_call(helper, pivot.op), "resolver_protocol")
        rawname, alias, importer = self.protocol(pivot.op, base.BY_NAME)
        ret = returned(helper)
        self.require(
            alias
            and not importer
            and raw(helper) == (rawname,)
            and ret
            and ret.value_var == pivot.op.target
            and len(prior.body(self.lens.defs[fn.data].node)) == 1,
            "resolver_return",
        )
        home = self.origin(helper, alias)
        self.require(
            home and home.kind is ir.ScopeKind.MODULE and self.public(home), "unsigned_table"
        )
        p = (
            p.join(fn.p, pivot.handler.p)
            .at(arg, "field-for-selection", field)
            .at(op, "registry-helper", fn.data)
            .at(pivot.op, "registry-loader", base.BY_NAME, "external-loader")
            .at(ret, "class-result", fn.data)
            .at(store, "resolved-field", field)
        )
        for key, text, root in self.entries(home, alias, pivot.op):
            try:
                cls = self.class_name(text)
                supplied = Value("literal", key)
                frame = self.complete(
                    helper, base.Packet((supplied,)), p.join(root, cls.p), op, "source-bind"
                )
                self.require(frame.values[rawname] is supplied, "registry_argument")
                q = frame.p
                if slot:
                    decl = next(
                        (
                            (self.classes[c], self.defined(self.classes[c], slot))
                            for c in self.w.order(cls.data)
                            if self.writes.get((self.classes[c].scope_id, slot))
                        ),
                        None,
                    )
                    self.require(decl and not self.changed(cls.data, slot), "missing_class_slot")
                    owner, write = decl
                    if isinstance(write, ir.IRCopyVar) and write.target == write.source:
                        outer = self.parent_unit(owner)
                        self.require(outer and outer.kind is ir.ScopeKind.MODULE, "bad_lexical")
                        selected = self.lexical(
                            outer, write.source, self.defs[owner.scope_id].stmt_id
                        )
                    elif isinstance(write, ir.IRLoadAttr):
                        ref = self.lexical(owner, write.base_var, write.stmt_id)
                        self.require(
                            ref and ref.kind == "module" and ref.data in self.mods,
                            "not_module_reference",
                        )
                        selected = self.lexical(self.mods[ref.data], write.attr_name)
                        q = q.join(ref.p)
                    elif isinstance(write, ir.IRCopyVar):
                        selected = self.lexical(owner, write.source, write.stmt_id)
                    else:
                        self.reject("not_class_copy")
                    self.require(
                        selected and selected.kind == "class" and self.native(selected.data),
                        "no_class_symbol",
                    )
                    q = q.join(selected.p).at(write, "nested-class", cls.data + "." + slot)
                    cls = selected
                yield cls, q.at(pivot.op, "alias-class", text), key
            except base.Refusal:
                pass

    def option(self, home, group, table, entry, prefix, label):
        declaration = self.direct.get(entry.stmt_id)
        self.require(
            declaration and declaration.kind == "class" and normal(entry) and normal(group),
            "option_type",
        )
        fn, p = self.initializer(declaration.data)
        f = base.Frame(home, "", {}, Proof())
        binding = self.complete(
            fn,
            self.arguments(f, entry),
            p.join(declaration.p),
            entry,
            "source-bind",
            Value("self", declaration.data),
        )
        self.require(len(raw(fn)) >= 2, "option_initializer")
        flag = raw(fn)[1]
        store = one(
            s
            for s in fn.stmts
            if isinstance(s, ir.IRStoreAttr)
            and s.base_var == base.first(fn)
            and s.value_var == flag
        )
        self.require(
            store
            and not self.written(fn, flag, store.stmt_id)
            and store.attr_name not in dict(entry.kw_args),
            "option_field",
        )
        p = binding.p.at(store, "option-value", flag)
        for call, key in ((table, label), (group, prefix)):
            b = self.direct.get(call.stmt_id)
            if b and b.kind == "builtin" and b.data == "dict":
                self.require(not call.pos_args, "dict_options")
                continue
            self.require(b and b.kind == "function", "namespace_function")
            maker = self.native(b.data)
            ret = returned(maker) if maker else None
            self.require(
                ret
                and ret.value_var == maker.param_sig.kwarg_name
                and not self.written(maker, ret.value_var, ret.stmt_id),
                "namespace_return",
            )
            applied = self.complete(
                maker, self.arguments(f, call), p.join(b.p), call, "source-bind"
            )
            self.require(key in dict(applied.values[ret.value_var].data), "namespace_captured")
            p = applied.p.at(ret, "options-return", maker.qualname)
        return p

    def options_for(self, home, outer, key):
        if not normal(outer) or not outer.target or self.defined(home, outer.target) is not outer:
            return
        for prefix, ref in outer.kw_args:
            if not prefix or not key.startswith(prefix + "_"):
                continue
            namespace = self.defined(home, ref)
            if not normal(namespace):
                continue
            label = key[len(prefix) + 1 :]
            value = dict(namespace.kw_args).get(label)
            choice = self.defined(home, value) if value else None
            if not normal(choice) or len(choice.pos_args) != 1:
                continue
            loc = self.defined(home, choice.pos_args[0][0])
            text = base.literal_text(loc)
            if not text or not base.QUALIFIED.fullmatch(text):
                continue
            try:
                p = self.option(home, outer, namespace, choice, prefix, label)
            except base.Refusal:
                continue
            p = (
                p.at(outer, "declared-group", prefix)
                .at(namespace, "declared-setting", label)
                .at(choice, "declared-option", key, "option-layout")
            )
            yield loc, text, p

    def declared(self, key):
        if key not in self.sources:
            self.sources[key] = [
                v
                for home in self.mods.values()
                for outer in home.stmts
                for v in self.options_for(home, outer, key)
            ]
        if len(self.sources[key]) != 1:
            self.stats["nonunique_setting"] += 1
        else:
            yield from self.sources[key]

    def stable_table(self, home, name, load):
        # Reject rebinding, exits through an unrecognized alias and table
        # mutation. Individual literal insertions are validated separately.
        self.require((home.module_qualname, name) not in self.unstable, "table_rebound")
        for u in self.known.values():
            uses = self.uses.get((u.scope_id, name), ())
            if not uses or self.origin(u, name) is not home:
                continue
            for use in uses:
                if use is load:
                    continue
                if isinstance(use, ir.IRStoreSubscr) and u is home and use.base_var == name:
                    continue
                if isinstance(use, ir.IRLoadSubscr) and use.base_var == name:
                    continue
                if (
                    isinstance(use, ir.IRLoadAttr)
                    and use.base_var == name
                    and use.attr_name in ("keys", "get", "items", "values")
                ):
                    continue
                self.reject("registry_escape")

    def forwarding(self, f, pivot, read, source):
        self.require(
            isinstance(read, ir.IRLoadAttr) and not prior.BLOCKED.intersection(f.p.gaps),
            "loader_packet",
        )
        self.require(
            all(
                s.operation in ("formal", "formal-transport", "external-field") for s in source.path
            ),
            "input_transfer",
        )
        self.require(
            pivot.op.target and self.defined(f.u, pivot.op.target) is pivot.op, "loader_result"
        )
        self.require(self.verified_call(f.u, pivot.op), "loader_site")
        slot = self.protocol(pivot.op, base.BY_NAME)[0]
        initial = f
        while f.parent:
            fn = f.u
            sig = fn.param_sig
            self.require(self.native(fn.qualname) is fn, "forwarder_declaration")
            if f.owner:
                self.require(
                    not self.changed(f.owner, base.key(fn.qualname))
                    and not any(
                        self.selfstores.get((q, base.key(fn.qualname)))
                        for q in self.w.order(f.owner)
                    ),
                    "changed_forwarder",
                )
            self.require(
                len(prior.body(self.lens.defs[fn.qualname].node)) == 1 and returned(fn),
                "return_required",
            )
            actual = f.call
            parent = f.parent
            self.require(
                actual
                and self.verified_call(parent.u, actual)
                and actual.pos_args
                and not actual.pos_args[0][1],
                "incoming_slot",
            )
            head = raw(fn)[1:] if self.owner(fn) else raw(fn)
            self.require(
                head == (slot,)
                and not self.written(fn, slot)
                and sig.vararg_name
                and sig.kwarg_name,
                "forwarding_formals",
            )
            source = actual.pos_args[0][0]
            if parent.parent:
                p = parent.u.param_sig
                self.require(
                    actual.pos_args == ((source, False), (p.vararg_name, True))
                    and actual.kw_args == ((None, p.kwarg_name),)
                    and returned(parent.u)
                    and returned(parent.u).value_var == actual.target,
                    "forwarding_clause",
                )
            else:
                self.require(
                    normal(actual)
                    and source == read.target
                    and self.defined(parent.u, source) is read
                    and not self.written(parent.u, read.base_var, read.stmt_id),
                    "no_literal_packet",
                )
            slot = source
            f = parent
        self.require(initial is not f, "missing_invocation")
        return f

    def verified_call(self, u, op):
        expr = self.call(u, op)
        return expr and self.comp.index.call(u, expr) is op

    def stale(self, step):
        if step.site not in self.w.layout:
            return True
        u, t = self.w.layout[step.site]
        if t.span.file_path != u.file_path or u.module_qualname in self.w.tainted:
            return True
        if (
            isinstance(t, ir.IRCallStmt)
            and t.stmt_id in u.compiler_only_dispatch_ids
            and step.operation in BRIDGES
        ):
            return True
        mod = u.module_qualname
        if mod not in self.dead:
            if mod not in self.lens.modules:
                return True
            self.dead[mod] = tuple(_span(n) for n in prior._dead(self.lens.modules[mod]))
        point = _span(t)[:2]
        return any(a[:2] <= point < a[2:] for a in self.dead[mod])

    def dispatch(self, f, pivot):
        op = pivot.op
        name, aliases, importer = self.protocol(op, base.BY_NAME)
        if importer or aliases or not f.parent:
            return
        entry = f
        while entry.parent:
            entry = entry.parent
        for x in self.read(f, name, op.stmt_id, self.limits.depth):
            if x.kind != "selector" or x.data:
                continue
            source = prior.single_step(x.p, "external-field")
            if not source:
                continue
            u, read = self.w.layout[source.site]
            if entry.u is not u or not isinstance(read, ir.IRLoadAttr) or not entry.owner:
                continue
            if prior.BLOCKED.intersection(f.p.gaps):
                continue
            self.available()
            self.require(self.forwarding(f, pivot, read, x.p) is entry, "loader_entry")
            for root, install in self.by_cls[entry.owner]:
                try:
                    for cls, proof in self.derive(root, install, entry, read):
                        p = f.p.join(pivot.handler.p, x.p, proof).at(
                            op, "loader", base.BY_NAME, "external-loader"
                        )
                        yield base.Marker(
                            cls.data, p.at(op, "selected-class", cls.data, "conditional-selection")
                        )
                except base.Refusal:
                    self.stats["refused_hosts"] += 1

    def record(self, f, op, target, p):
        self.require(
            not {"external-packet", "unknown-unpack", "empty-unpack"}.intersection(p.gaps), "packet"
        )
        self.require(
            "existential-arguments" in p.gaps
            and all(
                prior.present(p, k)
                for k in ("keyword-witness", "conditional-keyword", "typed-host")
            ),
            "missing_entry",
        )
        sig = f.u.param_sig
        self.require(
            self.verified_call(f.u, op)
            and op.pos_args == ((sig.vararg_name, True),)
            and op.kw_args == ((None, sig.kwarg_name),),
            "factory_shape",
        )
        site = self.defined(f.u, op.func_var)
        marker = prior.single_step(p, "selected-class")
        ret = returned(f.u)
        self.require(
            marker and site and site.stmt_id == marker.site and ret and ret.value_var == op.target,
            "selected_identity",
        )
        cls = marker.symbol
        self.require(
            not self.changed(cls, "__init__") and not self.changed(cls, "__new__"),
            "constructor_reassigned",
        )
        self.require(not any(self.stale(s) for s in p.path), "unlinked_path")
        self.require(p.path[-1] == Step("bind", op.stmt_id, target.qualname), "terminal_bind")
        keep = {
            "comprehension-call",
            "entry-value",
            "keyword-witness",
            "collection",
            "typed-host",
            "field-input",
            "selector",
            "config-owner",
            "config-key",
            "host-store",
            "registered-class",
            "nested-class",
            "constructor",
            "initializer",
            "loader",
            "registry-loader",
            "selected-class",
            "dynamic-subclass",
            "enable-input",
            "selected-key",
        }
        cut = [
            z
            for z in p.path
            if z.operation in BRIDGES
            or z.operation in keep
            or (z.operation.startswith("forward-") and z.site == op.stmt_id)
        ]
        self.require(len(cut) < self.limits.path, "path_limit")
        short = (
            *cut[:-1],
            Step("full-path", p.path[0].site, base.checksum(self.w, p.path)),
            cut[-1],
        )
        family = (
            "nested"
            if prior.present(p, "nested-class")
            else "alias"
            if prior.present(p, "selected-key")
            else "field"
        )
        row = Candidate(
            f.u.qualname,
            target.qualname,
            _span(op),
            op.stmt_id,
            "selected." + family,
            "structural",
            short,
            p.gaps,
        )
        self.full[row] = p.path
        self.support[row] = tuple(
            s.site for s in p.path if s.operation in ("registered-class", "selected-key")
        )
        self.stats[family + "_paths"] += 1
        self.stats["summarized"] += 1

    def scan(self, focus=None):
        result = super().scan(focus)
        if getattr(self, "comp", None) and not getattr(self, "counted", False):
            self.counted = True
            for key in (
                "native_binds",
                "native_success",
                "failed_binds",
                "rejected_arity",
                "unresolved_arity",
                "unlinked_iteration",
            ):
                self.stats[key] += self.comp.count.get(key, 0)
        return result


def guard(engine, row):
    """Deny a regenerated candidate when live evidence closes an incompatible hop.

    This is a veto after reconstruction on the same publication. It never
    turns conditional roles or input labels into data-flow facts.
    """
    world, ev = engine.world, engine.ev
    require(row.family in ("selected.alias", "selected.field", "selected.nested"), "unknown-family")
    require(
        row.path and row.path[-1] == Step("bind", row.statement, row.target), "selected-terminal"
    )
    chosen = one(s for s in row.path if s.operation == "selected-class")
    require(chosen and chosen.symbol in world.classes, "selected-class")
    selected = world.member(chosen.symbol, "__init__")
    require(selected and selected.scope.qualname == row.target, "selected-target")
    require(row.statement not in ev.closed, "closed-site")
    for step in row.path:
        require(step.site in world.layout, "missing-link")
        u, op = world.layout[step.site]
        require(u.module_qualname not in ev.polluted, "polluted-link")
        if step.operation in BRIDGES and step.site != row.statement and step.site in ev.closed:
            supported = (step.site, step.symbol) in ev.exact
            if not supported and step.symbol.endswith(".__init__"):
                supported = any(
                    (m := world.member(q, "__init__")) and m.scope.qualname == step.symbol
                    for site, q in ev.exact
                    if site == step.site and q in world.classes
                )
            require(supported, "closed-bridge")
        elif step.operation == "comprehension-call":
            split = comprehension(world, u, op)
            require(
                split
                and (step.site not in ev.closed or (step.site, split[0].qualname) in ev.exact),
                "closed-comprehension",
            )
        elif step.operation == "typed-host":
            require(isinstance(op, ir.IRLoadAttr), "host-read")
            slot = var(u.scope_id, op.base_var)
            if slot in ev.known:
                require(
                    any(c == step.symbol for _, _, c, _ in ev.anchors.get(slot, ())), "closed-host"
                )
        elif step.operation in ("field-input", "loader", "registry-loader"):
            require(var(u.scope_id, op.target) not in ev.known, "closed-selection")
            if step.operation == "field-input":
                require(isinstance(op, ir.IRLoadAttr) and op.attr_name == step.symbol, "field-name")
            else:
                require(
                    step.site not in ev.closed or (step.site, step.symbol) in ev.exact,
                    "closed-loader",
                )
        elif step.operation == "bind" and step.site == row.statement:
            require(
                isinstance(op, ir.IRCallStmt)
                and _span(op) == row.span
                and u.qualname == row.caller,
                "terminal-location",
            )
            require(var(u.scope_id, op.func_var) not in ev.known, "closed-operand")
