"""Finite argument packets retained at every transfer through a callback."""

from __future__ import annotations

import ast
import json
from dataclasses import replace

from pythonstan.tcb_core.gates.indirection_v31.callbackgraph.callback_index import (
    MAX_PACKETS,
    MAX_POS,
    Code,
    Env,
    Failure,
    Function,
    Keywords,
    Place,
    Shape,
    Signed,
    Token,
    _span,
    contains,
    ir,
    join,
    literal,
    names,
    need,
    own,
    possible,
    receipt,
    scalar,
    terminal,
)
from pythonstan.tcb_core.gates.indirection_v31.deferred_shapes import Local


def packlabel(shape):
    return json.dumps([len(shape.pos), [key for key, _ in shape.kw.items]], separators=(",", ":"))


def ref(env, raw, before):
    return Token("place", raw, data=Place(env, before))


def inserted(body, target):
    """A store must dominate on a continuation path reaching the consumer."""
    for st in body:
        if st is target:
            return True
        if isinstance(st, ast.Try) and inserted(st.body, target):
            if st.finalbody or st.orelse:
                return False
            if all(h.body and isinstance(h.body[-1], (ast.Return, ast.Raise)) for h in st.handlers):
                return True
    return False


def required_reads(s, u, call):
    # Extra keys needed for a straight-line mapping subscript on entry.
    key = u.param_sig.kwarg_name
    if not key:
        return frozenset()
    out = set()
    for op in s.uses.get((u.scope_id, key), ()):
        if s.pos[op.stmt_id] >= s.pos[call.stmt_id]:
            continue
        if isinstance(op, ir.IRLoadSubscr) and op.base_var == key:
            n = s.defined(u, op.index_var)
            if isinstance(n, ir.IRAssignConst) and type(n.lit_val) is str:
                out.add(n.lit_val)
    return frozenset(out)


