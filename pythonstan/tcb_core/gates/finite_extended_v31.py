"""Bounded specialization of ordinary reflective calls, typed handlers and read-only data.

This gate is for a fresh no-argument invocation in a closed module snapshot with
standard builtins and standard library bindings. A refusal preserves the caller's
entire existing graph. No target module, function or decorator is executed.
"""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from typing import Protocol

from pythonstan.tcb_core.gates.finite_control_v31 import (
    Control,
    Raised,
    Suspended,
    builtin_errors,
    empty_exception,
    special_function,
)
from pythonstan.tcb_core.gates.finite_domain_v31 import (
    Arguments,
    Builtin,
    Certificate,
    Class,
    Frame,
    Function,
    Instance,
    Module,
    Position,
    Sources,
    Unknown,
    bounded,
    ordinary,
    require,
    text,
)
from pythonstan.tcb_core.gates.finite_inputs_v31 import Inputs, decode, sibling
from pythonstan.tcb_core.gates.finite_ops_v31 import arity, attribute
from pythonstan.tcb_core.gates.finite_v31 import put, snapshot


def _generated_class(args: Arguments, owner: str) -> Class:
    arity(args, 3)
    name, bases, namespace = args
    name = ordinary(name)
    if not (type(bases) is tuple and len(bases) == 1 and isinstance(bases[0], Class)):
        raise Unknown("type bases")
    if type(namespace) is not dict:
        raise Unknown("type namespace")
    generated = Class(owner + "." + name, bases[0])
    for key, value in namespace.items():
        if not (isinstance(value, Function) and value.mode == "direct"):
            raise Unknown("dynamic member")
        generated.members[ordinary(key)] = replace(value, mode="method")
    return generated


def _has(args: Arguments) -> bool:
    arity(args, 2)
    obj, field = args
    if not isinstance(obj, Instance):
        raise Unknown("unknown descriptor")
    name = ordinary(field)
    return name in obj.fields or obj.owner.has(name)


def _standard(name: str) -> Module | None:
    exports = {
        "importlib": "import_module",
        "pathlib": "Path",
        "json": "loads",
        "tomllib": "loads",
        "asyncio": "run",
        "contextlib": "asynccontextmanager",
    }
    key = exports.get(name)
    return Module(name, {key: Builtin(name + "." + key)}) if key else None


