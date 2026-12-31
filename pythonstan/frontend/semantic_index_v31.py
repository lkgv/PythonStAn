"""Immutable input snapshot for fast, read-only, source-scoped AST queries."""

from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path

from pythonstan.frontend import source_discovery_v31

Fn = ast.FunctionDef | ast.AsyncFunctionDef


def token_id(qualified: str) -> str:
    return "c_" + sha256(qualified.encode()).hexdigest()[:14]


def production(mod: str) -> bool:
    parts = mod.split(".")
    return not any(
        x in {"tests", "test", "testing", "conftest"}
        or x.startswith("test_")
        or x.endswith(("_test", "_tests"))
        for x in parts
    )


def members(fn: Fn) -> Iterator[ast.AST]:
    """Stay inside one lexical scope. Comprehensions share the surrounding source site."""
    todo: list[ast.AST] = list(reversed(fn.body))
    while todo:
        node = todo.pop()
        yield node
        if not isinstance(node, (Fn, ast.ClassDef, ast.Lambda)):
            todo.extend(reversed(list(ast.iter_child_nodes(node))))


def dotted(n):
    if isinstance(n, ast.Name):
        return n.id
    if isinstance(n, ast.Attribute):
        prefix = dotted(n.value)
        return prefix + "." + n.attr if prefix else n.attr
    return ""


def keyname(target):
    if isinstance(target, ast.Attribute):
        return target.attr
    if isinstance(target, ast.Name):
        return target.id
    if isinstance(target, ast.Subscript) and isinstance(target.slice, ast.Constant):
        return str(target.slice.value)
    return ""


@dataclass(frozen=True)
class Definition:
    name: str
    owner: str
    module: str
    node: Fn

    @property
    def short(self):
        return self.node.name

    @property
    def signature(self):
        return self.name + "(" + ast.unparse(self.node.args) + ")"


@dataclass(frozen=True)
class Call:
    host: Definition
    node: ast.Call
    requested: str
    receiver: str
    kind: str
    extended: bool = False

    @property
    def site(self):
        n = self.node
        location = f"{self.host.name}@{n.lineno}.{n.col_offset}"
        return location + (f"-{n.end_lineno}.{n.end_col_offset}" if self.extended else "")

    @property
    def location(self):
        return self.host.name, self.node.lineno


def describe(host, n):
    if isinstance(n.func, ast.Attribute):
        return Call(host, n, n.func.attr, ast.unparse(n.func.value), "method")
    if isinstance(n.func, ast.Name):
        return Call(host, n, n.func.id, "", "named")
    if isinstance(n.func, ast.Call) and dotted(n.func.func) == "getattr" and len(n.func.args) > 1:
        k = n.func.args[1]
        if isinstance(k, ast.Constant) and isinstance(k.value, str):
            return Call(host, n, k.value, ast.unparse(n.func.args[0]), "method")
    return None


