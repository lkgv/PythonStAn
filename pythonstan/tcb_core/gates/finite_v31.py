"""Static entry specialization for finite, deterministic Python fragments.

The abstract domain has singleton literals and allocation-site plus invocation identities.
Any unmodeled operation yields Unknown for the *whole* proof. Nothing imports the project.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Sequence
from hashlib import sha256
from pathlib import Path
from typing import cast

from pythonstan.tcb_core.gates.finite_domain_v31 import (
    Arguments,
    Bindings,
    Builtin,
    CellKey,
    Certificate,
    Class,
    Frame,
    Function,
    Module,
    Position,
    Returned,
    Sources,
    Unknown,
    bounded,
    declared_name,
    function,
    key,
    lookup,
    numeric,
    ordinary,
    require,
    scalar,
    simple_binary,
    text,
    truth,
)
from pythonstan.tcb_core.gates.finite_ops_v31 import Transfers, arity, attribute, store_attr


def literal(n: ast.expr | None) -> object:
    if isinstance(n, ast.Constant):
        return scalar(n.value)
    if isinstance(n, (ast.List, ast.Tuple)):
        items = [literal(i) for i in n.elts]
        return bounded(tuple(items) if isinstance(n, ast.Tuple) else items)
    if isinstance(n, ast.Dict):
        return bounded({key(literal(k)): literal(v) for k, v in zip(n.keys, n.values, strict=True)})
    raise Unknown("nonliteral module binding")


def declaration(node: ast.Assign, values: Bindings) -> None:
    if not (len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)):
        raise Unknown("declaration")
    name = declared_name(node.targets[0].id)
    require(name not in values, "redefinition")
    values[name] = literal(node.value)


def put(values: Bindings, name: str, value: object) -> None:
    name = declared_name(name)
    require(name not in values, "duplicate definition")
    values[name] = value


def inert(node: ast.stmt) -> bool:
    return isinstance(node, ast.Pass) or (
        isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    )


def define_class(node: ast.ClassDef, mod: Module) -> Class:
    require(
        not (node.keywords or node.decorator_list or getattr(node, "type_params", None)),
        "metaclass or decorator",
    )
    require(len(node.bases) <= 1, "multiple inheritance")
    base = None
    if node.bases:
        parent = node.bases[0]
        if not isinstance(parent, ast.Name):
            raise Unknown("dynamic base")
        obj = lookup(mod, parent.id)
        if isinstance(obj, Class):
            base = obj
        else:
            require(isinstance(obj, Builtin) and obj.name == "object", "external base")
    owner = Class(mod.name + "." + node.name, base)
    for x in node.body:
        if isinstance(x, ast.FunctionDef):
            put(owner.members, x.name, function(x, mod, owner))
        elif isinstance(x, ast.Assign):
            declaration(x, owner.members)
        elif not inert(x):
            raise Unknown("class effect")
    return owner


def snapshot(root: str | Path) -> tuple[Sources, str]:
    root = Path(root)
    files: Sources = {}
    digest = sha256()
    used = 0
    for p in sorted(root.rglob("*.py")):
        require(p.parent == root and not p.is_symlink(), "package or symlink")
        require(p.stem.isidentifier() and p.stem != "__init__", "module name")
        used += p.stat().st_size
        require(used <= 262144 and len(files) < 64, "source budget")
        src = p.read_bytes()
        digest.update(p.name.encode() + b"\0" + sha256(src).digest())
        files[p.stem] = parse_source(src)
    return files, digest.hexdigest()


def parse_source(src: bytes) -> ast.Module:
    tree = ast.parse(src)
    for item in ast.walk(tree):
        require(
            not isinstance(item, ast.AnnAssign)
            and getattr(item, "annotation", None) is None
            and getattr(item, "returns", None) is None,
            "annotated",
        )
    return tree


def formatted(n: ast.expr, eval_expr: Callable[[ast.expr], object]) -> str:
    if isinstance(n, ast.Constant):
        return text(n.value)
    if not (isinstance(n, ast.FormattedValue) and n.conversion == -1 and n.format_spec is None):
        raise Unknown("format")
    v = eval_expr(n.value)
    require(type(v) in (int, str), "custom format")
    return str(v)


class Machine(Transfers):
    def __init__(self, trees: Sources, fuel: int) -> None:
        self.trees = trees
        self.fuel = fuel
        self.modules: dict[str, Module] = {}
        self.loading: set[str] = set()
        self.functions: set[str] = set()
        self.visited: set[str] = set()
        self.calls: set[tuple[str, str, int]] = set()
        self.writes: list[tuple[str, int, str, str]] = []
        self.depth = 0
        self.loops = 0
        self.steps = 0

    def tick(self) -> None:
        self.steps += 1
        require(self.steps <= self.fuel, "fuel exhausted")

    def load(self, name: str) -> Module:
        if name in self.modules:
            return self.modules[name]
        require(name not in self.loading, "import cycle")
        self.loading.add(name)
        self.tick()
        mod = Module(name)
        if name in {"functools", "operator"}:
            require(name not in self.trees, "shadowed intrinsic")
            intrinsic = "partial" if name == "functools" else "methodcaller"
            mod.bindings[intrinsic] = Builtin(intrinsic)
        else:
            require(name in self.trees, "external import")
            for n in self.trees[name].body:
                self.module_stmt(n, mod)
        self.modules[name] = mod
        self.loading.remove(name)
        return mod

    def module_stmt(self, n: ast.stmt, mod: Module) -> None:
        self.tick()
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            self.imports(n, mod.bindings)
        elif isinstance(n, ast.Assign):
            declaration(n, mod.bindings)
        elif isinstance(n, ast.ClassDef):
            c = define_class(n, mod)
            self.functions.update(x.name for x in c.members.values() if isinstance(x, Function))
            put(mod.bindings, n.name, c)
        elif isinstance(n, ast.FunctionDef):
            f = function(n, mod)
            self.functions.add(f.name)
            put(mod.bindings, n.name, f)
        elif not inert(n):
            raise Unknown("module effect")

    def imports(self, n: ast.Import | ast.ImportFrom, dest: Bindings) -> None:
        if isinstance(n, ast.ImportFrom):
            if not (n.level == 0 and n.module and n.module.isidentifier()):
                raise Unknown("nonlocal import")
            mod = self.load(n.module)
            for a in n.names:
                put(dest, a.asname or a.name, mod.bindings[ordinary(a.name)])
        else:
            for a in n.names:
                require(a.name.isidentifier(), "package import")
                put(dest, a.asname or a.name, self.load(a.name))

    def transfer(self, fn: Function, args: Arguments, at: Position | None) -> object:
        arity(args, len(fn.params))
        require(self.depth < 24, "call depth")
        self.depth += 1
        fr = Frame(fn, dict(zip(fn.params, args, strict=True)))
        if at is not None:
            self.calls.add((at[0], fn.name, at[1]))
        self.visited.add(fn.name)
        try:
            self.block(fn.syntax.body, fr)
        except Returned as v:
            return v.value
        finally:
            self.depth -= 1
        return None

    def block(self, nodes: Sequence[ast.stmt], fr: Frame) -> None:
        for n in nodes:
            self.tick()
            if isinstance(n, ast.Return):
                raise Returned(self.expr(n.value, fr) if n.value else None)
            if isinstance(n, ast.Expr):
                self.expr(n.value, fr)
            elif isinstance(n, (ast.For, ast.While)):
                self.loop(n, fr)
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                self.imports(n, fr.values)
            elif isinstance(n, ast.If):
                self.block(n.body if truth(self.expr(n.test, fr)) else n.orelse, fr)
            elif isinstance(n, (ast.Assign, ast.AugAssign)):
                self.assign(n, fr)
            elif not isinstance(n, ast.Pass):
                raise Unknown("statement " + type(n).__name__)

    def loop(self, n: ast.For | ast.While, fr: Frame) -> None:
        if isinstance(n, ast.For):
            seq = self.expr(n.iter, fr)
            for item in self.iterate(seq, (fr.fn.name, n.lineno)):
                self.tick()
                self.loops += 1
                self.store(n.target, item, fr)
                self.block(n.body, fr)
        else:
            while truth(self.expr(n.test, fr)):
                self.tick()
                self.loops += 1
                self.block(n.body, fr)
        self.block(n.orelse, fr)

    def assign(self, n: ast.Assign | ast.AugAssign, fr: Frame) -> None:
        if isinstance(n, ast.AugAssign):
            if not isinstance(n.target, ast.Name):
                raise Unknown("augmented write")
            old = fr.resolve(n.target.id)
            self.store(n.target, simple_binary(n.op, old, self.expr(n.value, fr)), fr)
        else:
            v = self.expr(n.value, fr)
            for dst in n.targets:
                self.store(dst, v, fr)

    def store(self, dst: ast.expr, v: object, fr: Frame) -> None:
        self.tick()
        at = (fr.fn.name, dst.lineno)
        if isinstance(dst, ast.Name):
            fr.values[dst.id] = v
        elif isinstance(dst, (ast.Tuple, ast.List)):
            if not (type(v) is tuple or type(v) is list) or len(dst.elts) != len(v):
                raise Unknown("unpacking")
            for d, val in zip(dst.elts, tuple(v), strict=True):
                self.store(d, val, fr)
        elif isinstance(dst, ast.Attribute):
            store_attr(self.expr(dst.value, fr), dst.attr, v)
            self.write(at, dst.attr, v)
        elif isinstance(dst, ast.Subscript):
            obj = self.expr(dst.value, fr)
            if not (type(obj) is dict or type(obj) is list):
                raise Unknown("write through unknown receiver")
            k = key(self.expr(dst.slice, fr))
            if isinstance(obj, list):
                obj[numeric(k)] = v
            else:
                obj[k] = v
            bounded(obj)
            self.write(at, k, v)
        else:
            raise Unknown("store")

    def expr(self, n: ast.expr, fr: Frame) -> object:
        self.tick()
        at = (fr.fn.name, n.lineno)
        if isinstance(n, ast.Name):
            return fr.resolve(n.id)
        if isinstance(n, ast.Constant):
            return scalar(n.value)
        if isinstance(n, ast.Attribute):
            return attribute(self.expr(n.value, fr), n.attr)
        if isinstance(n, ast.Subscript):
            return self.indexed(self.expr(n.value, fr), self.expr(n.slice, fr), at)
        if isinstance(n, ast.Call):
            require(not n.keywords, "keyword arguments")
            target = self.expr(n.func, fr)
            return self.dispatch(target, tuple(self.expr(x, fr) for x in n.args), at)
        if isinstance(n, (ast.DictComp, ast.ListComp)):
            return self.comprehension(n, fr, at)
        return self.derived(n, fr, at)

    def derived(self, n: ast.expr, fr: Frame, at: Position) -> object:
        if isinstance(n, ast.BinOp):
            return simple_binary(n.op, self.expr(n.left, fr), self.expr(n.right, fr))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return scalar(-numeric(self.expr(n.operand, fr)))
        if isinstance(n, ast.Compare):
            arity(n.ops, 1)
            return self.compare(
                n.ops[0], self.expr(n.left, fr), self.expr(n.comparators[0], fr), at
            )
        if isinstance(n, ast.JoinedStr):
            return scalar("".join(formatted(x, lambda expr: self.expr(expr, fr)) for x in n.values))
        return self.collection(n, fr)

    def collection(self, n: ast.expr, fr: Frame) -> object:
        if isinstance(n, (ast.List, ast.Tuple)):
            values = [self.expr(x, fr) for x in n.elts]
            return bounded(tuple(values) if isinstance(n, ast.Tuple) else values)
        if isinstance(n, ast.Dict):
            require(all(k is not None for k in n.keys), "dict spread")
            return bounded(
                {
                    key(self.expr(cast(ast.expr, k), fr)): self.expr(v, fr)
                    for k, v in zip(n.keys, n.values, strict=True)
                }
            )
        raise Unknown("expression " + type(n).__name__)

    def comprehension(self, n: ast.DictComp | ast.ListComp, fr: Frame, at: Position) -> object:
        arity(n.generators, 1)
        g = n.generators[0]
        require(not g.is_async, "async iteration")
        local = Frame(fr.fn, fr.values.copy())
        records: dict[CellKey, object] = {}
        values: list[object] = []
        for v in self.iterate(self.expr(g.iter, fr), at):
            self.tick()
            self.loops += 1
            self.store(g.target, v, local)
            if not all(truth(self.expr(cond, local)) for cond in g.ifs):
                continue
            if isinstance(n, ast.DictComp):
                k = key(self.expr(n.key, local))
                records[k] = self.expr(n.value, local)
                bounded(records)
            else:
                values.append(self.expr(n.elt, local))
                bounded(values)
        return records if isinstance(n, ast.DictComp) else values


def prove(
    root: str | Path, module: str, entry: str, *, fuel: int = 4096
) -> tuple[Certificate | None, str | None]:
    """Assumes fresh source modules, standard builtins and one no-argument invocation."""
    try:
        require(0 < fuel <= 16384, "invalid proof budget")
        files, digest = snapshot(root)
        m = Machine(files, fuel)
        fn = m.load(module).bindings[entry]
        if not (isinstance(fn, Function) and fn.module.name == module):
            raise Unknown("foreign entry")
        result = m.transfer(fn, (), None)
        proof = Certificate(
            digest,
            fn.name,
            tuple(sorted(m.functions)),
            tuple(sorted(m.visited)),
            tuple(sorted(m.calls)),
            tuple(m.writes),
            m.steps,
            type(result).__name__,
            m.loops,
        )
        return proof, None
    except Unknown as err:
        return None, str(err)
    except (
        ArithmeticError,
        LookupError,
        RecursionError,
        TypeError,
        SyntaxError,
        ValueError,
        OSError,
        AttributeError,
    ) as err:
        return None, type(err).__name__
