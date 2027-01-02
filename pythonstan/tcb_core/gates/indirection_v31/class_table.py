"""One-way conditional calls through a copied class dictionary.

The owner is a nominal entry hypothesis. Its object must travel by explicit
Python arguments from an owner method to a real lookup. No class is supplied
by a request, a method-name search, or an unknown argument expansion.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from hashlib import sha256

from pythonstan.frontend.semantic_index_v31 import members
from pythonstan.frontend.symbol_index import resolve_relative_qualname
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, require
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_routes_v31 import reason, signed_target, symbol
from pythonstan.tcb_core.gates.witness_search_v31 import first
from pythonstan.tcb_core.gates.witness_table_v31 import var
from pythonstan.tcb_core.gates.witness_world_v31 import Member

MAX_HOPS = 6
MAX_STATES = 192
MAX_KEYS = 64
GAPS = (
    "branch",
    "dictionary-state",
    "holder-instance",
    "nominal-owner",
    "owner-entry",
    "runtime-dispatch",
    "selection-key",
)
HOOKS = frozenset({"__getattr__", "__getattribute__", "__setattr__", "__new__"})


def _one(items, label):
    items = tuple(items)
    require(len(items) == 1, label)
    return items[0]


def _raw(n):
    return n.id if isinstance(n, ast.Name) else None


def _attr(n, base):
    return n.attr if base and isinstance(n, ast.Attribute) and _raw(n.value) == base else None


def _step(action, op, value):
    return Step(action, op.stmt_id, value)


def _param(routes, value):
    return _one((name for operand, name in routes if operand == value), "argument")


@dataclass(frozen=True, slots=True)
class Entry:
    value: object
    cls: str
    initializer: object
    path: tuple


@dataclass(frozen=True, slots=True)
class Copy:
    owner: str
    field: str
    entries: tuple
    path: tuple


class Scanner:
    def __init__(self, w):
        self.w = w
        self.stats = Counter()
        self.modules = {
            u.module_qualname: u for u in w.units.values() if u.kind is ir.ScopeKind.MODULE
        }
        self.defs = {}
        self.stores = defaultdict(list)
        self.calls = defaultdict(list)
        self.pos = {}
        self.invalid = set()
        self.deps = {}
        self.cleaned = set()
        self.results = {}
        self._done = False
        for u in w.units.values():
            outer = w.units.get(u.parent_scope_id)
            for index, op in enumerate(u.stmts):
                self.pos[op.stmt_id] = index
                if op.stmt_id in u.compiler_only_dispatch_ids:
                    continue
                if isinstance(op, (ir.IRFuncDef, ir.IRClassDef)):
                    self.defs[op.child_scope_id] = op
                elif isinstance(op, ir.IRCallStmt):
                    self.calls[u.scope_id, _span(op)].append(op)
                elif (
                    isinstance(op, ir.IRStoreAttr)
                    and outer
                    and outer.kind is ir.ScopeKind.CLASS
                    and op.base_var == first(u)
                ):
                    self.stores[outer.qualname, op.attr_name].append((u, op))
        self._hazards = {}

    def _refuse(self, err):
        self.stats["refused_" + str(err)] += 1

    def _body(self, u):
        if u.kind is ir.ScopeKind.MODULE:
            return self.w.lens.modules[u.module_qualname]
        if u.kind is ir.ScopeKind.CLASS:
            require(u.qualname in self.w.classes, "class")
            return self.w.lens.classes[u.qualname]
        info = self.w.lens.defs.get(u.qualname)
        require(info and isinstance(info.node, ast.FunctionDef), "function")
        return info.node

    def _decl(self, u):
        tag = self.defs.get(u.scope_id)
        require(
            tag
            and not tag.decorator_vars
            and len(self.w.keys[u.qualname]) == 1
            and u.qualname not in self.w.lens.ambiguous,
            "definition",
        )
        require(u.module_qualname not in self.w.tainted and symbol(norm(u.qualname)), "scope")
        if isinstance(tag, ir.IRFuncDef):
            require(u.param_sig and not tag.is_generator and not tag.is_async, "suspended")
        node = self._body(u)
        parent = self.w.units[u.parent_scope_id]
        require(
            _span(tag) == _span(node)
            and node in self._body(parent).body
            and self.w.single(parent, node.name) is tag,
            "rebound",
        )
        return tag

    def _op(self, u, n):
        return _one(self.calls.get((u.scope_id, _span(n)), ()), "call-site")

    def _single(self, u, value, kind):
        op = self.w.single(u, value)
        require(isinstance(op, kind), "writer")
        return op

    def _stable(self, module, key):
        name = module.module_qualname
        require(name not in self.w.tainted and symbol(norm(name)), "module")
        if name not in self._hazards:
            changes = set()
            for n in ast.walk(self._body(module)):
                if isinstance(n, ast.Global):
                    changes.update(n.names)
                if (
                    isinstance(n, ast.Attribute)
                    and not isinstance(n.ctx, ast.Load)
                    and _raw(n.value)
                ):
                    changes.add(_raw(n.value))
                if (
                    isinstance(n, ast.Call)
                    and _raw(n.func) in {"setattr", "delattr"}
                    and n.args
                    and _raw(n.args[0])
                ):
                    changes.add(_raw(n.args[0]))
                if isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names):
                    changes.add("*")
            self._hazards[name] = changes
        require(not self._hazards[name].intersection({key, "*"}), "namespace")

    def _reference(self, u, raw, at):
        """One bare local import, direct global import or direct global declaration."""
        mod = self.modules[u.module_qualname]
        self._stable(mod, raw)
        scope = mod if u is mod or raw in u.global_vars else u
        link = self.w.single(scope, raw)
        require(
            link and (scope is not u or self.pos[link.stmt_id] < self.pos[at.stmt_id]), "reference"
        )
        if isinstance(link, ir.IRImportStmt):
            require(link.imported_symbol and link.imported_symbol != "*", "import")
            found = resolve_relative_qualname(
                mod.module_qualname,
                mod.module_qualname in self.w.lens.packages,
                link.module_qualname,
                link.relative_level,
            )
            require(
                found in self.modules
                and any(
                    isinstance(n, ast.ImportFrom)
                    and n.lineno == link.span.start_line
                    and any(
                        a.name == link.imported_symbol and (a.asname or a.name) == raw
                        for a in n.names
                    )
                    for n in self._body(scope).body
                ),
                "direct-import",
            )
            mod = self.modules[found]
            raw = link.imported_symbol
            self._stable(mod, raw)
        else:
            require(scope is mod, "local-shadow")
        return mod, raw, link

    def _resolve(self, u, raw, at):
        owner, key, link = self._reference(u, raw, at)
        op = self._single(owner, key, (ir.IRFuncDef, ir.IRClassDef))
        target = self.w.units[op.child_scope_id]
        require(self._decl(target) is op, "symbol")
        return target, (_step("reference", link, target.qualname),)

    def _clean(self, cls):
        if cls not in self.cleaned:
            require(cls in self.w.classes and self.w.lineage_ok(cls), "mro")
            for name in self.w.order(cls):
                base = self.w.classes[name]
                self._decl(base)
                self._stable(self.modules[base.module_qualname], self._body(base).name)
                require(
                    not self._body(base).keywords
                    and HOOKS.isdisjoint(self.w.index.writes.get(name, ())),
                    "hook",
                )
                for stmt in self._body(base).body:
                    if not isinstance(stmt, ast.FunctionDef):
                        continue
                    names = (*stmt.args.posonlyargs, *stmt.args.args)
                    if not names:
                        continue
                    receiver = names[0].arg
                    for n in members(stmt):
                        if (
                            isinstance(n, ast.Call)
                            and _raw(n.func) in {"setattr", "delattr"}
                            and len(n.args) > 1
                            and _raw(n.args[0]) == receiver
                        ):
                            k = n.args[1]
                            self.invalid.add(
                                (
                                    name,
                                    k.value
                                    if isinstance(k, ast.Constant) and type(k.value) is str
                                    else "*",
                                )
                            )
                        if (
                            isinstance(n, ast.Attribute)
                            and isinstance(n.ctx, ast.Del)
                            and _raw(n.value) == receiver
                        ):
                            self.invalid.add((name, n.attr))
            self.cleaned.add(cls)

    def _method(self, cls, key):
        self._clean(cls)
        method = self.w.member(cls, key)
        require(method and method.binding == "method" and not method.guarded, "method")
        fn = method.scope
        self._decl(fn)
        require(first(fn) and not self.w.binding.get((fn.scope_id, first(fn))), "self-write")
        for c in self.w.order(cls):
            require(
                not self.stores.get((c, key))
                and not any((c, k) in self.invalid for k in (key, "__class__", "*")),
                "method-write",
            )
        return fn

    def _field(self, owner, fn, store):
        key = store.attr_name
        require(
            len(self.stores[owner, key]) == 1 and self.stores[owner, key][0][0] is fn, "field-write"
        )
        require(
            not any(
                key in self.w.index.writes.get(c, ())
                or any((c, k) in self.invalid for k in (key, "__class__", "*"))
                for c in self.w.order(owner)
            ),
            "descriptor",
        )

    def _table_state(self, scope, variable, attr=None):
        for node in members(self._body(scope)):
            if isinstance(node, ast.Subscript) and not isinstance(node.ctx, ast.Load):
                obj = node.value
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr
                in {
                    "update",
                    "pop",
                    "popitem",
                    "clear",
                    "setdefault",
                    "__delitem__",
                    "__setitem__",
                    "__ior__",
                }
            ):
                obj = node.func.value
            else:
                continue
            hit = _attr(obj, variable) == attr if attr else _raw(obj) == variable
            require(not hit, "mapping-write")

    def _bind(self, target, op, bound):
        args = arguments(op)
        require(args is not None, "unpack")
        self.stats["native_binds"] += 1
        plan = bind(
            Member(target, "method" if bound else "function", False), op, None, args, bound=bound
        )
        if not plan or (bound and plan[0] != first(target)):
            self.stats["failed_binds"] += 1
            raise Refused("arity")
        return plan[1]

    def _named_call(self, u, n):
        op = self._op(u, n)
        require(_raw(n.func) == op.func_var, "callee")
        target, trace = self._resolve(u, op.func_var, op)
        construct = target.kind is ir.ScopeKind.CLASS
        if construct:
            trace += (
                _step("class", self._decl(target), target.qualname),
                _step("construct", op, target.qualname),
            )
            target = self._method(target.qualname, "__init__")
        mapping = self._bind(target, op, construct)
        return target, mapping, (*trace, _step("bind", op, target.qualname))

    def _allocation(self, owner):
        """Require ordinary construction. Method entry on the object remains conditional."""
        cls = self.w.classes[owner]
        label = self._body(cls).name
        calls = []
        for u in self.w.units.values():
            if u.kind is ir.ScopeKind.CLASS:
                continue
            for op in u.stmts:
                if (
                    not isinstance(op, ir.IRCallStmt)
                    or op.func_var != label
                    or op.stmt_id in u.compiler_only_dispatch_ids
                ):
                    continue
                try:
                    if u.kind is not ir.ScopeKind.MODULE:
                        self._decl(u)
                    expr = _one(
                        (
                            n
                            for n in members(self._body(u))
                            if isinstance(n, ast.Call) and _span(n) == _span(op)
                        ),
                        "allocation-site",
                    )
                    dest, _, trace = self._named_call(u, expr)
                    require(
                        dest is self._method(owner, "__init__")
                        and any(s.operation == "construct" and s.symbol == owner for s in trace),
                        "allocation",
                    )
                    calls.append((norm(u.qualname), _span(op), trace))
                except Refused:
                    continue
        require(calls, "owner-origin")
        return min(calls)[2]

    def _entries(self, source, table):
        tag = self._body(source)
        d = _one(
            (
                n.value
                for n in tag.body
                if isinstance(n, ast.Assign)
                and len(n.targets) == 1
                and _raw(n.targets[0]) == table.target
                and isinstance(n.value, ast.Dict)
                and _span(n.value) == _span(table)
            ),
            "dictionary",
        )
        require(
            table.alloc_kind == "dict"
            and 0 < len(d.keys) == len(table.key_vars) == len(table.elem_vars) <= MAX_KEYS,
            "width",
        )
        seen = set()
        for k, v, r, s in zip(d.keys, d.values, table.key_vars, table.elem_vars, strict=True):
            literal = self._single(source, r, ir.IRAssignConst)
            require(
                isinstance(k, ast.Constant)
                and type(k.value) in (str, int)
                and k.value not in seen
                and type(k.value) is type(literal.lit_val)
                and k.value == literal.lit_val
                and _raw(v) == s,
                "key",
            )
            seen.add(k.value)
            cls, trace = self._resolve(source, s, table)
            require(cls.kind is ir.ScopeKind.CLASS, "non-class")
            fn = self._method(cls.qualname, "__init__")
            trace += (
                _step("entry-key", literal, cls.qualname),
                _step("entry-class", self._decl(cls), cls.qualname),
            )
            yield Entry(k.value, cls.qualname, fn, trace)

    def _table(self, cls, fn, st, copy, access):
        require(
            self._method(cls, "__init__") is fn and not copy.pos_args and not copy.kw_args, "copy"
        )
        self._field(cls, fn, st)
        n = _one(
            (
                x.value
                for x in self._body(fn).body
                if isinstance(x, ast.Assign)
                and len(x.targets) == 1
                and _attr(x.targets[0], first(fn)) == st.attr_name
                and isinstance(x.value, ast.Call)
                and _span(x.value) == _span(copy)
            ),
            "store",
        )
        require(
            _attr(n.func, access.base_var) == "copy" and _span(n.func) == _span(access), "copy-load"
        )
        source, name, link = self._reference(fn, access.base_var, access)
        table = self._single(source, name, ir.IRAllocObj)
        self._table_state(source, name)
        self._table_state(fn, access.base_var)
        self._table_state(fn, first(fn), st.attr_name)
        entries = tuple(self._entries(source, table))
        label = source.qualname + "." + name
        trace = (
            *self._allocation(cls),
            _step("table", table, label),
            _step("import-table", link, label),
            _step("copy-table", copy, label),
            _step("store-table", st, cls + "." + st.attr_name),
        )
        self.stats["tables"] += 1
        self.stats["entries"] += len(entries)
        return Copy(cls, st.attr_name, entries, trace)

    def _copies(self):
        for (cls, _), writes in self.stores.items():
            if len(writes) != 1:
                continue
            fn, st = writes[0]
            copy = self.w.single(fn, st.value_var)
            if not isinstance(copy, ir.IRCallStmt):
                continue
            read = self.w.single(fn, copy.func_var)
            if (
                not isinstance(read, ir.IRLoadAttr)
                or read.attr_name != "copy"
                or not read.base_var.isidentifier()
            ):
                continue
            try:
                yield self._table(cls, fn, st, copy, read)
            except Refused as exc:
                self._refuse(exc)

    def _plain(self, cls):
        root = self.w.classes[cls]
        for n in self._body(root).body:
            if not isinstance(n, ast.FunctionDef) or n.decorator_list:
                continue
            try:
                fn = self._method(cls, n.name)
            except Refused:
                continue
            if self.w.units[fn.parent_scope_id] is root:
                yield fn

    def _handoff(self, copy):
        """Carry a single receiver through actual calls, preserving its parameter identity."""
        todo = deque()
        for method in self._plain(copy.owner):
            entry = _step("nominal-owner", self._decl(method), copy.owner)
            todo.append((method, first(method), (*copy.path, entry), 0))
        seen = set()
        while todo:
            u, key, t, depth = todo.popleft()
            state = (u.scope_id, key)
            if state in seen:
                continue
            if len(seen) >= MAX_STATES:
                self.stats["enumeration_limit"] += 1
                return
            seen.add(state)
            self.stats["states"] += 1
            if self.w.binding.get(state):
                continue
            for n in members(self._body(u)):
                if not isinstance(n, ast.Call) or not _raw(n.func):
                    continue
                if not any(_raw(v) == key for v in [*n.args, *(kw.value for kw in n.keywords)]):
                    continue
                try:
                    op = self._op(u, n)
                    target, mapping, trace = self._named_call(u, n)
                    formal = _param(mapping, key)
                    flow = t + trace + (_step("argument", op, formal),)
                    if any(part.operation == "construct" for part in trace):
                        yield (
                            u,
                            key,
                            op,
                            target,
                            formal,
                            mapping,
                            t,
                            (*trace, _step("argument", op, formal)),
                        )
                    if depth < MAX_HOPS:
                        todo.append((target, formal, flow, depth + 1))
                    else:
                        self.stats["depth_limit"] += 1
                except Refused as exc:
                    self._refuse(exc)

    def _lookup(self, copy, host, key, op, value):
        sub = self._single(host, value, ir.IRLoadSubscr)
        read = self._single(host, sub.base_var, ir.IRLoadAttr)
        require(
            read.base_var == key
            and read.attr_name == copy.field
            and self.pos[read.stmt_id] < self.pos[sub.stmt_id] < self.pos[op.stmt_id],
            "holder",
        )
        n = _one(
            (
                x
                for x in members(self._body(host))
                if isinstance(x, ast.Subscript) and _span(x) == _span(sub)
            ),
            "selector",
        )
        require(_attr(n.value, key) == copy.field and _span(n.value) == _span(read), "read")
        require(
            not isinstance(n.slice, (ast.Tuple, ast.Set, ast.List, ast.Dict, ast.Slice)), "non-key"
        )
        self._table_state(host, key, copy.field)
        literal = self.w.single(host, sub.index_var)
        options = copy.entries
        if isinstance(literal, ir.IRAssignConst):
            options = tuple(
                e
                for e in options
                if type(e.value) is type(literal.lit_val) and e.value == literal.lit_val
            )
        require(options, "miss")
        trace = (_step("owner-read", read, copy.owner), _step("select", sub, copy.field))
        return options, trace

    def _product(self, fn, formal, slot):
        """The supplied class is non-None. Only that precise fallback is harmless."""
        receiver = first(fn)
        cls = self.w.units[fn.parent_scope_id].qualname
        nodes = self._body(fn).body
        require(not self.w.binding.get((fn.scope_id, formal)), "carrier-write")
        guard = ()
        writes = self.w.binding.get((fn.scope_id, slot), ())
        if writes:
            other = _one(writes, "class-writes")
            cond = _one(
                (
                    n
                    for n in nodes
                    if isinstance(n, ast.If)
                    and not n.orelse
                    and len(n.body) == 1
                    and isinstance(n.body[0], ast.Assign)
                    and len(n.body[0].targets) == 1
                    and _raw(n.body[0].targets[0]) == slot
                    and _span(n.body[0].value) == _span(other)
                ),
                "fallback",
            )
            test = cond.test
            require(
                isinstance(test, ast.Compare)
                and _raw(test.left) == slot
                and len(test.ops) == 1
                and isinstance(test.ops[0], ast.Is)
                and isinstance(test.comparators[0], ast.Constant)
                and test.comparators[0].value is None,
                "fallback-guard",
            )
            guard = (_step("skip-null-default", other, slot),)
        a = _one(
            (
                n
                for n in nodes
                if isinstance(n, ast.Assign)
                and len(n.targets) == 1
                and _attr(n.targets[0], receiver)
                and isinstance(n.value, ast.Call)
                and _raw(n.value.func) == slot
            ),
            "holder-store",
        )
        launch = self._op(fn, a.value)
        require(
            launch.func_var == slot and launch.pos_args and launch.pos_args[0] == (formal, False),
            "class-packet",
        )
        if writes:
            require(nodes.index(cond) < nodes.index(a), "fallback-order")
        key = a.targets[0].attr
        st = _one((s for u, s in self.stores.get((cls, key), ()) if u is fn), "product-store")
        self._field(cls, fn, st)
        require(
            st.value_var == launch.target
            and self.w.single(fn, st.value_var) is launch
            and self.pos[launch.stmt_id] < self.pos[st.stmt_id],
            "product",
        )
        return launch, st, guard

    def _sites(self, fn, field=None):
        self_arg = first(fn)
        for n in members(self._body(fn)):
            if not isinstance(n, ast.Call) or not isinstance(n.func, ast.Attribute):
                continue
            base = n.func.value
            if (field and _attr(base, self_arg) != field) or (not field and _raw(base) != self_arg):
                continue
            try:
                call = self._op(fn, n)
                load = self._single(fn, call.func_var, ir.IRLoadAttr)
                require(
                    load.attr_name == n.func.attr and _span(load) == _span(n.func), "method-read"
                )
                steps = ()
                if field:
                    before = self._single(fn, load.base_var, ir.IRLoadAttr)
                    require(
                        before.attr_name == field
                        and before.base_var == self_arg
                        and _span(before) == _span(base),
                        "product-read",
                    )
                    steps = (_step("product-read", before, field),)
                else:
                    require(load.base_var == self_arg, "receiver")
                yield call, load, steps
            except Refused as exc:
                self._refuse(exc)

    def _seal(self, trace, target):
        # The library and production projection of a full world use the same
        # source trees. Statement IDs and the unrelated test modules differ.
        modules = {self.w.layout[s.site][0].module_qualname for s in trace}
        modules.add(target.module_qualname)
        for step in trace:
            if step.operation == "bind":
                modules.update(u.module_qualname for u in self.w.keys.get(step.symbol, ()))
            if step.operation in {"class", "entry-class", "nominal-owner"}:
                modules.update(self.w.classes[c].module_qualname for c in self.w.order(step.symbol))
        for name in modules:
            if name not in self.deps:
                tree = self.w.lens.modules[name]
                self.deps[name] = sha256(
                    ast.dump(tree, include_attributes=True).encode()
                ).hexdigest()
        data = tuple(sorted((norm(name), self.deps[name]) for name in modules))
        return sha256(repr(data).encode()).hexdigest()

    def _offer(self, u, call, target, t, kind):
        self.stats["considered"] += 1
        path = (
            *t,
            _step("source-sha256", call, self._seal(t, target)),
            _step("bind", call, target.qualname),
        )
        row = Candidate(
            u.qualname,
            target.qualname,
            _span(call),
            call.stmt_id,
            "classtable." + kind,
            "conditional",
            path,
            GAPS,
        )
        failure = reason(self.w, row)
        if failure or not signed_target(row):
            self.stats["refused_" + (failure or "target")] += 1
            return
        k = (call.stmt_id, target.qualname)
        rank = (
            len(path),
            tuple((p.operation, norm(p.symbol), _span(self.w.layout[p.site][1])) for p in path),
        )
        if k not in self.results or rank < self.results[k][0]:
            self.results[k] = (rank, row)

    def _emit(self, ctor, create, store, entry, t):
        self._bind(entry.initializer, create, True)
        proof = t + entry.path + (_step("apply-class", create, entry.cls),)
        self._offer(ctor, create, entry.initializer, proof, "construct")
        proof += (
            _step("bind", create, entry.initializer.qualname),
            _step("store-product", store, store.attr_name),
        )
        owner = self.w.units[ctor.parent_scope_id].qualname
        for fn in self._plain(owner):
            for op, load, steps in self._sites(fn, store.attr_name):
                try:
                    method = self._method(entry.cls, load.attr_name)
                    self._bind(method, op, True)
                except Refused as exc:
                    self._refuse(exc)
                    continue
                a = proof + steps + (_step("product-member", load, method.qualname),)
                self._offer(fn, op, method, a, "product")
                for use, read, _ in self._sites(method):
                    try:
                        dest = self._method(entry.cls, read.attr_name)
                        self._bind(dest, use, True)
                        tail = (
                            *a,
                            _step("bind", op, method.qualname),
                            _step("same-receiver", read, dest.qualname),
                        )
                        self._offer(method, use, dest, tail, "virtual")
                    except Refused as exc:
                        self._refuse(exc)

    def _run(self):
        for copy in self._copies():
            for host, key, op, ctor, formal, route, chain, handoff in self._handoff(copy):
                for varname, param in route:
                    if not isinstance(self.w.single(host, varname), ir.IRLoadSubscr):
                        continue
                    try:
                        options, read = self._lookup(copy, host, key, op, varname)
                        create, store, extra = self._product(ctor, formal, param)
                    except Refused as exc:
                        self._refuse(exc)
                        continue
                    self.stats["bridges"] += 1
                    t = chain + read + handoff + (_step("selected-class", op, param),) + extra
                    for entry in options:
                        try:
                            self._emit(ctor, create, store, entry, t)
                        except Refused as exc:
                            self._refuse(exc)

    def scan(self, focus=None):
        if not self._done:
            self._run()
            self._done = True
        self.stats["rows"] = len(self.results)
        return tuple(
            self.results[k][1] for k in sorted(self.results) if focus is None or k[0] in focus
        )


def guard(engine, row):
    """Apply live vetoes only to a route reconstructed from the current source."""
    w = engine.world
    ev = engine.ev

    def open_value(u, label):
        require(var(u.scope_id, label) not in ev.known, "closed_carrier")

    binds = {p.site: p.symbol for p in row.path if p.operation == "bind"}
    products = {p.site for p in row.path if p.operation == "apply-class"}
    for step in row.path:
        host, op = w.layout[step.site]
        require(host.module_qualname not in ev.polluted, "polluted")
        action = step.operation
        if action in ("argument", "selected-class"):
            callee = _one(w.keys.get(binds.get(step.site), ()), "unknown-handoff")
            open_value(callee, step.symbol)
        elif action == "bind":
            callee = _one(w.keys.get(step.symbol, ()), "unknown-callee")
            require(callee.module_qualname not in ev.polluted, "polluted")
            load = w.single(host, op.func_var)
            if isinstance(load, ir.IRLoadAttr) or step.site in products:
                require(step.site not in ev.closed, "closed_carrier_call")
        elif action == "nominal-owner":
            u = w.units[op.child_scope_id]
            open_value(u, first(u))
        elif action in ("owner-read", "product-read", "product-member", "same-receiver"):
            open_value(host, op.base_var)
            open_value(host, op.target)
        elif action in ("store-product", "store-table"):
            open_value(host, op.base_var)
            open_value(host, op.value_var)
        elif action == "select":
            open_value(host, op.target)
            if not isinstance(w.single(host, op.index_var), ir.IRAssignConst):
                open_value(host, op.index_var)
        elif action == "apply-class":
            open_value(host, op.func_var)
            open_value(host, op.target)
