"""Modeled operations. Operations never dispatch to code in an inspected project."""

from __future__ import annotations

import ast
from abc import ABC, abstractmethod
from collections.abc import Iterator, Sized
from typing import cast

from pythonstan.tcb_core.gates.finite_domain_v31 import (
    Arguments,
    Bound,
    Builtin,
    Class,
    Function,
    Instance,
    MethodCaller,
    Module,
    Position,
    Stream,
    Unknown,
    bounded,
    key,
    numeric,
    ordinary,
    require,
    scalar,
    simple_compare,
    singleton_repr,
    text,
    truth,
)


def bind(owner: Class, obj: Instance | None, name: str) -> object:
    val = owner.find(name)
    if not isinstance(val, Function):
        return val
    if val.mode == "classmethod":
        return Bound(val, (owner,))
    if val.mode == "method" and obj is not None:
        return Bound(val, (obj,))
    return val


def attribute(obj: object, name: object) -> object:
    if isinstance(obj, Module):
        return obj.bindings[ordinary(name)]
    if (
        isinstance(obj, Builtin)
        and obj.name == "object"
        and name in {"__setattr__", "__getattribute__"}
    ):
        return Builtin("object." + name)
    name = ordinary(name)
    if isinstance(obj, Class):
        return bind(obj, None, name)
    if isinstance(obj, Instance):
        if name in obj.fields:
            return obj.fields[name]
        return bind(obj.owner, obj, name)
    allowed: dict[type[object], tuple[str, ...]] = {
        dict: ("setdefault", "get", "update"),
        list: ("append",),
        str: ("lower", "strip"),
    }
    require(name in allowed.get(type(obj), ()), "unmodeled attribute")
    return Builtin(name, obj)


def store_attr(obj: object, name: object, value: object) -> None:
    if not isinstance(obj, Instance):
        raise Unknown("unknown write receiver")
    obj.fields[ordinary(name)] = value
    bounded(obj.fields)


def unpack_index(target: object, index: object) -> object:
    if type(target) is dict:
        return target[key(index)]
    require(type(target) in (str, bytes, tuple, list), "subscript receiver")
    return cast(str | bytes | tuple[object, ...] | list[object], target)[numeric(index)]


def sequence(v: object) -> Arguments:
    if type(v) is not tuple:
        raise Unknown("iterator may be mutable")
    return bounded(v)


def arity(args: Sized, n: int) -> None:
    require(len(args) == n, "arity")


def make_stream(name: str, args: Arguments) -> Stream:
    if name == "zip":
        require(0 < len(args) <= 16, "zip arity")
        return Stream(tuple(zip(*(sequence(v) for v in args), strict=False)))
    if name == "enumerate":
        require(len(args) in (1, 2), "enumerate arity")
        start = numeric(args[1]) if len(args) == 2 else 0
        require(abs(start) < 2**60, "enumerate overflow")
        return Stream(tuple(enumerate(sequence(args[0]), start=start)))
    arity(args, 1)
    return Stream(sequence(args[0]))


def field_or_factory(name: str, args: Arguments) -> object:
    if name in {"getattr", "object.__getattribute__"}:
        arity(args, 2)
        if name.startswith("object."):
            require(isinstance(args[0], Instance), "base read")
        return attribute(*args)
    if name == "isinstance":
        arity(args, 2)
        if not (isinstance(args[0], Instance) and isinstance(args[1], Class)):
            raise Unknown("type predicate")
        return args[0].owner.derives(args[1])
    if name == "partial":
        require(args and isinstance(args[0], (Function, Bound, Class)), "partial target")
        return Bound(args[0], args[1:])
    if name == "methodcaller":
        require(args, "methodcaller name")
        return MethodCaller(ordinary(args[0]), args[1:])
    raise Unknown("builtin")


def primitive(name: str, args: Arguments, obj: object) -> object:
    if name in {"iter", "zip", "enumerate"}:
        return make_stream(name, args)
    if name == "len":
        arity(args, 1)
        require(type(args[0]) in (tuple, list, dict, str, bytes), "custom length")
        return len(cast(Sized, args[0]))
    if name in {"lower", "strip"}:
        arity(args, 0)
        return scalar(text(obj).lower() if name == "lower" else text(obj).strip())
    if name == "get":
        require(len(args) in (1, 2), "get arity")
        return _dictionary(obj).get(key(args[0]), *args[1:])
    return field_or_factory(name, args)