class Operands(Local):
    def __init__(self, index, env):
        super().__init__(index, env.unit, env.frame)
        self.env = env

    def force(self, obj, d):
        if obj.kind == "place":
            need(d > 0, "spread_depth")
            last = obj.data
            v = Operands(self.s, last.host).value(obj.name, last.before, True, d - 1)
            return v.via(obj)
        return super().force(obj, d)

    def _ordinary(self, raw, before, pack, d):
        s, u = self.s, self.u
        op = s.defined(u, raw)
        if isinstance(op, ir.IRAssignConst) and (
            before is None or s.pos[op.stmt_id] < s.pos[before]
        ):
            return literal(op.lit_val).hop("literal", op.stmt_id, type(op.lit_val).__name__)
        if not pack:
            return ref(self.env, raw, before)
        if raw in u.free_vars:
            host = s.scope(u, raw)
            outer = s.owner_env(self.env, host)
            need(
                outer
                and outer.frame
                and raw in s.params.get(host.scope_id, ())
                and not s.written(host, raw),
                "unlinked_captured_pack",
            )
            actual = s.formal(outer, raw, None)
            decl = s.declaration[u.qualname]
            return self.force(actual, d - 1).hop(
                "captured-pack", decl.stmt_id, host.qualname + "." + raw, "captured-container"
            )
        if raw in s.params.get(u.scope_id, ()):
            need(not s.written(u, raw, before), "modified_pack")
            if self.frame:
                return self.force(s.formal(self.env, raw, before), d - 1)
            sig = u.param_sig
            site = s.declaration[u.qualname].stmt_id
            # Only variadic formals have a guaranteed tuple/mapping shape.
            if sig.vararg_name == raw:
                return Token("tuple", raw, data=(None,)).hop(
                    "source-pack", site, u.qualname + ".*" + raw
                )
            if sig.kwarg_name == raw:
                forbidden = frozenset((*sig.pos_or_kw_params, *sig.kwonly_params))
                return Token("mapping", raw, data=Keywords(unknown=True, absent=forbidden)).hop(
                    "source-pack", site, u.qualname + ".**" + raw
                )
            raise Failure("unlinked_aggregate")
        if (
            isinstance(op, ir.IRCopyVar)
            and op.may_read_unbound
            and op.source in s.params.get(u.scope_id, ())
        ):
            return self.value(op.source, op.stmt_id, True, d - 1).hop("copy", op.stmt_id, op.target)
        if isinstance(op, ir.IRLoadSubscr):
            index = s.defined(u, op.index_var)
            if (
                isinstance(index, ir.IRAllocObj)
                and index.alloc_kind == "slice"
                and len(index.elem_vars) == 3
            ):
                base = self.value(op.base_var, op.stmt_id, True, d - 1)
                need(base.kind == "tuple" and None not in base.data, "unknown_slice")
                values = []
                for arg in index.elem_vars:
                    item = s.defined(u, arg)
                    need(
                        isinstance(item, ir.IRAssignConst)
                        and (item.lit_val is None or type(item.lit_val) is int),
                        "dynamic_slice",
                    )
                    values.append(item.lit_val)
                possible(values[2] != 0, "zero_slice_step")
                return base._replace(data=base.data[slice(*values)]).hop(
                    "slice-packet", op.stmt_id, repr(tuple(values))
                )
        v = super()._ordinary(raw, before, pack, d)
        need(v.kind in ("literal", "mapping", "tuple"), "unlinked_aggregate")
        return v

    def key(self, raw, before, d):
        obj = self.value(raw, before, False, d - 1)
        if obj.kind == "place":
            obj = self.s.force(obj)
        need(obj.kind == "literal", "unknown_keyword_label")
        possible(type(obj.data) is str, "non_string_keyword")
        return obj.data, obj

    def mapping_effects(self, raw, before, value, d):
        u, s = self.u, self.s
        tree = s.tree(u)
        for use in s.uses.get((u.scope_id, raw), ()):
            if s.pos[use.stmt_id] >= s.pos[before]:
                continue
            if isinstance(use, ir.IRLoadSubscr) and use.base_var == raw:
                optional = self.optional_lookup(tree, use, before)
                if optional:
                    value = value.via(optional)
                    continue
                key, k = self.key(use.index_var, use.stmt_id, d)
                possible(value.data.state(key) is True, "missing_packet_read")
                value = value.via(k).hop("requires-key", use.stmt_id, key)
            elif isinstance(use, ir.IRStoreSubscr) and use.base_var == raw:
                targets = [
                    n
                    for n in own(tree)
                    if isinstance(n, ast.Assign)
                    and len(n.targets) == 1
                    and isinstance(n.targets[0], ast.Subscript)
                    and isinstance(n.targets[0].value, ast.Name)
                    and n.targets[0].value.id == raw
                    and (_span(n.targets[0]) == _span(use) or _span(n) == _span(use))
                ]
                need(
                    len(targets) == 1 and inserted(tree.body, targets[0]),
                    "conditional_packet_write",
                )
                key, k = self.key(use.index_var, use.stmt_id, d)
                actual = self.value(use.value_var, use.stmt_id, False, d - 1)
                data = value.data.combine(Keywords(((key, actual),)), overlay=True)
                value = (
                    value._replace(data=data)
                    .via(k)
                    .hop("packet-replace", use.stmt_id, key, "continuation")
                )
            elif (
                isinstance(use, ir.IRLoadAttr)
                and use.base_var == raw
                and use.attr_name in {"get", "keys", "items", "values", "copy"}
            ):
                continue
            elif isinstance(use, ir.IRLoadAttr) and use.base_var == raw and use.attr_name == "pop":
                actions = s.uses.get((u.scope_id, use.target), ())
                need(len(actions) == 1, "mapping_pop_alias")
                call = actions[0]
                need(
                    terminal(call)
                    and call.func_var == use.target
                    and len(call.pos_args) in (1, 2)
                    and not call.kw_args
                    and not any(star for _, star in call.pos_args)
                    and s.call(u, call)
                    and s.pos[call.stmt_id] < s.pos[before],
                    "mapping_pop_signature",
                )
                need(
                    any(
                        isinstance(st, (ast.Assign, ast.Expr)) and st.value is s.call(u, call)
                        for st in tree.body
                    ),
                    "conditional_pop",
                )
                key, k = self.key(call.pos_args[0][0], call.stmt_id, d)
                possible(len(call.pos_args) == 2 or value.data.state(key) is True, "invalid_pop")
                value = (
                    value._replace(data=value.data.without(key))
                    .via(k)
                    .hop("packet-pop", call.stmt_id, key)
                )
            elif terminal(use) and any(k is None and v == raw for k, v in use.kw_args):
                need(
                    not any(x == raw for x, _ in use.pos_args)
                    and not any(k and x == raw for k, x in use.kw_args),
                    "packet_escape",
                )
            elif isinstance(use, ir.IRJumpCond):
                continue
            elif type(use).__name__ == "IRBinOp" and getattr(use.op, "name", "") in (
                "IN",
                "NOT_IN",
            ):
                continue
            else:
                raise Failure("packet_escape")
        return value

    def optional_lookup(self, tree, lookup, before):
        # An empty list generated by an optional lookup may bypass a block
        # of reads. Mutations and escapes are checked independently.
        s, u = self.s, self.u
        consumer = s.w.layout[before][1]
        for branch in tree.body:
            if (
                not isinstance(branch, ast.If)
                or branch.orelse
                or not isinstance(branch.test, ast.Name)
            ):
                continue
            if not contains(branch, lookup) or _span(branch)[2:] >= _span(consumer)[:2]:
                continue
            name = branch.test.id
            result = s.defined(u, name)
            if not terminal(result) or result.func_var != "$opaque_ListComp":
                continue
            candidates = [
                a.value
                for a in tree.body
                if isinstance(a, ast.Assign)
                and isinstance(a.value, ast.ListComp)
                and _span(a.value) == _span(result)
                and len(a.value.generators) == 1
            ]
            if len(candidates) != 1:
                continue
            source = candidates[0].generators[0].iter
            if (
                not isinstance(source, ast.Call)
                or not isinstance(source.func, ast.Attribute)
                or source.func.attr != "get"
            ):
                continue
            if (
                len(source.args) != 2
                or not isinstance(source.args[1], (ast.List, ast.Tuple))
                or source.args[1].elts
            ):
                continue
            jump = s.site(u, branch, ir.IRJumpCond)
            if jump.cond_var != name or s.pos[result.stmt_id] >= s.pos[jump.stmt_id]:
                continue
            return receipt("empty-iteration", result.stmt_id, name, "empty-iteration").hop(
                "skip-lookup", jump.stmt_id, name
            )
        return None

    def effects(self, raw, before, value, d):
        if self.u.param_sig and raw == self.u.param_sig.kwarg_name and value.kind == "mapping":
            return self.mapping_effects(raw, before, value, d)
        if self.u.param_sig and raw == self.u.param_sig.vararg_name and value.kind == "tuple":
            return value
        return super().effects(raw, before, value, d)

    def shape(self, op):
        shape = super().shape(op)
        need(shape.pos.count(None) <= 1, "multiple_unknown_positional")
        if shape.open:
            # Do not complete an unresolved value from a call, attribute, nested
            # display, mutation, ordinary formal, or a different lexical frame.
            need(not self.frame and self.u.param_sig, "unproved_pack")
            sig = self.u.param_sig
            if None in shape.pos:
                need(
                    [raw for raw, star in op.pos_args if star] == [sig.vararg_name], "unproved_star"
                )
            if shape.kw.unknown:
                need(
                    [raw for key, raw in op.kw_args if key is None] == [sig.kwarg_name],
                    "unproved_spread",
                )
                need(
                    not any(
                        p.operation in ("mapping-update", "packet-replace")
                        for p in shape.proof.path
                    ),
                    "open_modified_pack",
                )
        # Fixed positional and named operands are fully identified by the call
        # site and the ordered packet. The selected callback has its own proof.
        proof = shape.proof._replace(
            path=tuple(
                p for p in shape.proof.path if p.operation not in ("operand", "keyword", "literal")
            )
        )
        if not shape.open:
            proof = proof.hop("packet", op.stmt_id, packlabel(shape))
        return replace(shape, proof=proof)


