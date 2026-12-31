"""Values for a closed-entry, finite singleton abstraction. No project objects are loaded."""

from __future__ import annotations

import ast
from collections.abc import Sized
from dataclasses import dataclass, field
from typing import TypeVar, cast

Position = tuple[str, int]
Arguments = tuple[object, ...]
Bindings = dict[str, object]
Sources = dict[str, ast.Module]
CellKey = int | str | bytes
Leaf = int | bool | str | bytes | None
Definition = ast.FunctionDef | ast.AsyncFunctionDef
_Container = TypeVar("_Container", bound=Sized)


class Unknown(Exception):
    """The requested proof exceeds the supported fragment."""


def require(ok: object, reason: str) -> None:
    if not ok:
        raise Unknown(reason)


def scalar(v: object) -> Leaf:
    require(type(v) in (int, bool, str, bytes, type(None)), "nonliteral")
    if type(v) is int:
        require(v.bit_length() <= 128, "integer budget")
    if type(v) is str or type(v) is bytes:
        require(len(v) <= 4096, "literal budget")
    return cast(Leaf, v)


def key(v: object) -> CellKey:
    require(type(v) in (int, str, bytes), "unsupported key")
    scalar(v)
    return cast(CellKey, v)


def bounded(v: _Container) -> _Container:
    require(type(v) in (tuple, list, dict) and len(v) <= 128, "container budget")
    return v


def text(v: object) -> str:
    require(type(v) is str, "nontext")
    scalar(v)
    return cast(str, v)


def ordinary(v: object) -> str:
    name = text(v)
    require(name.isidentifier() and not name.startswith("__"), "special attribute")
    return name


def numeric(v: object) -> int:
    require(type(v) is int, "noninteger")
    scalar(v)
    return cast(int, v)


def simple_binary(op: ast.operator, a: object, b: object) -> Leaf:
    if isinstance(op, ast.Add):
        if type(a) is str and type(b) is str:
            return scalar(a + b)
        if type(a) is bytes and type(b) is bytes:
            return scalar(a + b)
    a, b = numeric(a), numeric(b)
    if isinstance(op, ast.Add):
        return scalar(a + b)
    if isinstance(op, ast.Sub):
        return scalar(a - b)
    if isinstance(op, ast.Mult):
        return scalar(a * b)
    raise Unknown("binary operator")


def simple_compare(op: ast.cmpop, a: object, b: object) -> bool:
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


def truth(v: object) -> bool:
    if type(v) in (tuple, list, dict):
        return bool(v)
    return bool(scalar(v))


@dataclass(eq=False, slots=True)
class Module:
    name: str
    bindings: Bindings = field(default_factory=dict)


@dataclass(eq=False, slots=True)
class Class:
    name: str
    base: Class | None = None
    members: Bindings = field(default_factory=dict)

    def find(self, name: str) -> object:
        current: Class | None = self
        while current:
            if name in current.members:
                return current.members[name]
            current = current.base
        raise Unknown("missing class member")

    def has(self, name: str) -> bool:
        try:
            self.find(name)
        except Unknown:
            return False
        return True

    def derives(self, base: Class) -> bool:
        target: Class | None = self
        while target:
            if target is base:
                return True
            target = target.base
        return False


@dataclass(eq=False, slots=True)
class Instance:
    owner: Class
    fields: Bindings = field(default_factory=dict)


@dataclass(eq=False, slots=True)
class Function:
    name: str
    module: Module
    syntax: Definition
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
    prefix: Arguments


@dataclass(eq=False, slots=True)
class MethodCaller:
    name: str
    args: Arguments


@dataclass(eq=False, slots=True)
class Stream:
    values: Arguments
    cursor: int = 0


@dataclass(eq=False, slots=True)
class Frame:
    fn: Function
    values: Bindings

    def resolve(self, name: str) -> object:
        if name in self.values:
            return self.values[name]
        require(name not in self.fn.locals, "unbound local")
        return lookup(self.fn.module, name)


def lookup(mod: Module, name: str) -> object:
    if name in mod.bindings:
        return mod.bindings[name]
    if name in BUILTINS:
        return Builtin(name)
    raise Unknown("unknown name")


BUILTINS = frozenset(
    ["object", "len", "enumerate", "zip", "isinstance", "getattr", "setattr", "iter"]
)
PROTOCOLS = frozenset({"__class_getitem__", "__eq__", "__iter__", "__init__"})
RESERVED = frozenset({"classmethod", "staticmethod", "__builtins__", "__class__", "__slots__"})


def declared_name(name: str) -> str:
    require(name.isidentifier() and name not in RESERVED, "reserved binding")
    require(not name.startswith("__") or name in PROTOCOLS or name == "__all__", "magic binding")
    return name


def function(node: ast.FunctionDef, mod: Module, owner: Class | None = None) -> Function:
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


def decorator(node: ast.FunctionDef, owner: Class | None) -> str:
    if node.decorator_list:
        if not (owner is not None and len(node.decorator_list) == 1):
            raise Unknown("decorator")
        deco = node.decorator_list[0]
        if not (isinstance(deco, ast.Name) and deco.id in {"classmethod", "staticmethod"}):
            raise Unknown("decorator")
        require(not node.name.startswith("__"), "decorated special")
        return deco.id
    if node.name == "__class_getitem__":
        return "classmethod"
    return "method" if owner else "direct"


def reject_unsupported_binding(child: ast.AST, node: Definition) -> None:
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


def singleton_repr(value: object) -> str:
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
    def __init__(self, value: object) -> None:
        self.value = value
