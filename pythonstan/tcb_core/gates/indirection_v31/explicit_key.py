"""H-only registered options of an optional formal forwarded by a real public call.

The declared default accounts for omission. It cannot exclude an explicit
registered key at the same caller. No external value becomes a solver fact.
"""

from __future__ import annotations

import ast
from collections import Counter

from pythonstan.tcb_core.gates import witness_routes_v31 as gate
from pythonstan.tcb_core.gates.indirection_v31 import registry_table
from pythonstan.tcb_core.gates.indirection_v31.p03_support import (
    WIDTH,
    Frame,
    Ref,
    Step,
    Token,
    _span,
    first,
    ir,
    qlast,
    unique,
)
from pythonstan.tcb_core.gates.indirection_v31.p03_tables import showkey

_MARK = "provided-registry-option"


def _name(expr, spelling):
    return isinstance(expr, ast.Name) and expr.id == spelling


def _assignment(src, formal):
    """Identity, or the positive arm of x if x is not None else default."""
    if _name(src, formal):
        return True
    if not isinstance(src, ast.IfExp) or not _name(src.body, formal):
        return False
    c = src.test
    return (
        isinstance(c, ast.Compare)
        and _name(c.left, formal)
        and len(c.ops) == 1
        and isinstance(c.ops[0], ast.IsNot)
        and isinstance(c.comparators[0], ast.Constant)
        and c.comparators[0].value is None
    )


def _writes(stmt, raw):
    return any(_name(x, raw) and not isinstance(x.ctx, ast.Load) for x in ast.walk(stmt))


def _default_none(fn, raw):
    sig = fn.args
    pos = [*sig.posonlyargs, *sig.args]
    defaults = dict(zip((k.arg for k in reversed(pos)), reversed(sig.defaults), strict=False))
    defaults.update(zip((k.arg for k in sig.kwonlyargs), sig.kw_defaults, strict=True))
    val = defaults.get(raw)
    return isinstance(val, ast.Constant) and val.value is None


def _feature(module, guarded, flag):
    """One positive module assignment or a try importing an optional dependency."""

    def sets(node, value):
        return (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and _name(node.targets[0], flag)
            and isinstance(node.value, ast.Constant)
            and node.value.value is value
        )

    defining = [x for x in module.body if _writes(x, flag)]
    if len(defining) != 1 or defining[0].lineno >= guarded.lineno:
        return False
    node = defining[0]
    if sets(node, True):
        return True
    return (
        isinstance(node, ast.Try)
        and not node.finalbody
        and not node.orelse
        and sets(node.body[-1], True)
        and all(isinstance(k, (ast.Import, ast.ImportFrom)) for k in node.body[:-1])
        and all(len(k.body) == 1 and sets(k.body[0], False) for k in node.handlers)
    )