class Lens:
    """Construct once per masked snapshot. Tested code is parsed, never imported."""

    def __init__(self, root: Path, *, non_test=True, legacy_locations=False):
        self._reset(legacy_locations)
        self._load(root, non_test)
        self._index()

    def _reset(self, legacy_locations):
        self.legacy_locations = legacy_locations
        self.defs = {}
        self.classes = {}
        self.class_modules = {}
        self.packages = set()
        self._query_edges = None
        self.modules = {}
        self.ambiguous = set()
        self.writers = defaultdict(list)
        self.by_short = defaultdict(list)
        self.by_class = defaultdict(list)
        self.parents = {}
        self.overrides = defaultdict(list)
        self.calls = {}
        self.imports = {}
        self.digest = ""

    @classmethod
    def from_trees(cls, trees, hashes):
        """Build a verifier view from the original parser output in the current session."""
        obj = cls.__new__(cls)
        obj._reset(False)
        digest = sha256()
        for mod, tree, package in sorted(trees, key=lambda row: row[0]):
            if mod in obj.modules or mod not in hashes or type(tree) is not ast.Module:
                raise ValueError("Ambiguous or absent module snapshot")
            digest.update(mod.encode() + b"\0" + hashes[mod].encode())
            obj.modules[mod] = tree
            if package:
                obj.packages.add(mod)
            obj.imports[mod] = cls._imports(mod, tree, package)
            obj._defs(mod, "", tree.body)
        obj.digest = digest.hexdigest()
        obj._index()
        return obj

    def _load(self, root, non_test):
        fp = sha256()
        for file in sorted(root.rglob("*.py")):
            if file.is_symlink():
                continue
            rel = file.relative_to(root)
            mod = ".".join(rel.with_suffix("").parts).removesuffix(".__init__").removeprefix("src.")
            if non_test and not production(mod):
                continue
            src = file.read_bytes()
            fp.update(str(rel).encode() + b"\x00" + sha256(src).digest())
            tree = ast.parse(src)
            if any(
                isinstance(n, ast.AnnAssign)
                or getattr(n, "annotation", None) is not None
                or getattr(n, "returns", None) is not None
                for n in ast.walk(tree)
            ):
                raise ValueError("Annotation present in input " + mod)
            if mod in self.modules:
                raise ValueError("Colliding module name " + mod)
            self.modules[mod] = tree
            if file.name == "__init__.py":
                self.packages.add(mod)
            self.imports[mod] = self._imports(mod, tree, file.name == "__init__.py")
            self._defs(mod, "", tree.body)
        self.digest = fp.hexdigest()

    @staticmethod
    def _imports(mod, tree, package):
        imports = {}
        for n in tree.body:
            if isinstance(n, ast.Import):
                for a in n.names:
                    imports[a.asname or a.name.split(".")[0]] = (
                        a.name if a.asname else a.name.split(".")[0]
                    )
            if not isinstance(n, ast.ImportFrom):
                continue
            base = n.module or ""
            if n.level:
                offset = n.level - int(package)
                top = mod.split(".")
                base = ".".join([*(top[:-offset] if offset else top), base]).strip(".")
            for a in n.names:
                imports[a.asname or a.name] = (base + "." + a.name).strip(".")
        return imports

    def _defs(self, mod, owner, body):
        for n in body:
            if isinstance(n, ast.ClassDef):
                cls = (owner or mod) + "." + n.name
                if cls in self.classes:
                    self.ambiguous.add(cls)
                self.classes[cls] = n
                self.class_modules[cls] = mod
                self._defs(mod, cls, n.body)
            if isinstance(n, Fn):
                q = (owner or mod) + "." + n.name
                if q in self.defs:
                    self.ambiguous.add(q)
                self.defs[q] = Definition(q, owner, mod, n)

    def resolve(self, mod, q, table):
        first, _, suffix = q.partition(".")
        expanded = self.imports.get(mod, {}).get(first, first)
        for name in ((expanded + "." + suffix).strip("."), mod + "." + q, q):
            if name in table and name not in self.ambiguous:
                return name
        return None

    def _index(self):
        for cls, node in self.classes.items():
            mod = cls.rsplit(".", 1)[0]
            self.parents[cls] = tuple(
                self.resolve(mod, dotted(b), self.classes) or dotted(b) for b in node.bases
            )
        for q, fn in sorted(self.defs.items()):
            if q in self.ambiguous or fn.owner in self.ambiguous:
                continue
            self.by_short[fn.short].append(q)
            if fn.owner:
                self.by_class[fn.owner.rsplit(".", 1)[-1]].append(q)
                for base in self.ancestry(fn.owner):
                    self.overrides[base, fn.short].append(q)
            self._scan(fn)
        self._bodies = {q: ast.unparse(fn.node) for q, fn in self.defs.items()}

    def _scan(self, fn):
        for x in members(fn.node):
            if isinstance(x, ast.Call):
                self._call(fn, x)
            targets = (
                x.targets
                if isinstance(x, ast.Assign)
                else [x.target]
                if isinstance(x, ast.AugAssign)
                else []
            )
            for t in targets:
                k = keyname(t)
                if k:
                    self.writers[k].append((fn.name, x.lineno, ast.unparse(x)[:150]))
            if isinstance(x, ast.Dict):
                for k, v in zip(x.keys, x.values):
                    if isinstance(k, ast.Constant) and isinstance(k.value, str):
                        self.writers[k.value].append((fn.name, x.lineno, ast.unparse(v)[:150]))

    def ancestry(self, cls):
        todo = list(self.parents.get(cls, ()))
        found = set()
        while todo:
            target = todo.pop()
            if target in found:
                continue
            found.add(target)
            todo.extend(self.parents.get(target, ()))
        return frozenset(found)

    def peek_symbol(self, q, cap=480):
        return self._bodies.get(q, "")[: min(max(0, cap), 1200)]

    def find_attr_or_key_writers(self, k):
        return tuple(self.writers.get(k, ())[:5])

    def find_subclasses_implementing(self, base, method):
        return tuple(self.overrides.get((base, method), ())[:20])

    def discover_bases(self, cls):
        """Lazy lookup only. The initial ranking graph and trusted resolver stay independent."""
        if self._query_edges is None:
            self._query_edges = source_discovery_v31.edges(self)
        todo = list(self._query_edges.get(cls, ()))
        result = set()
        while todo:
            owner = todo.pop()
            if owner != cls and owner not in result:
                result.add(owner)
                todo.extend(self._query_edges.get(owner, ()))
        return frozenset(result)

    def find_subclasses(self, base, method="", *, start=0):
        """A deterministic page of descendant classes or implementations."""
        if base not in self.classes or base in self.ambiguous or type(start) is not int or start < 0:
            return ()
        owners = {q for q in self.classes if q not in self.ambiguous and base in self.discover_bases(q)}
        if method:
            matches = [q for q in self.by_short.get(method, ()) if self.defs[q].owner in owners]
        else:
            matches = list(owners)
        return tuple(sorted(set(matches))[start : start + 32])

    def find_attr_writers(self, key, *, start=0):
        if type(start) is not int or start < 0:
            return ()
        return tuple(sorted(set(self.writers.get(key, ())))[start : start + 32])

    def lookup_mro_prefix(self, owner, prefix, *, start=0):
        """Candidate discovery only. The verifier recomputes effective lookup in native IR."""
        if owner not in self.classes or owner in self.ambiguous or not prefix:
            return ()
        if type(start) is not int or start < 0:
            return ()
        owners = self.discover_bases(owner) | {owner}
        names = [
            q for q, fn in self.defs.items() if fn.owner in owners
            and fn.short.startswith(prefix) and q not in self.ambiguous and fn.owner not in self.ambiguous
        ]
        return tuple(sorted(names)[start : start + 32])

    def _call(self, fn, x):
        site = describe(fn, x)
        if site is None and not self.legacy_locations:
            site = operator_site(fn, x)
        if site is not None:
            self._remember(site)

    def _remember(self, site):
        # Python gives f() and f().g() the same starting coordinates.
        # Preserve all distinct end positions, leaving the innermost ID stable.
        prior = self.calls.get(site.site)
        if prior is not None and not self.legacy_locations:
            outer = replace(prior, extended=True)
            if outer.site in self.calls:
                raise ValueError("Duplicate source span")
            self.calls[outer.site] = outer
        self.calls[site.site] = site


def operator_site(host, node):
    inner = node.func
    if not isinstance(inner, ast.Call) or not inner.args or len(node.args) != 1:
        return None
    if not isinstance(inner.args[0], ast.Constant) or not isinstance(inner.args[0].value, str):
        return None
    return Call(host, node, inner.args[0].value, ast.unparse(node.args[0]), "operator")
