"""Prove built-in property reads and writes in a single closed entry invocation.

Supports flat project imports, ordinary classes without bases, and classes
using a direct subclass of type that only supplies read-only properties.
The program is interpreted from syntax. No project code is imported or run.
"""

from __future__ import annotations

import ast
import sys
from copy import copy
from dataclasses import dataclass
from pathlib import Path

from pythonstan.tcb_core.gates.finite_domain_v31 import (
    Arguments,
    Builtin,
    Class,
    Frame,
    Function,
    Instance,
    Module,
    Position,
    Sources,
    Unknown,
    function,
    ordinary,
    require,
    scalar,
    truth,
)
from pythonstan.tcb_core.gates.finite_extended_v31 import Invocation, _certify
from pythonstan.tcb_core.gates.finite_inputs_v31 import Inputs
from pythonstan.tcb_core.gates.finite_ops_v31 import attribute, store_attr
from pythonstan.tcb_core.gates.finite_v31 import Machine, inert, put, snapshot


@dataclass(frozen=True, slots=True)
class Access:
    kind: str
    caller: str
    caller_line: int
    target: str
    definition_line: int


@dataclass(frozen=True, slots=True)
class DescriptorProof:
    invocation: Invocation
    accesses: tuple[Access, ...]


@dataclass(frozen=True, slots=True)
class _Property:
    get: Function
    set: Function | None = None


def _accessor(node: ast.FunctionDef, module: Module, owner: Class, size: int) -> Function:
    # The decorator is checked in _register. Never modify the original syntax.
    syntax = copy(node)
    syntax.decorator_list = []
    fn = function(syntax, module, owner)
    require(len(fn.params) == size, "accessor arity")
    return fn


def _register(node: ast.FunctionDef, module: Module, owner: Class, meta: bool) -> Function:
    label = node.name
    table = owner.members
    require(not meta or label != "mro", "metaclass resolution hook")
    require(label not in ("type", "property"), "shadowed constructor")
    if not node.decorator_list:
        require(not meta, "metaclass method")
        require(label == "__init__" or not label.startswith("__"), "implicit hook")
        fn = function(node, module, owner)
        put(table, label, fn)
        return fn
    require(len(node.decorator_list) == 1, "stacked decorators")
    deco = node.decorator_list[0]
    ordinary(label)
    if isinstance(deco, ast.Name) and deco.id == "property":
        getter = _accessor(node, module, owner, 1)
        put(table, label, _Property(getter))
        return getter
    require(_setter(deco, label) and not meta, "unrecognized descriptor")
    old = table.get(label)
    if not (isinstance(old, _Property) and old.set is None):
        raise Unknown("unmatched setter")
    setter = _accessor(node, module, owner, 2)
    table[label] = _Property(old.get, setter)
    return setter


def _setter(deco: ast.expr, label: str) -> bool:
    return (
        isinstance(deco, ast.Attribute)
        and deco.attr == "setter"
        and isinstance(deco.value, ast.Name)
        and deco.value.id == label
    )


def _reject_binding_effects(node: ast.stmt) -> None:
    for part in ast.walk(node):
        if isinstance(part, (ast.ListComp, ast.DictComp, ast.GeneratorExp, ast.SetComp)):
            raise Unknown("implicit scope")
        if isinstance(part, ast.alias):
            require(not (part.asname or part.name).startswith("__"), "private import")
        if isinstance(part, ast.arg):
            require(not part.arg.startswith("__"), "private parameter")
        if isinstance(part, ast.Attribute):
            ordinary(part.attr)


