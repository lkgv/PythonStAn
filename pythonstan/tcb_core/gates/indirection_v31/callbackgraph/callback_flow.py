"""Link a selected callback place through concrete, never spliced activations."""

from __future__ import annotations

import ast
from dataclasses import replace

from pythonstan.tcb_core.gates.indirection_v31.callbackgraph.callback_index import (
    MAX_DEPTH,
    MAX_FRAMES,
    Creation,
    Env,
    Failure,
    Keywords,
    Shape,
    Token,
    _span,
    contains,
    first,
    ir,
    join,
    literal,
    need,
    own,
    possible,
    receipt,
    simple,
    terminal,
)
from pythonstan.tcb_core.gates.indirection_v31.callbackgraph.callback_packets import required_reads
from pythonstan.tcb_core.gates.indirection_v31.callbackgraph.callback_values import Values


def simple_origin(s, u, raw, before):
    """Follow copies until a direct operand, preserving its source scope."""
    for _ in range(8):
        if raw in s.params.get(u.scope_id, ()) or raw in u.free_vars:
            return raw, None
        op = s.defined(u, raw)
        if not op or s.pos[op.stmt_id] >= s.pos[before]:
            return raw, None
        if not isinstance(op, ir.IRCopyVar):
            return raw, op
        raw = op.source
        before = op.stmt_id
    raise Failure("copy_bound")


def callable_role(s, u, op):
    raw, initial = simple_origin(s, u, op.func_var, op.stmt_id)
    if isinstance(initial, ir.IRLoadSubscr):
        raw, _ = simple_origin(s, u, initial.base_var, initial.stmt_id)
    elif terminal(initial) and initial.pos_args and not initial.pos_args[0][1]:
        access = s.defined(u, initial.func_var)
        if (
            isinstance(access, ir.IRLoadAttr)
            and access.attr_name in ("get", "pop")
            and access.base_var in s.params.get(u.scope_id, ())
        ):
            if len(initial.pos_args) == 1 and not initial.kw_args:
                return access.base_var
            return None
        try:
            kind = s.read(s.source_ref(u), initial.func_var, initial.stmt_id)
        except Failure:
            return None
        if kind.kind != "stdlib" or kind.name != "functools.partial":
            return None
        raw, _ = simple_origin(s, u, initial.pos_args[0][0], initial.stmt_id)
    if raw in s.params.get(u.scope_id, ()) or raw in u.free_vars:
        return raw
    return None


def plain_formal(s, u, raw):
    return raw in s.params.get(u.scope_id, ()) and not (
        raw == first(u) and s.owner(u) and s.owner(u).kind is ir.ScopeKind.CLASS
    )


