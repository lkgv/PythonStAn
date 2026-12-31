"""Conditional, normal-return tuple certificates for a single indexed Python body.

An assertion about a body is conditional on executing precisely that code.
It cannot identify a dispatch target, prove reachability or establish argument
values. Only immutable tuple positions are described. Arbitrary effects of a
call on the objects in those positions remain possible.
"""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from typing import TypeAlias

Guard: TypeAlias = tuple[tuple[str, bool], ...]
Span: TypeAlias = tuple[int, int, int, int]
_MAX_RETURNS = 64
_MAX_WIDTH = 32


class Refused(ValueError):
    """A proof outside the supported fragment is unknown."""


@dataclass(frozen=True, slots=True, order=True)
class Body:
    module: str
    name: str
    line: int
    source: str


@dataclass(frozen=True, slots=True, order=True)
class Field:
    expression: Span
    always_none: bool


@dataclass(frozen=True, slots=True, order=True)
class Row:
    exit: Span
    display: Span
    fields: tuple[Field, ...]


@dataclass(frozen=True, slots=True)
class Certificate:
    body: Body
    when: Guard
    width: int
    rows: tuple[Row, ...]


def _span(node: ast.stmt | ast.expr) -> Span:
    if node.end_lineno is None or node.end_col_offset is None:
        raise Refused("missing source position")
    return node.lineno, node.col_offset, node.end_lineno, node.end_col_offset


def definitions(module: str, source: str) -> Iterator[tuple[Body, ast.FunctionDef]]:
    """Enumerate syntactic bodies. A repeated name needs a particular definition line."""
    digest = sha256(source.encode("utf-8")).hexdigest()
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            yield Body(module, node.name, node.lineno, digest), node
        if isinstance(node, ast.ClassDef):
            for fn in node.body:
                if isinstance(fn, ast.FunctionDef):
                    yield Body(module, node.name + "." + fn.name, fn.lineno, digest), fn


def formals(fn: ast.FunctionDef) -> tuple[str, ...]:
    spec = fn.args
    return tuple(p.arg for p in (*spec.posonlyargs, *spec.args, *spec.kwonlyargs))


def _condition(expr: ast.expr, known: Mapping[str, bool]) -> bool | None:
    if isinstance(expr, ast.Name):
        return known.get(expr.id)
    if isinstance(expr, ast.Constant) and type(expr.value) is bool:
        return expr.value
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        val = _condition(expr.operand, known)
        return None if val is None else not val
    if isinstance(expr, ast.BoolOp):
        return _logic(expr, known)
    return None


def _logic(expr: ast.BoolOp, known: Mapping[str, bool]) -> bool | None:
    # Abstain on a dynamic operand before deciding any later terms.
    stop = isinstance(expr.op, ast.Or)
    for member in expr.values:
        value = _condition(member, known)
        if value is None or value is stop:
            return value
    return not stop


def _active(x: ast.AST, known: Mapping[str, bool]) -> Iterator[ast.AST]:
    yield x
    if isinstance(x, ast.If):
        choice = _condition(x.test, known)
        yield from _active(x.test, known)
        if choice is not False:
            for item in x.body:
                yield from _active(item, known)
        if choice is not True:
            for item in x.orelse:
                yield from _active(item, known)
    else:
        for child in ast.iter_child_nodes(x):
            yield from _active(child, known)


def _linear(body: Sequence[ast.stmt], known: Mapping[str, bool]) -> Iterator[ast.stmt]:
    """Only statements on the unconditional outer spine can provide carriers."""
    for stmt in body:
        if isinstance(stmt, ast.If):
            decision = _condition(stmt.test, known)
            if decision is not None:
                yield from _linear(stmt.body if decision else stmt.orelse, known)
                continue
        yield stmt


def _terminal(body: Sequence[ast.stmt], known: Mapping[str, bool]) -> bool:
    for stmt in _linear(body, known):
        if isinstance(stmt, (ast.Return, ast.Raise)):
            return True
        if (
            isinstance(stmt, ast.If)
            and _terminal(stmt.body, known)
            and _terminal(stmt.orelse, known)
        ):
            return True
    return False


def _writer(x: ast.AST) -> str | None:
    if isinstance(x, ast.Name) and not isinstance(x.ctx, ast.Load):
        return x.id
    if isinstance(x, ast.ExceptHandler):
        return x.name
    if isinstance(x, ast.alias):
        return x.asname or x.name.split(".")[0]
    return None


def _reject_syntax(node: ast.AST) -> None:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
        raise Refused("nested scope")
    if isinstance(node, (ast.Yield, ast.YieldFrom, ast.Await)):
        raise Refused("suspended execution")
    if isinstance(node, (ast.Global, ast.Nonlocal, ast.NamedExpr, ast.Match, ast.TryStar)):
        raise Refused("unsupported binding")
    if type(node).__name__ == "TypeAlias":
        raise Refused("type alias")
    if isinstance(node, ast.Name) and node.id in ("exec", "eval", "vars", "locals", "globals"):
        raise Refused("dynamic namespace")
    if isinstance(node, ast.Attribute) and node.attr in (
        "_getframe",
        "currentframe",
        "f_locals",
        "f_back",
    ):
        raise Refused("frame access")


