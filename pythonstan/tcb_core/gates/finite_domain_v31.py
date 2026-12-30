"""Values for a closed-entry, finite singleton abstraction. No project objects are loaded."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field


class Unknown(Exception):
    """The requested proof exceeds the supported fragment."""


def require(ok, reason):
    if not ok:
        raise Unknown(reason)


def scalar(v):
    require(type(v) in (int, bool, str, bytes, type(None)), "nonliteral")
    if type(v) is int:
        require(v.bit_length() <= 128, "integer budget")
    if type(v) in (str, bytes):
        require(len(v) <= 4096, "literal budget")
    return v


def key(v):
    require(type(v) in (int, str, bytes), "unsupported key")
    return scalar(v)


def bounded(v):
    require(type(v) in (tuple, list, dict) and len(v) <= 128, "container budget")
    return v


def text(v):
    require(type(v) is str, "nontext")
    return scalar(v)


def ordinary(v):
    name = text(v)
    require(name.isidentifier() and not name.startswith("__"), "special attribute")
    return name


def numeric(v):
    require(type(v) is int, "noninteger")
    return scalar(v)


def simple_binary(op, a, b):
    if isinstance(op, ast.Add) and type(a) is type(b) and type(a) in (str, bytes):
        return scalar(a + b)
    a, b = numeric(a), numeric(b)
    if isinstance(op, ast.Add):
        return scalar(a + b)
    if isinstance(op, ast.Sub):
        return scalar(a - b)
    if isinstance(op, ast.Mult):
        return scalar(a * b)
    raise Unknown("binary operator")


def simple_compare(op, a, b):
    if isinstance(op, ast.Eq):
        return scalar(a) == scalar(b)
    if isinstance(op, ast.NotEq):
        return scalar(a) != scalar(b)
    if isinstance(op, ast.Is) and b is None:
        return a is None
    if isinstance(op, ast.IsNot) and b is None:
        return a is not None
    a, b = numeric(a), numeric(b)
    if isinstance(op, ast.Lt):
        return a < b
    if isinstance(op, ast.LtE):
        return a <= b
    if isinstance(op, ast.Gt):
        return a > b
    if isinstance(op, ast.GtE):
        return a >= b
    raise Unknown("comparison")


def truth(v):
    if type(v) in (tuple, list, dict):
        return bool(v)
    return bool(scalar(v))


@dataclass(eq=False, slots=True)
class Module:
    name: str
    bindings: dict = field(default_factory=dict)


@dataclass(eq=False, slots=True)
class Class:
    name: str
    base: Class | None = None
    members: dict = field(default_factory=dict)

    def find(self, name):
        current = self
        while current:
            if name in current.members:
                return current.members[name]
            current = current.base
        raise Unknown("missing class member")

    def has(self, name):
        try:
            self.find(name)
        except Unknown:
            return False
        return True

    def derives(self, base):
        target = self
        while target:
            if target is base:
                return True
            target = target.base
        return False


@dataclass(eq=False, slots=True)
class Instance:
    owner: Class
    fields: dict = field(default_factory=dict)


@dataclass(eq=False, slots=True)
class Function:
    name: str
    module: Module
    syntax: ast.FunctionDef
    mode: str
    params: tuple[str, ...]
    locals: frozenset[str]


@dataclass(eq=False, slots=True)
class Builtin:
    name: str
    receiver: object = None


@dataclass(eq=False, slots=True)
class Bound:
    target: object
    prefix: tuple


@dataclass(eq=False, slots=True)
class MethodCaller:
    name: str
    args: tuple


@dataclass(eq=False, slots=True)
class Stream:
    values: tuple
    cursor: int = 0


@dataclass(eq=False, slots=True)
class Frame:
    fn: Function
    values: dict

    def resolve(self, name):
        if name in self.values:
            return self.values[name]
        require(name not in self.fn.locals, "unbound local")
        return lookup(self.fn.module, name)


def lookup(mod, name):
    if name in mod.bindings:
        return mod.bindings[name]
    if name in BUILTINS:
        return Builtin(name)
    raise Unknown("unknown name")


BUILTINS = frozenset("object len enumerate zip isinstance getattr setattr iter".split())
PROTOCOLS = frozenset({"__class_getitem__", "__eq__", "__iter__", "__init__"})
RESERVED = frozenset({"classmethod", "staticmethod", "__builtins__", "__class__", "__slots__"})


def declared_name(name):
    require(name.isidentifier() and name not in RESERVED, "reserved binding")
    require(not name.startswith("__") or name in PROTOCOLS or name == "__all__", "magic binding")
    return name


def function(node, mod, owner=None):
    name = declared_name(node.name)
    require(not getattr(node, "type_params", ()), "type parameters")
    args = node.args
    require(not (args.vararg or args.kwarg or args.kwonlyargs or args.defaults), "signature")
    params = tuple(x.arg for x in (*args.posonlyargs, *args.args))
    require(len(set(params)) == len(params), "repeated parameter")
    symbols = set(params)
    for child in ast.walk(node):
        reject_unsupported_binding(child, node)
        if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
            symbols.add(child.id)
        if isinstance(child, ast.alias):
            symbols.add(child.asname or child.name)
    mode = decorator(node, owner)
    prefix = owner.name if owner else mod.name
    return Function(prefix + "." + name, mod, node, mode, params, frozenset(symbols))


def decorator(node, owner):
    if node.decorator_list:
        require(owner is not None and len(node.decorator_list) == 1, "decorator")
        deco = node.decorator_list[0]
        require(
            isinstance(deco, ast.Name) and deco.id in {"classmethod", "staticmethod"}, "decorator"
        )
        require(not node.name.startswith("__"), "decorated special")
        return deco.id
    if node.name == "__class_getitem__":
        return "classmethod"
    return "method" if owner else "direct"


def reject_unsupported_binding(child, node):
    excluded = (
        ast.Yield,
        ast.YieldFrom,
        ast.Global,
        ast.Nonlocal,
        ast.AsyncFunctionDef,
        ast.Lambda,
        ast.ClassDef,
        ast.Await,
        ast.NamedExpr,
        ast.Match,
        ast.Try,
        ast.TryStar,
        ast.With,
        ast.Delete,
    )
    require(not isinstance(child, excluded), "implicit effect or scope")
    require(child is node or not isinstance(child, ast.FunctionDef), "nested function")
    if isinstance(child, ast.Name):
        require(not child.id.startswith("__"), "private name mangling")


def singleton_repr(value):
    if type(value) in (int, bool, str, bytes, type(None)):
        return repr(value)[:80]
    if isinstance(value, (Class, Function, Builtin)):
        return value.name
    if isinstance(value, Instance):
        return value.owner.name + "()"
    if isinstance(value, Bound):
        return "bound(" + singleton_repr(value.target) + ")"
    return type(value).__name__


@dataclass(frozen=True, slots=True)
class Certificate:
    digest: str
    entry: str
    functions: tuple[str, ...]
    scopes: tuple[str, ...]
    calls: tuple[tuple[str, str, int], ...]
    writes: tuple[tuple[str, int, str, str], ...]
    steps: int
    return_kind: str
    loop_steps: int


class Returned(Exception):
    def __init__(self, value):
        self.value = value
