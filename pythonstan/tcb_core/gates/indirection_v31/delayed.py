"""Source-only deferred class-call receipts. Does not publish or solve."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, replace
from typing import NamedTuple

from pythonstan.tcb_core.gates.indirection_v31.deferred_binding import (
    Binder,
    Failure,
    Frame,
    Function,
    Keywords,
    Shape,
    need,
    receipt,
)
from pythonstan.tcb_core.gates.indirection_v31.deferred_guards import checked_guard
from pythonstan.tcb_core.gates.indirection_v31.deferred_index import Index
from pythonstan.tcb_core.gates.indirection_v31.deferred_shapes import Local
from pythonstan.tcb_core.gates.indirection_v31.p03_support import (
    Token,
    _span,
    first,
    ir,
    qlast,
    terminal,
)

MAX_PATH = 124
MAX_ROOTS = 192
MAX_TARGETS = 512


@dataclass(frozen=True, slots=True)
class Proposal:
    caller: str
    target: str
    span: tuple
    statement: int
    family: str
    level: str
    path: tuple
    gaps: tuple
    runtime: str
    order: tuple
    carrier: str
    carrier_site: int
    producer: int | None
    consumer: int | None
    endpoint: str
    minimum: int
    keywords: tuple
    open_pos: bool
    open_kw: bool


@dataclass(frozen=True, slots=True)
class Denial:
    stage: str
    site: int
    reason: str
    contradiction: bool
    runtime: str
    producer: int | None
    consumer: int | None


class Call(NamedTuple):
    host: object
    op: object
    receiver: Token | None = None


class Use(NamedTuple):
    fn: object
    op: object
    field: str
    method: object


class Definition(NamedTuple):
    initializer: object
    stores: tuple
    uses: tuple


class Trigger(NamedTuple):
    frame: Frame | None
    root: int | None
    proof: Token
    open: bool
    runtime: str


class Capture(NamedTuple):
    actual: Token
    carrier: str
    site: int
    root: int | None
    frame: Frame
    fields: tuple
    proof: Token
    open: bool


class Scanner(Index):
    def __init__(self, w):
        super().__init__(w)
        self.engine = Binder(self.stats)
        self.guards = {}
        self.carriers = {}
        self.class_calls = defaultdict(list)
        self.factory_calls = defaultdict(list)
        self.consumers = defaultdict(list)
        self.changes = defaultdict(set)
        self.member_changes = defaultdict(set)
        self.denials = []
        self._candidates()

    def denied(self, stage, site, error, c="", root=None, consumer=None):
        category = "contradiction" if error.contradiction else "unsupported"
        self.stats[category] += 1
        self.stats["refusal_" + error.reason] += 1
        if len(self.denials) < 4096:
            self.denials.append(
                Denial(stage, site, error.reason, error.contradiction, c, root, consumer)
            )

    def formal(self, fn, store):
        key = store.value_var
        for _ in range(6):
            if key in self.params[fn.scope_id] and not self.writes.get((fn.scope_id, key)):
                return key
            copy = self.defined(fn, key)
            if not isinstance(copy, ir.IRCopyVar):
                break
            key = copy.source
        return None

    def _packed_field(self, fn, store):
        # A copied vector and a literal packet of vectors both keep the
        # initializer activation. Never reconstruct a packet from labels.
        source = self.defined(fn, store.value_var)
        if isinstance(source, ir.IRAllocObj) and source.alloc_kind in ("dict", "tuple", "list"):
            values = source.elem_vars
            if not values or len(values) > 12:
                return False
        elif terminal(source):
            if (
                source.func_var not in ("dict", "tuple", "list")
                or len(source.pos_args) != 1
                or source.pos_args[0][1]
                or source.kw_args
            ):
                return False
            builtin = self.symbol(fn, source.func_var, source.stmt_id)
            if not builtin or builtin.kind != "builtin":
                return False
            values = (source.pos_args[0][0],)
        else:
            return False
        return all(
            name in self.params[fn.scope_id]
            and name != first(fn)
            and not self.writes.get((fn.scope_id, name))
            for name in values
        )

    def _storage(self, cls, order):
        init = self.member(cls, "__init__")
        need(init and init.binding == "method" and first(init.fn), "carrier_initializer")
        need(not self.member(cls, "__new__"), "custom_carrier_allocation")
        need(
            not self.member(cls, "__getattribute__") and not self.member(cls, "__setattr__"),
            "carrier_hooks",
        )
        selfkey = first(init.fn)
        need(not self.writes.get((init.fn.scope_id, selfkey)), "carrier_receiver_rebound")
        stores = {}
        for op in init.fn.stmts:
            if not isinstance(op, ir.IRStoreAttr) or op.base_var != selfkey:
                continue
            param = self.formal(init.fn, op)
            if param == selfkey or (not param and not self._packed_field(init.fn, op)):
                continue
            owners = [q for q in order if self.selfstores.get((q, op.attr_name))]
            if owners != [init.owner] or len(self.selfstores[init.owner, op.attr_name]) != 1:
                continue
            if any(op.attr_name in self.w.index.writes.get(q, ()) for q in order):
                continue
            stores[op.attr_name] = (param, op)
        need(len(stores) >= 2, "missing_stored_vector")
        return init, stores

    def _candidates(self):
        uses = defaultdict(list)
        for fn, op in self.calls:
            if not (any(star for _, star in op.pos_args) or any(k is None for k, _ in op.kw_args)):
                continue
            owner = self.owner(fn)
            if (
                not owner
                or owner.qualname not in self.classes
                or not first(fn)
                or not self.call(fn, op)
            ):
                continue
            load, _ = self.origin(fn, op.func_var, op.stmt_id)
            if not isinstance(load, ir.IRLoadAttr) or load.base_var != first(fn):
                continue
            uses[owner.qualname].append((fn, op, load.attr_name))
        if not uses:
            return
        for c in sorted(self.classes):
            try:
                order = self.order(c).names
                if not any(name in uses for name in order):
                    continue
                init, stores = self._storage(c, order)
                available = []
                for name in order:
                    for fn, op, field in uses.get(name, ()):
                        if field not in stores:
                            continue
                        m = self.member(c, qlast(fn.qualname))
                        if m and m.fn is fn and m.binding == "method":
                            available.append(Use(fn, op, field, m))
                if available:
                    self.carriers[c] = Definition(init, tuple(stores.items()), tuple(available))
            except Failure as e:
                self.stats["skipped_" + e.reason] += 1
        self.stats["carriers"] = len(self.carriers)
        if not self.carriers:
            return
        labels = {
            qlast(use.fn.qualname) for holder in self.carriers.values() for use in holder.uses
        }
        for fn, op in self.calls:
            if not self.call(fn, op):
                continue
            try:
                obj = self.symbol(fn, op.func_var, op.stmt_id)
            except Failure:
                obj = None
            if obj:
                if obj.kind == "class":
                    self.class_calls[obj.name].append(Call(fn, op))
                if obj.kind == "function":
                    self.factory_calls[obj.name].append(Call(fn, op, obj.data))
            fnload, _ = self.origin(fn, op.func_var, op.stmt_id)
            if isinstance(fnload, ir.IRLoadAttr) and fnload.attr_name in labels:
                try:
                    source, proof = self._receiver(fn, fnload.base_var, fnload.stmt_id)
                except Failure:
                    source = None
                if source:
                    self.consumers[source.stmt_id, fnload.attr_name].append(
                        Call(fn, op, proof.hop("consumer-member", fnload.stmt_id, fnload.attr_name))
                    )
            elif "__call__" in labels and terminal(fnload):
                self.consumers[fnload.stmt_id, "__call__"].append(
                    Call(fn, op, receipt("consumer-object", fnload.stmt_id, op.func_var))
                )
        self._changes()
        for name, stores in self.attrs.items():
            for fn, op in stores:
                try:
                    source, _ = self._receiver(fn, op.base_var, op.stmt_id)
                except Failure:
                    source = None
                if source:
                    self.changes[source.stmt_id].add(name)
        self._instance_factories()

    def _instance_factories(self):
        # Only methods returning a real, directly allocated carrier qualify.
        pending = defaultdict(set)
        for holder in self.carriers:
            for call in self.class_calls.get(holder, ()):
                host = call.host
                if host.kind is not ir.ScopeKind.FUNCTION or not self.returned_by(host, call.op):
                    continue
                if qlast(host.qualname) in ("__new__", "__init__"):
                    continue
                parent = self.owner(host)
                if not parent or parent.qualname not in self.classes:
                    continue
                try:
                    method = self.member(parent.qualname, qlast(host.qualname))
                except Failure:
                    continue
                if method and method.fn is host and method.binding == "method":
                    pending[method.label].add(host.scope_id)
        if not pending:
            return
        for host, op in self.calls:
            method = self.defined(host, op.func_var)
            if (
                not isinstance(method, ir.IRLoadAttr)
                or method.attr_name not in pending
                or not self.call(host, op)
            ):
                continue
            try:
                source, via = self._receiver(host, method.base_var, method.stmt_id)
                owner = self.w.layout[source.stmt_id][0]
                c = self.symbol(owner, source.func_var, source.stmt_id)
                if not c or c.kind != "class":
                    continue
                dispatch = self.member(c.name, method.attr_name)
                if (
                    not dispatch
                    or dispatch.fn.scope_id not in pending[method.attr_name]
                    or dispatch.binding != "method"
                ):
                    continue
                need(
                    not self.member(c.name, "__new__")
                    and not self.member(c.name, "__getattribute__")
                    and not self.member(c.name, "__setattr__"),
                    "selector_protocol",
                )
                need(
                    not self.changes[source.stmt_id].intersection({"*", "__class__"}),
                    "changed_runtime_class",
                )
                ctor = self.member(c.name, "__init__")
                recv = Token("instance", c.name)
                if ctor:
                    need(ctor.binding == "method" and first(ctor.fn), "selector_initializer")
                frame = self.engine.bind(
                    Function(ctor.fn, recv) if ctor else Function(None, None),
                    Local(self, owner).shape(source),
                    source.stmt_id,
                )
                fields = {}
                if ctor:
                    for store in ctor.fn.stmts:
                        if not isinstance(store, ir.IRStoreAttr) or store.base_var != first(
                            ctor.fn
                        ):
                            continue
                        raw = self.formal(ctor.fn, store)
                        val = frame.get(raw) if raw else None
                        if not val or val.kind != "class":
                            continue
                        attr = store.attr_name
                        if attr in self.changes[source.stmt_id]:
                            continue
                        if (
                            sum(
                                len(self.selfstores.get((name, attr), ()))
                                for name in self.order(c.name).names
                            )
                            != 1
                        ):
                            continue
                        if any(
                            attr in self.w.index.writes.get(name, ())
                            for name in self.order(c.name).names
                        ):
                            continue
                        fields[attr] = val.hop("selector-store", store.stmt_id, attr)
                actor = recv._replace(data=tuple(fields.items())).via(
                    c, via, frame.proof, dispatch.proof, ctor.proof if ctor else None
                )
                actor = actor.hop("producer-object", source.stmt_id, c.name).hop(
                    "factory-member", method.stmt_id, dispatch.fn.qualname
                )
                self.factory_calls[dispatch.fn.qualname].append(Call(host, op, actor))
            except Failure as exc:
                self.denied("factory-receiver", op.stmt_id, exc)

    def _changes(self):
        mutable = {
            "clear",
            "pop",
            "popitem",
            "__delitem__",
            "__setitem__",
            "setdefault",
            "update",
            "append",
            "insert",
            "extend",
            "remove",
            "reverse",
            "sort",
        }
        interesting = {
            name for definition in self.carriers.values() for name, _ in definition.stores
        }

        def mark(fn, raw, before, label):
            if first(fn) == raw and self.owner(fn) and self.owner(fn).kind is ir.ScopeKind.CLASS:
                self.member_changes[self.owner(fn).qualname].add(label)
            try:
                op, _ = self._receiver(fn, raw, before)
            except Failure:
                return
            if op:
                self.changes[op.stmt_id].add(label)

        for fn in self.known.values():
            for op in fn.stmts:
                raw = None
                if isinstance(op, ir.IRStoreSubscr):
                    raw = op.base_var
                elif isinstance(op, ir.IRCallStmt) and op.subscript_delete:
                    raw = op.subscript_delete.receiver_var
                elif terminal(op):
                    if op.func_var in ("setattr", "delattr") and len(op.pos_args) >= 2:
                        key = self.defined(fn, op.pos_args[1][0])
                        label = (
                            key.lit_val
                            if isinstance(key, ir.IRAssignConst) and type(key.lit_val) is str
                            else "*"
                        )
                        mark(fn, op.pos_args[0][0], op.stmt_id, label)
                    load = self.defined(fn, op.func_var)
                    if isinstance(load, ir.IRLoadAttr) and load.attr_name in mutable:
                        raw = load.base_var
                if not raw:
                    continue
                source, _ = self.origin(fn, raw, op.stmt_id)
                if isinstance(source, ir.IRLoadAttr) and source.attr_name in interesting:
                    mark(fn, source.base_var, source.stmt_id, source.attr_name)

    def _receiver(self, fn, raw, before):
        origin = self.scope(fn, raw)
        need(origin and origin.qualname in self.known, "unknown_holder")
        op, copies = self.origin(origin, raw, before if origin is fn else None)
        proof = Token("proof", "receiver")
        for copy in copies:
            proof = proof.hop("copy", copy.stmt_id, copy.target)
        if isinstance(op, ir.IRLoadAttr):
            base = self.symbol(origin, op.base_var, op.stmt_id)
            if base and base.kind == "class":
                owner = base.name
                proof = proof.via(base)
            elif first(origin) == op.base_var and self.owner(origin):
                owner = self.owner(origin).qualname
                proof = proof.uncertain("receiver-entry")
            else:
                raise Failure("unknown_holder")
            need(owner in self.classes, "unknown_holder")
            for c in self.order(owner).names[:-1]:
                need(not self.selfstores.get((c, op.attr_name)), "holder_rebound")
                if not self.writes.get((self.classes[c].scope_id, op.attr_name)):
                    continue
                proof = proof.hop("class-holder", op.stmt_id, c + "." + op.attr_name, "class-state")
                op = self.defined(self.classes[c], op.attr_name)
                break
        need(terminal(op), "unknown_holder")
        return op, proof.hop("holder-result", op.stmt_id, op.target or "")

    def _class_trigger(self, issuer, c, method, entry):
        guard = checked_guard(self, c, method)
        need(guard.capture_site == issuer.op.stmt_id, "foreign_capture")
        cls = Token("class", c).via(method.proof)
        if entry:
            op = entry.op
            root = op.stmt_id
            shape = Local(self, entry.host).shape(op)
            target = self.symbol(entry.host, op.func_var, root)
            need(target and target.kind == "class" and target.name == c, "foreign_class")
            proof = target.hop("class-entry", root, c)
            if entry.host.kind is ir.ScopeKind.FUNCTION:
                proof = proof.uncertain("producer-entry")
            if entry.host.scope_id in self.controlled:
                proof = proof.uncertain("producer-branch")
            site = root
        else:
            root = None
            site = self.declaration[c].stmt_id
            proof = receipt("class-template", site, c, "external-class-entry")
            shape = Shape((None,), Keywords(unknown=True))
        shape = guard.at(shape, True)
        frame = self.engine.bind(Function(method.fn, cls), shape, site)
        trace = Token("proof", "new").via(proof, method.proof, guard.proof, frame.proof)
        return Trigger(frame, root, trace, shape.open, c)

    def _factory_trigger(self, fn, actual):
        if actual.receiver and actual.receiver.kind == "instance":
            method = self.member(actual.receiver.name, qlast(fn.qualname))
            need(method and method.fn is fn, "foreign_method")
            target = actual.receiver
        else:
            target = self.symbol(actual.host, actual.op.func_var, actual.op.stmt_id)
            need(
                target and target.kind == "function" and target.name == fn.qualname,
                "foreign_factory",
            )
        shape = Local(self, actual.host).shape(actual.op)
        bound = self.engine.bind(Function(fn, actual.receiver), shape, actual.op.stmt_id)
        trace = bound.proof.via(target).hop("factory-entry", actual.op.stmt_id, fn.qualname)
        if fn.scope_id in self.controlled:
            trace = trace.uncertain("factory-branch")
        if actual.host.kind is ir.ScopeKind.FUNCTION:
            trace = trace.uncertain("producer-entry")
        return Trigger(
            bound,
            actual.op.stmt_id,
            trace,
            shape.open,
            actual.receiver.name if actual.receiver else "",
        )

    def _triggers(self, issuer):
        fn, op, _ = issuer
        if fn.kind is ir.ScopeKind.FUNCTION and qlast(fn.qualname) == "__new__":
            if not self.returned_by(fn, op):
                return
            for c in sorted(self.classes):
                try:
                    method = self.member(c, "__new__")
                except Failure:
                    continue
                if not method or method.fn is not fn:
                    continue
                incoming = self.class_calls.get(c, ())
                for entry in incoming[:MAX_ROOTS] if incoming else (None,):
                    try:
                        yield self._class_trigger(issuer, c, method, entry)
                    except Failure as exc:
                        self.denied(
                            "producer", op.stmt_id, exc, c, entry.op.stmt_id if entry else None
                        )
            return
        if fn.kind is ir.ScopeKind.FUNCTION and self.returned_by(fn, op):
            callers = self.factory_calls.get(fn.qualname, ())
            for actual in callers[:MAX_ROOTS]:
                try:
                    yield self._factory_trigger(fn, actual)
                except Failure as exc:
                    self.denied("producer", op.stmt_id, exc, "", actual.op.stmt_id)
            if callers:
                return
        token = receipt("producer", op.stmt_id, fn.qualname)
        if fn.kind is ir.ScopeKind.FUNCTION:
            token = token.uncertain("producer-entry")
        yield Trigger(None, op.stmt_id, token, False, "")

    def _capture(self, c, definition, issuer, entry):
        init = definition.initializer
        factory = self.symbol(issuer.host, issuer.op.func_var, issuer.op.stmt_id)
        need(factory and factory.name == c and factory.kind == "class", "carrier_symbol")
        shape = Local(self, issuer.host, entry.frame).shape(issuer.op)
        receiver = Token("instance", c, data=issuer.op.stmt_id)
        frame = self.engine.bind(Function(init.fn, receiver), shape, issuer.op.stmt_id)
        fields = {}
        context = Local(self, init.fn, frame)
        for attr, (raw, store) in definition.stores:
            if raw is None:
                val = context.value(store.value_var, store.stmt_id, True)
            else:
                val = frame.get(raw)
            if val is None:
                continue
            fields[attr] = val.hop("capture-actual", issuer.op.stmt_id, raw or store.value_var).hop(
                "store-field", store.stmt_id, attr
            )
        writes = set(self.changes[entry.root])
        for owner in self.order(c).names:
            writes.update(self.member_changes.get(owner, ()))
        need(not writes.intersection(fields) and "*" not in writes, "overwritten_holder")
        path = Token("proof", "carrier").via(entry.proof, factory, init.proof, frame.proof)
        path = path.hop("carrier", issuer.op.stmt_id, c, "mutable-carrier")
        for use in definition.uses:
            actual = fields.get(use.field)
            if not actual or actual.kind != "class":
                continue
            need(actual.name in self.classes, "unproved_class")
            if entry.runtime and qlast(issuer.host.qualname) == "__new__":
                need(actual.name == entry.runtime, "different_runtime")
            yield (
                use,
                Capture(
                    actual,
                    c,
                    issuer.op.stmt_id,
                    entry.root,
                    frame,
                    tuple(fields.items()),
                    path.via(actual),
                    entry.open or shape.open,
                ),
            )

    def _consumer(self, use, capture, link):
        target = Function(use.fn, Token("instance", capture.carrier, data=capture.site))
        if link:
            shape = Local(self, link.host).shape(link.op)
            site = link.op.stmt_id
            proof = link.receiver.hop("consumer-entry", site, use.fn.qualname)
            if link.host.kind is ir.ScopeKind.FUNCTION:
                proof = proof.uncertain("caller-reachability")
            if link.host.scope_id in self.controlled:
                proof = proof.uncertain("caller-branch")
        else:
            site = self.declaration[use.fn.qualname].stmt_id
            shape = Shape((None,), Keywords(unknown=True))
            proof = receipt("consumer-template", site, use.fn.qualname, "consumer-entry")
        frame = self.engine.bind(target, shape, site)
        proof = Token("proof", "consumer").via(capture.proof, use.method.proof, proof, frame.proof)
        if use.fn.scope_id in self.controlled:
            proof = proof.uncertain("consumer-branch")
        local = Local(self, use.fn, frame, dict(capture.fields))
        actual = local.value(use.op.func_var, use.op.stmt_id)
        need(actual.kind == "class" and actual.name == capture.actual.name, "unproved_class")
        args = local.shape(use.op)
        pack_fields = {p.symbol for p in args.proof.path if p.operation == "load-pack"}
        need(bool(pack_fields - {use.field}), "missing_consumed_pack")
        need(pack_fields.issubset(dict(capture.fields)), "foreign_pack")
        path = Token("proof", "dispatch").via(proof, actual, args.proof)
        return replace(args, proof=path)

    def _dispatch(self, runtime, shape, site):
        order = self.order(runtime)
        new = self.member(runtime, "__new__")
        init = self.member(runtime, "__init__")
        proof = shape.proof.via(order.proof)
        signatures = []
        endpoints = [("class", runtime)]
        if new:
            guard = checked_guard(self, runtime, new)
            shape = guard.at(shape, False)
            proof = Token("proof", "allocation").via(shape.proof, new.proof, guard.proof)
            signatures.append(Function(new.fn, Token("class", runtime)))
            endpoints.append(("allocator", new.fn.qualname))
        if init:
            need(init.binding == "method" and first(init.fn), "initializer_descriptor")
            signatures.append(Function(init.fn, Token("instance", runtime)))
            endpoints.append(("initializer", init.fn.qualname))
            proof = proof.via(init.proof)
        if not signatures:
            signatures.append(Function(None, None))
        plans = self.engine.fit(tuple(signatures), shape, site)
        for plan in plans:
            proof = proof.via(plan.proof)
        if shape.open:
            need(len({plan.completion for plan in plans}) == 1, "inconsistent_completion")
            witness = json.dumps(plans[0].completion, ensure_ascii=True, separators=(",", ":"))
            proof = proof.hop("argument-completion", site, witness)
        return order.names, shape, proof, endpoints

    def _emit(self, use, capture, link):
        runtime = capture.actual.name
        args = self._consumer(use, capture, link)
        mro, shape, proof, endpoints = self._dispatch(runtime, args, use.op.stmt_id)
        level = (
            "open"
            if capture.open
            or shape.open
            or set(proof.gaps).intersection({"open-positional", "open-keywords"})
            else "feasible"
        )
        if level == "open":
            proof = proof.uncertain("existential-arguments")
        family = (
            "Delayed.template"
            if capture.root is None
            else "Delayed.linked"
            if link
            else "Delayed.producer"
        )
        for kind, target in endpoints:
            call = proof.hop("invoke-" + kind, use.op.stmt_id, target)
            need(len(call.path) <= MAX_PATH, "path_bound")
            yield Proposal(
                use.fn.qualname,
                target,
                _span(use.op),
                use.op.stmt_id,
                family,
                level,
                call.path,
                call.gaps,
                runtime,
                mro,
                capture.carrier,
                capture.site,
                capture.root,
                link.op.stmt_id if link else None,
                kind,
                shape.minimum,
                tuple(sorted(shape.kw.names)),
                None in shape.pos,
                shape.kw.unknown,
            )

    def _search(self):
        for c, definition in sorted(self.carriers.items()):
            for issuer in self.class_calls.get(c, ())[:MAX_ROOTS]:
                for entry in self._triggers(issuer):
                    try:
                        captures = list(self._capture(c, definition, issuer, entry))
                        if not captures:
                            raise Failure("missing_class_actual")
                    except Failure as exc:
                        self.denied("capture", issuer.op.stmt_id, exc, entry.runtime, entry.root)
                        continue
                    for use, capture in captures:
                        links = self.consumers.get((entry.root, qlast(use.fn.qualname)), ())
                        for link in links[:MAX_ROOTS] if links else (None,):
                            try:
                                yield from self._emit(use, capture, link)
                            except Failure as exc:
                                self.denied(
                                    "consumer",
                                    use.op.stmt_id,
                                    exc,
                                    capture.actual.name,
                                    entry.root,
                                    link.op.stmt_id if link else None,
                                )

    def scan(self):
        records = {}
        for row in self._search():
            if len(records) >= MAX_TARGETS:
                self.stats["target_bound"] += 1
                break
            key = (
                row.statement,
                row.target,
                row.runtime,
                row.carrier_site,
                row.producer if row.producer is not None else -1,
                row.consumer if row.consumer is not None else -1,
            )
            records.setdefault(key, row)
        self.stats["proposals"] = len(records)
        return tuple(records[k] for k in sorted(records))


def scan(world):
    yield from Scanner(world).scan()
