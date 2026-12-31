"""Explicit typed raises and one synchronous path through an async context manager.

All modeled exceptions are synthetic domain elements. Unsupported operations always
escape the proof as Unknown. A project handler cannot catch checker failures.
"""

from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import cast

from pythonstan.tcb_core.gates.finite_domain_v31 import (
    Arguments,
    Builtin,
    Definition,
    Frame,
    Function,
    Module,
    Position,
    Unknown,
    declared_name,
    lookup,
    reject_unsupported_binding,
    require,
    scalar,
)
from pythonstan.tcb_core.gates.finite_ops_v31 import arity
from pythonstan.tcb_core.gates.finite_v31 import Machine, inert


@dataclass(eq=False, frozen=True, slots=True)
class ExceptionClass:
    name: str
    base: ExceptionClass | None = None


@dataclass(eq=False, frozen=True, slots=True)
class Signal:
    kind: ExceptionClass


class Raised(Exception):
    def __init__(self, value: Signal) -> None:
        self.value = value


def builtin_errors() -> dict[str, ExceptionClass]:
    base = ExceptionClass("Exception")
    key = ExceptionClass("LookupError", base)
    return {
        base.name: base,
        key.name: key,
        "KeyError": ExceptionClass("KeyError", key),
        "ValueError": ExceptionClass("ValueError", base),
        "TypeError": ExceptionClass("TypeError", base),
        "RuntimeError": ExceptionClass("RuntimeError", base),
    }


def empty_exception(
    node: ast.ClassDef, mod: Module, errors: Mapping[str, object]
) -> ExceptionClass | None:
    if len(node.bases) != 1 or not isinstance(node.bases[0], ast.Name):
        return None
    key = node.bases[0].id
    base = mod.bindings.get(key, errors.get(key))
    if not isinstance(base, ExceptionClass):
        return None
    require(not node.decorator_list and not node.keywords, "exception class protocol")
    require(not getattr(node, "type_params", ()), "type parameters")
    require(all(inert(n) for n in node.body), "custom exception behavior")
    return ExceptionClass(mod.name + "." + declared_name(node.name), base)


def accepts(error: ExceptionClass | None, parent: object) -> bool:
    require(isinstance(parent, ExceptionClass), "unsupported handler")
    while error:
        if error is parent:
            return True
        error = error.base
    return False


def signature(n: Definition) -> tuple[str, ...]:
    args = n.args
    require(not getattr(n, "type_params", ()), "type parameters")
    require(not (args.vararg or args.kwarg or args.kwonlyargs or args.defaults), "signature")
    params = tuple(x.arg for x in (*args.posonlyargs, *args.args))
    require(len(params) == len(set(params)) and "__file__" not in params, "unsafe parameter")
    return params


def yielding(node: Definition) -> ast.Yield:
    if not (len(node.body) == 1 and isinstance(node.body[0], ast.Try)):
        raise Unknown("manager shape")
    protected = node.body[0]
    if not (len(protected.body) == 1 and isinstance(protected.body[0], ast.Expr)):
        raise Unknown("manager entry")
    selected = protected.body[0].value
    if not (isinstance(selected, ast.Yield) and selected.value is not None):
        raise Unknown("manager yield")
    require(not any(isinstance(x, ast.Return) for x in ast.walk(node)), "manager return")
    return selected


def _statement(child: ast.AST, node: Definition, mark: ast.Yield | None) -> None:
    if child is node or child is mark:
        return
    if isinstance(child, ast.Try):
        require(child.handlers and not child.orelse and not child.finalbody, "try shape")
    elif isinstance(child, ast.ExceptHandler):
        require(child.type and not child.name, "handler shape")
    elif isinstance(child, ast.Name) and child.id == "__file__":
        require(isinstance(child.ctx, ast.Load), "file shadow")
    else:
        reject_unsupported_binding(child, node)


