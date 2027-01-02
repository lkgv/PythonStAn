"""Check a single registration and its local installation statement."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import NamedTuple

from pythonstan.tcb_core.gates.indirection_v31.installation_index import (
    SIMPLE,
    Failure,
    Shape,
    Token,
    _span,
    first,
    formals,
    ir,
    join,
    literals,
    need,
    receipt,
    terminal,
    unique,
)
from pythonstan.tcb_core.gates.indirection_v31.installation_values import Values

PROTOCOLS = ("contribute_to_class", "__set_name__")
INSTALLERS = (*PROTOCOLS, "add_to_class")
METHOD_MODES = ("function", "classmethod", "staticmethod")


@dataclass(frozen=True, slots=True)
class Slot:
    owner: str
    label: str
    role: str
    value: Token
    mode: str
    site: int
    carrier: Token | None = None


class Write(NamedTuple):
    owner: Token
    label: Token | None
    value: str | None
    site: int


def anchored(item):
    return item and item.kind == "class"


def text_key(item):
    return (
        item
        and item.kind == "literal"
        and type(item.data) is str
        and item.data
        and item.data.isidentifier()
    )


def exact_args(op, size):
    return (
        terminal(op)
        and len(op.pos_args) == size
        and not any(star for _, star in op.pos_args)
        and not op.kw_args
    )


class Hooks(Values):
    def __init__(self, w):
        super().__init__(w)
        self.root_packages = {}

    def _direct_action(self, u, op):
        """Only top-level effects, outside loops and conditional branches."""
        if u.kind is ir.ScopeKind.MODULE:
            n = self.lens.modules[u.module_qualname]
        elif u.kind is ir.ScopeKind.FUNCTION:
            decl = self.declaration.get(u.qualname)
            n = unique(self.func_spans.get((u.module_qualname, _span(decl)), ())) if decl else None
        else:
            n = None
        if not n:
            return False
        for stmt in n.body:
            if isinstance(stmt, (ast.Raise, ast.Return)) and _span(stmt)[0] <= _span(op)[0]:
                return False
            if terminal(op) and isinstance(stmt, ast.Expr) and _span(stmt.value) == _span(op):
                return True
            if isinstance(op, ir.IRStoreAttr) and isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                ts = stmt.targets if isinstance(stmt, ast.Assign) else (stmt.target,)
                if len(ts) == 1 and isinstance(ts[0], ast.Attribute) and _span(ts[0]) == _span(op):
                    return True
        return False

    def _write(self, u, op, frame=None):
        site = op.stmt_id
        if isinstance(op, ir.IRStoreAttr):
            actor = self.read(u, op.base_var, site, frame)
            if not anchored(actor):
                return None
            need(self.attr(u, op), "store_layout")
            label = literals(op.attr_name).hop("attribute-name", site, op.attr_name)
            return Write(actor, label, op.value_var, site)
        if (
            terminal(op)
            and op.func_var in ("setattr", "delattr")
            and op.pos_args
            and not op.pos_args[0][1]
        ):
            actor = self.read(u, op.pos_args[0][0], site, frame)
            if not anchored(actor):
                return None
            if (
                not self.builtin(u, op.func_var, op.func_var)
                or not self.call(u, op)
                or not exact_args(op, 3 if op.func_var == "setattr" else 2)
            ):
                return Write(actor, None, None, site)
            label = self.literal(u, op.pos_args[1][0], site, frame)
            return Write(
                actor, label, op.pos_args[2][0] if op.func_var == "setattr" else None, site
            )
        return None

    def _public_origin(self, c):
        if c not in self.root_packages:
            self.root_packages[c] = frozenset(
                q.partition(".")[0]
                for q in self.order(c).names
                if q not in self.classes
                and q not in SIMPLE
                and "." in q
                and q.partition(".")[0] not in ("typing", "abc", "collections", "builtins")
            )
        return self.root_packages[c]

    def external_hook(self, carrier, method, owner, write):
        """Require a visible same-package base on both sides and a real
        super call forwarding the same owner and field to the same hook.
        """
        need(self._public_origin(owner) & self._public_origin(carrier.name), "unrelated_framework")
        need(self._public_origin(owner) & self._public_origin(method.owner), "framework_origin")
        fn = method.fn
        need(len(formals(fn)) >= 3, "register_roles")
        _, arg, key = formals(fn)[:3]
        links = []
        for op in fn.stmts:
            if not exact_args(op, 2) or self.pos[op.stmt_id] >= self.pos[write.site]:
                continue
            lookup = self.defined(fn, op.func_var)
            if not isinstance(lookup, ir.IRLoadAttr) or lookup.attr_name != method.label:
                continue
            parent = self.defined(fn, lookup.base_var)
            if not exact_args(parent, 0) or not self.builtin(fn, parent.func_var, "super"):
                continue
            if not self.call(fn, parent) or not self.call(fn, op) or not self.attr(fn, lookup):
                continue
            if not self._direct_action(fn, op):
                continue
            if not self.pos[parent.stmt_id] < self.pos[lookup.stmt_id] < self.pos[op.stmt_id]:
                continue
            (o, oa), (k, ka) = (self.root(fn, raw, op.stmt_id) for raw, _ in op.pos_args)
            if (o, k) != (arg, key):
                continue
            chain = self.order(carrier.name).names
            suffix = chain[chain.index(method.owner) + 1 :]
            need(
                any(p not in SIMPLE and p not in self.classes for p in suffix),
                "missing_framework_super",
            )
            need(not self.member(carrier.name, method.label, after=method.owner), "internal_super")
            links.append(
                join(oa, ka)
                .hop("super", parent.stmt_id, method.owner)
                .hop("super-member", lookup.stmt_id, method.label)
                .hop("framework-forward", op.stmt_id, method.label, "framework-super")
            )
        proof = unique(links)
        need(proof, "framework_forwarding")
        return proof

    def make_slot(self, owner, label, value, mode, site, *, carrier=None, proof=None):
        need(owner in self.classes and label and label.isidentifier(), "slot_identity")
        need(not label.startswith("__") or label.endswith("__"), "private_field")
        self.order(owner)
        if value.kind == "object":
            need(
                self.first_owner(value.name, "__get__")[0]
                or self.first_owner(value.name, "__set__")[0],
                "not_descriptor",
            )
            role = "descriptor"
        elif value.kind in ("cached", "property"):
            role = value.kind
        elif value.kind in METHOD_MODES:
            need(
                mode in ("assign", "assign-alias", "set-name", "register", "add-to-class"),
                "ordinary_method",
            )
            need(value.data is None, "bound_callable")
            fn = self.known.get(value.name)
            decl = self.declaration.get(value.name)
            need(
                fn
                and isinstance(decl, ir.IRFuncDef)
                and not decl.is_async
                and not decl.is_generator,
                "unsigned_install",
            )
            role = "method"
        else:
            raise Failure("unimplemented_value")
        marker = value.via(proof).hop(
            "installation", site, owner + "." + label, "member-interference"
        )
        return Slot(owner, label, role, marker, mode, site, carrier)

    def registration(self, carrier, owner, name, method, site, *, mode, upstream):
        need(carrier.kind == "object" and anchored(owner) and text_key(name), "register_types")
        need(method and method.binding == "method" and method.label in PROTOCOLS, "register_method")
        fn = method.fn
        roles = formals(fn)
        need(len(roles) >= 3 and first(fn) == roles[0], "register_roles")
        plan = self.order(owner.name)
        proof = join(upstream, plan.proof, carrier, owner, name, method.proof)
        param = Shape((owner, name))
        hidden = mode in ("framework", "set-name")
        if hidden:
            decl = self.declaration[fn.qualname]
            origin = decl.stmt_id
            frame = self.method_frame(method, carrier, param, origin)
            marker = "set-name-shape" if mode == "set-name" else "registration-shape"
            activation = "automatic-set-name" if mode == "set-name" else "external-bootstrap"
            # A feasible packet is not evidence of a physical framework call.
            proof = proof.hop(marker, origin, fn.qualname).hop(
                activation, site, owner.name + "." + name.data, activation
            )
        else:
            frame = self.method_frame(method, carrier, param, site)
            proof = proof.via(frame.proof)
        need(
            frame.get(first(fn)) is carrier
            and frame.get(roles[1]) is owner
            and frame.get(roles[2]) is name,
            "register_binding",
        )
        writers = []
        for op in fn.stmts:
            if isinstance(op, ir.IRStoreAttr):
                base = op.base_var
            elif terminal(op) and op.func_var in ("setattr", "delattr") and op.pos_args:
                base = op.pos_args[0][0]
            else:
                continue
            if self.root(fn, base, op.stmt_id)[0] != roles[1]:
                continue
            write = self._write(fn, op, frame)
            need(write and text_key(write.label) and write.value, "unknown_hook_write")
            need(
                self._direct_action(fn, op) and write.owner.name == owner.name,
                "unconditional_hook_write",
            )
            if isinstance(op, ir.IRCallStmt):
                key_root, key_proof = self.root(fn, op.pos_args[1][0], op.stmt_id)
                if key_root:
                    need(key_root == roles[2], "unlinked_field_name")
                    proof = proof.via(key_proof).hop(
                        "registration-key", op.stmt_id, write.label.data
                    )
                else:
                    need(
                        mode == "set-name" and write.label.data != name.data, "unlinked_field_name"
                    )
            else:
                need(mode == "set-name" and write.label.data != name.data, "unlinked_field_name")
            writers.append(write)
        write = unique(writers)
        need(
            write and (mode == "set-name" or write.label.data == name.data), "ambiguous_hook_write"
        )
        if mode == "framework":
            proof = proof.via(self.external_hook(carrier, method, owner.name, write))
        value = self.read(fn, write.value, write.site, frame, carrier=carrier)
        if value.kind == "object":
            linked = value is carrier or (
                value.name == carrier.name
                and value.data is carrier.data
                and any(
                    x.operation == "actual" and x.symbol == fn.qualname + "." + first(fn)
                    for x in value.path
                )
            )
            firstpath = [
                x
                for x in value.path
                if x.operation == "actual" and x.symbol == fn.qualname + "." + first(fn)
            ]
            if mode == "framework":
                need(linked or firstpath, "unlinked_registration")
        proof = proof.via(write.owner, write.label).hop(
            "register", write.site, fn.qualname, "registration-return"
        )
        return self.make_slot(
            owner.name, write.label.data, value, mode, write.site, carrier=carrier, proof=proof
        )

    def _forwarded_registration(self, u, op, owner, key, carrier):
        helper = self.member(owner.name, "add_to_class")
        need(helper and helper.binding == "classmethod", "unsigned_add_to_class")
        fn = helper.fn
        params = formals(fn)
        need(len(params) >= 3, "add_to_class_signature")
        outer = self.method_frame(helper, owner, Shape((key, carrier)), op.stmt_id)
        need(
            outer.get(params[0]).name == owner.name
            and outer.get(params[1]) is key
            and outer.get(params[2]) is carrier,
            "wrong_helper_roles",
        )
        links = []
        for inner in fn.stmts:
            if not exact_args(inner, 2) or not self._direct_action(fn, inner):
                continue
            at = self.defined(fn, inner.func_var)
            if (
                not isinstance(at, ir.IRLoadAttr)
                or at.attr_name != "contribute_to_class"
                or not self.attr(fn, at)
            ):
                continue
            if self.root(fn, at.base_var, at.stmt_id)[0] != params[2]:
                continue
            if (
                tuple(self.root(fn, raw, inner.stmt_id)[0] for raw, _ in inner.pos_args)
                != params[:2]
            ):
                continue
            links.append((at, inner))
        link = unique(links)
        need(link, "unlinked_helper")
        at, inner = link
        method = self.member(carrier.name, "contribute_to_class")
        proof = join(owner, key, carrier, helper.proof, outer.proof).hop(
            "add-to-class", at.stmt_id, at.attr_name
        )
        return self.registration(
            carrier, owner, key, method, inner.stmt_id, mode="add-to-class", upstream=proof
        )

    def explicit(self, u, op, at):
        need(exact_args(op, 2) and self.call(u, op) and self.attr(u, at), "registration_packet")
        need(self._direct_action(u, op), "conditional_registration")
        base = self.read(u, at.base_var, at.stmt_id)
        if at.attr_name == "add_to_class":
            need(anchored(base), "wrong_add_to_class_owner")
            key = self.literal(u, op.pos_args[0][0], op.stmt_id)
            actor = self.read(u, op.pos_args[1][0], op.stmt_id)
            need(text_key(key) and actor.kind == "object", "wrong_add_to_class_packet")
            return self._forwarded_registration(u, op, base, key, actor)
        need(base.kind == "object" and at.attr_name in PROTOCOLS, "not_carrier")
        owner = self.read(u, op.pos_args[0][0], op.stmt_id)
        key = self.literal(u, op.pos_args[1][0], op.stmt_id)
        method = self.member(base.name, at.attr_name)
        upstream = receipt("registration-lookup", at.stmt_id, at.attr_name)
        return self.registration(
            base, owner, key, method, op.stmt_id, mode="register", upstream=upstream
        )