class _Descriptors(Machine):
    def __init__(self, trees: Sources, inputs: Inputs, fuel: int) -> None:
        super().__init__(trees, fuel)
        self.inputs = inputs
        self.allocations: set[tuple[str, str, int]] = set()
        self.meta: set[Class] = set()
        self.owners: dict[Class, Class] = {}
        self.accesses: list[Access] = []

    def load(self, name: str) -> Module:
        require(name in self.trees and name not in sys.stdlib_module_names, "nonproject module")
        return super().load(name)

    def module_stmt(self, node: ast.stmt, mod: Module) -> None:
        _reject_binding_effects(node)
        if isinstance(node, ast.ClassDef):
            self.tick()
            cls = self.make_class(node, mod)
            put(mod.bindings, node.name, cls)
        else:
            super().module_stmt(node, mod)
        require(not ({"property", "type"} & mod.bindings.keys()), "shadowed constructor")

    def make_class(self, node: ast.ClassDef, mod: Module) -> Class:
        require(not (node.decorator_list or getattr(node, "type_params", None)), "class effects")
        owner = Class(mod.name + "." + node.name)
        if node.bases:
            require(len(node.bases) == 1 and not node.keywords, "inheritance")
            base = node.bases[0]
            require(isinstance(base, ast.Name) and base.id == "type", "external base")
            self.meta.add(owner)
        if node.keywords:
            self.owners[owner] = self.resolve_meta(node, mod)
        for item in node.body:
            if not inert(item):
                if not isinstance(item, ast.FunctionDef):
                    raise Unknown("class body")
                fn = _register(item, mod, owner, owner in self.meta)
                self.functions.add(fn.name)
        return owner

    def resolve_meta(self, node: ast.ClassDef, mod: Module) -> Class:
        require(len(node.keywords) == 1, "class keyword")
        kw = node.keywords[0]
        if not (kw.arg == "metaclass" and isinstance(kw.value, ast.Name)):
            raise Unknown("metaclass form")
        meta = mod.bindings.get(kw.value.id)
        if not (isinstance(meta, Class) and meta in self.meta):
            raise Unknown("unknown metaclass")
        return meta

    def dispatch(self, target: object, args: Arguments, at: Position) -> object:
        require(not isinstance(target, Builtin), "unmodeled intrinsic")
        if isinstance(target, Class):
            require(target not in self.meta, "metaclass construction")
            self.allocations.add((at[0], target.name, at[1]))
        return super().dispatch(target, args, at)

    def invoke(self, kind: str, fn: Function, args: Arguments, at: Position) -> object:
        self.accesses.append(Access(kind, at[0], at[1], fn.name, fn.syntax.lineno))
        return self.dispatch(fn, args, at)

    def read(self, obj: object, label: str, at: Position) -> object:
        ordinary(label)
        if isinstance(obj, Class):
            owner = self.owners.get(obj)
            if owner is not None:
                meta_prop = owner.members.get(label)
                if isinstance(meta_prop, _Property):
                    return self.invoke("meta", meta_prop.get, (obj,), at)
            require(not isinstance(obj.members.get(label), _Property), "unbound descriptor")
        elif isinstance(obj, Instance):
            prop = obj.owner.members.get(label)
            if isinstance(prop, _Property):
                return self.invoke("get", prop.get, (obj,), at)
        else:
            require(isinstance(obj, Module), "unmodeled attribute base")
        return attribute(obj, label)

    def expr(self, node: ast.expr, fr: Frame) -> object:
        if isinstance(node, ast.Attribute):
            self.tick()
            return self.read(self.expr(node.value, fr), node.attr, (fr.fn.name, node.lineno))
        if isinstance(node, ast.IfExp):
            self.tick()
            branch = node.body if truth(self.expr(node.test, fr)) else node.orelse
            return self.expr(branch, fr)
        value = super().expr(node, fr)
        require(not isinstance(value, Builtin), "unmodeled intrinsic")
        return value

    def store(self, dst: ast.expr, value: object, fr: Frame) -> None:
        if not isinstance(dst, ast.Attribute):
            return super().store(dst, value, fr)
        self.tick()
        at = fr.fn.name, dst.lineno
        obj = self.expr(dst.value, fr)
        if not isinstance(obj, Instance):
            raise Unknown("non-instance assignment")
        label = ordinary(dst.attr)
        prop = obj.owner.members.get(label)
        if isinstance(prop, _Property):
            if prop.set is None:
                raise Unknown("read-only property")
            self.invoke("set", prop.set, (obj, value), at)
        else:
            store_attr(obj, label, value)
            self.write(at, label, value)


def prove_descriptors(
    root: str | Path, module: str, entry: str, *, fuel: int = 4096
) -> tuple[DescriptorProof | None, str | None]:
    """A refusal discards every partial result, including all accessor evidence."""
    try:
        require(type(fuel) is int and 0 < fuel <= 16384, "invalid proof budget")
        inputs = Inputs(root)
        trees, digest = snapshot(root)
        machine = _Descriptors(trees, inputs, fuel)
        fn = machine.load(module).bindings[entry]
        if not (isinstance(fn, Function) and fn.module.name == module):
            raise Unknown("entry")
        result = scalar(machine.transfer(fn, (), None))
        require(machine.accesses, "no descriptor action")
        require(snapshot(root)[1] == digest, "changed sources")
        proof = _certify(machine, digest, fn, result)
        return DescriptorProof(proof, tuple(machine.accesses)), None
    except Unknown as error:
        return None, str(error)
    except (
        ArithmeticError,
        LookupError,
        RecursionError,
        TypeError,
        SyntaxError,
        ValueError,
        OSError,
        AttributeError,
    ) as error:
        return None, type(error).__name__