def _parameters(fn: ast.FunctionDef, when: Guard) -> dict[str, bool]:
    if type(when) is not tuple or len(when) > 2:
        raise Refused("malformed guard")
    flags: dict[str, bool] = {}
    for clause in when:
        if type(clause) is not tuple or len(clause) != 2:
            raise Refused("malformed clause")
        name, value = clause
        if type(name) is not str or type(value) is not bool:
            raise Refused("expected named boolean")
        if name not in formals(fn) or name in flags:
            raise Refused("unknown or repeated formal")
        flags[name] = value
    _check_body(fn, flags)
    return flags


def _mangled(name: str) -> bool:
    return name.startswith("__") and not name.endswith("__")


def _check_body(fn: ast.FunctionDef, flags: Mapping[str, bool]) -> None:
    if any(_mangled(n) for n in formals(fn)):
        raise Refused("private formal")
    for statement in fn.body:
        for x in ast.walk(statement):
            _reject_syntax(x)
            name = _writer(x)
            if name is not None and _mangled(name):
                raise Refused("private binding")
            if name in flags:
                raise Refused("formal may be rebound")


def _carriers(
    fn: ast.FunctionDef, flags: Mapping[str, bool], nodes: Sequence[ast.AST]
) -> dict[str, ast.Tuple]:
    writes = Counter(_writer(x) for x in nodes)
    known = {}
    for item in _linear(fn.body, flags):
        if (
            not isinstance(item, ast.Assign)
            or len(item.targets) != 1
            or not isinstance(item.value, ast.Tuple)
        ):
            continue
        lhs = item.targets[0]
        if isinstance(lhs, ast.Name) and writes[lhs.id] == 1:
            known[lhs.id] = item.value
    return known


def _exit(statement: ast.Return, names: Mapping[str, ast.Tuple]) -> Row:
    expr = statement.value
    if isinstance(expr, ast.Name):
        source = names.get(expr.id)
        if source is None or _span(source) >= _span(statement):
            raise Refused("unknown or non-dominating carrier")
        expr = source
    if not isinstance(expr, ast.Tuple):
        raise Refused("non-display return")
    if len(expr.elts) > _MAX_WIDTH or any(isinstance(x, ast.Starred) for x in expr.elts):
        raise Refused("expanded or wide tuple")
    info = tuple(
        Field(_span(x), isinstance(x, ast.Constant) and x.value is None) for x in expr.elts
    )
    return Row(_span(statement), _span(expr), info)


def _prefix(fn: ast.FunctionDef, flags: Mapping[str, bool]) -> Iterator[ast.AST]:
    # A definite transfer in the outer statement sequence cuts off later returns.
    # Never apply this rule to a protected, suppressible, or repeated region.
    for item in _linear(fn.body, flags):
        yield from _active(item, flags)
        if _terminal((item,), flags):
            break


def _derive(body: Body, fn: ast.FunctionDef, when: Guard) -> Certificate:
    flags = _parameters(fn, when)
    if not _terminal(fn.body, flags):
        raise Refused("possible fallthrough")
    active = list(_prefix(fn, flags))
    returns = [x for x in active if isinstance(x, ast.Return)]
    if not 1 <= len(returns) <= _MAX_RETURNS:
        raise Refused("empty or excessive exits")
    carriers = _carriers(fn, flags, active)
    rows = tuple(sorted(_exit(stmt, carriers) for stmt in returns))
    size = len(rows[0].fields)
    if any(len(r.fields) != size for r in rows):
        raise Refused("width varies")
    return Certificate(body, tuple(sorted(flags.items())), size, rows)


def derive(source: str, body: Body, when: Guard = ()) -> Certificate:
    """Require exact masked source, module-relative scope and definition line.

    The environment supplies source and the body binding. Proposed guards
    carry no authority. Their truth is always a premise on this invocation.
    """
    if type(body) is not Body or type(body.line) is not int:
        raise Refused("invalid identity")
    if any(type(x) is not str for x in (body.module, body.name, body.source)):
        raise Refused("invalid body metadata")
    if type(source) is not str:
        raise Refused("missing text")
    try:
        for actual, fn in definitions(body.module, source):
            if actual == body:
                return _derive(body, fn, when)
    except (SyntaxError, RecursionError, UnicodeError) as exc:
        raise Refused("syntax or recursion limit") from exc
    raise Refused("stale or missing body")


def admit(source: str, body: Body, when: Guard, width: int) -> Certificate | None:
    """Validate one proposed length from scratch. Wrong or unknown claims give no proof."""
    if type(width) is not int or not 0 <= width <= _MAX_WIDTH:
        return None
    try:
        fact = derive(source, body, when)
    except Refused:
        return None
    return fact if fact.width == width else None
