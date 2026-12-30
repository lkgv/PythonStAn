"""Modeled operations. Operations never dispatch to code in an inspected project."""

from __future__ import annotations

import ast

from pythonstan.tcb_core.gates.finite_domain_v31 import (
    Bound,
    Builtin,
    Class,
    Function,
    Instance,
    MethodCaller,
    Module,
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


def bind(owner, obj, name):
    val = owner.find(name)
    if not isinstance(val, Function):
        return val
    if val.mode == "classmethod":
        return Bound(val, (owner,))
    if val.mode == "method" and obj is not None:
        return Bound(val, (obj,))
    return val


def attribute(obj, name):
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
    allowed = {dict: ("setdefault", "get", "update"), list: ("append",), str: ("lower", "strip")}
    require(name in allowed.get(type(obj), ()), "unmodeled attribute")
    return Builtin(name, obj)


def store_attr(obj, name, value):
    require(isinstance(obj, Instance), "unknown write receiver")
    obj.fields[ordinary(name)] = value
    bounded(obj.fields)


def unpack_index(target, index):
    if type(target) is dict:
        return target[key(index)]
    require(type(target) in (str, bytes, tuple, list), "subscript receiver")
    return target[numeric(index)]


def sequence(v):
    require(type(v) is tuple, "iterator may be mutable")
    return bounded(v)


def arity(args, n):
    require(len(args) == n, "arity")


def make_stream(name, args):
    if name == "zip":
        require(0 < len(args) <= 16, "zip arity")
        return Stream(tuple(zip(*(sequence(v) for v in args))))
    if name == "enumerate":
        require(len(args) in (1, 2), "enumerate arity")
        start = numeric(args[1]) if len(args) == 2 else 0
        require(abs(start) < 2**60, "enumerate overflow")
        return Stream(tuple(enumerate(sequence(args[0]), start=start)))
    arity(args, 1)
    return Stream(sequence(args[0]))


def field_or_factory(name, args):
    if name in {"getattr", "object.__getattribute__"}:
        arity(args, 2)
        if name.startswith("object."):
            require(isinstance(args[0], Instance), "base read")
        return attribute(*args)
    if name == "isinstance":
        arity(args, 2)
        require(isinstance(args[0], Instance) and isinstance(args[1], Class), "type predicate")
        return args[0].owner.derives(args[1])
    if name == "partial":
        require(args and isinstance(args[0], (Function, Bound, Class)), "partial target")
        return Bound(args[0], args[1:])
    if name == "methodcaller":
        require(args, "methodcaller name")
        return MethodCaller(ordinary(args[0]), args[1:])
    raise Unknown("builtin")


def primitive(name, args, obj):
    if name in {"iter", "zip", "enumerate"}:
        return make_stream(name, args)
    if name == "len":
        arity(args, 1)
        require(type(args[0]) in (tuple, list, dict, str, bytes), "custom length")
        return len(args[0])
    if name in {"lower", "strip"}:
        arity(args, 0)
        return scalar(text(obj).lower() if name == "lower" else text(obj).strip())
    if name == "get":
        require(len(args) in (1, 2), "get arity")
        return obj.get(key(args[0]), *args[1:])
    return field_or_factory(name, args)


class Transfers:
    """The subclass supplies the step budget, write journal and function-body transfer."""

    def write(self, at, k, v):
        self.writes.append((at[0], at[1], str(k)[:120], singleton_repr(v)))

    def change(self, name, obj, args, at):
        if name in {"setattr", "object.__setattr__"}:
            arity(args, 3)
            store_attr(*args)
            self.write(at, args[1], args[2])
        elif name == "append":
            arity(args, 1)
            self.write(at, len(obj), args[0])
            obj.append(args[0])
            bounded(obj)
        elif name == "update":
            arity(args, 1)
            require(type(args[0]) is dict, "unknown update")
            for k, v in args[0].items():
                self.tick()
                obj[k] = v
                self.write(at, k, v)
            bounded(obj)
        elif name == "setdefault":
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

    def dispatch(self, callee, args, at):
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

    def indexed(self, obj, k, at):
        if isinstance(obj, Class):
            return self.dispatch(bind(obj, None, "__class_getitem__"), (k,), at)
        return unpack_index(obj, k)

    def iterate(self, value, at):
        if isinstance(value, Instance):
            value = self.dispatch(bind(value.owner, value, "__iter__"), (), at)
            require(isinstance(value, Stream), "non-iterator")
        if type(value) in (list, tuple):
            yield from value
        elif isinstance(value, Stream):
            while value.cursor < len(value.values):
                value.cursor += 1
                yield value.values[value.cursor - 1]
        else:
            raise Unknown("iteration")

    def compare(self, op, left, right, at):
        if isinstance(op, (ast.In, ast.NotIn)):
            result = self.contains(left, right, at)
            return not result if isinstance(op, ast.NotIn) else result
        return simple_compare(op, left, right)

    def contains(self, elem, container, at):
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