def _dictionary(obj: object) -> dict[object, object]:
    if type(obj) is dict:
        return obj
    raise Unknown("dictionary receiver")


def _array(obj: object) -> list[object]:
    if type(obj) is list:
        return obj
    raise Unknown("list receiver")


class Transfers(ABC):
    """The subclass supplies the step budget, write journal and function-body transfer."""

    writes: list[tuple[str, int, str, str]]

    @abstractmethod
    def tick(self) -> None: ...

    @abstractmethod
    def transfer(self, fn: Function, args: Arguments, at: Position | None) -> object: ...

    def write(self, at: Position, k: object, v: object) -> None:
        self.writes.append((at[0], at[1], str(k)[:120], singleton_repr(v)))

    def change(self, name: str, obj: object, args: Arguments, at: Position) -> object:
        if name in {"setattr", "object.__setattr__"}:
            arity(args, 3)
            store_attr(*args)
            self.write(at, args[1], args[2])
        elif name == "append":
            arity(args, 1)
            obj = _array(obj)
            self.write(at, len(obj), args[0])
            obj.append(args[0])
            bounded(obj)
        elif name == "update":
            obj = _dictionary(obj)
            arity(args, 1)
            if type(args[0]) is not dict:
                raise Unknown("unknown update")
            for k, v in args[0].items():
                self.tick()
                obj[k] = v
                self.write(at, k, v)
            bounded(obj)
        elif name == "setdefault":
            obj = _dictionary(obj)
            arity(args, 2)
            k = key(args[0])
            if k not in obj:
                obj[k] = args[1]
                self.write(at, k, args[1])
                bounded(obj)
            return obj[k]
        else:
            return primitive(name, args, obj)
        return None

    def dispatch(self, callee: object, args: Arguments, at: Position) -> object:
        self.tick()
        bounded(args)
        if isinstance(callee, Bound):
            return self.dispatch(callee.target, callee.prefix + args, at)
        if isinstance(callee, MethodCaller):
            arity(args, 1)
            return self.dispatch(attribute(args[0], callee.name), callee.args, at)
        if isinstance(callee, Function):
            return self.transfer(callee, args, at)
        if isinstance(callee, Class):
            inst = Instance(callee)
            if callee.has("__init__"):
                answer = self.dispatch(bind(callee, inst, "__init__"), args, at)
                require(answer is None, "initializer return")
            else:
                arity(args, 0)
            return inst
        if isinstance(callee, Builtin):
            return self.change(callee.name, callee.receiver, args, at)
        raise Unknown("unmodeled dispatch")

    def indexed(self, obj: object, k: object, at: Position) -> object:
        if isinstance(obj, Class):
            return self.dispatch(bind(obj, None, "__class_getitem__"), (k,), at)
        return unpack_index(obj, k)

    def iterate(self, value: object, at: Position) -> Iterator[object]:
        if isinstance(value, Instance):
            value = self.dispatch(bind(value.owner, value, "__iter__"), (), at)
            require(isinstance(value, Stream), "non-iterator")
        if type(value) is list or type(value) is tuple:
            yield from value
        elif isinstance(value, Stream):
            while value.cursor < len(value.values):
                value.cursor += 1
                yield value.values[value.cursor - 1]
        else:
            raise Unknown("iteration")

    def compare(self, op: ast.cmpop, left: object, right: object, at: Position) -> bool:
        if isinstance(op, (ast.In, ast.NotIn)):
            result = self.contains(left, right, at)
            return not result if isinstance(op, ast.NotIn) else result
        return simple_compare(op, left, right)

    def contains(self, elem: object, container: object, at: Position) -> bool:
        for item in self.iterate(container, at):
            self.tick()
            if isinstance(item, Instance):
                require(
                    isinstance(elem, Instance) and elem.owner is item.owner, "reflected equality"
                )
                if item is elem:
                    return True
                result = self.dispatch(bind(item.owner, item, "__eq__"), (elem,), at)
                if truth(result):
                    return True
            elif scalar(item) == scalar(elem):
                return True
        return False
