"""Fresh dictionary proofs for individual normal returns over one masked Python body.

Every origin names a value *occurrence* in the source. It conveys no information
about a dynamic callee or the class of the result. No project code is evaluated.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, replace

from pythonstan.frontend.semantic_index_v31 import Fn, Lens
from pythonstan.tcb_core.gates.claims_v31 import mangled

Span = tuple[int, int, int, int]
Branch = tuple[Span, bool]
MAX_PATHS = 16
MAX_FIELDS = 64


class OutsideFragment(ValueError):
    """Reject the entire transfer if any retained path loses its frame."""


@dataclass(frozen=True, order=True, slots=True)
class Entry:
    key: str
    site: Span
    call: bool


@dataclass(frozen=True, order=True, slots=True)
class Case:
    path: tuple[Branch, ...]
    entries: tuple[Entry, ...]


@dataclass(frozen=True, slots=True)
class Certificate:
    snapshot: str
    scope: str
    definition_line: int
    return_line: int
    cases: tuple[Case, ...]


def span(x: ast.expr | ast.stmt) -> Span:
    if x.end_lineno is None or x.end_col_offset is None:
        raise OutsideFragment("missing span")
    return x.lineno, x.col_offset, x.end_lineno, x.end_col_offset


def field(k: ast.expr | None, v: ast.expr) -> Entry:
    if not isinstance(k, ast.Constant) or type(k.value) is not str:
        raise OutsideFragment("nonliteral or expanded key")
    if len(k.value) > 192 or not k.value.isprintable():
        raise OutsideFragment("unrepresentable key")
    return Entry(k.value, span(v), isinstance(v, ast.Call))


def display(expr: ast.expr) -> tuple[Entry, ...]:
    if type(expr) is not ast.Dict:
        raise OutsideFragment("not a dictionary display")
    return tuple(field(k, v) for k, v in zip(expr.keys, expr.values, strict=True))


def extend(case: Case, extra: tuple[Entry, ...]) -> Case:
    fields = case.entries + extra
    if len(fields) > MAX_FIELDS:
        raise OutsideFragment("key limit")
    if len({v.key for v in fields}) != len(fields):
        raise OutsideFragment("overwrite")
    return replace(case, entries=tuple(sorted(fields)))


def named(x: ast.AST, name: str) -> bool:
    return isinstance(x, ast.Name) and x.id == name


def touches(x: ast.AST, name: str) -> bool:
    return any(named(y, name) for y in ast.walk(x))


def reflective(y: ast.AST) -> bool:
    sensitive = {
        "locals",
        "vars",
        "eval",
        "exec",
        "_getframe",
        "f_locals",
        "currentframe",
        "getreferrers",
        "get_objects",
        "tb_frame",
        "traceback",
        "gi_frame",
        "cr_frame",
    }
    if isinstance(y, ast.Name):
        return y.id in sensitive
    return isinstance(y, ast.Attribute) and y.attr in sensitive


def validate_local(nodes: tuple[ast.AST, ...], name: str) -> None:
    """Block captures and bindings with no corresponding Name(Store) node."""
    hidden = (
        ast.Import,
        ast.ImportFrom,
        ast.ClassDef,
        ast.FunctionDef,
        ast.AsyncFunctionDef,
        ast.Lambda,
        ast.Global,
        ast.Nonlocal,
        ast.Match,
    )
    if mangled(name) or name in ("__class__", "__classcell__"):
        raise OutsideFragment("compiler-specific binding")
    for y in nodes:
        if reflective(y):
            raise OutsideFragment("frame access")
        if isinstance(y, hidden) or type(y).__name__ == "TypeAlias":
            raise OutsideFragment("hidden binding or scope")
        check_capture(y, name)


def check_capture(y: ast.AST, name: str) -> None:
    if isinstance(y, ast.ExceptHandler) and y.name and (y.name == name or mangled(y.name)):
        raise OutsideFragment("exception binding")
    if isinstance(y, (ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.DictComp)) and touches(
        y, name
    ):
        raise OutsideFragment("capture")
    if isinstance(y, ast.Name) and mangled(y.id):
        raise OutsideFragment("name mangling")


def fresh_start(fn: ast.FunctionDef, name: str) -> tuple[Case, list[ast.stmt]]:
    for i, stmt in enumerate(fn.body[:-1]):
        if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
            continue
        if named(stmt.targets[0], name) and isinstance(stmt.value, ast.Dict):
            if touches(stmt.value, name):
                raise OutsideFragment("self reference")
            return extend(Case((), ()), display(stmt.value)), fn.body[i + 1 : -1]
    raise OutsideFragment("no fresh local")


def update(node: ast.expr, name: str) -> tuple[Entry, ...]:
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        raise OutsideFragment("escaped map")
    direct = named(node.func.value, name) and node.func.attr == "update"
    if not direct or len(node.args) != 1 or node.keywords or touches(node.args[0], name):
        raise OutsideFragment("indirect update")
    return display(node.args[0])


def additions(stmt: ast.stmt, name: str) -> tuple[Entry, ...]:
    if isinstance(stmt, ast.Expr):
        return update(stmt.value, name)
    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
        sub = stmt.targets[0]
        if (
            isinstance(sub, ast.Subscript)
            and named(sub.value, name)
            and not touches(stmt.value, name)
        ):
            return (field(sub.slice, stmt.value),)
    raise OutsideFragment("alias or unsupported write")


def branch(stmt: ast.If, name: str, before: tuple[Case, ...]) -> tuple[Case, ...]:
    if any(len(c.path) >= MAX_PATHS for c in before):
        raise OutsideFragment("branch limit")
    if touches(stmt.test, name):
        raise OutsideFragment("map escapes in test")
    rows: list[Case] = []
    for truth, block in ((False, stmt.orelse), (True, stmt.body)):
        bit = (span(stmt), truth)
        start = tuple(replace(c, path=(*c.path, bit)) for c in before)
        rows.extend(flow(block, name, start))
    return tuple(rows)


def flow(block: list[ast.stmt], name: str, cases: tuple[Case, ...]) -> tuple[Case, ...]:
    for stmt in block:
        if not touches(stmt, name):
            continue
        if isinstance(stmt, ast.If):
            cases = branch(stmt, name, cases)
        else:
            fields = additions(stmt, name)
            cases = tuple(extend(c, fields) for c in cases)
        if len(cases) > MAX_PATHS:
            raise OutsideFragment("path limit")
    return cases


def interpret(fn: Fn) -> tuple[Case, ...]:
    """Cover all paths to a sole top-level return, including infeasible branches."""
    if type(fn) is not ast.FunctionDef or not fn.body or not isinstance(fn.body[-1], ast.Return):
        raise OutsideFragment("need final return")
    items = tuple(x for stmt in fn.body for x in ast.walk(stmt))
    if any(isinstance(x, (ast.Yield, ast.YieldFrom, ast.Await)) for x in items):
        raise OutsideFragment("suspended body")
    if sum(isinstance(x, ast.Return) for x in items) != 1:
        raise OutsideFragment("other return")
    value = fn.body[-1].value
    if isinstance(value, ast.Dict):
        return (extend(Case((), ()), display(value)),)
    if not isinstance(value, ast.Name):
        raise OutsideFragment("unsupported return expression")
    validate_local(items, value.id)
    first, tail = fresh_start(fn, value.id)
    return tuple(sorted(flow(tail, value.id, (first,))))


def derive(index: Lens, scope: str) -> Certificate:
    if type(scope) is not str or scope not in index.defs or scope in index.ambiguous:
        raise OutsideFragment("ambiguous body")
    item = index.defs[scope]
    if item.owner in index.ambiguous:
        raise OutsideFragment("ambiguous owner")
    fn = item.node
    cases = interpret(fn)
    return Certificate(index.digest, scope, fn.lineno, fn.body[-1].lineno, cases)
