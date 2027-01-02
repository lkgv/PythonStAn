"""Produce conditional installed-member access and call proposals."""

from __future__ import annotations

import re
from collections import Counter
from typing import NamedTuple

from pythonstan.tcb_core.gates import witness_routes_v31 as native
from pythonstan.tcb_core.gates.indirection_v31.deferred_binding import scalar
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.sketch_site_v31 import norm

from pythonstan.tcb_core.gates.indirection_v31.installation_index import (
    Failure,
    Frame,
    Shape,
    Token,
    _span,
    first,
    ir,
    join,
    literals,
    need,
    qlast,
    terminal,
    unique,
)
from pythonstan.tcb_core.gates.indirection_v31.installation_inputs import Inputs

ACCESS = "installed_access"
CALL = "installed_call"
MAX_ROUTES = 4096
ACCESS_LIMIT = 128
GENERATED = frozenset(
    {
        "alias",
        "copy",
        "operand",
        "positional-spread",
        "keyword-spread",
        "mapping-copy",
        "source-argument",
        "producer",
        "unpack",
        "selector",
        "consumer-object",
        "keyword",
        "sequence-copy",
    }
)
TMP = re.compile(r"\$(ir|tmp|block|decorator)_([0-9]+)(?:_\d+)?")


def channel(row):
    return ACCESS if row.family.startswith("Installed.access.") else CALL


def stable_path(w, path):
    """Normalize compiler-private variables by their lexical owner only."""
    ids = {}
    concrete = {(p.site, p.symbol) for p in path if p.operation == "receiver-c3"}
    for action, site, label in path:
        if action == "declaration" and (site, label) in concrete:
            continue
        if action in GENERATED:
            parent, sep, name = label.rpartition(".")
            match = TMP.fullmatch(name)
            if match:
                scope = parent if sep else w.layout[site][0].qualname
                i = ids.setdefault((scope, name), len(ids))
                label = f"{parent}{sep}$local_{match[1]}_{i}"
        yield Step(action, site, label)


def access_reason(w, row):
    """Structural sanity for one implicit descriptor attempt, before replay."""
    if not row.path or len(row.path) > ACCESS_LIMIT or row.statement not in w.layout:
        return "unlinked"
    host, stmt = w.layout[row.statement]
    if (
        not isinstance(stmt, (ir.IRLoadAttr, ir.IRStoreAttr))
        or host.qualname != row.caller
        or _span(stmt) != row.span
        or stmt.stmt_id in host.compiler_only_dispatch_ids
    ):
        return "location"
    if channel(row) != ACCESS or row.level != "structural":
        return "family"
    if not (native.symbol(norm(row.caller)) and native.symbol(norm(row.target))):
        return "symbol"
    if any(len(w.keys.get(k, ())) != 1 or k in w.lens.ambiguous for k in (row.target, row.caller)):
        return "unknown"
    target = w.keys[row.target][0]
    if target.kind is not ir.ScopeKind.FUNCTION or not target.param_sig:
        return "nonfunction"
    if "member-interference" not in row.gaps or not native.signed_target(row):
        return "unsigned"
    if set(row.gaps).intersection(
        {
            "unknown-unpack",
            "empty-unpack",
            "open-keywords",
            "open-positional",
            "existential-arguments",
        }
    ):
        return "arity"
    links = {}
    for step in row.path:
        if step.site not in w.layout:
            return "link"
        scope, op = w.layout[step.site]
        if scope.module_qualname in w.tainted or not native.symbol(norm(scope.module_qualname)):
            return "foreign"
        if step.operation in {"open-bind", "open-arity", "assume-empty", "possible-bind"}:
            return "arity"
        links.setdefault(step.operation, []).append(step)
        if step.operation in GENERATED and TMP.fullmatch(step.symbol.rpartition(".")[2]):
            return "unstable"

    def last(name):
        return unique([x for x in links.get(name, ()) if x.site == row.statement])

    kind = "read" if isinstance(stmt, ir.IRLoadAttr) else "write"
    name = last("access-name")
    receiver = last("access-receiver")
    target_link = last("implicit-" + kind)
    if (
        not name
        or name.symbol != stmt.attr_name
        or not receiver
        or not target_link
        or target_link.symbol != row.target
    ):
        return "protocol"
    if (
        receiver.symbol not in w.keys
        or len(w.keys[receiver.symbol]) != 1
        or w.keys[receiver.symbol][0].kind is not ir.ScopeKind.CLASS
    ):
        return "receiver"
    if not any(s.symbol == receiver.symbol for s in links.get("receiver-c3", ())):
        return "order"
    role = last("access-role")
    if (
        not role
        or role.symbol not in ("object", "class")
        or kind == "write"
        and role.symbol != "object"
    ):
        return "role"
    installed = unique(
        [s for s in links.get("installation", ()) if s.symbol.rpartition(".")[2] == stmt.attr_name]
    )
    if not installed:
        return "missing_installation"
    if not any(
        s.symbol == installed.symbol.rpartition(".")[0] for s in links.get("receiver-c3", ())
    ):
        return "install_owner"
    if not any(
        s.symbol == row.target
        and isinstance(w.layout[s.site][1], ir.IRFuncDef)
        and w.layout[s.site][1].child_scope_id == target.scope_id
        for k in ("method", "getter-definition", "declaration")
        for s in links.get(k, ())
    ):
        return "declaration"
    if not row.family.endswith("." + kind):
        return "direction"
    if row.family.startswith("Installed.access.framework."):
        if not {"external-bootstrap", "framework-super"}.issubset(row.gaps):
            return "bootstrap_gap"
        if not all(
            v in links
            for v in (
                "framework-forward",
                "register",
                "registration-shape",
                "external-bootstrap",
                "class-field",
            )
        ):
            return "bootstrap_link"
    return None


