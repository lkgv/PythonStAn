"""Reject cross-module replacements of names supporting a physical use.

Provide all signed route modules plus the original class, method, import,
singleton, driver and local alias spellings. This check only consumes syntax.
Native field, binding, MRO and frame checks are still required. Nothing here
opens or closes a port, promotes an edge, or supplies a receiver.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from itertools import product

from pythonstan.tcb_core.gates.recent_object_v31 import require
from pythonstan.tcb_core.gates.replacement_flow_v31 import LexicalEffects, arms as _arms

_PATCH = frozenset({"unittest.mock.patch", "mock.patch"})
_SPECIAL = frozenset({"__dict__", "__globals__", "__kwdefaults__", "__defaults__", "__code__"})
_BUILTIN = frozenset(
    {
        "setattr",
        "delattr",
        "getattr",
        "vars",
        "globals",
        "__import__",
        "type",
        "object",
    }
)
_MUTATORS = frozenset(
    {"builtins.setattr", "builtins.delattr", "builtins.*"}
    | {
        f"builtins.{kind}.{attr}"
        for kind in ("object", "type")
        for attr in ("__setattr__", "__delattr__")
    }
)
_UNKNOWN = "?"


def _canonical(name):
    return name.removeprefix("src.")


def _ancestors(path):
    while path:
        yield path
        path = path.rpartition(".")[0]


def _unbound(name):
    return {"builtins." + name} if name in _BUILTIN else {_UNKNOWN}


class _Index(LexicalEffects):
    def __init__(self, lens):
        super().__init__(_unbound)
        self.lens = lens
        self.rows = set()
        self.patchers = defaultdict(set)
        self.handles = {}
        self.active = set()
        self.exports = {
            _canonical(m + "." + key): _canonical(value)
            for m, symbols in lens.imports.items()
            for key, value in symbols.items()
        }

    def build(self):
        for module, tree in self.lens.modules.items():
            self.module = self.owner = module
            self.names = {key: {value} for key, value in self.lens.imports[module].items()}
            self.strings = {}
            for n in tree.body:
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    self.names.setdefault(n.name, {module + "." + n.name})
            self._scan(tree.body)
        for path in self.active:
            self.rows.update(self.patchers.get(path, ()))
        return frozenset(self.rows)

    def _aliases(self, path):
        """Keep both the exporting spelling and each explicitly imported origin."""
        path = _canonical(path)
        seen = set()
        while True:
            yield path
            key = next((p for p in _ancestors(path) if p in self.exports), None)
            if key is None or key in seen:
                break
            seen.add(key)
            path = self.exports[key] + path[len(key) :]

    def _write(self, owners, keys):
        self.rows.update(product(owners, keys))

    def _mapping(self, paths, keys):
        for path in paths:
            owner, _, entry = path.rpartition(".")
            if path == "sys.modules":
                self._write({""}, keys)
            elif entry in {"__dict__", "__globals__"} or (
                entry == "*" and not owner.startswith("?")
            ):
                self._write({owner}, keys)
            elif entry in {"__kwdefaults__", "__defaults__", "__code__"}:
                obj, _, method = owner.removesuffix(".__func__").rpartition(".")
                self._write({obj or _UNKNOWN}, {method})

    def _strings(self, n):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            return {n.value}
        if isinstance(n, ast.Name):
            return self.strings.get(n.id, {None})
        if isinstance(n, ast.IfExp):
            return set().union(*(self._strings(x) for x in _arms(n)))
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
            left, right = self._strings(n.left), self._strings(n.right)
            if len(left) * len(right) <= 128:
                return {
                    a + b if None not in (a, b) and len(a) + len(b) <= 1024 else None
                    for a, b in product(left, right)
                }
        return {None}

    def _refs(self, n):
        return {p for raw in self._expr(n) for p in self._aliases(raw)} or {_UNKNOWN}

    def _expr(self, n):
        if isinstance(n, ast.Name):
            yield from self.names.get(n.id, _unbound(n.id))
        elif isinstance(n, ast.Attribute):
            for base in self._refs(n.value):
                yield base + "." + n.attr
        elif isinstance(n, ast.IfExp):
            for arm in _arms(n):
                yield from self._refs(arm)
        elif isinstance(n, ast.Subscript):
            yield from self._mapping_read(n)

        elif isinstance(n, ast.Call):
            for op in self._refs(n.func):
                yield from self._result(op, n)

    def _mapping_read(self, n):
        for base, key in product(self._refs(n.value), self._strings(n.slice)):
            if key is not None and base == "sys.modules":
                yield key
            if key is not None and base.endswith(".__dict__"):
                yield base.removesuffix(".__dict__") + "." + key

    def _result(self, op, n):
        args = n.args
        if op in _PATCH or op.rpartition(".")[0] in _PATCH:
            ident = self._patcher(n, op)
            yield ident
        elif op == "builtins.getattr" and len(args) >= 2:
            for owner, key in product(self._refs(args[0]), self._strings(args[1])):
                yield owner + "." + (key or "*")
        else:
            yield from self._namespace(op, args)

    def _namespace(self, op, args):
        if op == "builtins.vars" and len(args) == 1:
            for base in self._refs(args[0]):
                yield base + ".__dict__"
        elif op == "builtins.globals" and not args:
            yield self.module + ".__dict__"
        elif op in {"builtins.__import__", "importlib.import_module", "sys.modules.get"} and args:
            yield from self._strings(args[0]) - {None}

    def _patcher(self, n, op):
        # The signed AST owns each allocation. Use a local ordinal so
        # repeat visits share a handle and no process address ever escapes.
        label = self.handles.setdefault(n, len(self.handles))
        ident = f"#{label}:{op}"
        if ident not in self.patchers:
            # A delayed activation uses the original operands.
            outer = self.rows
            self.rows = self.patchers[ident]
            try:
                self._patch(op, n)
            finally:
                self.rows = outer
        return ident

    def _patch(self, kind, call):
        args = call.args
        kw = {k.arg: k.value for k in call.keywords}
        subject = args[0] if args else kw.get("target")
        if kind in _PATCH:
            for full in self._strings(subject):
                if full and "." in full:
                    owner, _, label = full.rpartition(".")
                    self._write(self._aliases(owner), {label})
                else:
                    self._write({_UNKNOWN}, {None})
        elif kind.endswith(".object"):
            key = args[1] if len(args) > 1 else kw.get("attribute")
            self._write(self._refs(subject), self._strings(key))
        elif kind.endswith(".dict"):
            self._dictionary_patch(subject, args, kw)
        elif kind.endswith(".multiple"):
            owners = self._strings(subject) - {None} or self._refs(subject)
            self._write(owners, set(kw) - {"target"})
        elif kind.endswith(".*"):
            self._write({_UNKNOWN}, {None})

    def _dictionary_patch(self, subject, args, kw):
        target = subject or kw.get("in_dict")
        paths = self._strings(target) - {None} or self._refs(target)
        clear = args[2] if len(args) > 2 else kw.get("clear")
        if clear and not (isinstance(clear, ast.Constant) and not clear.value):
            self._mapping(paths, {None})
        values = args[1:2] or ([kw["values"]] if "values" in kw else [])
        self._updates(
            paths,
            values,
            (k for k in kw if k not in {"in_dict", "clear", "values"}),
        )

    def _updates(self, paths, args, keywords):
        for item in args:
            if isinstance(item, ast.Dict):
                for key in item.keys:
                    self._mapping(paths, self._strings(key))
            else:
                self._mapping(paths, {None})
        self._mapping(paths, set(keywords))

    def _delayed_call(self, op, node):
        if op in _PATCH or op.rpartition(".")[0] in _PATCH:
            ident = self._patcher(node, op)
            # A bare construction or unused binding is inert. A callback,
            # a container, a with block or a passed argument can activate it.
            if node not in self.discarded:
                self.active.add(ident)
            return True
        if op in {"functools.partial", "functools.partialmethod"} and node.args:
            bound = ast.Call(func=node.args[0], args=node.args[1:], keywords=node.keywords)
            for fn in self._refs(node.args[0]):
                if fn in _PATCH or fn.rpartition(".")[0] in _PATCH:
                    self._patch(fn, bound)
                elif fn in _MUTATORS:
                    owner = self._refs(bound.args[0]) if bound.args else {_UNKNOWN}
                    key = self._strings(bound.args[1]) if len(bound.args) > 1 else {None}
                    self._write(owner, key)
            return True
        return False

    def visit_Call(self, node):
        args = node.args
        for op in self._refs(node.func):
            if self._delayed_call(op, node):
                continue
            owner, _, method = op.rpartition(".")
            if method in {"start", "__enter__"}:
                self.active.add(owner)
            elif op.startswith("#"):
                self.active.add(op)
            elif op in _MUTATORS and len(args) >= 2:
                self._write(self._refs(args[0]), self._strings(args[1]))
            elif args and (
                method in {"__setattr__", "__delattr__"}
                or (method == "*" and not owner.startswith("?"))
            ):
                self._write({owner}, self._strings(args[0]))
            else:
                self._mapping_call(op, owner, method, node)
        self.generic_visit(node)

    def _mapping_call(self, op, owner, method, node):
        args = node.args
        if op in {"operator.setitem", "operator.delitem"} and len(args) >= 2:
            self._mapping(self._refs(args[0]), self._strings(args[1]))
        elif method in {"__setitem__", "__delitem__", "pop", "setdefault"} and args:
            self._mapping({owner}, self._strings(args[0]))
        elif method in {"update", "__ior__"}:
            self._updates({owner}, args, (k.arg for k in node.keywords))
        elif method in {"clear", "popitem"}:
            self._mapping({owner}, {None})

    def visit_Subscript(self, node):
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self._mapping(self._refs(node.value), self._strings(node.slice))
        self.generic_visit(node)

    def visit_Attribute(self, node):
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            if node.attr in _SPECIAL:
                self._mapping(self._refs(node), {None})
            else:
                owners = {x for x in self._refs(node.value) if not x.startswith("?")}
                self._write(owners, {node.attr})
        self.generic_visit(node)

    def visit_withitem(self, node):
        self.active.update(self._refs(node.context_expr))
        self.generic_visit(node)

    def _targets(self, target, value):
        # Evaluate every right side in the pre-assignment environment.
        if isinstance(target, (ast.Tuple, ast.List)):
            known = isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts)
            for i, part in enumerate(target.elts):
                yield from self._targets(part, value.elts[i] if known else None)
        elif isinstance(target, ast.Starred):
            yield from self._targets(target.value, None)
        else:
            yield target, self._refs(value), self._strings(value)

    def _assign(self, target, value):
        for dest, refs, strings in tuple(self._targets(target, value)):
            self._record(dest, refs, strings)

    def _record(self, target, refs, strings):
        exported = set()
        if isinstance(target, ast.Name):
            self._bind(target.id, refs, strings)
            if not self.depth:
                exported.add(_canonical(self.module + "." + target.id))
        elif isinstance(target, ast.Attribute):
            exported = self._refs(target)
        for name, ref in product(exported, refs):
            if ref in self.patchers:
                self.patchers[name].update(self.patchers[ref])

    def visit_AugAssign(self, node):
        if isinstance(node.op, ast.BitOr):
            self._updates(self._refs(node.target), [node.value], ())
        self.generic_visit(node)


def _index(ctx):
    cache = getattr(ctx, "_replacement_index", None)
    if cache is None or cache[0] is not ctx.lens:
        # A ProofIndex owns one immutable semantic lens for this revision.
        # Cache only syntax, never a previous certificate's verdict.
        source = {_canonical(m) for m in ctx.lens.modules}
        cache = ctx._replacement_index = (ctx.lens, source, _Index(ctx.lens).build())
    return cache


def check(ctx, *, modules, labels):
    """Refuse a conflicting source write on this path. No solver mutation."""
    modules = {_canonical(m) for m in modules}
    labels = frozenset(labels)
    require(modules and labels and all(isinstance(key, str) and key for key in labels))
    cache = _index(ctx)
    require(modules.issubset(cache[1]))
    protected = {p for m in modules for p in _ancestors(m)}
    for owner, key in cache[2]:
        _guard_write(owner, key, protected, modules, labels, cache[1])


def _guard_write(owner, key, protected, modules, labels, sources):
    if not owner:
        require(key is not None and _canonical(key) not in protected)
    elif owner == "builtins" or owner.startswith(_UNKNOWN):
        require(key is not None and key not in labels)
    else:
        if key:
            require(_canonical(owner + "." + key) not in protected)
        source = next((s for s in _ancestors(_canonical(owner)) if s in sources), None)
        if source in modules:
            require(key is not None and key not in labels)


def check_route(ctx, scopes, labels):
    """Recover the protected modules from signed scope IDs and their labels."""
    units = tuple(ctx.s._scopes[i] for i in scopes)
    protected = {
        "__getattribute__",
        "__getattr__",
        "__new__",
        "__init__",
        "__class__",
        "__bases__",
        "__defaults__",
        "__kwdefaults__",
        "__code__",
        "__dict__",
    }
    protected.update(u.qualname.rpartition(".")[2] for u in units)
    protected.update(labels)
    check(ctx, modules={u.module_qualname for u in units}, labels=protected)
