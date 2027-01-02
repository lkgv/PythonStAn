"""Build immutable class entries and track later physical replacements."""

from __future__ import annotations

import ast
from collections import defaultdict
from typing import NamedTuple

from pythonstan.tcb_core.gates.indirection_v31.installation_hooks import (
    INSTALLERS,
    Hooks,
    Slot,
    anchored,
    text_key,
)
from pythonstan.tcb_core.gates.indirection_v31.installation_index import (
    SIMPLE,
    Failure,
    Shape,
    Token,
    _span,
    contains,
    first,
    ir,
    join,
    literals,
    need,
    terminal,
    unique,
)


class Change(NamedTuple):
    scope: object
    site: int
    item: Slot | None


class Slots(Hooks):
    def __init__(self, w):
        super().__init__(w)
        self.fields = {}
        self.labels = set()
        self.changes = defaultdict(list)
        self.blocked = set()
        self.mutations = []
        self.module_edits = set()
        self.edited = set()
        self.discovered = False

    def _save(self, item):
        key = item.owner, item.label
        if key in self.fields and self.fields[key] != item:
            self.blocked.add(key)
            self.record("multiple_installations")
            return
        self.fields[key] = item
        self.labels.add(item.label)
        self.stats["slot_" + item.mode] += 1

    def _field(self, c, name, stmt, value):
        unit = self.classes[c]
        op = self.defined(unit, name)
        need(op and contains(stmt, op), "field_binding")
        need(op.stmt_id not in unit.compiler_only_dispatch_ids, "generated_field")
        if terminal(op):
            need(isinstance(value, ast.Call) and _span(value) == _span(op), "field_call")
            obj = self.result(unit, op)
        elif isinstance(op, ir.IRCopyVar) and not op.may_read_unbound:
            obj = self.read(unit, op.source, op.stmt_id).hop(
                "field-alias", op.stmt_id, c + "." + name
            )
        else:
            return
        if obj.kind not in ("object", "property"):
            return
        self.order(c)
        site = op.stmt_id
        owner = Token("class", c).hop("owner", self.declaration[c].stmt_id, c)
        key = literals(name).hop("declared-key", site, name)
        producer = join(owner, key, obj).hop("class-field", site, c + "." + name)
        if obj.kind == "object":
            protocol = self.member(obj.name, "__set_name__")
            hidden = self.member(obj.name, "contribute_to_class")
            if protocol or hidden:
                method = protocol or hidden
                mode = "set-name" if protocol else "framework"
                try:
                    item = self.registration(
                        obj,
                        owner,
                        key,
                        method,
                        self.declaration[c].stmt_id,
                        mode=mode,
                        upstream=producer,
                    )
                except Failure as ex:
                    self.record(ex)
                    # A body may define a harmless __set_name__ and still have
                    # a direct descriptor. It cannot write a replacement.
                    if protocol:
                        if any(
                            isinstance(s, ir.IRStoreAttr)
                            and s.base_var != first(protocol.fn)
                            or terminal(s)
                            and s.func_var in ("setattr", "delattr")
                            for s in protocol.fn.stmts
                        ):
                            return
                        actor = self.method_frame(
                            protocol, obj, Shape((owner, key)), self.declaration[c].stmt_id
                        )
                        producer = producer.via(actor.proof, protocol.proof).uncertain(
                            "set-name-effects"
                        )
                    elif self._public_origin(c) & self._public_origin(obj.name):
                        return
                else:
                    self._save(item)
                    if item.label == name:
                        return
        label = "body-alias" if isinstance(op, ir.IRCopyVar) else "body"
        if obj.kind == "property":
            label = "property"
        self._save(self.make_slot(c, name, obj, label, site, proof=producer))

    def _decorated(self, decl):
        if not decl.op.decorator_vars:
            return
        entry = self.decorator(decl)
        if not entry or entry.key not in ("descriptor", "cached"):
            return
        fn = decl.scope
        need(
            self.known.get(fn.qualname) is fn and not decl.op.is_async and not decl.op.is_generator,
            "unsigned_getter",
        )
        fun = Token("function", fn.qualname).hop("getter-definition", decl.op.stmt_id, fn.qualname)
        action = entry.application.stmt_id
        carrier = join(entry.operand, fun).hop("install-decorator", action, entry.operand.name)
        if entry.key == "cached":
            mode = "lazy"
            if entry.operand.name != "functools.cached_property":
                mode = "external-lazy"
                carrier = carrier.uncertain("external-lazy-binding")
            value = (
                Token("cached", fn.qualname, data=(fun, None)).via(carrier).uncertain("cache-miss")
            )
        else:
            value = self.construct(entry.operand, Shape((fun,), proof=carrier), action)
            need(not self.first_owner(value.name, "__set_name__")[0], "custom_set_name")
            mode = "decorated"
        self._save(self.make_slot(decl.owner, decl.label, value, mode, action))

    def _post_value(self, u, write):
        raw = write.value
        site = write.site
        op, copies = self.origin(u, raw, site)
        if isinstance(op, ir.IRLoadSubscr):
            link = self.defined(u, op.base_var)
            if isinstance(link, ir.IRLoadAttr):
                need(link.attr_name == "__dict__" and self.attr(u, link), "unsigned_namespace")
                source = link.base_var
            elif terminal(link):
                need(
                    self.builtin(u, link.func_var, "vars")
                    and len(link.pos_args) == 1
                    and not link.pos_args[0][1]
                    and not link.kw_args
                    and self.call(u, link),
                    "unsigned_namespace",
                )
                source = link.pos_args[0][0]
            else:
                raise Failure("unsigned_namespace")
            owner = self.read(u, source, link.stmt_id)
            field = self.literal(u, op.index_var, op.stmt_id)
            need(anchored(owner) and text_key(field), "unknown_raw_entry")
            need(self.pos[link.stmt_id] < self.pos[op.stmt_id] and not copies, "mutable_raw_entry")
            item, _ = self.lookup(owner, u, op, field.data)
            need(item and item.owner == owner.name, "inherited_raw_entry")
            body = item.value.via(owner, field).hop("class-namespace", link.stmt_id, owner.name)
            return body.hop("raw-entry", op.stmt_id, item.label), "assign-alias"
        return self.read(u, raw, site), "assign"

    def _change(self, u, op):
        raw = (
            op.base_var
            if isinstance(op, ir.IRStoreAttr)
            else op.pos_args[0][0]
            if op.pos_args
            else None
        )
        if raw and raw not in self.params[u.scope_id]:
            base = self.resolve(u, raw, op.stmt_id)
            if base and base.kind in ("module", "external"):
                key = (
                    literals(op.attr_name)
                    if isinstance(op, ir.IRStoreAttr)
                    else self.literal(u, op.pos_args[1][0], op.stmt_id)
                    if len(op.pos_args) >= 2
                    else None
                )
                label = key.data if text_key(key) else "*"
                self.module_edits.add((base.name, label))
                self.mutations.append((base.name, label, op.stmt_id, "module-member"))
                return
        write = self._write(u, op)
        if not write:
            return
        c = write.owner.name
        if not text_key(write.label):
            self.mutations.append((c, "*", op.stmt_id, "unknown-name"))
            self.blocked.add((c, "*"))
            self.record("unbounded_class_edit")
            return
        label = write.label.data
        if label in ("__bases__", "__class__", "__getattribute__", "__setattr__", "__delattr__"):
            self.mutations.append((c, label, op.stmt_id, "protocol-edit"))
            self.blocked.add((c, "*"))
            self.record("class_protocol_edit")
            return
        self.edited.add((c, label))
        if not write.value or u.kind is not ir.ScopeKind.MODULE or not self._direct_action(u, op):
            self.mutations.append((c, label, op.stmt_id, "unordered-replacement"))
            self.blocked.add((c, label))
            self.record("unordered_class_edit")
            return
        item = None
        try:
            value, mode = self._post_value(u, write)
            proof = join(write.owner, write.label).hop("class-update", op.stmt_id, c + "." + label)
            item = self.make_slot(c, label, value, mode, op.stmt_id, proof=proof)
        except Failure as ex:
            self.record(ex)
        self.mutations.append(
            (c, label, op.stmt_id, "verified-update" if item else "opaque-update")
        )
        self.changes[c, label].append(Change(u, op.stmt_id, item))
        if item:
            self.labels.add(label)
            self.stats["slot_" + item.mode] += 1

    def _edits(self):
        rows = []
        for scope, op in self.calls:
            if op.func_var in ("setattr", "delattr"):
                rows.append((scope, op, None))
                continue
            if scope.kind is not ir.ScopeKind.MODULE:
                continue
            origin = self.defined(scope, op.func_var)
            if isinstance(origin, ir.IRLoadAttr) and origin.attr_name in INSTALLERS:
                rows.append((scope, op, origin))
        for targets in self.attrs.values():
            rows.extend((u, op, None) for u, op in targets)
        for u, op, at in sorted(rows, key=lambda x: (x[0].scope_id, self.pos[x[1].stmt_id])):
            try:
                if at:
                    item = self.explicit(u, op, at)
                    label = item.label
                    owner = item.owner
                    self.mutations.append((owner, label, op.stmt_id, "explicit-registration"))
                    self.edited.add((owner, label))
                    self.changes[owner, label].append(Change(u, op.stmt_id, item))
                    self.labels.add(label)
                    self.stats["slot_" + item.mode] += 1
                else:
                    self._change(u, op)
            except Failure as ex:
                if at:
                    self.record(ex)
        for mod, tree in self.lens.modules.items():
            for node in ast.walk(tree):
                if (
                    not isinstance(node, ast.Attribute)
                    or not isinstance(node.ctx, ast.Del)
                    or not isinstance(node.value, ast.Name)
                ):
                    continue
                try:
                    actor = self.resolve(self.mods[mod], node.value.id, None)
                except Failure:
                    continue
                if actor and actor.kind in ("module", "external"):
                    self.module_edits.add((actor.name, node.attr))
                if anchored(actor):
                    self.blocked.add((actor.name, node.attr))
                    self.record("deleted_member")

    def module_intact(self, proof):
        if not self.module_edits:
            return
        actions = {
            "import",
            "external-import",
            "external-member",
            "qualified",
            "receiver-c3",
            "declaration",
            "getter-definition",
        }
        for step in proof.path:
            if step.operation not in actions:
                continue
            container, _, key = step.symbol.rpartition(".")
            need(
                (container, key) not in self.module_edits
                and (container, "*") not in self.module_edits,
                "module_replacement",
            )

    def discover(self):
        if self.discovered:
            return
        self.discovered = True
        for (c, key), rows in sorted(self.assignments.items()):
            field = unique(rows)
            if not field or not isinstance(field[1], (ast.Name, ast.Call)):
                continue
            try:
                self._field(c, key, *field)
            except Failure as ex:
                self.record(ex)
        for (_c, key), decls in sorted(self.declarations.items()):
            decl = unique(decls)
            if not decl or key not in self.atoms and key not in self.attrs:
                continue
            try:
                self._decorated(decl)
            except Failure as ex:
                self.record(ex)
        self._edits()
        self.stats["blocked_entries"] = len(self.blocked)
        self.stats["body_entries"] = len(self.fields)
        self.stats["field_names"] = len(self.labels)
        self.stats["edits"] = sum(map(len, self.changes.values()))

    def _untouched(self, owner, label):
        need(
            (owner, "*") not in self.blocked and (owner, label) not in self.blocked,
            "unknown_replacement",
        )

    def changes_at(self, owner, label, u, op):
        self._untouched(owner, label)
        edits = self.changes.get((owner, label))
        if not edits:
            return None
        need(len({edit.scope.scope_id for edit in edits}) == 1, "competing_modules")
        mod = edits[0].scope
        if mod is u:
            edits = [e for e in edits if self.pos[e.site] < self.pos[op.stmt_id]]
        else:
            need(
                mod.module_qualname in (u.module_qualname, self.classes[owner].module_qualname),
                "unrelated_module_edit",
            )
        return edits[-1] if edits else None

    def lookup(self, actor, u, op, label):
        plan = self.order(actor.name)
        proof = join(actor, plan.proof)
        for edge in plan.proof.path:
            if edge.operation == "metaclass" and edge.symbol in self.meta_edits:
                _, edits = self.meta_edits[edge.symbol]
                need(label not in edits, "metaclass_replacement")
        if actor.kind == "object":
            intercept = "__setattr__" if isinstance(op, ir.IRStoreAttr) else "__getattribute__"
            need(not self.first_owner(actor.name, intercept)[0], "instance_intercept")
        for c in plan.names:
            if c in SIMPLE:
                continue
            if c not in self.classes:
                proof = proof.uncertain("external-lookup")
                continue
            if actor.kind == "class":
                meta = self.declaration[c].metaclass_var
                if meta:
                    origin = self.resolve(
                        self.owner(self.classes[c]), meta, self.declaration[c].stmt_id
                    )
                    if origin and origin.kind == "class":
                        need(not self.first_owner(origin.name, label)[0], "metaclass_shadow")
            edit = self.changes_at(c, label, u, op)
            if edit:
                need(edit.item, "overwritten")
                if edit.scope is not u:
                    proof = proof.uncertain("module-initialized")
                return edit.item, proof.hop("latest-write", edit.site, c + "." + label)
            item = self.fields.get((c, label))
            if item:
                return item, proof
            if self.writes.get((self.classes[c].scope_id, label)):
                raise Failure("ordinary_shadow")
        raise Failure("absent_member")