class Packets(Signed):
    def shape(self, env, op):
        return Operands(self, env).shape(op)

    def formal(self, env, raw, before):
        u = env.unit
        need(
            env.frame and env.frame.fn is u and raw in self.params.get(u.scope_id, ()),
            "ungrounded_formal",
        )
        need(not self.written(u, raw, before), "rewritten_formal")
        actual = env.frame.get(raw)
        need(actual, "missing_operand")
        declaration = self.declaration[u.qualname]
        if actual.kind == "value" and actual.name == "default":
            initial = self.formals[u.scope_id].get(raw)
            need(initial, "default_source")
            lexical = env.outer or self.source_ref(self.owner(u))
            actual = ref(lexical, initial, declaration.stmt_id).hop(
                "initial-default", declaration.stmt_id, u.qualname + "." + raw, "default-retained"
            )
        return actual.hop("actual", env.frame.site, u.qualname + "." + raw)

    def complete(self, fn, shape, site, extra=(), reads=(), root=None):
        """Enumerate finite concrete operands and bind the same ones at each hop."""
        if not shape.open:
            yield shape
            return
        need(None not in shape.pos or shape.pos.count(None) == 1, "correlated_packet")
        fns = [
            self.signature(fn),
            *(self.signature(t) for t in extra if t and t.kind == "function"),
        ]
        need(1 <= len(fns) <= 12, "packet_targets_bound")
        upper = shape.minimum
        if None in shape.pos:
            upper = max(shape.minimum, min(MAX_POS, sum(max(0, x.fixed) for x in fns)))
        count = 0
        for n in range(shape.minimum, upper + 1):
            pos = shape.with_count(n)
            mandatory = self.native_binder._required(fns[0], n, shape.kw)
            mandatory.update(set(reads) - shape.kw.names)
            variants = [frozenset(mandatory)]
            if shape.kw.unknown:
                for target in fns[1:]:
                    for k in range(max(0, min(target.fixed, MAX_POS)) + 1):
                        needed = self.native_binder._required(target, k, shape.kw)
                        variants.append(frozenset(mandatory | needed))
            else:
                variants = [frozenset()]
            for labels in sorted(set(variants), key=lambda x: (len(x), sorted(x))):
                if labels.intersection(shape.kw.absent):
                    continue
                if count >= MAX_PACKETS:
                    self.stats["packet_limit"] += 1
                    return
                count += 1
                kw = (*shape.kw.items, *((key, scalar("trial-keyword")) for key in sorted(labels)))
                draft = Shape(pos, Keywords(kw), shape.proof)
                proof = shape.proof
                if root:
                    outer = self.verify_root(root, shape, n, labels, site)
                    origin = self.declaration[root.unit.qualname]
                    proof = proof.hop("outer-plan", origin.stmt_id, packlabel(outer))
                proof = proof.hop("finite-packet", site, packlabel(draft), "existential-arguments")
                self.stats["packet_trials"] += 1
                yield replace(draft, proof=proof)

    def verify_root(self, root, shape, n, labels, site):
        """Show that the actual outer *args/**kwargs could contain this trial."""
        sig = root.unit.param_sig
        need(sig and not root.frame, "unlinked_variadic_host")
        pos = tuple(scalar("outer-value") for _ in (*names(root.unit), *range(n - shape.minimum)))
        supplied = set(sig.kwonly_params) | set(labels)
        need(not supplied.intersection(set(sig.pos_or_kw_params)), "consumed_keywords")
        keys = tuple((key, scalar("outer-value")) for key in sorted(supplied))
        # The fixed operands are opaque. Their origins are checked separately
        # when selected as a callback, receiver, selector or captured value.
        outer = Shape(pos, Keywords(keys))
        self.native_binder.bind(Function(root.unit, None), outer, site)
        return outer

    def signature(self, fn):
        need(fn.kind == "function" and isinstance(fn.data, Code), "unsigned_callable")
        return Function(self.body(fn.name), fn.data.receiver)

    def enter(self, fn, shape, site, *, virtual=False, proof=None):
        need(not shape.open, "open_entry")
        call = self.signature(fn)
        if fn.data.prefix:
            p = fn.data.prefix
            need(not p.open, "open_partial")
            shape = Shape(
                (*p.pos, *shape.pos),
                p.kw.combine(shape.kw, overlay=True),
                join(p.proof, shape.proof).hop("partial-merge", site, fn.name, "partial-state"),
            )
        if call.receiver is not None and call.fixed < 0:
            need(call.signature.vararg_name, "missing_receiver_slot")
            shape = replace(
                shape,
                pos=(call.receiver, *shape.pos),
                proof=shape.proof.hop("receiver-prefix", site, call.name),
            )
            call = Function(call.scope, None)
        frame = self.native_binder.bind(call, shape, site)
        need(not frame.open and frame.fn is call.scope, "open_entry")
        if virtual:
            evidence = shape.proof.hop("entry-plan", site, fn.name, "virtual-entry")
        else:
            evidence = frame.proof
        if call.scope.scope_id in self.controlled:
            evidence = evidence.uncertain("control-flow")
        evidence = evidence.via(proof, fn)
        frame = replace(frame, proof=evidence)
        return Env(call.scope, fn.data.lexical, frame, evidence)
