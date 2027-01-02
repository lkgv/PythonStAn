"""Replay ordinary formals, literal packs and dictionary overlays by IR site."""

from __future__ import annotations

import ast

from pythonstan.tcb_core.gates.indirection_v31.deferred_binding import (
    LIMIT,
    Failure,
    Keywords,
    Shape,
    need,
    possible,
    receipt,
    scalar,
)
from pythonstan.tcb_core.gates.indirection_v31.p03_support import (
    Token,
    _span,
    first,
    ir,
    terminal,
    unique,
)


class Local:
    """Read one lexical activation. Stored attributes come from one capture only."""

    def __init__(self, index, unit, frame=None, fields=None):
        self.s = index
        self.u = unit
        self.frame = frame
        self.fields = fields or {}
        self.reading = set()

    def _ordinary(self, raw, before, pack, d):
        s, u = self.s, self.u
        formal = raw in s.params.get(u.scope_id, ())
        if formal:
            if s.writes.get((u.scope_id, raw)):
                need(not s.written(u, raw, before), "reassigned_formal")
            if self.frame:
                need(self.frame.fn is u, "foreign_entry")
                v = self.frame.get(raw)
                if v:
                    proof = v.hop("actual", self.frame.site, u.qualname + "." + raw)
                    return self.force(proof, d) if pack else proof
            return scalar(raw)
        op = s.defined(u, raw)
        if op and s.pos[op.stmt_id] >= s.pos[before]:
            op = None
        if isinstance(op, ir.IRAssignConst):
            return Token("literal", type(op.lit_val).__name__, data=op.lit_val).hop(
                "literal", op.stmt_id, type(op.lit_val).__name__
            )
        if isinstance(op, ir.IRCopyVar):
            if op.may_read_unbound:
                need(self.frame and self.frame.get(op.source) is not None, "unbound_copy")
            return self.value(op.source, op.stmt_id, pack, d - 1).hop("copy", op.stmt_id, op.target)
        if (
            isinstance(op, ir.IRLoadAttr)
            and op.base_var == first(u)
            and op.attr_name in self.fields
        ):
            need(not s.writes.get((u.scope_id, first(u))), "holder_reassigned")
            value = self.fields[op.attr_name]
            if pack:
                value = self.force(value, d - 1)
                action = "load-pack"
            else:
                action = "load-field"
            return value.hop(action, op.stmt_id, op.attr_name)
        if self.frame and first(u):
            recv = self.frame.get(first(u))
            if recv and recv.kind == "instance" and isinstance(recv.data, tuple):
                if isinstance(op, ir.IRLoadAttr) and op.base_var == first(u):
                    if op.attr_name == "__class__":
                        return (
                            Token("class", recv.name)
                            .via(recv)
                            .hop("runtime-class", op.stmt_id, recv.name)
                        )
                    stored = dict(recv.data).get(op.attr_name)
                    if stored:
                        return stored.via(recv).hop(
                            "selector-load", op.stmt_id, op.attr_name, "selector-state"
                        )
                if (
                    terminal(op)
                    and op.func_var == "type"
                    and op.pos_args == ((first(u), False),)
                    and not op.kw_args
                ):
                    builtin = s.symbol(u, op.func_var, op.stmt_id)
                    if builtin and builtin.kind == "builtin":
                        return (
                            Token("class", recv.name)
                            .via(recv)
                            .hop("runtime-class", op.stmt_id, recv.name)
                        )
        if isinstance(op, ir.IRLoadSubscr):
            base = self.value(op.base_var, op.stmt_id, True, d - 1)
            key = self.value(op.index_var, op.stmt_id, False, d - 1)
            if key.kind == "literal" and base.kind in ("tuple", "mapping"):
                if base.kind == "mapping":
                    if type(key.data) is not str:
                        return scalar(raw)
                    state = base.data.state(key.data)
                    possible(state is not False, "missing_carrier_key")
                    if state is None:
                        return scalar(raw)
                    value = dict(base.data.items)[key.data]
                else:
                    if type(key.data) is not int or None in base.data:
                        return scalar(raw)
                    possible(-len(base.data) <= key.data < len(base.data), "missing_carrier_index")
                    value = base.data[key.data]
                if pack:
                    value = self.force(value, d - 1)
                return value.via(base, key).hop("pack-member", op.stmt_id, key.name)
            return scalar(raw)
        if isinstance(op, ir.IRAllocObj) or terminal(op):
            # A nested dictionary may itself be an ordinary argument. Its
            # keys matter only when a later physical expression expands it.
            if not pack:
                return Token("delayed", raw, data=(self, before)).hop("operand", op.stmt_id, raw)
            if isinstance(op, ir.IRAllocObj):
                if op.alloc_kind in ("tuple", "list"):
                    return self.sequence(op, d - 1)
                if op.alloc_kind == "dict":
                    return self.mapping(op, d - 1)
                return scalar(raw)
            if op.func_var == "$opaque_Dict":
                return self.mapping(op, d - 1)
            if op.func_var == "$opaque_Starred":
                return self.starred(op, d - 1)
            if op.func_var in ("dict", "tuple", "list"):
                symbol = s.symbol(u, op.func_var, op.stmt_id)
                need(
                    symbol and symbol.kind == "builtin" and symbol.name == op.func_var,
                    "shadowed_aggregate",
                )
                if op.func_var == "dict":
                    return self.dictionary(op, d - 1)
                possible(
                    not any(k is not None for k, _ in op.kw_args)
                    and sum(not star for _, star in op.pos_args) <= 1,
                    "sequence_arity",
                )
                need(
                    not op.kw_args and not any(star for _, star in op.pos_args), "dynamic_sequence"
                )
                source = (
                    self.expand_pos(op.pos_args[0][0], op.stmt_id, d - 1)
                    if op.pos_args
                    else Token("tuple", op.func_var, data=())
                )
                return source.hop("sequence-copy", op.stmt_id, op.func_var)
            fn = s.defined(u, op.func_var)
            if (
                isinstance(fn, ir.IRLoadAttr)
                and fn.attr_name == "copy"
                and not op.pos_args
                and not op.kw_args
            ):
                data = self.expand_map(fn.base_var, fn.stmt_id, d - 1)
                return data.hop("mapping-copy", op.stmt_id, fn.base_var)
            return scalar(raw)
        try:
            value = s.symbol(u, raw, before)
        except Failure:
            value = None
        if value:
            return value
        return scalar(raw)

    def value(self, raw, before, pack=False, d=20):
        key = raw, before, pack
        need(d > 0 and key not in self.reading, "expression_cycle")
        self.reading.add(key)
        try:
            value = self._ordinary(raw, before, pack, d)
            if pack and value.kind in ("mapping", "tuple"):
                value = self.effects(raw, before, value, d - 1)
            return value
        finally:
            self.reading.remove(key)

    def force(self, obj, d):
        if obj.kind != "delayed":
            return obj
        local, before = obj.data
        value = local.value(obj.name, before, True, d - 1)
        return value.via(obj)

    def expand_pos(self, raw, before, d):
        value = self.value(raw, before, True, d - 1)
        if value.kind == "tuple":
            return value
        if value.kind == "mapping":
            # A positional mapping expansion iterates keys. An unresolved
            # mapping still contributes at least its mandatory keys.
            items = tuple(Token("literal", "str", data=k) for k, _ in value.data.items)
            if value.data.unknown:
                items = (None, *(scalar("mapping-key") for _ in items))
            return Token("tuple", "mapping-keys", data=items).via(value)
        if value.kind == "literal":
            possible(type(value.data) in (str, bytes), "non_iterable_star")
            need(len(value.data) <= LIMIT, "positional_bound")
            seq = tuple(scalar("element") for _ in value.data)
            return Token("tuple", "literal-star", data=seq).via(value)
        return Token("tuple", "unknown-star", data=(None,)).via(value).uncertain("unproved-starred")

    def expand_map(self, raw, before, d):
        value = self.value(raw, before, True, d - 1)
        if value.kind == "mapping":
            return value
        possible(value.kind not in ("literal", "tuple"), "non_mapping_spread")
        return (
            Token("mapping", "unknown-mapping", data=Keywords(unknown=True))
            .via(value)
            .uncertain("unproved-mapping")
        )

    def starred(self, op, d):
        need(len(op.pos_args) == 1 and not op.pos_args[0][1] and not op.kw_args, "bad_starred_item")
        return self.expand_pos(op.pos_args[0][0], op.stmt_id, d - 1).hop(
            "starred-element", op.stmt_id, "*"
        )

    def sequence(self, op, d):
        need(len(op.elem_vars) <= LIMIT, "positional_bound")
        seq = []
        holes = set()
        proof = receipt("pos-pack", op.stmt_id, op.alloc_kind)
        for raw in op.elem_vars:
            source = self.s.defined(self.u, raw)
            if terminal(source) and source.func_var == "$opaque_Starred":
                v = self.starred(source, d - 1)
                if None in v.data:
                    key = self._spread_key(v, source.pos_args[0][0])
                    need(key not in holes, "correlated_positional_spread")
                    holes.add(key)
                seq.extend(v.data)
            else:
                v = self.value(raw, op.stmt_id, False, d - 1)
                seq.append(v)
            proof = proof.via(v)
        return Token("tuple", op.alloc_kind, data=tuple(seq)).via(proof)

    def key(self, raw, before, d):
        key = self.value(raw, before, False, d - 1)
        need(key.kind == "literal", "unknown_keyword_label")
        possible(type(key.data) is str, "non_string_keyword")
        return key.data, key

    def mapping(self, op, d):
        tag = op.stmt_id
        if isinstance(op, ir.IRAllocObj):
            need(len(op.key_vars) == len(op.elem_vars) <= LIMIT, "mapping_shape")
            pairs = zip(op.key_vars, op.elem_vars, strict=True)
        else:
            # The compiler emits all key expressions first, followed by the
            # values, for dictionary displays containing ** unpacking.
            node = unique(self.s.dict_spans.get((self.u.module_qualname, _span(op)), ()))
            need(
                isinstance(node, ast.Dict)
                and not op.kw_args
                and not any(flag for _, flag in op.pos_args),
                "mapping_layout",
            )
            labels = [k for k in node.keys if k is not None]
            raws = [v for v, _ in op.pos_args]
            need(len(raws) == len(labels) + len(node.values) <= 2 * LIMIT, "mapping_layout")
            keys = iter(raws[: len(labels)])
            pairs = []
            for n, value, name in zip(node.keys, node.values, raws[len(labels) :], strict=True):
                raw = next(keys) if n else None
                for expr, field in ((n, raw), (value, name)):
                    if not expr:
                        continue
                    if isinstance(expr, ast.Name):
                        need(expr.id == field, "mapping_layout")
                    else:
                        actual = self.s.defined(self.u, field)
                        need(actual and _span(actual) == _span(expr), "mapping_layout")
                pairs.append((raw, name))
        proof = receipt("mapping-pack", tag, "dict")
        mapping = Keywords()
        for key, val in pairs:
            if key is None:
                value = self.expand_map(val, tag, d - 1)
                mapping = mapping.combine(value.data, overlay=True)
                proof = proof.via(value)
            else:
                label, source = self.key(key, tag, d - 1)
                value = self.value(val, tag, False, d - 1)
                extra = Keywords(((label, value),))
                mapping = mapping.combine(extra, overlay=True)
                proof = proof.via(source, value)
        return Token("mapping", "dict", data=mapping).via(proof)

    def _spread_key(self, value, raw):
        # A repeated unknown expansion is correlated. The positional and
        # keyword completion search does not pretend that it is independent.
        origins = tuple((p.site, p.symbol) for p in value.path if p.operation == "store-field")
        if origins:
            return ("stored", origins)
        actual = tuple((p.site, p.symbol) for p in value.path if p.operation == "actual")
        return ("actual", actual) if actual else ("raw", raw)

    def keywords(self, op, d):
        mapping = Keywords()
        holes = set()
        proof = Token("proof", "keywords")
        for key, raw in op.kw_args:
            if key is None:
                source = self.expand_map(raw, op.stmt_id, d - 1)
                if source.data.unknown:
                    key_origin = self._spread_key(source, raw)
                    need(key_origin not in holes, "correlated_keyword_spread")
                    holes.add(key_origin)
                mapping = mapping.combine(source.data)
                proof = proof.via(source).hop("keyword-spread", op.stmt_id, raw)
            else:
                source = self.value(raw, op.stmt_id, False, d - 1)
                mapping = mapping.combine(Keywords(((key, source),)))
                proof = proof.via(source).hop("keyword", op.stmt_id, key)
        return mapping, proof

    def dictionary(self, op, d):
        possible(len([x for x in op.pos_args if not x[1]]) <= 1, "dict_too_many_positional")
        need(not any(star for _, star in op.pos_args), "dynamic_dict_positional")
        base = Keywords()
        proof = receipt("mapping-constructor", op.stmt_id, "dict")
        if op.pos_args:
            raw = op.pos_args[0][0]
            source = self.value(raw, op.stmt_id, True, d - 1)
            if source.kind == "mapping":
                base = source.data
            elif source.kind == "literal":
                # A nonempty str or bytes object has no two-element entries.
                possible(
                    type(source.data) in (bytes, str) and not source.data, "dict_invalid_source"
                )
            elif source.kind == "tuple":
                need(None not in source.data, "open_dictionary_pairs")
                for item in source.data:
                    item = self.force(item, d - 1)
                    if item.kind == "literal":
                        possible(
                            type(item.data) is str and len(item.data) == 2,
                            "invalid_dictionary_pair",
                        )
                        k, v = item.data
                        item = Token(
                            "tuple",
                            "chars",
                            data=(Token("literal", "str", data=k), Token("literal", "str", data=v)),
                        ).via(item)
                    need(item.kind == "tuple" and None not in item.data, "unknown_dictionary_pair")
                    possible(len(item.data) == 2, "invalid_dictionary_pair")
                    key, value = item.data
                    need(key.kind == "literal", "unknown_keyword_label")
                    possible(type(key.data) is str, "non_string_keyword")
                    base = base.combine(Keywords(((key.data, value),)), overlay=True)
                    proof = proof.via(item, key, value)
            else:
                base = Keywords(unknown=True)
                proof = proof.uncertain("mapping-source")
            proof = proof.via(source)
        mapping, kw = self.keywords(op, d - 1)
        return Token("mapping", "dict", data=base.combine(mapping, overlay=True)).via(proof, kw)

    def effects(self, raw, before, value, d):
        """Check intervening local effects before expanding a stored vector."""
        s, u = self.s, self.u
        creation = s.defined(u, raw)
        start = s.pos[creation.stmt_id] if creation else -1
        stop = s.pos[before]
        if start >= stop:
            return value
        changes = []
        for use in s.uses.get((u.scope_id, raw), ()):
            where = s.pos[use.stmt_id]
            if not start < where < stop:
                continue
            if isinstance(use, ir.IRStoreSubscr) and use.base_var == raw:
                changes.append(("store", use))
                continue
            if isinstance(use, ir.IRLoadAttr) and use.base_var == raw:
                if use.attr_name in ("get", "keys", "values", "items", "copy", "__len__"):
                    continue
                app = unique(s.uses.get((u.scope_id, use.target), ()))
                need(
                    terminal(app) and app.func_var == use.target and s.pos[app.stmt_id] < stop,
                    "aggregate_escape",
                )
                changes.append((use.attr_name, app))
                continue
            if isinstance(use, ir.IRLoadSubscr) and use.base_var == raw:
                continue
            if isinstance(use, ir.IRStoreAttr) and use.value_var == raw:
                continue
            if type(use).__name__ == "IRBinOp" and getattr(use.op, "name", "") in ("IN", "NOT_IN"):
                continue
            if value.kind == "tuple" and value.name == "tuple":
                continue
            if isinstance(use, ir.IRCopyVar):
                # A forwarded alias could mutate the same dictionary through
                # another route. Only the direct move used at this site is safe.
                raise Failure("aggregate_alias")
            if terminal(use) and (
                any(x == raw and flag for x, flag in use.pos_args)
                or any(k is None and x == raw for k, x in use.kw_args)
            ):
                continue
            if isinstance(use, (ir.IRGoto, ir.IRJumpCond)):
                continue
            raise Failure("aggregate_escape")
        if not changes:
            return value
        need(d > 0 and value.kind == "mapping" and len(changes) <= 10, "aggregate_mutation")
        need(
            not any(isinstance(st, ir.IRJumpCond) for st in u.stmts[start + 1 : stop]),
            "conditional_mutation",
        )
        data = value.data
        for action, op in changes:
            if action == "update":
                addition = self.dictionary(op, d - 1)
                data = data.combine(addition.data, overlay=True)
                value = value.via(addition)
            elif action == "store":
                label, key = self.key(op.index_var, op.stmt_id, d - 1)
                item = self.value(op.value_var, op.stmt_id, False, d - 1)
                extra = Keywords(((label, item),))
                data = data.combine(extra, overlay=True)
                value = value.via(key, item)
            elif action == "clear" and not op.pos_args and not op.kw_args:
                data = Keywords()
            elif (
                action in ("pop", "setdefault")
                and not op.kw_args
                and len(op.pos_args) in (1, 2)
                and not any(star for _, star in op.pos_args)
            ):
                label, key = self.key(op.pos_args[0][0], op.stmt_id, d - 1)
                need(label is not None, "unknown_mutation_key")
                state = data.state(label)
                if action == "pop":
                    possible(state is not False or len(op.pos_args) > 1, "missing_pop_key")
                    data = data.without(label)
                elif state is not True:
                    data = data.combine(Keywords(((label, scalar("setdefault")),)), overlay=True)
                value = value.via(key)
            else:
                raise Failure("aggregate_mutation")
            value = value.hop("mapping-update", op.stmt_id, action)
        return value._replace(data=data)

    def shape(self, op):
        need(terminal(op) and self.s.call(self.u, op), "not_source_call")
        proof = Token("proof", "shape")
        pos = []
        holes = set()
        for raw, star in op.pos_args:
            if star:
                val = self.expand_pos(raw, op.stmt_id, 20)
                if None in val.data:
                    key_origin = self._spread_key(val, raw)
                    need(key_origin not in holes, "correlated_positional_spread")
                    holes.add(key_origin)
                pos.extend(val.data)
                proof = proof.via(val).hop("positional-spread", op.stmt_id, raw)
            else:
                val = self.value(raw, op.stmt_id, False, 20)
                pos.append(val)
                proof = proof.via(val).hop("operand", op.stmt_id, raw)
        kw, kw_receipt = self.keywords(op, 20)
        return Shape(tuple(pos), kw, proof.via(kw_receipt))
