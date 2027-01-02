"""Find incoming table holders by following direct calls and actual arguments.

A field label only schedules the search. A signed table store, a declared
callee, its bound actual and a source object are each independently required.
"""

from __future__ import annotations

from collections import defaultdict

from pythonstan.tcb_core.gates.indirection_v31.p03_dynamic import Dynamic, marked
from pythonstan.tcb_core.gates.indirection_v31.p03_support import (
    Frame,
    Ref,
    Token,
    ir,
    qlast,
    terminal,
    trim,
)


class Holders(Dynamic):
    def index_holders(self):
        self.tracing = False
        self.incoming = {}
        self.by_tag = defaultdict(list)
        eligible = defaultdict(set)
        for u, op in self.calls:
            if not op.pos_args and not op.kw_args:
                continue
            names = {self.method_tag(u, op)}
            holder = self.scope_for(u, op.func_var)
            if holder:
                source = self.defined(holder, op.func_var)
                if isinstance(source, ir.IRImportStmt) and source.imported_symbol:
                    names.add(source.imported_symbol)
            for name in sorted(z for z in names if z):
                self.by_tag[name].append((u, op))
        for (cls, label), stores in self.selfstores.items():
            if cls not in self.class_nodes:
                continue
            for writer, op in stores:
                direct = self.defined(writer, op.value_var)
                if not (
                    (isinstance(direct, ir.IRAllocObj) and direct.alloc_kind == "dict")
                    or terminal(direct)
                ):
                    continue
                for obj in self.read(writer, op.value_var, (), op.stmt_id, 14):
                    if obj.kind != "table":
                        continue
                    items = self.entries(obj, 14)
                    if any(
                        t.value.kind in ("class", "fn", "object")
                        or (t.value.kind == "str" and ":" in t.value.name)
                        for t in items
                    ):
                        eligible[label].add(cls)
                        break
        self.registry_fields = dict(eligible)
        self.stats["holder_fields"] = len(eligible)
        self.clear()

    def predecessors(self, fn):
        """A symbol index only narrows candidates. Match a real definition and bind."""
        if fn.scope_id in self.incoming:
            return self.incoming[fn.scope_id]
        host = self.owner(fn)
        init = host and host.qualname in self.class_nodes and qlast(fn.qualname) == "__init__"
        tag = qlast((host if init else fn).qualname)
        rows = []
        for u, op in self.by_tag.get(tag, ())[:96]:
            if not self.call(u, op):
                continue
            for target in self.read(u, op.func_var, (), op.stmt_id, 9):
                if marked(target):
                    continue
                if init:
                    if target.kind != "class":
                        continue
                    m = self.member(target.name, "__init__")
                    if not m or m.scope is not fn or m.binding != "method":
                        continue
                    receiver = Token("object", target.name, data=op.stmt_id).via(target)
                elif target.kind == "fn" and target.name == fn.qualname and not target.data[1]:
                    receiver = target.data[0]
                else:
                    continue
                frame = self.bind(u, op, fn, receiver)
                if isinstance(frame, Frame):
                    rows.append((frame, target.hop("caller-bind", op.stmt_id, fn.qualname)))
                    if len(rows) >= 16:
                        break
            if len(rows) >= 16:
                break
        self.incoming[fn.scope_id] = tuple(rows)
        return self.incoming[fn.scope_id]

    def _origin(self, u, raw, before, d, seen, site=None):
        if d <= 0 or not u:
            return
        if self.fuel <= 0:
            self.stats["carrier_limit"] += 1
            return
        self.fuel -= 1
        tag = (u.scope_id, raw, before)
        if tag in seen or (u.module_qualname, raw) in self.unstable:
            return
        seen = (*seen, tag)
        found = False
        for obj in self.read(u, raw, (), before, 10):
            if obj.kind == "object" and not marked(obj):
                found = True
                yield obj
        if found:
            return
        holder = self.scope_for(u, raw)
        if not holder or holder.qualname not in self.known:
            return
        if holder is not u:
            u = holder
            before = None
        defs = self.written(u, raw, before)
        if not defs and raw in self._params[u.scope_id]:
            for frame, callee in self.predecessors(u):
                if site is not None and frame.site != site:
                    continue
                operand = dict(frame.actuals).get(raw)
                if not isinstance(operand, Ref):
                    continue
                for obj in self._origin(
                    self.w.units.get(operand.uid),
                    operand.name,
                    operand.before,
                    d - 1,
                    seen,
                ):
                    yield obj.via(callee).hop(
                        "incoming",
                        frame.site,
                        u.qualname + "." + raw,
                        "caller-reachability",
                    )
        if len(defs) != 1:
            return
        source = defs[0]
        if isinstance(source, ir.IRCopyVar) and not source.may_read_unbound:
            for obj in self._origin(u, source.source, source.stmt_id, d - 1, seen, site):
                yield obj.hop("copy", source.stmt_id, u.qualname + "." + raw)
        if not isinstance(source, ir.IRLoadAttr):
            return
        for base in self._origin(u, source.base_var, source.stmt_id, d - 1, seen):
            init = self.member(base.name, "__init__")
            if not init or init.binding != "method":
                continue
            for name in self.order(base.name):
                stores = self.selfstores.get((name, source.attr_name), ())
                if len(stores) != 1:
                    continue
                writer, store = stores[0]
                if writer is not init.scope:
                    continue
                for obj in self._origin(
                    writer, store.value_var, store.stmt_id, d - 1, seen, base.data
                ):
                    field = name + "." + source.attr_name
                    receipt = base.hop("store", store.stmt_id, field, "field-origin")
                    yield obj.via(receipt).hop("field", source.stmt_id, field)

    def holders(self, u, op):
        if self.tracing:
            return ()
        classes = self.registry_fields.get(op.attr_name)
        if not classes:
            return ()
        self.tracing = True
        self.fuel = 96
        try:
            origins = trim(
                (
                    obj
                    for obj in self._origin(u, op.base_var, op.stmt_id, 7, ())
                    if classes.intersection(self.order(obj.name))
                    and any(step.operation == "incoming" for step in obj.path)
                ),
                self.stats,
                12,
            )
        finally:
            self.tracing = False
        self.stats["carrier_resolved" if origins else "carrier_ungrounded"] += 1
        return origins