class Batch(NamedTuple):
    rows: tuple
    stats: Counter


class Search(Inputs):
    def __init__(self, w):
        super().__init__(w)
        self.receipts = {}
        self.pending = {}
        self.long = []
        self.scanned = False
        self.rejections = self.reasons

    def emit(self, u, op, target, family, proof):
        self.module_intact(proof)
        path = tuple(stable_path(self.w, proof.path))
        implicit = family.startswith("Installed.access.")
        if len(path) > 64 and implicit:
            self.stats["access_over_64"] += 1
        if len(path) > (ACCESS_LIMIT if implicit else 64):
            self.long.append((op.stmt_id, target, family, path))
            self.stats["path_limit"] += 1
            return
        if len(self.receipts) >= MAX_ROUTES:
            self.stats["route_limit"] += 1
            return
        gaps = set(proof.gaps)
        if u.kind is ir.ScopeKind.FUNCTION:
            gaps.add("host-entry")
        row = Candidate(
            u.qualname,
            target,
            _span(op),
            op.stmt_id,
            family,
            "structural",
            path,
            tuple(sorted(gaps)),
        )
        reason = access_reason(self.w, row) if implicit else native.reason(self.w, row)
        if reason or not native.signed_target(row):
            self.stats["rejected_" + (reason or "unsigned")] += 1
            return
        self.receipts.setdefault(row, row)

    def _protocol(self, c, key):
        for owner in self.order(c).names:
            if owner in self.classes:
                self._untouched(owner, key)
                need((owner, key) not in self.edited, "changed_protocol")
                if self.writes.get((self.classes[owner].scope_id, key)):
                    break
        return self.member(c, key)

    def _not_shadowed(self, u, op, actor, item):
        if actor.kind != "object" or isinstance(op, ir.IRStoreAttr) or item.role == "property":
            return
        if item.role == "descriptor" and (
            self._protocol(item.value.name, "__set__")
            or self._protocol(item.value.name, "__delete__")
        ):
            return
        for p in self.order(actor.name).names:
            for writer, store in self.selfstores.get((p, item.label), ()):
                if (
                    qlast(writer.qualname) == "__init__"
                    and self._direct_action(writer, store)
                    and writer is not u
                ):
                    raise Failure("instance_install")
        for writer, store in self.attrs.get(item.label, ()):
            if (
                writer is u
                and store.base_var == op.base_var
                and self.pos[store.stmt_id] < self.pos[op.stmt_id]
            ):
                raise Failure("already_shadowed")
        if item.role == "cached":
            for reader, load in self.atoms[item.label]:
                if (
                    reader is u
                    and load.base_var == op.base_var
                    and self.pos[load.stmt_id] < self.pos[op.stmt_id]
                ):
                    raise Failure("earlier_cache_read")

    def _access(self, u, op, actor, item, source):
        read = isinstance(op, ir.IRLoadAttr)
        site = op.stmt_id
        self._not_shadowed(u, op, actor, item)
        proof = (
            join(source, item.value, actor)
            .hop("access-name", site, item.label)
            .hop("access-receiver", site, actor.name)
            .hop("access-role", site, actor.kind)
        )
        role = item.role
        if not read:
            need(actor.kind == "object", "class_assignment")
        if role == "method":
            need(read, "method_overwrite")
            return None, proof
        operation = "read" if read else "write"
        if role == "descriptor":
            key = "__get__" if read else "__set__"
            m = self._protocol(item.value.name, key)
            need(m and m.binding == "method", "unknown_protocol")
            if read:
                obj = literals(None) if actor.kind == "class" else actor
                operands = (obj, Token("class", actor.name))
                if actor.kind == "object" and not self._protocol(item.value.name, "__set__"):
                    proof = proof.uncertain("instance-shadow")
            else:
                operands = (actor, scalar(op.value_var))
                proof = proof.hop("source-argument", site, op.value_var)
            native_frame = self.method_frame(m, item.value, Shape(operands), site)
            fn = m.fn
            proof = proof.via(m.proof, native_frame.proof).hop("descriptor", site, item.value.name)
        else:
            need(role in ("property", "cached") and actor.kind == "object", "noninstance_getter")
            fnval = item.value.data[0 if read else 1]
            need(fnval and fnval.kind == "function" and fnval.data is None, "unbound_getter")
            fn = self.known.get(fnval.name)
            decl = self.declaration.get(fnval.name)
            need(
                fn
                and isinstance(decl, ir.IRFuncDef)
                and not decl.is_generator
                and not decl.is_async,
                "getter_declaration",
            )
            shape = Shape() if read else Shape((scalar(op.value_var),))
            native_frame = self.bind(fn, actor, shape, site)
            if item.mode == "external-lazy":
                # Signature compatibility is measurable. An unseen imported
                # wrapper does not establish an invocation of this getter.
                self.module_intact(proof)
                note = proof.via(fnval).hop(
                    "lazy-shape", site, fn.qualname, "unverified-lazy-wrapper"
                )
                note = note.hop("unresolved-read", site, item.label, "host-entry")
                row = Candidate(
                    u.qualname,
                    fn.qualname,
                    _span(op),
                    site,
                    "Pending.external-lazy.read",
                    "diagnostic",
                    tuple(stable_path(self.w, note.path)),
                    note.gaps,
                )
                self.pending.setdefault(row, row)
                return None, note
            proof = proof.via(fnval, native_frame.proof).hop("backing-function", site, fn.qualname)
            if not read:
                proof = proof.hop("source-argument", site, op.value_var)
        proof = proof.hop("implicit-" + operation, site, fn.qualname)
        self.emit(u, op, fn.qualname, "Installed.access." + item.mode + "." + operation, proof)
        return native_frame, proof

    def _captured(self, item, getter):
        """Only a return of the descriptor or its unique captured constructor
        argument is projected into a subsequent explicit call.
        """
        fn = getter.fn
        need(fn.scope_id not in self.controlled and first(fn), "conditional_projection")
        ret = unique(self.returns.get(fn.scope_id, ()))
        need(ret, "getter_return")
        root, chain = self.root(fn, ret.value_var, ret.stmt_id)
        if root == first(fn):
            return item.value.via(chain).hop(
                "getter-return", ret.stmt_id, item.value.name, "getter-return"
            )
        frame = item.value.data
        need(
            frame
            and isinstance(frame, Frame)
            and frame.fn
            and first(frame.fn)
            and frame.fn.scope_id not in self.controlled,
            "unsigned_capture",
        )
        load, copies = self.origin(fn, ret.value_var, ret.stmt_id)
        need(
            isinstance(load, ir.IRLoadAttr)
            and load.base_var == first(fn)
            and not copies
            and self.attr(fn, load),
            "getter_value",
        )
        keys = self.order(item.value.name).names
        need(not self.first_owner(item.value.name, load.attr_name)[0], "capture_descriptor")
        need(
            not self.first_owner(item.value.name, "__getattribute__")[0]
            and not self.first_owner(item.value.name, "__setattr__")[0],
            "capture_intercept",
        )
        rows = [(u, s) for p in keys for u, s in self.selfstores.get((p, load.attr_name), ())]
        stored = unique(rows)
        need(
            stored and stored[0] is frame.fn and self._direct_action(frame.fn, stored[1]),
            "nonunique_capture",
        )
        store = stored[1]
        formal, aliases = self.root(frame.fn, store.value_var, store.stmt_id)
        actor = frame.get(formal)
        need(
            actor
            and actor.kind == "object"
            and actor.name in self.classes
            and formal != first(frame.fn),
            "unresolved_capture",
        )
        if item.carrier:
            need(
                actor.name == item.carrier.name and actor.data is item.carrier.data,
                "unmatched_registration",
            )
        return (
            actor.via(aliases)
            .hop("capture", store.stmt_id, store.attr_name)
            .hop("capture-load", load.stmt_id, load.attr_name, "captured-state")
            .hop("getter-return", ret.stmt_id, actor.name, "getter-return")
        )

    def _uses(self, u, load):
        if self.defined(u, load.target) is not load:
            return ()
        return tuple(
            s
            for s in self.uses.get((u.scope_id, load.target), ())
            if self.pos[load.stmt_id] < self.pos[s.stmt_id]
            and s.stmt_id not in u.compiler_only_dispatch_ids
        )

    def _invoke(self, u, load, context, method, fn, mode, proof):
        for site in self._uses(u, load):
            if not terminal(site) or site.func_var != load.target:
                continue
            try:
                shape = self.shape(u, site)
                if method == "classmethod":
                    receiver = Token("class", context.name)
                elif method == "staticmethod" or context.kind == "class":
                    receiver = None
                else:
                    receiver = context
                packet = self.bind(fn, receiver, shape, site.stmt_id, allow_open=True)
                linked = proof.via(packet.proof).hop("installed-call", site.stmt_id, fn.qualname)
                self.emit(u, site, fn.qualname, "Installed.call." + mode, linked)
            except Failure as ex:
                self.record(ex)

    def _projection(self, u, op, actor, item, returned, proof):
        if item.role == "method":
            fn = self.known[item.value.name]
            self._invoke(u, op, actor, item.value.kind, fn, item.mode, proof)
        if item.role != "descriptor":
            return
        for load in self._uses(u, op):
            if (
                not isinstance(load, ir.IRLoadAttr)
                or load.base_var != op.target
                or not self.attr(u, load)
            ):
                continue
            if not any(
                terminal(use) and use.func_var == load.target for use in self._uses(u, load)
            ):
                continue
            try:
                obj = self._captured(item, returned)
                need(not self.first_owner(obj.name, "__getattribute__")[0], "projected_intercept")
                m = self._protocol(obj.name, load.attr_name)
                need(m, "unknown_manager_method")
                link = proof.via(obj, m.proof).hop(
                    "manager-member", load.stmt_id, m.fn.qualname, "instance-shadow"
                )
                self._invoke(u, load, obj, m.binding, m.fn, "captured", link)
            except Failure as ex:
                self.record(ex)

    def process(self, u, op):
        need(self.attr(u, op), "unknown_attribute_location")
        actor = self.input_actor(u, op)
        need(actor.kind in ("object", "class") and actor.name in self.classes, "not_nominal")
        item, closure = self.lookup(actor, u, op, op.attr_name)
        need(item, "missing_slot")
        self.stats["linked_slots"] += 1
        returned, proof = self._access(u, op, actor, item, closure)
        if isinstance(op, ir.IRLoadAttr):
            self._projection(u, op, actor, item, returned, proof)

    def scan(self, focus=None, *, route=None):
        if not self.scanned:
            self.discover()
            for label in sorted(self.labels):
                for collection in (self.atoms, self.attrs):
                    for u, op in collection.get(label, ()):
                        self.stats["access_candidates"] += 1
                        try:
                            self.process(u, op)
                        except Failure as ex:
                            self.record(ex)
            self.stats["candidates"] = len(self.receipts)
            self.stats["diagnostics"] = len(self.pending)
            self.scanned = True
        return tuple(
            sorted(
                r
                for r in self.receipts
                if (focus is None or r.statement in focus)
                and (route is None or channel(r) == route)
            )
        )


def project(world, focus=None, *, route=None):
    s = Search(world)
    rows = s.scan(focus, route=route)
    return Batch(rows, s.stats)


def scan(world, focus=None, *, route=None):
    return project(world, focus, route=route).rows