class Flow(Values):
    def __init__(self, w):
        super().__init__(w)
        self.sinks = {}
        self._conditions = {}
        self._finished = False

    def roles(self, u):
        if u.scope_id not in self.sinks:
            out = []
            for op in self.by_unit.get(u.scope_id, ()):
                try:
                    raw = callable_role(self, u, op)
                    if raw:
                        out.append((op, raw))
                except Failure as exc:
                    self.block("role", exc)
            self.sinks[u.scope_id] = tuple(out)
        return self.sinks[u.scope_id]

    def truth(self, env, expr, before):
        if isinstance(expr, ast.Constant):
            return bool(expr.value)
        if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
            v = self.truth(env, expr.operand, before)
            return not v if v is not None else None
        if isinstance(expr, ast.BoolOp):
            xs = [self.truth(env, x, before) for x in expr.values]
            if isinstance(expr.op, ast.And):
                return False if False in xs else True if all(x is True for x in xs) else None
            return True if True in xs else False if all(x is False for x in xs) else None

        def known(node):
            if isinstance(node, ast.Constant):
                return literal(node.value)
            if isinstance(node, ast.Name):
                if (
                    node.id not in self.params.get(env.unit.scope_id, ())
                    and node.id not in env.unit.free_vars
                ):
                    return None
                try:
                    return self.read(env, node.id, before)
                except Failure:
                    return None

        if isinstance(expr, ast.Name):
            x = known(expr)
            if x and x.kind == "literal":
                return bool(x.data)
            if x and x.kind == "function":
                return True
            if x and x.kind == "tuple" and None not in x.data:
                return bool(x.data)
            if x and x.kind == "mapping" and not x.data.unknown:
                return bool(x.data.items)
        elif (
            isinstance(expr, ast.Call)
            and simple(expr.func) == "callable"
            and self.builtin(env.unit, "callable")
            and len(expr.args) == 1
        ):
            x = known(expr.args[0])
            if x and x.kind in ("function", "class"):
                return True
            if x and x.kind in ("literal", "tuple", "mapping"):
                return False
        elif isinstance(expr, ast.Compare) and len(expr.ops) == 1:
            left = known(expr.left)
            right = known(expr.comparators[0])
            op = expr.ops[0]
            if left and right:
                if isinstance(op, (ast.Is, ast.IsNot)):
                    if (left.kind == "literal" and left.data is None) or (
                        right.kind == "literal" and right.data is None
                    ):
                        if left.kind == "value" or right.kind == "value":
                            return None
                        val = left.kind == right.kind == "literal" and left.data is right.data
                        return val if isinstance(op, ast.Is) else not val
                if left.kind == right.kind == "literal":
                    if isinstance(op, ast.Eq):
                        return left.data == right.data
                    if isinstance(op, ast.NotEq):
                        return left.data != right.data
                if (
                    isinstance(op, (ast.In, ast.NotIn))
                    and left.kind == "literal"
                    and right.kind == "mapping"
                ):
                    state = right.data.state(left.data)
                    if state is not None:
                        return state if isinstance(op, ast.In) else not state
        return None

    def check(self, env, op):
        u = env.unit
        if u.kind is not ir.ScopeKind.FUNCTION:
            return
        if op.stmt_id not in self._conditions:
            body = self.tree(u)
            tests = []
            for node in own(body):
                if isinstance(node, (ast.If, ast.IfExp, ast.While)):
                    for expected, branch in ((True, node.body), (False, node.orelse)):
                        if not isinstance(branch, list):
                            branch = [branch]
                        if any(contains(st, op) for st in branch):
                            tests.append((expected, node.test))
            for st in body.body:
                if _span(st)[:2] >= _span(op)[:2] or contains(st, op):
                    break
                if isinstance(st, (ast.Return, ast.Raise)):
                    tests.append((False, ast.Constant(True)))
                if isinstance(st, ast.If):
                    if st.body and isinstance(st.body[-1], (ast.Return, ast.Raise)):
                        tests.append((False, st.test))
                    if st.orelse and isinstance(st.orelse[-1], (ast.Return, ast.Raise)):
                        tests.append((True, st.test))
            self._conditions[op.stmt_id] = tests
        for expected, test in self._conditions[op.stmt_id]:
            seen = self.truth(env, test, op.stmt_id)
            possible(seen is None or seen == expected, "branch_conflict")

    def selected(self, env, op):
        fn = self.read(env, op.func_var, op.stmt_id)
        need(fn.kind == "function", "target_not_callable")
        return fn

    def member_contexts(self, env, op):
        """A verified constructor can supply a retained field for its own method."""
        u = env.unit
        if not isinstance(op, ir.IRLoadAttr):
            return
        if op.base_var in u.free_vars:
            host = self.scope(u, op.base_var)
            if not host:
                return
            decl = self.declaration.get(u.qualname)
            if not decl or decl.decorator_vars:
                return
            if self.owner(u) is not host:
                return
            for parent in self.member_contexts(self.source_ref(host), op):
                yield replace(
                    env,
                    outer=parent,
                    proof=parent.proof.hop(
                        "lexical-capture", decl.stmt_id, op.base_var, "closure-entry"
                    ),
                )
            return
        if op.base_var != first(u):
            return
        try:
            base = self.lexical_receiver(env)
            if base.kind != "instance" or not self.field_stores(base.name, op.attr_name):
                return
            anchored = False
            for src in self.sources(u):
                obj = src.fn.data.receiver
                if (
                    not obj
                    or obj.kind != "instance"
                    or obj.name != base.name
                    or not isinstance(obj.data, Creation)
                ):
                    continue
                anchored = True
                try:
                    self.check(src.host, src.op)
                    packet = self.shape(src.host, src.op)
                    need(not packet.open, "open_carrier_entry")
                    entry = self.enter(src.fn, packet, src.op.stmt_id, proof=src.host.proof)
                    yield replace(
                        entry, proof=entry.proof.hop("carrier-call", src.op.stmt_id, u.qualname)
                    )
                except Failure as exc:
                    self.block("carrier-invoke", exc)
            if anchored:
                return
            for inst in self.objects(base.name):
                release = self.exposed(inst)
                if release:
                    yield replace(
                        env,
                        hint=inst,
                        proof=release.via(base).hop(
                            "carrier-entry",
                            self.declaration[u.qualname].stmt_id,
                            u.qualname,
                            "receiver-entry",
                        ),
                    )
        except Failure as exc:
            self.block("member-context", exc)

    def upstream(self, src, role, seen):
        """Follow only the particular physical argument selected by the role."""
        host, op, fn = src
        if len(seen) >= MAX_DEPTH or op.stmt_id in seen:
            return
        need(fn.kind == "function", "unknown_forwarder")
        shape = self.shape(host, op)
        frame = self.native_binder.bind(self.signature(fn), shape, op.stmt_id)
        slot = frame.get(role)
        if not slot or slot.kind != "place":
            return
        link = slot.data
        if link.host is not host:
            return
        u = host.unit
        raw, root = simple_origin(self, u, slot.name, link.before)
        if isinstance(root, ir.IRLoadAttr):
            yield from self.member_contexts(host, root)
        elif plain_formal(self, u, raw):
            for entry in self.activations(u, raw, (*seen, op.stmt_id)):
                yield entry

    def frame_variants(self, src, role, seen):
        host, op, fn = src
        need(fn.kind == "function", "unsigned_host")
        target = self.body(fn.name)
        direct = False

        def at_source(env):
            nonlocal direct
            self.check(env, op)
            current = self.read(env, op.func_var, op.stmt_id)
            need(current.kind == "function" and current.name == fn.name, "changed_delivery")
            packet = self.shape(env, op)
            extras = ()
            if packet.open:
                preview = self.native_binder.bind(self.signature(current), packet, op.stmt_id)
                hinted = Env(target, current.data.lexical, preview)
                try:
                    value = self.read(hinted, role, None)
                    if value.kind == "function":
                        extras = (value,)
                except Failure:
                    pass
            for packet1 in self.complete(current, packet, op.stmt_id, extras, root=env):
                try:
                    entry = self.enter(current, packet1, op.stmt_id, proof=env.proof)
                    candidate = self.read(entry, role, None)
                    if candidate.kind not in ("function", "tuple", "mapping"):
                        continue
                    direct = True
                    yield entry
                except Failure as exc:
                    self.block("activate", exc)

        try:
            yield from at_source(host)
        except Failure as exc:
            self.block("frame", exc)
        if not direct and len(seen) < MAX_DEPTH:
            try:
                for env in self.upstream(src, role, seen):
                    try:
                        yield from at_source(env)
                    except Failure as exc:
                        self.block("upstream-entry", exc)
            except Failure as exc:
                self.block("upstream", exc)

    def activations(self, u, role, seen=()):
        token = u.scope_id, role
        if not seen and token in self._entries:
            yield from self._entries[token]
            return
        out = []
        for src in self.sources(u):
            if src.op.stmt_id in seen:
                continue
            try:
                for entry in self.frame_variants(src, role, seen):
                    out.append(entry)
                    if len(out) > MAX_FRAMES:
                        self.stats["context_limit"] += 1
                        break
            except Failure as exc:
                self.block("activations", exc)
            if len(out) > MAX_FRAMES:
                break
        result = tuple(out[:MAX_FRAMES])
        if not seen:
            self._entries[token] = result
        yield from result

    def consume(self, env, op, fn, family, *, packet=None, proof=None):
        self.check(env, op)
        need(fn.kind == "function", "unverified_terminal")
        shape = self.shape(env, op) if packet is None else packet
        self.stats["terminal_attempts"] += 1
        for concrete in self.complete(fn, shape, op.stmt_id, root=env):
            try:
                result = self.enter(fn, concrete, op.stmt_id, proof=join(env.proof, proof))
                ev = result.proof
                if env.unit.scope_id in self.controlled:
                    ev = ev.uncertain("control-flow")
                if "retain-field" in {p.operation for p in fn.path}:
                    family = "field-forward" if family == "argument" else family
                elif "partial" in {p.operation for p in fn.path}:
                    family = "partial" if family == "argument" else family
                elif "initial-default" in {p.operation for p in fn.path}:
                    family = "default" if family == "argument" else family
                elif sum(p.operation == "actual" for p in fn.path) > 1 and family == "argument":
                    family = "forwarded"
                if self.append(env.unit, op, fn.name, ev, family):
                    return result
            except Failure as exc:
                self.block("terminal-bind", exc)
        return None

    def direct(self, u):
        for op, raw in self.roles(u):
            if not plain_formal(self, u, raw):
                continue
            for env in self.activations(u, raw):
                try:
                    fn = self.selected(env, op)
                    need(any(st.operation == "actual" for st in fn.path), "no_call_operand")
                    self.consume(env, op, fn, "argument")
                except Failure as exc:
                    self.block("direct", exc)

    def fields(self, u):
        for op in self.by_unit.get(u.scope_id, ()):
            source = self.defined(u, op.func_var)
            if not isinstance(source, ir.IRLoadAttr):
                continue
            if source.base_var != first(u) or source.attr_name.startswith("__"):
                continue
            for env in self.member_contexts(self.source_ref(u), source):
                try:
                    fn = self.selected(env, op)
                    need(any(p.operation == "retain-field" for p in fn.path), "unregistered_field")
                    self.consume(env, op, fn, "field")
                except Failure as exc:
                    self.block("field", exc)

    def seed_decorators(self):
        for q, u in sorted(self.known.items()):
            decl = self.declaration.get(q)
            if not isinstance(decl, ir.IRFuncDef) or not decl.decorator_vars:
                continue
            mod = self.owner(u)
            if not mod:
                continue
            if mod.kind is ir.ScopeKind.FUNCTION:
                continue
            try:
                self.decorated(self.source_ref(mod), decl, None)
            except Failure as exc:
                self.block("decorator", exc)

    def wrapper_sinks(self, fn):
        u = self.body(fn.name)
        seed = Env(u, fn.data.lexical)
        for op, raw in self.roles(u):
            if raw in u.free_vars:
                try:
                    callback = self.selected(seed, op)
                    need(any(p.operation == "actual" for p in callback.path), "not_captured")
                    yield op, callback, None
                except Failure as exc:
                    self.block("closure", exc)
        # A returned wrapper can call an inner closure synchronously, which
        # reads both the registered callback and the current delivery packet.
        for call in self.by_unit.get(u.scope_id, ()):
            source = self.defined(u, call.func_var)
            if not isinstance(source, ir.IRFuncDef) or source.decorator_vars:
                continue
            nested = self.w.units[source.child_scope_id]
            if self.known.get(nested.qualname) is not nested:
                continue
            for op, raw in self.roles(nested):
                if raw not in nested.free_vars or raw not in u.free_vars:
                    continue
                try:
                    cb = self.selected(Env(nested, seed), op)
                    need(any(p.operation == "actual" for p in cb.path), "not_captured")
                    yield op, cb, call
                except Failure as exc:
                    self.block("nested", exc)

    def invoke_wrapper(
        self, fn, source, shape, proof, family, *, virtual=False, depth=0, root=None
    ):
        if depth >= MAX_DEPTH:
            self.stats["depth_limit"] += 1
            return
        target = self.body(fn.name)
        for op, cb, inner in self.wrapper_sinks(fn):
            reads = required_reads(self, target, inner or op)
            for trial in self.complete(fn, shape, source.stmt_id, (cb,), reads, root=root):
                try:
                    current = self.enter(fn, trial, source.stmt_id, virtual=virtual, proof=proof)
                    if inner:
                        self.check(current, inner)
                        sub = self.selected(current, inner)
                        current = self.enter(
                            sub, self.shape(current, inner), inner.stmt_id, proof=current.proof
                        )
                    selected = self.selected(current, op)
                    need(selected.name == cb.name and selected.data == cb.data, "changed_capture")
                    transfer = self.declaration[current.unit.qualname]
                    evidence = receipt(
                        "closure-link", transfer.stmt_id, selected.name, "closure-retained"
                    )
                    result = self.consume(current, op, selected, family, proof=evidence)
                    if not result:
                        continue
                    if selected.data.lexical and selected.data.lexical.frame:
                        self.invoke_wrapper(
                            selected,
                            op,
                            self.shape(current, op),
                            result.proof,
                            family,
                            depth=depth + 1,
                        )
                    break
                except Failure as exc:
                    self.block("delivery", exc)

    def factories(self, u):
        if not u.param_sig:
            return
        for _op, raw in self.roles(u):
            if raw not in u.free_vars:
                continue
            owner = self.scope(u, raw)
            if not owner or owner is not self.owner(u) or not plain_formal(self, owner, raw):
                continue
            for activation in self.activations(owner, raw):
                try:
                    item = self.returned(activation)
                    need(
                        item.kind == "function" and item.name == u.qualname,
                        "unrelated_factory_exit",
                    )
                    host, producer = self.w.layout[activation.frame.site]
                    need(producer.target, "ignored_factory_result")
                    need(
                        self.defined(host, producer.target) is producer,
                        "overwritten_factory_result",
                    )
                    uses = self.uses.get((host.scope_id, producer.target), ())
                    for use in uses:
                        if (
                            terminal(use)
                            and use.func_var == producer.target
                            and self.call(host, use)
                        ):
                            need(
                                self.pos[producer.stmt_id] < self.pos[use.stmt_id],
                                "backward_factory",
                            )
                            env = self.source_ref(host)
                            self.check(env, use)
                            packet = self.shape(env, use)
                            need(not packet.open, "open_factory_consumer")
                            self.invoke_wrapper(item, use, packet, activation.proof, "factory")
                    exported = host.kind in (
                        ir.ScopeKind.MODULE,
                        ir.ScopeKind.CLASS,
                    ) and not producer.target.startswith("$")
                    for use in uses:
                        if (
                            isinstance(use, (ir.IRReturnStmt, ir.IRStoreAttr))
                            and self.pos[use.stmt_id] > self.pos[producer.stmt_id]
                        ):
                            exported = True
                    if exported:
                        self.invoke_wrapper(
                            item,
                            producer,
                            Shape((None,), Keywords(unknown=True)),
                            activation.proof,
                            "factory",
                            virtual=True,
                        )
                except Failure as exc:
                    self.block("factory", exc)

    def frozen_defaults(self, u):
        """A factory may freeze a callback by value in a nested definition."""
        owner = self.owner(u)
        if not owner or not owner.param_sig or u.scope_id not in self.formals:
            return
        defaults = self.formals[u.scope_id]
        decl = self.declaration[u.qualname]
        for op, raw in self.roles(u):
            source = defaults.get(raw)
            if not source:
                continue
            try:
                root, initial = simple_origin(self, owner, source, decl.stmt_id)
                need(initial is None and plain_formal(self, owner, root), "nonformal_snapshot")
            except Failure:
                continue
            for outer in self.activations(owner, root):
                try:
                    wrapper = self.returned(outer)
                    need(
                        wrapper.kind == "function"
                        and wrapper.name == u.qualname
                        and wrapper.data.lexical is outer,
                        "snapshot_return",
                    )
                    caller, make = self.w.layout[outer.frame.site]
                    need(
                        make.target and self.defined(caller, make.target) is make,
                        "unretained_snapshot",
                    )
                    issued = False
                    exports = []
                    for use in self.uses.get((caller.scope_id, make.target), ()):
                        if self.pos[use.stmt_id] <= self.pos[make.stmt_id]:
                            continue
                        if (
                            isinstance(use, (ir.IRReturnStmt, ir.IRStoreAttr))
                            and use.value_var == make.target
                        ):
                            exports.append(use)
                        if terminal(use) and use.func_var == make.target and self.call(caller, use):
                            issued = True
                            self.realize_default(
                                wrapper,
                                op,
                                raw,
                                use,
                                self.shape(self.source_ref(caller), use),
                                False,
                            )
                    if not issued and (
                        exports
                        or (
                            caller.kind in (ir.ScopeKind.MODULE, ir.ScopeKind.CLASS)
                            and not make.target.startswith("$")
                        )
                    ):
                        site = exports[0] if exports else make
                        self.realize_default(wrapper, op, raw, site, Shape(), True)
                except Failure as exc:
                    self.block("snapshot", exc)

    def realize_default(self, fn, op, role, source, shape, virtual):
        initial = shape.proof.hop("released-default", source.stmt_id, fn.name, "default-retained")
        env = self.enter(fn, shape, source.stmt_id, virtual=virtual, proof=initial)
        entry = self.formal(env, role, op.stmt_id)
        need(any(x.operation == "initial-default" for x in entry.path), "overridden_snapshot")
        selected = self.selected(env, op)
        need(sum(x.operation == "actual" for x in selected.path) >= 2, "uncaptured_snapshot")
        self.consume(env, op, selected, "snapshot")

    def decorators(self):
        for app, external in tuple(self.deliveries):
            try:
                item = app.result
                host, _ = self.w.layout[app.op.stmt_id]
                if host.kind is ir.ScopeKind.FUNCTION:
                    continue
                need(item.data.lexical is app.env, "decorator_not_closure")
                evidence = app.env.proof
                if external:
                    need(external.pos_args == ((app.op.target, False),), "decorator_delivery")
                    evidence = evidence.hop(
                        "passes-wrapper", external.stmt_id, item.name, "external-delivery"
                    )
                else:
                    observed = 0
                    for caller, call in self.possible_calls(app.op.target):
                        if observed >= MAX_FRAMES:
                            break
                        root = self.source_ref(caller)
                        try:
                            bound = self.selected(root, call)
                            if bound.name != item.name or bound.data.lexical is not app.env:
                                continue
                            observed += 1
                            self.check(root, call)
                            self.invoke_wrapper(
                                bound,
                                call,
                                self.shape(root, call),
                                evidence,
                                "decorator",
                                root=root,
                            )
                        except Failure as exc:
                            self.block("decorator-invoke", exc)
                    if observed:
                        continue
                prefix = ()
                if host.kind is ir.ScopeKind.CLASS:
                    proof = self.order(host.qualname).proof
                    obj = Token("instance", host.qualname).via(proof)
                    evidence = evidence.via(obj).hop(
                        "wrapper-receiver", app.op.stmt_id, host.qualname, "receiver-entry"
                    )
                    prefix = (obj,)
                self.invoke_wrapper(
                    item,
                    app.op,
                    Shape((*prefix, None), Keywords(unknown=True)),
                    evidence,
                    "decorator",
                    virtual=True,
                )
            except Failure as exc:
                self.block("apply", exc)

    def structural(self):
        self.seed_decorators()
        for _q, u in sorted(self.known.items()):
            if not u.param_sig or u.scope_id not in self._tree:
                continue
            self.direct(u)
            self.factories(u)
            self.frozen_defaults(u)
            self.fields(u)
        self.decorators()

    def scan(self, focus=None):
        if not self._finished:
            self.structural()
            self._finished = True
        self.stats["native_binds"] = self.stats["native_trials"]
        rows = sorted(self._rows.values(), key=lambda x: (x.caller, x.span, x.target, x.family))
        self.stats["routes"] = len(rows)
        self.stats["existential"] = sum("existential-arguments" in x.gaps for x in rows)
        self.stats["fully_shaped"] = len(rows) - self.stats["existential"]
        return tuple(r for r in rows if focus is None or r.statement in focus)