class Extended(Control):
    def __init__(self, files: Sources, inputs: Inputs, fuel: int) -> None:
        super().__init__(files, fuel)
        self.inputs = inputs
        self.allocations: set[tuple[str, str, int]] = set()
        self.running = False
        self.extras = {"type": Builtin("type"), "hasattr": Builtin("hasattr"), **builtin_errors()}

    def load(self, name: str) -> Module:
        if name in self.modules:
            return self.modules[name]
        require(
            name not in self.trees or name not in sys.stdlib_module_names,
            "shadowed standard module",
        )
        known = _standard(name)
        if known is not None:
            self.tick()
            self.modules[name] = known
            return known
        return super().load(name)

    def module_stmt(self, n: ast.stmt, mod: Module) -> None:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            self.tick()
            fn = special_function(n, mod)
            self.functions.add(fn.name)
            if n.name == "__getattr__":
                require(n.name not in mod.bindings, "duplicate fallback")
                mod.bindings[n.name] = fn
            else:
                put(mod.bindings, n.name, fn)
            return
        if isinstance(n, ast.ClassDef):
            error = empty_exception(n, mod, self.extras)
            if error is not None:
                self.tick()
                put(mod.bindings, n.name, error)
                return
        super().module_stmt(n, mod)

    def expr(self, n: ast.expr, fr: Frame) -> object:
        if (
            isinstance(n, ast.Name)
            and n.id in self.extras
            and n.id not in fr.fn.locals
            and n.id not in fr.fn.module.bindings
        ):
            self.tick()
            return self.extras[n.id]
        if isinstance(n, ast.Attribute):
            self.tick()
            obj = self.expr(n.value, fr)
            return self.attr(obj, n.attr, (fr.fn.name, n.lineno))
        if (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == "read_text"
        ):
            self.tick()
            return self.inputs.read(sibling(n, fr, self.expr))
        return super().expr(n, fr)

    def attr(self, obj: object, name: object, at: Position) -> object:
        if isinstance(obj, Module) and ordinary(name) not in obj.bindings:
            target = obj.bindings.get("__getattr__")
            require(isinstance(target, Function), "missing module attribute")
            return self.dispatch(target, (name,), at)
        if type(obj) is str and name == "split":
            return Builtin("str.split", obj)
        return attribute(obj, name)

    def dispatch(self, target: object, args: Arguments, at: Position) -> object:
        if isinstance(target, Class):
            self.allocations.add((at[0], target.name, at[1]))
        return super().dispatch(target, args, at)

    def change(self, name: str, obj: object, args: Arguments, at: Position) -> object:
        if name == "hasattr":
            return _has(args)
        if name == "type":
            return _generated_class(args, at[0])
        if name == "getattr":
            arity(args, 2)
            return self.attr(args[0], args[1], at)
        if name == "str.split":
            arity(args, 1)
            return bounded(text(obj).split(text(args[0])))
        if name == "importlib.import_module":
            arity(args, 1)
            mod = ordinary(args[0])
            require(mod in self.trees, "external dynamic import")
            return self.load(mod)
        if name in ("json.loads", "tomllib.loads"):
            arity(args, 1)
            return decode(name, args[0])
        if name == "asyncio.run":
            arity(args, 1)
            return self.drive(args[0])
        return super().change(name, obj, args, at)


@dataclass(frozen=True, slots=True)
class Invocation(Certificate):
    result_digest: str | None
    data_digests: tuple[tuple[str, str], ...]
    allocations: tuple[tuple[str, str, int], ...]


def scalar_digest(result: object) -> str | None:
    if type(result) not in (str, bytes, int, bool, type(None)):
        return None
    return sha256((type(result).__name__ + "\0" + repr(result)).encode("utf8")).hexdigest()


class _State(Protocol):
    allocations: set[tuple[str, str, int]]
    inputs: Inputs
    functions: set[str]
    visited: set[str]
    calls: set[tuple[str, str, int]]
    writes: list[tuple[str, int, str, str]]
    steps: int
    loops: int


def _certify(m: _State, digest: str, fn: Function, result: object) -> Invocation:
    require(not isinstance(result, Suspended), "deferred result")
    return Invocation(
        m.inputs.seal(digest),
        fn.name,
        tuple(sorted(m.functions)),
        tuple(sorted(m.visited)),
        tuple(sorted(m.calls)),
        tuple(m.writes),
        m.steps,
        type(result).__name__,
        m.loops,
        scalar_digest(result),
        tuple((k, sha256(v).hexdigest()) for k, v in sorted(m.inputs.used.items())),
        tuple(sorted(m.allocations)),
    )


def prove_extended(
    root: str | Path, module: str, entry: str, *, fuel: int = 4096
) -> tuple[Invocation | None, str | None]:
    """Specialize a single invocation. The certificate is valid only for the matching digest."""
    try:
        require(type(fuel) is int and 0 < fuel <= 16384, "invalid proof budget")
        inputs = Inputs(root)
        trees, digest = snapshot(root)
        machine = Extended(trees, inputs, fuel)
        fn = machine.load(module).bindings[entry]
        if not (isinstance(fn, Function) and fn.mode == "direct" and fn.module.name == module):
            raise Unknown("entry")
        result = machine.transfer(fn, (), None)
        if inputs.used:
            require(snapshot(root)[1] == digest, "changed sources")
        return _certify(machine, digest, fn, result), None
    except Unknown as err:
        return None, str(err)
    except (
        Raised,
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
