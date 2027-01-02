"""Explicit mapping sources, updates, registration and lookup evidence."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from typing import NamedTuple

from pythonstan.tcb_core.gates.indirection_v31.p03_hooks import setup_hooks
from pythonstan.tcb_core.gates.indirection_v31.p03_support import (
    DEPTH,
    MAX_KEYS,
    WIDTH,
    Token,
    ir,
    qlast,
    terminal,
)
from pythonstan.tcb_core.gates.indirection_v31.p03_symbols import Symbols


def compatible(a, b):
    """Match correlated selections and physical caller steps, never a pooled tuple."""

    def tags(obj):
        out = {}
        for p in obj.path:
            if p.operation in ("lookup", "split"):
                out[(p.operation, p.site)] = p.symbol
            if p.operation in ("incoming", "actual"):
                out[(p.operation, p.symbol.rpartition(".")[0])] = p.site
        return out

    left, right = tags(a), tags(b)
    return all(left[k] == right[k] for k in left.keys() & right.keys())


def literal(x):
    if x.kind == "bool":
        return ("int", "1" if x.name == "True" else "0")
    return (x.kind, x.name) if x.kind in ("str", "int", "bool", "NoneType") else None


def showkey(key):
    if key is None:
        return "*"
    v = key[1]
    if key[0] == "str" and v and len(v) <= 55 and all(c.isalnum() or c in "-_." for c in v):
        return v
    text = (key[0] + "|" + v).encode("utf8", "surrogatepass")
    return key[0] + "#" + hashlib.sha256(text).hexdigest()[:24]


class Item(NamedTuple):
    key: tuple | None
    value: Token
    site: int
    activation: tuple = ()


class Tables(Symbols):
    def __init__(self, w):
        super().__init__(w)
        self.registered = defaultdict(list)
        self.hooks = defaultdict(lambda: defaultdict(list))
        self.mutable = set()
        self.direct_mutations = defaultdict(list)
        self.registrar = defaultdict(list)
        self.forwarding = defaultdict(list)
        self.regnames = set()
        self._audit = {}
        self._content = {}
        self._collect = set()
        self._source_reads = defaultdict(list)
        self._setup_index()

    def method_tag(self, u, st):
        src = self.defined(u, st.func_var)
        if isinstance(src, ir.IRLoadAttr):
            return src.attr_name
        if isinstance(src, ir.IRImportStmt):
            return src.imported_symbol
        return st.func_var

    def _setup_index(self):
        for u in self.known.values():
            for st in u.stmts:
                for raw in ir.stmt_read_vars(st):
                    if u.kind is ir.ScopeKind.MODULE or raw in u.global_vars:
                        self._source_reads[u.module_qualname, raw].append((u, st))
                if isinstance(st, ir.IRStoreSubscr):
                    self.effects.append((u, st, "store"))
                elif isinstance(st, ir.IRCallStmt) and st.subscript_delete:
                    self.effects.append((u, st, "delete"))
                elif terminal(st):
                    src = self.defined(u, st.func_var)
                    if isinstance(src, ir.IRLoadAttr) and src.attr_name in (
                        "setdefault",
                        "update",
                        "clear",
                        "pop",
                        "popitem",
                        "__setitem__",
                        "__delitem__",
                    ):
                        self.effects.append((u, st, src.attr_name))
        for u, op, mode in self.effects:
            if mode not in ("store", "update", "setdefault", "__setitem__"):
                continue
            self.registrar[u.scope_id].append((op, mode))
            owner = u
            while owner and owner.kind is ir.ScopeKind.FUNCTION:
                self.regnames.add(qlast(owner.qualname))
                owner = self.owner(owner)

        # Syntactic prefilter only. A forwarder must later have a real call
        # to a registrar whose body directly stores into the target table.
        names = set()
        for u, op in self.calls:
            if u.kind is not ir.ScopeKind.FUNCTION or self.method_tag(u, op) not in self.regnames:
                continue
            if len(self.forwarding[u.scope_id]) < 12:
                self.forwarding[u.scope_id].append(op)
                names.add(qlast(u.qualname))
        self.regnames.update(names)

    def static_readonly(self, table):
        """A local negative source audit. External mutation is never ruled out."""
        site = table.data.site
        if site in self._audit:
            return self._audit[site]
        u, op = self.w.layout[site]
        result = False
        if (
            table.data.flavor == "literal"
            and isinstance(op, ir.IRAllocObj)
            and not op.target.startswith("$")
            and self.defined(u, op.target) is op
            and u.kind in (ir.ScopeKind.FUNCTION, ir.ScopeKind.MODULE)
            and u.module_qualname not in self.dynamic | self.wild
            and op.target not in u.cell_vars
            and not self.imports.get(op.target)
            and not self.imports.get("*")
            and not self.atoms.get(op.target)
            and not self.attrs.get(op.target)
            and (u.module_qualname, op.target) not in self.unstable
        ):
            reads = (
                self._source_reads.get((u.module_qualname, op.target), ())
                if u.kind is ir.ScopeKind.MODULE
                else tuple((u, s) for s in self.uses[u.scope_id, op.target])
            )
            result = bool(reads) and all(
                isinstance(s, ir.IRLoadSubscr)
                and s.base_var == op.target
                and s.index_var != op.target
                for host, s in reads
            )
        self._audit[site] = result
        return result

    def entries(self, t, d):
        data = t.data
        if d < 0 or data in self._collect:
            return ()
        cache_key = (data, d)
        if cache_key in self._content:
            return self._content[cache_key]
        self._collect.add(data)
        try:
            result = []
            for item in self._items(t, d):
                if len(result) >= MAX_KEYS:
                    self.stats["table_limit"] += 1
                    break
                result.append(item)
            out = tuple(result)
        finally:
            self._collect.remove(data)
        if len(self._content) < 18000:
            self._content[cache_key] = out
        return out

    def _key(self, u, key, env, site, d):
        values = self.read(u, key, env, site, d - 1)
        if len(values) == 1 and literal(values[0]) is not None:
            return literal(values[0]), values[0]
        return None, None

    def _items(self, t, d):
        data = t.data
        u, op = self.w.layout[data.site]
        env = data.env
        if data.flavor == "literal":
            if len(op.key_vars) != len(op.elem_vars) or len(op.elem_vars) > MAX_KEYS:
                return
            sources = [self._key(u, k, env, op.stmt_id, d) for k in op.key_vars]
            keys = [key for key, _ in sources]
            for i, ((key, proof), name) in enumerate(zip(sources, op.elem_vars)):
                if key is not None and key in keys[i + 1 :]:
                    continue
                for v in self.read(u, name, env, op.stmt_id, d - 1):
                    yield Item(key, v.via(proof), op.stmt_id)
        elif not (
            data.flavor == "subclass"
            and (self.member(data.cls, "__init__") or self.member(data.cls, "__new__"))
        ):
            raw = None
            if data.flavor == "copy":
                src = self.defined(u, op.func_var)
                if isinstance(src, ir.IRLoadAttr):
                    raw = src.base_var
            elif op.pos_args and not op.pos_args[0][1]:
                raw = op.pos_args[0][0]
            if raw:
                for other in self.read(u, raw, env, op.stmt_id, d - 1):
                    if other.kind != "table":
                        continue
                    for item in self.entries(other, d - 1):
                        yield Item(
                            item.key,
                            item.value.via(other).hop("mapping-copy", op.stmt_id, other.name),
                            item.site,
                        )
            for label, name in op.kw_args:
                if not label:
                    continue
                for value in self.read(u, name, env, op.stmt_id, d - 1):
                    yield Item(("str", label), value, op.stmt_id)
        active = self.activation(data)
        for item in self.registered.get(data.site, ()):
            if item.activation and active != item.activation:
                continue
            yield item

    def activation(self, data):
        owner = self.w.layout[data.site][0].scope_id
        return tuple((f.uid, f.site) for f in data.env if f.uid == owner)

    def _register(self, u, op, kind, env, via, *, hook=False):
        if kind == "store":
            base, key, value = op.base_var, op.index_var, op.value_var
        elif kind == "delete":
            base, key, value = op.subscript_delete.receiver_var, None, None
        else:
            src = self.defined(u, op.func_var)
            if not isinstance(src, ir.IRLoadAttr):
                return
            base = src.base_var
            if kind in ("setdefault", "__setitem__"):
                if len(op.pos_args) != 2 or any(x[1] for x in op.pos_args) or op.kw_args:
                    return
                key, value = op.pos_args[0][0], op.pos_args[1][0]
            else:
                key = value = None
        tables = self.read(u, base, env, op.stmt_id, DEPTH - 3)
        for table in tables:
            if table.kind != "table":
                continue
            site = table.data.site
            if table.data.flavor == "proxy":
                continue
            self.mutable.add(site)
            if kind in ("clear", "pop", "popitem", "__delitem__", "delete"):
                self.direct_mutations[site].append(op.stmt_id)
                continue
            items = []
            if kind == "update":
                if len(op.pos_args) == 1 and not op.pos_args[0][1]:
                    sources = self.read(u, op.pos_args[0][0], env, op.stmt_id, DEPTH - 4)
                    for other in sources:
                        if other.kind == "table" and other.data.site != site:
                            for item in self.entries(other, DEPTH - 5):
                                items.append(Item(item.key, item.value.via(other), op.stmt_id))
                for name, raw in op.kw_args:
                    if not name:
                        continue
                    for token in self.read(u, raw, env, op.stmt_id, DEPTH - 4):
                        items.append(Item(("str", name), token, op.stmt_id))
            else:
                actual, key_source = self._key(u, key, env, op.stmt_id, DEPTH - 3)
                items.extend(
                    Item(actual, v.via(key_source), op.stmt_id)
                    for v in self.read(u, value, env, op.stmt_id, DEPTH - 3)
                )
            for item in items:
                if item.value.kind not in (
                    "class",
                    "fn",
                    "object",
                    "str",
                    "module",
                    "table",
                    "sequence",
                ):
                    continue
                event = "register" if via else "write"
                gap = () if u.kind is ir.ScopeKind.MODULE else ("registration-order",)
                proof = item.value.via(via, table).hop(
                    event, op.stmt_id, table.name + "[" + showkey(item.key) + "]", *gap
                )
                if table.data.cls and self.member(table.data.cls, "__setitem__"):
                    proof = proof.uncertain("custom-mapping-write")
                record = Item(item.key, proof, op.stmt_id, self.activation(table.data))
                if hook and item.key is None:
                    continue
                destination = self.hooks[site][item.key] if hook else self.registered[site]
                if len(destination) < MAX_KEYS and record not in destination:
                    destination.append(record)
                    self.stats["setup_hook" if hook else "setup_" + event] += 1

    def setup(self):
        """Collect explicit write sites and calls that physically invoke a writer."""
        for u, op, kind in self.effects:
            if qlast(u.qualname) == "__init_subclass__":
                continue
            self._register(u, op, kind, (), None)
        self.clear()
        setup_hooks(self)
        self.clear()
        for u, st in self.calls:
            label = self.method_tag(u, st)
            applied = (
                st.target
                and st.pos_args == ((st.target, False),)
                and self.declarations.get((u.scope_id, st.target))
            )
            if not applied and label not in self.regnames:
                continue
            self.stats["registrar_sites"] += 1
            for token in self.read(u, st.func_var, (), st.stmt_id, DEPTH - 3):
                if token.kind != "fn":
                    continue
                fn = self.known.get(token.name)
                if not fn or (
                    fn.scope_id not in self.registrar and fn.scope_id not in self.forwarding
                ):
                    continue
                route = self.frame(u, st, token, ())
                if not route:
                    continue
                fn, env = route
                via = token.hop(
                    "decorator-registration" if applied else "registrar-call",
                    st.stmt_id,
                    token.name,
                )
                for op, kind in self.registrar.get(fn.scope_id, ()):
                    self._register(fn, op, kind, env, via)
                for relay in self.forwarding.get(fn.scope_id, ()):
                    for submit in self.read(fn, relay.func_var, env, relay.stmt_id, DEPTH - 6):
                        if submit.kind != "fn":
                            continue
                        target = self.known.get(submit.name)
                        if not target or target.scope_id not in self.registrar:
                            continue
                        bound = self.frame(fn, relay, submit, env)
                        if not bound:
                            continue
                        receipt = submit.via(via).hop(
                            "registration-forward", relay.stmt_id, submit.name
                        )
                        for store, kind in self.registrar[target.scope_id]:
                            self._register(target, store, kind, bound[1], receipt)
        self.clear()

    def clear(self):
        self.memo.clear()
        self._content.clear()

    def select(self, obj, keys, u, op, env, d):
        if d < 0:
            return
        if obj.kind == "sequence":
            series, closure = obj.data
            for v in keys:
                if v.kind != "int" or not v.name.lstrip("-").isdigit():
                    continue
                k = int(v.name)
                if -len(series) <= k < len(series):
                    for x in self.resolve(series[k], closure, d - 1):
                        yield x.via(obj).hop("unpack", op.stmt_id, str(k))
            return
        if obj.kind != "table":
            return
        options = self.entries(obj, d - 1)
        if keys:
            keys = tuple(k for k in keys if compatible(obj, k))
            if not keys:
                return
        known = {literal(k) for k in keys}
        unknown = not known or None in known
        site = obj.data.site
        indexed = self.hooks.get(site, {})
        if unknown and len(options) + len(indexed) > WIDTH:
            self.stats["wide_table_refused"] += 1
            return
        if indexed:
            options = (
                *options,
                *(
                    item
                    for key, items in indexed.items()
                    if unknown or key in known
                    for item in items
                ),
            )
        for item in options:
            if not unknown and item.key is not None and item.key not in known:
                continue
            gaps = []
            if unknown or len(known) > 1:
                gaps.append("lookup-key")
            if item.key is None:
                gaps.append("registration-key")
            if item.key is not None and any(
                other.key == item.key and other.value.name != item.value.name for other in options
            ):
                gaps.append("conflicting-registrations")
            if site in self.direct_mutations:
                gaps.append("destructive-update")
            if obj.data.cls and self.member(obj.data.cls, "__getitem__"):
                gaps.append("custom-mapping-read")
            if obj.data.flavor != "proxy":
                gaps.append("mutable-mapping")
            value = item.value.via(obj)
            witnesses = [key for key in keys if literal(key) == item.key]
            if witnesses and not unknown:
                value = value.via(witnesses[0])
            if self.static_readonly(obj):
                value = value.hop("source-readonly", site, obj.name)
            if site in self.mutable:
                value = value.uncertain("observed-writes")
            yield value.hop("lookup", op.stmt_id, obj.name + "[" + showkey(item.key) + "]", *gaps)