class Scanner(registry_table.Scanner):
    def __init__(self, world):
        self.extra = {}
        super().__init__(world)
        self.functions = {}
        for mod, tree in self.lens.modules.items():
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef):
                    self.functions[mod, _span(node)] = node
        if self.registered:
            for (uid, key), calls in self.literal_calls.items():
                if len(calls) > 16:
                    continue
                host = world.units[uid]
                found = tuple(self._incoming(host, key, calls))
                if found:
                    self.extra[uid, key] = found
        self.clear()

    def _source(self, unit):
        decl = self.defs.get(unit.scope_id)
        fn = self.functions.get((unit.module_qualname, _span(decl))) if decl else None
        if fn and not fn.decorator_list and not unit.free_vars:
            return fn

    def _incoming(self, host, raw, calls):
        cls = self.owner(host)
        if (
            not cls
            or cls.kind is not ir.ScopeKind.CLASS
            or not self._source(host)
            or self.writes.get((host.scope_id, raw))
            or self.writes.get((host.scope_id, first(host)))
            or raw == first(host)
        ):
            return
        for frame, default in calls:
            ref = dict(frame.actuals).get(raw)
            receiver = dict(frame.actuals).get(first(host))
            caller, call = self.w.layout[frame.site]
            if (
                not isinstance(ref, Ref)
                or ref.uid != caller.scope_id
                or ref.before != frame.site
                or not isinstance(receiver, Token)
                or receiver.kind != "object"
                or receiver.name != cls.qualname
                or not isinstance(receiver.data, int)
                or receiver.data not in self.w.layout
                or qlast(caller.qualname).startswith("_")
                or ref.name not in self._params[caller.scope_id]
                or self.writes.get((caller.scope_id, ref.name))
                or "default-activation" not in default.gaps
            ):
                continue
            creator, alloc = self.w.layout[receiver.data]
            if (
                not isinstance(alloc, ir.IRCallStmt)
                or alloc.pos_args
                or alloc.kw_args
                or creator.kind is not ir.ScopeKind.MODULE
                or not self.call(creator, alloc)
            ):
                continue
            fn = self._source(caller)
            source = self.call(caller, call)
            if (
                not fn
                or not source
                or not isinstance(fn.body[-1], ast.Return)
                or fn.body[-1].value is not source
                or any(isinstance(n, (ast.Return, ast.Raise)) for n in fn.body[:-1])
                or not any(isinstance(r, ast.Return) and r.value is source for r in fn.body)
            ):
                continue
            if (
                any(star for _, star in call.pos_args)
                or any(not label for label, _ in call.kw_args)
                or sum(_name(x, ref.name) for x in ast.walk(fn)) != 1
            ):
                continue
            signed = unique(self.read(caller, call.func_var, (), frame.site, 9))
            if (
                not signed
                or signed.kind != "fn"
                or signed.name != host.qualname
                or signed.data != (receiver, ())
                or signed.gaps
                or not any(
                    p.operation == "construct" and p.site == receiver.data for p in signed.path
                )
            ):
                continue
            rebound = self.bind(caller, call, host, receiver)
            if not isinstance(rebound, Frame) or rebound != frame:
                continue
            marker = Token(_MARK, raw, data=frame).via(signed)
            marker = marker.hop("caller-bind", frame.site, host.qualname, "caller-reachability")
            marker = marker.hop(
                "provided-formal",
                self.defs[caller.scope_id].stmt_id,
                caller.qualname + "." + ref.name,
                "provided-key",
            )
            yield marker.hop("incoming", frame.site, host.qualname + "." + raw)

    def parameter(self, u, raw, env, d):
        yield from super().parameter(u, raw, env, d)
        if not any(f.uid == u.scope_id for f in env):
            yield from self.extra.get((u.scope_id, raw), ())

    def _source_key(self, marker, selector, sub):
        """Follow the same invocation. Reject overwritten keys and conflicting arms."""
        frame = marker.data
        host = self.w.units[frame.uid]
        actuals = [x for x in marker.path if x.operation == "actual"]
        if len(actuals) != 1 or actuals[0].symbol != selector.qualname + "." + sub.index_var:
            return
        source, dispatch = self.w.layout[actuals[0].site]
        if source is not host or self.owner(selector) is not self.owner(host):
            return
        sel = self._source(selector)
        if not sel:
            return
        body = [
            n
            for n in sel.body
            if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))
        ]
        if len(body) == 1 and isinstance(body[0], ast.Try) and not body[0].finalbody:
            body = body[0].body
        if not (
            len(body) == 1
            and isinstance(body[0], ast.Return)
            and isinstance(body[0].value, ast.Subscript)
            and _span(body[0].value) == _span(sub)
            and _name(body[0].value.slice, sub.index_var)
            and isinstance(body[0].value.value, ast.Attribute)
            and _name(body[0].value.value.value, first(selector))
        ):
            return
        call = self.call(host, dispatch)
        if not (
            call
            and isinstance(call.func, ast.Attribute)
            and _name(call.func.value, first(host))
            and call.func.attr == qlast(selector.qualname)
            and len(call.args) == 1
            and isinstance(call.args[0], ast.Name)
            and not call.keywords
        ):
            return
        fn = self._source(host)
        if fn is None:
            return
        alias = call.args[0].id
        src = unique([x for x in fn.body if isinstance(x, ast.Assign) and x.value is call])
        if not src or len(src.targets) != 1 or not isinstance(src.targets[0], ast.Name):
            return
        if len(self.writes[host.scope_id, src.targets[0].id]) != 1:
            return
        return self._before_selector(marker, host, fn, alias, src)

    def _before_selector(self, marker, host, fn, alias, src):
        """Accept only the explicit caller's key or a proved unchanged local copy."""
        frame = marker.data
        assigned = alias == marker.name
        for node in fn.body:
            if node is src:
                break
            if isinstance(node, (ast.Return, ast.Raise)) or (
                isinstance(node, ast.If)
                and any(_name(x, alias) or _name(x, marker.name) for x in ast.walk(node.test))
            ):
                return
            if not _writes(node, alias):
                continue
            if (
                not assigned
                and isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and _name(node.targets[0], alias)
                and _assignment(node.value, marker.name)
            ):
                assigned = True
                continue
            if not (
                assigned
                and isinstance(node, ast.If)
                and isinstance(node.test, ast.Name)
                and not node.orelse
                and not self.writes.get((host.scope_id, node.test.id))
            ):
                return
            # The caller can omit the independently forwarded optional override.
            caller, _ = self.w.layout[frame.site]
            ref = dict(frame.actuals).get(node.test.id)
            if (
                not isinstance(ref, Ref)
                or ref.uid != caller.scope_id
                or ref.before != frame.site
                or ref.name == dict(frame.actuals)[marker.name].name
                or self.writes.get((caller.scope_id, ref.name))
                or not _default_none(self._source(caller), ref.name)
            ):
                return
            marker = marker.hop(
                "omitted-override",
                frame.site,
                caller.qualname + "." + ref.name,
                "override-omitted",
            )
        if assigned:
            return marker

    def _registered(self, obj, item):
        """Require a source-owned literal dict update, matched to a concrete class."""
        if (
            not item.key
            or item.key[0] != "str"
            or not item.key[1]
            or item.value.kind != "object"
            or item.value.name not in self.conditional
        ):
            return
        cls = self.known[item.value.name]
        factory, update = self.w.layout[item.site]
        call = self.call(factory, update) if isinstance(update, ir.IRCallStmt) else None
        if (
            factory is not self.w.layout[obj.data.site][0]
            or factory.module_qualname != cls.module_qualname
            or not call
            or not isinstance(call.func, ast.Attribute)
            or call.func.attr != "update"
            or len(call.args) != 1
            or not isinstance(call.args[0], ast.Dict)
            or call.keywords
        ):
            return
        key = item.key[1]
        entry = unique(
            [
                v
                for k, v in zip(call.args[0].keys, call.args[0].values, strict=True)
                if isinstance(k, ast.Constant) and k.value == key
            ]
        )
        if (
            not isinstance(entry, ast.Call)
            or not _name(entry.func, qlast(cls.qualname))
            or not any(
                x.operation == "construct"
                and x.symbol == cls.qualname
                and _span(self.w.layout[x.site][1]) == _span(entry)
                for x in item.value.path
            )
        ):
            return
        outer = self.lens.modules[cls.module_qualname]
        guarded = unique(
            [
                x
                for x in outer.body
                if isinstance(x, ast.If) and self.class_nodes[cls.qualname] in x.body
            ]
        )
        if not guarded or not isinstance(guarded.test, ast.Name):
            return
        factory_src = self._source(factory)
        flag = guarded.test.id
        if not factory_src or flag not in factory.global_vars:
            return
        branch = unique(
            [
                x
                for x in factory_src.body
                if isinstance(x, ast.If)
                and _name(x.test, flag)
                and len(x.body) == 1
                and isinstance(x.body[0], ast.Expr)
                and x.body[0].value is call
            ]
        )
        if not branch:
            return
        if any(
            self.w.layout[i][0] is factory for i in self.direct_mutations.get(obj.data.site, ())
        ):
            return
        if not _feature(outer, guarded, flag):
            return
        return Step("input-key", item.site, showkey(item.key))

    def select(self, obj, keys, u, op, env, d):
        markers = tuple(k for k in keys if k.kind == _MARK)
        yield from super().select(obj, tuple(k for k in keys if k.kind != _MARK), u, op, env, d)
        if (
            not markers
            or d < 1
            or obj.kind != "table"
            or obj.data.flavor != "literal"
            or not isinstance(op, ir.IRLoadSubscr)
            or obj.data.site not in self.registered
        ):
            return
        options = self.entries(obj, d - 1)
        # A direct write is also indexed as a registration via the active
        # factory call. Collapse only identical physical write and constructor
        # sites. The caller-specific duplicate has already passed activation().
        counts = Counter(
            key
            for key, *_ in {
                (x.key, x.site, x.value.kind, x.value.name, x.value.data) for x in options
            }
        )
        if len(options) > WIDTH or None in counts or self.hooks.get(obj.data.site):
            return
        for marker in markers:
            witness = self._source_key(marker, u, op)
            if not witness:
                continue
            for item in options:
                if not any(p.operation == "write" and p.site == item.site for p in item.value.path):
                    continue
                step = self._registered(obj, item)
                if not step or counts[item.key] != 1:
                    continue
                choice = Token(*item.key).via(witness).hop(*step, "matching-feature-guard")
                yield from super().select(obj, (choice,), u, op, env, d)

    def scan(self, focus=None):
        for row in super().scan(focus):
            if (
                "provided-key" not in row.gaps
                or "default-activation" in row.gaps
                or "external-initializer" in row.gaps
                or any(x.startswith("open-") for x in row.gaps)
                or gate.reason(self.w, row)
                or not gate.signed_target(row)
            ):
                continue
            ops = Counter(s.operation for s in row.path)
            if any(
                ops[k] != 1
                for k in (
                    "caller-bind",
                    "incoming",
                    "provided-formal",
                    "input-key",
                    "lookup",
                    "write",
                    "field",
                    "store",
                    "bind",
                )
            ):
                continue
            selected = next(s for s in row.path if s.operation == "input-key")
            write = next(s for s in row.path if s.operation == "write")
            if write.site != selected.site or not write.symbol.endswith(
                "[" + selected.symbol + "]"
            ):
                continue
            host, terminal = self.w.layout[row.statement]
            node = self._source(host)
            invocation = self.call(host, terminal)
            if not (
                node
                and invocation
                and isinstance(invocation.func, ast.Attribute)
                and isinstance(invocation.func.value, ast.Name)
                and any(
                    isinstance(n, (ast.Return, ast.Assign, ast.Expr)) and n.value is invocation
                    for n in node.body
                )
            ):
                continue
            yield row