def _mode(n: Definition, mod: Module) -> str:
    mode = "direct"
    if isinstance(n, ast.AsyncFunctionDef):
        mode = "async"
    if n.decorator_list:
        require(mode == "async" and len(n.decorator_list) == 1, "decorator")
        d = n.decorator_list[0]
        if not isinstance(d, ast.Name):
            raise Unknown("decorator expression")
        value = lookup(mod, d.id)
        require(
            isinstance(value, Builtin) and value.name == "contextlib.asynccontextmanager",
            "decorator",
        )
        mode = "manager"
    return mode


def special_function(n: Definition, mod: Module) -> Function:
    """Validate module-level functions. Ordinary class methods keep the original rules."""
    mode = _mode(n, mod)
    name = n.name if n.name == "__getattr__" else declared_name(n.name)
    require(name != "__getattr__" or mode == "direct", "async getattr")
    params = signature(n)
    names = set(params)
    marker = yielding(n) if mode == "manager" else None
    for part in ast.walk(n):
        _statement(part, n, marker)
        if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store):
            names.add(part.id)
        if isinstance(part, ast.alias):
            names.add(part.asname or part.name)
    return Function(mod.name + "." + name, mod, n, mode, params, frozenset(names))


@dataclass(eq=False, slots=True)
class Suspended:
    fn: Function
    args: Arguments
    origin: Position
    used: bool = False

    def open(self, kind: str) -> Function:
        require(self.fn.mode == kind and not self.used, "invalid resume")
        self.used = True
        return self.fn


class Control(Machine):
    running: bool

    def dispatch(self, target: object, args: Arguments, at: Position) -> object:
        if isinstance(target, ExceptionClass):
            require(len(args) <= 1, "exception arguments")
            for item in args:
                scalar(item)
            return Signal(target)
        if isinstance(target, Function) and target.mode in ("async", "manager"):
            arity(args, len(target.params))
            return Suspended(target, args, at)
        return super().dispatch(target, args, at)

    def drive(self, suspended: object) -> object:
        if not (isinstance(suspended, Suspended) and not self.running):
            raise Unknown("event loop")
        fn = suspended.open("async")
        self.running = True
        try:
            return self.transfer(fn, suspended.args, suspended.origin)
        finally:
            self.running = False

    def handle(self, n: ast.Try, frame: Frame, signal: Raised) -> None:
        for handler in n.handlers:
            if accepts(signal.value.kind, self.expr(cast(ast.expr, handler.type), frame)):
                self.block(handler.body, frame)
                return
        raise signal

    def managed(self, n: ast.AsyncWith, frame: Frame) -> None:
        require(self.running and len(n.items) == 1 and not n.items[0].optional_vars, "with shape")
        require(
            len(n.body) == 1 and isinstance(n.body[0], ast.Raise), "manager needs explicit raise"
        )
        suspended = self.expr(n.items[0].context_expr, frame)
        if not isinstance(suspended, Suspended):
            raise Unknown("unsupported manager")
        fn = suspended.open("manager")
        enter = Frame(fn, dict(zip(fn.params, suspended.args, strict=True)))
        self.calls.add((frame.fn.name, fn.name, n.lineno))
        self.visited.add(fn.name)
        self.expr(cast(ast.expr, yielding(fn.syntax).value), enter)
        try:
            self.block(n.body, frame)
        except Raised as err:
            self.handle(cast(ast.Try, fn.syntax.body[0]), enter, err)
            return
        raise Unknown("manager did not receive an exception")

    def block(self, nodes: Sequence[ast.stmt], fr: Frame) -> None:
        for n in nodes:
            if isinstance(n, ast.Raise):
                self.tick()
                if not (n.exc and not n.cause):
                    raise Unknown("bare or chained raise")
                error = self.expr(n.exc, fr)
                if not isinstance(error, Signal):
                    raise Unknown("unsupported raise")
                raise Raised(error)
            if isinstance(n, ast.Try):
                self.tick()
                try:
                    self.block(n.body, fr)
                except Raised as err:
                    self.handle(n, fr, err)
            elif isinstance(n, ast.AsyncWith):
                self.tick()
                self.managed(n, fr)
            else:
                super().block([n], fr)
