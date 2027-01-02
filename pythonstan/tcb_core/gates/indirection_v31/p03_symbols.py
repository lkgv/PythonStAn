"""Resolve only signed lexical definitions, imported names and actual bind routes."""

from __future__ import annotations

import ast
from collections import defaultdict

from pythonstan.tcb_core.gates.indirection_v31.p03_support import (
    DEPTH,
    Frame,
    Mapping,
    Ref,
    Source,
    Token,
    first,
    ids_of,
    ir,
    isdef,
    qlast,
    terminal,
    trim,
    unique,
)
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_world_v31 import Member

_BUILTINS = frozenset(
    {
        "dict",
        "getattr",
        "__import__",
        "str",
        "type",
        "object",
        "classmethod",
        "staticmethod",
    }
)


class Symbols(Source):
    def __init__(self, w):
        super().__init__(w)
        self.memo = {}
        self.visiting = set()
        self._base = {}
        self._params = {u.scope_id: set(ids_of(u.param_sig)) for u in self.known.values()}
        self.declarations = defaultdict(set)
        self._module_map = {}
        for m in sorted(self.mods):
            self._module_map.setdefault(m.removeprefix("src."), []).append(m)
        for u in self.known.values():
            if u.scope_id not in self.defs:
                continue
            definition = self.defs[u.scope_id]
            self.declarations[u.parent_scope_id, definition.target_var].add(u.scope_id)
        self.literal_calls = defaultdict(list)
        self.registry_fields = {}
        self.tracing = False
        self.class_nodes = {c: self.lens.classes[c] for c in self.w.classes if c in self.known}
        self.conditional = set()
        self._order = {}
        # A class under a module-level conditional can be absent from Lens.classes.
        # Demand a unique spelling, owner, declaration and physical source span.
        for c, unit in self.known.items():
            if unit.kind is not ir.ScopeKind.CLASS or c in self.class_nodes:
                continue
            decl = self.defs.get(unit.scope_id)
            owner = self.owner(unit)
            if (
                not isinstance(decl, ir.IRClassDef)
                or not owner
                or owner.kind is not ir.ScopeKind.MODULE
            ):
                continue
            node = unique(self.class_spans.get((unit.module_qualname, _span(decl)), ()))
            if (
                not node
                or node.keywords
                or node.decorator_list
                or self.defined(owner, node.name) is not decl
            ):
                continue
            if c != owner.qualname + "." + node.name or decl.target_var != node.name:
                continue
            self.class_nodes[c] = node
            self.conditional.add(c)

    def order(self, c, stack=()):
        if c not in self.class_nodes or c in stack or len(stack) > 20:
            return ()
        if c not in self.conditional:
            return tuple(q for q in self.w.order(c) if q in self.class_nodes)
        if c in self._order:
            return self._order[c]
        bases = self.class_nodes[c].bases
        tail = ()
        if len(bases) == 1 and isinstance(bases[0], ast.Name):
            mod = self.mods[self.known[c].module_qualname]
            base = self.defined(mod, bases[0].id)
            if isinstance(base, ir.IRClassDef):
                parent = self.w.units.get(base.child_scope_id)
                if (
                    parent
                    and self.pos[base.stmt_id] < self.pos[self.defs[self.known[c].scope_id].stmt_id]
                ):
                    tail = self.order(parent.qualname, (*stack, c))
        self._order[c] = (c, *tail)
        return self._order[c]

    def owner(self, u):
        return self.w.units.get(u.parent_scope_id)

    def module(self, name):
        if name in self.mods and name in self.known:
            return name
        match = unique(self._module_map.get(name, ()))
        return match if match in self.known else None

    def scope_for(self, u, key):
        parent = self.owner(u)
        if key in u.free_vars:
            while parent:
                if key in parent.local_vars or key in self._params.get(parent.scope_id, ()):
                    return parent
                parent = self.owner(parent)
            return None
        if key in self._params.get(u.scope_id, ()) or key in u.local_vars:
            return u
        if u.kind is not ir.ScopeKind.MODULE and key in u.global_vars:
            return self.mods.get(u.module_qualname)
        return u

    def read(self, u, key, env=(), before=None, d=DEPTH):
        if not key or u is None or d < 0:
            if d < 0:
                self.stats["depth_limit"] += 1
            return ()
        if u.qualname not in self.known:
            return ()
        if key in u.global_vars and u.kind is not ir.ScopeKind.MODULE and key not in u.local_vars:
            env = ()
        owner = self.scope_for(u, key)
        if owner is None or owner.qualname not in self.known:
            return ()
        if owner is not u:
            before = None
        if owner.kind is ir.ScopeKind.MODULE:
            env = ()
        if before is not None and len(self.writes.get((owner.scope_id, key), ())) <= 1:
            one = self.defined(owner, key)
            if one and self.pos[one.stmt_id] >= self.pos[before]:
                if key not in self._params[owner.scope_id]:
                    return ()
            else:
                before = None
        tag = (owner.scope_id, key, env, before)
        cache = (tag, d, self.tracing)
        if cache in self.memo:
            return self.memo[cache]
        if tag in self.visiting:
            self.stats["cycle_refused"] += 1
            return ()
        self.visiting.add(tag)
        try:
            values = trim(self._read(owner, key, env, before, d), self.stats)
        finally:
            self.visiting.remove(tag)
        if len(self.memo) < 160000:
            self.memo[cache] = values
        return values

    def resolve(self, ref, env, d):
        if isinstance(ref, Token):
            return (ref,)
        return self.read(self.w.units.get(ref.uid), ref.name, env, ref.before, d)

    def _read(self, u, raw, env, before, d):
        if (u.module_qualname, raw) in self.unstable:
            return
        rows = self.written(u, raw, before)
        if not rows and raw in self._params.get(u.scope_id, ()):
            yield from self.parameter(u, raw, env, d)
            return
        if not rows:
            if u.kind is ir.ScopeKind.MODULE and u.qualname not in self.wild:
                if raw in _BUILTINS:
                    yield Token("builtin", raw)
                if raw == "__name__":
                    yield Token("str", u.qualname)
            return
        declarations = [st for st in rows if isdef(st)]
        if declarations:
            if len(declarations) != 1:
                return
            decl = declarations[0]
            if any(
                t is not decl
                and not (
                    terminal(t)
                    and t.target == raw
                    and t.pos_args == ((raw, False),)
                    and t.func_var in decl.decorator_vars
                )
                for t in rows
            ):
                return
            target = self.w.units.get(decl.child_scope_id)
            if not target or target.qualname not in self.known:
                return
            gaps = ("decorated-binding",) if len(rows) > 1 else ()
            if isinstance(decl, ir.IRClassDef):
                if target.qualname in self.class_nodes:
                    if target.qualname in self.conditional:
                        gaps = (*gaps, "conditional-class")
                    yield Token("class", target.qualname).hop(
                        "class", decl.stmt_id, target.qualname, *gaps
                    )
            else:
                capture = env if u.kind is ir.ScopeKind.FUNCTION else ()
                yield Token("fn", target.qualname, data=(None, capture)).hop(
                    "definition", decl.stmt_id, target.qualname, *gaps
                )
            return
        if len(rows) > 5 or (any(isinstance(t, ir.IRImportStmt) for t in rows) and len(rows) != 1):
            return
        if len(rows) > 1 and u.kind in (ir.ScopeKind.MODULE, ir.ScopeKind.CLASS):
            return
        if raw in self._params[u.scope_id] and u.scope_id in self.controls:
            for v in self.parameter(u, raw, env, d):
                yield v.uncertain("conditional-parameter")
        for st in rows:
            if st.stmt_id in u.compiler_only_dispatch_ids and not (
                terminal(st) and st.func_var in ("$opaque_unpack", "$opaque_BoolOp")
            ):
                continue
            for val in self.defined_value(u, st, env, d):
                yield val.uncertain("multiple-definitions") if len(rows) > 1 else val

    def parameter(self, u, raw, env, d):
        for i in range(len(env) - 1, -1, -1):
            f = env[i]
            if f.uid != u.scope_id:
                continue
            arg = dict(f.actuals).get(raw)
            if arg is not None:
                for v in self.resolve(arg, env[:i], d - 1):
                    yield v.hop("actual", f.site, u.qualname + "." + raw)
            return
        cls = self.owner(u)
        if first(u) == raw and cls and cls.qualname in self.class_nodes:
            m = self.member(cls.qualname, qlast(u.qualname))
            if not m or m.scope is not u or m.binding == "staticmethod":
                return
            kind = "class" if m.binding == "classmethod" else "object"
            yield Token(kind, cls.qualname).hop(
                "lexical-owner",
                self.defs[u.scope_id].stmt_id,
                cls.qualname,
                "receiver-entry",
            )
            return
        # Restrict context recovery to real, traceable direct calls. Different
        # caller frames never share a plan or synthesized argument vector.
        found = False
        for f, actual in self.literal_calls.get((u.scope_id, raw), ())[:16]:
            for v in self.resolve(actual, (), d - 1):
                found = True
                yield v.hop("incoming", f.site, u.qualname + "." + raw, "caller-reachability")
        if not found:
            fallback = self.literal_default(u, raw, d)
            if fallback:
                yield fallback
            else:
                yield Token("unknown", u.qualname + "." + raw, gaps=("unbound-parameter",))

    def literal_default(self, u, raw, d):
        if d < 1 or not u.param_sig:
            return None
        default = dict(u.param_sig.default_init_vars).get(raw)
        decl = self.defs.get(u.scope_id)
        parent = self.owner(u)
        if not default or not decl or not parent:
            return None
        init = self.defined(parent, default)
        if not isinstance(init, (ir.IRAssignConst, ir.IRCopyVar)):
            return None
        values = self.read(parent, default, (), decl.stmt_id, d - 1)
        if len(values) != 1 or values[0].kind != "str":
            return None
        return values[0].hop(
            "declared-default",
            decl.stmt_id,
            u.qualname + "." + raw,
            "default-activation",
        )

    def imported(self, u, st, d):
        mod = st.module_qualname
        if st.relative_level:
            parts = u.module_qualname.split(".")
            offset = st.relative_level - int(u.module_qualname in self.lens.packages)
            if offset >= len(parts) or offset < 0:
                return
            mod = ".".join(parts[: len(parts) - offset] + ([mod] if mod else []))
        if st.imported_symbol == "*" or u.module_qualname in self.wild:
            return
        sym = st.imported_symbol
        if not sym and st.target_var == mod.partition(".")[0]:
            mod = st.target_var
        q = mod + "." + sym if sym else mod
        marker = Token("receipt", q).hop("import", st.stmt_id, q)
        home = self.module(mod)
        if sym and home and self.writes.get((self.mods[home].scope_id, sym)):
            for v in self.read(self.mods[home], sym, (), None, d - 1):
                yield v.via(marker)
            return
        child = self.module(q)
        if child:
            yield Token("module", child).via(marker)
        elif (
            not home
            and mod not in self.mods
            and not self._module_map.get(mod)
            and mod.partition(".")[0] not in self.mods
            and not self._module_map.get(mod.partition(".")[0])
        ):
            yield Token("external", q).via(marker)

    def defined_value(self, u, st, env, d):
        i = st.stmt_id
        if isinstance(st, ir.IRAssignConst):
            v = st.lit_val
            if type(v) is str and len(v) <= 400:
                yield Token("str", v).hop("literal", i, "str")
            elif type(v) in (bool, int, type(None)):
                yield Token(type(v).__name__, str(v)).hop("literal", i, type(v).__name__)
        elif isinstance(st, ir.IRImportStmt):
            yield from self.imported(u, st, d)
        elif isinstance(st, ir.IRCopyVar):
            if (
                env
                and env[-1].uid == u.scope_id
                and env[-1].iteration
                and env[-1].iteration[0] == i
            ):
                yield env[-1].iteration[1].hop("iteration-binding", i, st.target)
                return
            is_bound = (
                st.source in self._params[u.scope_id]
                and not self.writes.get((u.scope_id, st.source))
                and any(f.uid == u.scope_id and st.source in dict(f.actuals) for f in env)
            )
            holder = self.scope_for(u, st.source)
            decl = self.defined(holder, st.source) if holder else None
            # The compiler may materialize a module or class name before the
            # indexing expression. Reconnect only a unique, prior module binding.
            checked = bool(
                holder
                and decl
                and (
                    (holder is u and self.pos[decl.stmt_id] < self.pos[i])
                    or (
                        holder.kind is ir.ScopeKind.MODULE
                        and any(
                            self.w.layout[f.site][0] is holder
                            and self.pos[decl.stmt_id] < self.pos[f.site]
                            for f in env
                        )
                    )
                )
            )
            if not st.may_read_unbound or is_bound or checked:
                for v in self.read(u, st.source, env, i, d - 1):
                    if st.may_read_unbound and not is_bound:
                        v = v.uncertain("module-order")
                    yield v.hop(
                        "bound-read" if st.may_read_unbound else "copy",
                        i,
                        u.qualname + "." + st.target,
                    )
        elif isinstance(st, ir.IRAllocObj):
            if st.alloc_kind == "dict":
                yield self.table(u, st, env, "literal")
            elif st.alloc_kind in ("tuple", "list"):
                yield Token(
                    "sequence",
                    str(i),
                    data=(tuple(Ref(u.scope_id, x, i) for x in st.elem_vars), env),
                ).hop("sequence", i, st.alloc_kind)
        elif isinstance(st, ir.IRLoadAttr):
            bases = self.read(u, st.base_var, env, i, d - 1)
            if (
                not env
                and not self.tracing
                and st.attr_name in self.registry_fields
                and not any(
                    obj.kind in ("class", "object", "table", "module", "external") for obj in bases
                )
            ):
                bases = self.holders(u, st)
            for obj in bases:
                yield from self.attribute(obj, st.attr_name, u, st, env, d - 1)
        elif isinstance(st, ir.IRLoadSubscr):
            for obj in self.read(u, st.base_var, env, i, d - 1):
                if obj.kind not in ("sequence", "table"):
                    continue
                keys = self.read(u, st.index_var, env, i, d - 1)
                yield from self.select(obj, keys, u, st, env, d)
        elif terminal(st):
            yield from self.compute(u, st, env, d - 1)

    def table(self, u, st, env, flavor, cls=""):
        label = u.qualname + "." + (st.target or "<temporary>")
        return Token("table", label, data=Mapping(st.stmt_id, flavor, cls, env)).hop(
            "table", st.stmt_id, label
        )

    def member(self, c, key):
        if c not in self.class_nodes:
            return None
        if c in self.conditional:
            for parent in self.order(c):
                if key not in self.w.index.writes.get(parent, ()):
                    continue
                item = self.w.index.direct(parent, key)
                if not item or item.binding == "unknown" or item.target.qualname not in self.known:
                    return None
                return Member(item.target, item.binding, True)
            return None
        m = self.w.member(c, key)
        return m if m and m.scope.qualname in self.known else None

    def isdict(self, c):
        if c in self._base:
            return self._base[c]
        good = False
        for name in self.order(c):
            unit = self.known[name]
            mod = self.mods[unit.module_qualname]
            for base in self.class_nodes[name].bases:
                if (
                    isinstance(base, ast.Name)
                    and base.id == "dict"
                    and not self.writes[mod.scope_id, "dict"]
                ):
                    good = True
                if isinstance(base, ast.Name) and self.lens.imports[mod.qualname].get(base.id) in {
                    "collections.UserDict",
                    "collections.OrderedDict",
                    "collections.defaultdict",
                }:
                    good = True
                if (
                    isinstance(base, ast.Attribute)
                    and isinstance(base.value, ast.Name)
                    and self.lens.imports[mod.qualname].get(base.value.id) == "collections"
                    and base.attr in {"UserDict", "OrderedDict", "defaultdict"}
                ):
                    good = True
        self._base[c] = good
        return good

    def attribute(self, obj, key, u, st, env, d):
        if d < 0:
            return
        i = st.stmt_id
        if obj.kind in ("class", "fn") and key == "__name__":
            yield Token("str", qlast(obj.name)).via(obj).hop("name", i, key)
            return
        if obj.kind == "module":
            target = self.mods.get(obj.name)
            if not target or obj.name in self.wild:
                return
            if self.writes.get((target.scope_id, key)):
                for v in self.read(target, key, (), None, d - 1):
                    if (
                        self.attrs.get(key)
                        or key in self.attr_mutations
                        or "*" in self.attr_mutations
                        or target.qualname in self.dynamic
                    ):
                        v = v.uncertain("module-interference")
                    event = (
                        "module-attribute"
                        if any(p.operation == "import-module" for p in obj.path)
                        else "export"
                    )
                    yield v.via(obj).hop(event, i, obj.name + "." + key)
            elif child := self.module(obj.name + "." + key):
                yield (
                    Token("module", child)
                    .via(obj)
                    .hop("submodule", i, child, "module-availability")
                )
            return
        if obj.kind == "external":
            yield (
                Token("external", obj.name + "." + key).via(obj).hop("external-attribute", i, key)
            )
            return
        if obj.kind not in ("class", "object", "table"):
            return
        cls = obj.name if obj.kind != "table" else obj.data.cls
        if cls not in self.class_nodes:
            return
        m = self.member(cls, key)
        if m and m.binding in ("method", "classmethod", "staticmethod"):
            receiver = (
                None
                if (m.binding == "staticmethod" or (m.binding == "method" and obj.kind == "class"))
                else obj
            )
            if m.binding == "classmethod":
                receiver = Token("class", cls).via(obj)
            g = ("descriptor",) if m.guarded or not self.w.lineage_ok(cls) else ()
            if (
                self.attrs.get(key)
                or key in self.attr_mutations
                or "*" in self.attr_mutations
                or self.member(cls, "__getattribute__")
            ):
                g = (*g, "member-interference")
            yield (
                Token("fn", m.scope.qualname, data=(receiver, ()))
                .via(obj)
                .hop("member", i, m.scope.qualname, *g)
            )
            return
        if m and m.binding == "property" and obj.kind != "class":
            frame = self.bind(u, st, m.scope, obj, supplied=())
            if isinstance(frame, Frame):
                for v in self.returned(m.scope, (*env, frame), d - 1):
                    yield v.via(obj).hop("getter", i, m.scope.qualname, "descriptor")
            return
        if obj.kind != "class":
            for name in self.order(cls):
                rows = self.selfstores.get((name, key), ())
                for writer, store in rows[:8]:
                    context = env
                    mark = Token("receipt", name)
                    if (
                        obj.kind == "object"
                        and type(obj.data) is int
                        and qlast(writer.qualname) == "__init__"
                    ):
                        host, call = self.w.layout[obj.data]
                        init = self.member(cls, "__init__")
                        if not init or init.scope is not writer:
                            continue
                        bound = self.bind(host, call, writer, obj)
                        if not isinstance(bound, Frame):
                            continue
                        context = (bound,)
                        mark = mark.hop("initializer-entry", call.stmt_id, writer.qualname)
                    for v in self.read(writer, store.value_var, context, store.stmt_id, d - 1):
                        receipt = mark.hop("store", store.stmt_id, name + "." + key, "field-origin")
                        yield v.via(receipt, obj).hop("field", i, cls + "." + key)
        for name in self.order(cls):
            owner = self.known[name]
            if not self.writes.get((owner.scope_id, key)):
                continue
            for v in self.read(owner, key, (), None, d - 1):
                yield v.via(obj).hop("class-field", i, name + "." + key, "class-state")
            return

    def returned(self, fn, env, d):
        source = self.defs.get(fn.scope_id)
        if d < 0 or len(env) > 5 or not source or source.is_async or source.is_generator:
            return
        rows = self.returns.get(fn.scope_id, ())
        if len(rows) > 12:
            return
        for op in rows:
            for v in self.read(fn, op.value_var, env, op.stmt_id, d - 1):
                yield v.hop(
                    "return",
                    op.stmt_id,
                    fn.qualname,
                    *(["branch-return"] if len(rows) > 1 else []),
                )

    def constructor(self, u, st, target):
        c = target.name
        init = self.member(c, "__init__")
        if not init:
            if not st.pos_args and not st.kw_args:
                gaps = (
                    ()
                    if self.w.lineage_ok(c) and not self.member(c, "__new__")
                    else ("constructor-protocol",)
                )
                return ("object-init", None, gaps)
            if (
                c in self.conditional
                and not self.class_nodes[c].bases
                and not self.member(c, "__new__")
            ):
                return None
            if self.isdict(c) or not self.w.lineage_ok(c):
                return ("inherited-init", None, ("external-initializer",))
            return None
        if init.binding != "method":
            return None
        result = self.bind(u, st, init.scope, Token("object", c))
        if result is None:
            return None
        gaps = []
        if type(result) is str:
            gaps.append(result)
        if init.guarded:
            gaps.append("descriptor")
        if (
            self.attrs.get("__init__")
            or "__init__" in self.attr_mutations
            or "*" in self.attr_mutations
        ):
            gaps.append("member-interference")
        if self.member(c, "__new__") or not self.w.lineage_ok(c):
            gaps.append("constructor-protocol")
        return ("initialize", init.scope, tuple(gaps))

    def frame(self, u, st, f, env):
        target = self.known.get(f.name)
        if not target or target.kind is not ir.ScopeKind.FUNCTION:
            return None
        bound, captured = f.data
        binding = self.bind(u, st, target, bound)
        if not isinstance(binding, Frame):
            return None
        base = env
        if captured and not env:
            base = captured
        elif captured and env[: len(captured)] != captured:
            return None
        if len(base) > 4 or target.scope_id in {fr.uid for fr in base}:
            return None
        return target, (*base, binding)
