"""Explicit invocation of a locally defined function returned by a factory.

Property evaluation is only an intermediate transfer. The nomination is
always the physical IRCallStmt where the released callback is invoked.
"""

from __future__ import annotations

import ast

from pythonstan.tcb_core.gates.indirection_v31.callbackgraph.callback_flow import Flow
from pythonstan.tcb_core.gates.indirection_v31.callbackgraph.callback_index import (
    Code,
    Failure,
    Shape,
    Token,
    _span,
    ir,
    join,
    need,
    receipt,
    simple,
    terminal,
    unique,
)


class Released(Flow):
    def __init__(self, w):
        super().__init__(w)
        self._properties = {}
        self._factory_labels = set()
        self._getter_labels = set()
        self._index_returns()

    def _index_returns(self):
        for u in self.known.values():
            if not u.param_sig or u.scope_id not in self._tree:
                continue
            ret = unique(self.returns.get(u.scope_id, ()))
            if not ret:
                continue
            if not any(isinstance(st, ir.IRFuncDef) for st in u.stmts):
                continue
            decl = self.declaration[u.qualname]
            owner = self.owner(u)
            if decl.decorator_vars and owner and owner.kind is ir.ScopeKind.CLASS:
                self._properties[owner.qualname, decl.target_var] = u
                self._getter_labels.add(decl.target_var)
            self._factory_labels.update(self.labels(decl.target_var))

    def getter(self, base, lookup):
        need(base.kind == "instance", "getter_receiver")
        name = lookup.attr_name
        order = self.order(base.name)
        need(
            not any("__getattribute__" in self.w.index.writes.get(c, ()) for c in order.names),
            "intercepted_property",
        )
        holder = next((c for c in order.names if name in self.w.index.writes.get(c, ())), None)
        u = self._properties.get((holder, name))
        need(u and self.body(u.qualname) is u, "getter_not_selected")
        decl = self.declaration[u.qualname]
        owner = self.owner(u)
        options = self.writes.get((owner.scope_id, name), ())
        need(
            len(options) == 2 and options[0] is decl and len(decl.decorator_vars) == 1,
            "getter_replaced",
        )
        actual = unique(self.decorations(owner, decl))
        need(
            actual and options[1] is actual and not decl.is_async and not decl.is_generator,
            "invalid_access_protocol",
        )
        decorator = decl.decorator_vars[0]
        node = self.tree(u)
        need(
            len(node.decorator_list) == 1 and _span(node.decorator_list[0]) == _span(actual),
            "getter_layout",
        )
        if decorator == "property" and simple(node.decorator_list[0]) == "property":
            need(self.builtin(owner, "property"), "shadowed_property")
            kind = "builtins.property"
            evidence = join()
        else:
            ev = self.read(self.source_ref(owner), decorator, decl.stmt_id)
            need(
                ev.kind == "stdlib" and ev.name == "functools.cached_property", "unsupported_getter"
            )
            kind = ev.name
            evidence = ev.uncertain("cache-entry")
        need(not self.field_stores(base.name, name), "competing_getter_value")
        selected = self.w.member(base.name, name, action="read")
        need(
            selected and selected.scope is u and selected.binding == "property",
            "getter_selection_disagreement",
        )
        proof = join(base, order.proof, evidence).hop("getter-definition", decl.stmt_id, u.qualname)
        proof = proof.hop("getter-install", actual.stmt_id, kind, "member-interference")
        fn = Token("function", u.qualname, data=Code(self.source_ref(owner), base)).via(proof)
        entry = self.enter(
            fn, Shape(), lookup.stmt_id, proof=receipt("getter-read", lookup.stmt_id, name)
        )
        result = self.returned(entry)
        need(result.kind == "function" and result.data.lexical is entry, "nonclosure_property")
        return result

    def attribute(self, base, op, u):
        if base.kind == "instance" and op.attr_name in self._getter_labels:
            first_owner = next(
                (
                    c
                    for c in self.order(base.name).names
                    if op.attr_name in self.w.index.writes.get(c, ())
                ),
                None,
            )
            if (first_owner, op.attr_name) in self._properties:
                need(
                    op.attr_name
                    not in self.rebound_attrs.get((u.module_qualname, op.base_var), ()),
                    "getter_shadow",
                )
                return self.getter(base, op)
        return super().attribute(base, op, u)

    def release_origin(self, env, op):
        u = env.unit
        raw = op.func_var
        chain = []
        before = op.stmt_id
        for _ in range(8):
            if raw in self.params[u.scope_id] or raw in u.free_vars:
                return
            st = self.defined(u, raw)
            if not st or self.pos[st.stmt_id] >= self.pos[before]:
                return
            if isinstance(st, ir.IRCopyVar):
                chain.append(st)
                raw = st.source
                before = st.stmt_id
                continue
            if isinstance(st, ir.IRLoadAttr):
                if st.attr_name not in self._getter_labels:
                    return
                kind = "property-return"
            elif terminal(st):
                n = self.call(u, st)
                if not n or st.stmt_id in self.app_sites:
                    return
                key = n.func.attr if isinstance(n.func, ast.Attribute) else simple(n.func)
                if key not in self._factory_labels:
                    return
                kind = "factory-return"
            else:
                return
            if any(x.may_read_unbound for x in chain):
                # A compiler copy can be conservative after an unrelated branch.
                # Require the assignment to occur before entry to that branch.
                need(
                    u.param_sig
                    and any(
                        isinstance(a, (ast.Assign, ast.AnnAssign))
                        and a.value
                        and _span(a.value) == _span(st)
                        and _span(a)[2:] <= _span(op)[:2]
                        for a in self.tree(u).body
                    ),
                    "conditional_release",
                )
            value = self.read(env, raw, before)
            need(
                value.kind == "function" and not value.data.receiver and not value.data.prefix,
                "release_not_plain",
            )
            lexical = value.data.lexical
            need(
                lexical and lexical.frame and lexical.frame.site == st.stmt_id,
                "not_factory_product",
            )
            target = self.body(value.name)
            need(
                self.owner(target) is lexical.unit
                and self.known.get(lexical.unit.qualname) is lexical.unit,
                "nonlocal_factory_result",
            )
            decl = self.declaration[value.name]
            need(decl and not decl.is_async, "async_closure")
            proof = receipt("released-code", decl.stmt_id, value.name, "closure-retained")
            for captured in sorted(target.free_vars):
                owner = self.scope(target, captured)
                need(owner is lexical.unit, "escaping_capture")
                need(captured not in self.hazards.get(owner.module_qualname, ()), "mutable_capture")
                if captured in self.params[owner.scope_id]:
                    need(not self.written(owner, captured), "changed_capture")
                    self.formal(lexical, captured, None)
                    proof = proof.hop(
                        "capture-argument", st.stmt_id, owner.qualname + "." + captured
                    )
                else:
                    source = self.rooted(owner, captured, decl.stmt_id)
                    proof = proof.hop("capture-value", source.stmt_id, captured, "captured-value")
            for use in self.uses.get((u.scope_id, raw), ()):
                if not self.pos[st.stmt_id] < self.pos[use.stmt_id] < self.pos[op.stmt_id]:
                    continue
                if isinstance(use, ir.IRStoreAttr) and use.base_var == raw:
                    raise Failure("released_code_replacement")
            for link in reversed(chain):
                need(
                    link.target not in self.hazards.get(u.module_qualname, ()),
                    "release_alias_rebound",
                )
                proof = proof.hop("copy", link.stmt_id, link.target)
            return kind, value.via(proof)
        return None

    def releases(self):
        for u, op in self.terminal_calls:
            env = self.source_ref(u)
            try:
                related = self.release_origin(env, op)
                if not related:
                    continue
                kind, fn = related
                self.consume(env, op, fn, kind)
            except Failure as exc:
                self.block("release", exc)

    def structural(self):
        super().structural()
        self.releases()
