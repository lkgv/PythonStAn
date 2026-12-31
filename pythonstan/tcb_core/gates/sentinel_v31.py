"""Compose argument passthrough and an identity check across one precise call.

The call must directly bind the specified ordinary function body, preserve
the identified argument object, and meet its guard on entry. If a default is
omitted, a literal in the declaration cannot establish its runtime value.
The two sentinel loads must see the very same object to exclude passthrough.
These conditions always remain on the result.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

from pythonstan.tcb_core.gates.fallback_v31 import (
    Alternatives,
    Proposal,
    function,
    origins,
    valid,
    verify,
    well_formed,
)
from pythonstan.tcb_core.gates.tuple_results_v31 import (
    Body,
    Guard,
    Refused,
    Span,
    _parameters,
    _span,
    _writer,
)


@dataclass(frozen=True, slots=True)
class Transfer:
    caller: Body
    query: Proposal
    index: int


@dataclass(frozen=True, slots=True)
class Unpack:
    transfer: Transfer
    call: Span
    argument: Span
    selected: str
    omitted: Guard
    summary: Alternatives


@dataclass(frozen=True, slots=True)
class Exclusion:
    unpack: Unpack
    sentinel: str
    creation: Span
    comparison: Span
    guard: Span
    result: Span


@dataclass(frozen=True, slots=True)
class Path:
    excluded: Exclusion
    calls: tuple[Span, ...]


def legal(t: Transfer) -> bool:
    return (
        type(t) is Transfer
        and well_formed(t.caller)
        and valid(t.query)
        and type(t.index) is int
        and 0 <= t.index < t.query.width
    )


def _statements(fn: ast.FunctionDef) -> list[ast.stmt]:
    _parameters(fn, ())
    body = fn.body
    if ast.get_docstring(fn, clean=False) is not None:
        body = body[1:]
    if len(body) != 4:
        raise Refused("expected an isolated call and a guard")
    return body


def _assignment(stmt: ast.stmt) -> tuple[ast.expr, ast.expr]:
    if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
        raise Refused("expected one assignment")
    return stmt.targets[0], stmt.value


def _display(expr: ast.expr, width: int) -> list[ast.expr]:
    if not isinstance(expr, ast.Tuple) or len(expr.elts) != width:
        raise Refused("unexpected tuple")
    if any(isinstance(x, ast.Starred) for x in expr.elts):
        raise Refused("starred display")
    return expr.elts


def _name(x: ast.expr | None) -> str:
    if not isinstance(x, ast.Name):
        raise Refused("expected a name")
    return x.id


def _read_call(node: ast.expr, q: Proposal) -> ast.Call:
    if not isinstance(node, ast.Call) or node.args:
        raise Refused("expected keyword-only application")
    target = node.func
    short = target.attr if isinstance(target, ast.Attribute) else _name(target)
    if short != q.body.name.split(".")[-1]:
        raise Refused("spelling mismatch")
    keys = [k.arg for k in node.keywords]
    if None in keys or len(set(keys)) != len(keys):
        raise Refused("unresolved keywords")
    return node


def _implicit(spec: ast.arguments, name: str, value: bool) -> bool:
    positional = (*spec.posonlyargs, *spec.args)
    pairs = list(zip(reversed(positional), reversed(spec.defaults), strict=False))
    for parameter, expr in (*pairs, *zip(spec.kwonlyargs, spec.kw_defaults, strict=True)):
        if parameter.arg == name:
            return isinstance(expr, ast.Constant) and expr.value is value
    return False


def _flags(fn: ast.FunctionDef, call: ast.Call, q: Proposal, local: str) -> Guard:
    spec = fn.args
    keywords = {x.arg for x in (*spec.args, *spec.kwonlyargs)}
    if q.formal not in keywords:
        raise Refused("fallback not keyword-bindable")
    actual = {k.arg: k.value for k in call.keywords}
    if _name(actual.get(q.formal)) != local:
        raise Refused("different fallback")
    missing = []
    for name, value in q.when:
        expr = actual.get(name)
        if expr is not None:
            if (
                not isinstance(expr, ast.Constant)
                or expr.value is not value
                or name not in keywords
            ):
                raise Refused("unknown or inconsistent flag")
        elif _implicit(spec, name, value):
            missing.append((name, value))
        else:
            raise Refused("missing flag has no matching declared default")
    return tuple(missing)


def _unpack(source: str, client: str, t: Transfer, summary: Alternatives) -> Unpack:
    body = _statements(function(client, t.caller))
    local, literal = _assignment(body[0])
    _display(literal, t.query.width)
    lhs, rhs = _assignment(body[1])
    selected = [_name(k) for k in _display(lhs, t.query.width)]
    if len(set(selected)) != len(selected):
        raise Refused("repeated binding")
    call = _read_call(rhs, t.query)
    fn = function(source, t.query.body)
    implicit = _flags(fn, call, t.query, _name(local))
    return Unpack(t, _span(call), _span(literal), selected[t.index], implicit, summary)


def unpack(source: str, client: str, t: Transfer) -> Unpack | None:
    """All normal returns of this invocation supply an exact-width tuple."""
    if not legal(t):
        return None
    summary = verify(source, t.query)
    if summary is None:
        return None
    try:
        return _unpack(source, client, t, summary)
    except (Refused, RecursionError):
        return None


def _identity(node: ast.stmt, selected: str, sentinel: str) -> Span:
    if (
        not isinstance(node, ast.If)
        or node.orelse
        or len(node.body) != 1
        or not isinstance(node.body[0], ast.Raise)
    ):
        raise Refused("expected mandatory escape")
    cond = node.test
    if (
        not isinstance(cond, ast.Compare)
        or len(cond.ops) != 1
        or not isinstance(cond.ops[0], ast.Is)
    ):
        raise Refused("expected identity check")
    if _name(cond.left) != selected or _name(cond.comparators[0]) != sentinel:
        raise Refused("different operands")
    return _span(cond.comparators[0])


def _exclude(client: str, u: Unpack) -> Exclusion:
    t = u.transfer
    seq = _statements(function(client, t.caller))
    fields = _display(_assignment(seq[0])[1], t.query.width)
    symbol = fields[t.index]
    sentinel = _name(symbol)
    if any(_writer(x) == sentinel for stmt in seq for x in ast.walk(stmt)):
        raise Refused("sentinel rebound")
    comparison = _identity(seq[2], u.selected, sentinel)
    result = seq[3]
    if not isinstance(result, ast.Return) or _name(result.value) != u.selected:
        raise Refused("different result")
    return Exclusion(u, sentinel, _span(symbol), comparison, _span(seq[2]), _span(result))


def exclude(source: str, client: str, t: Transfer) -> Exclusion | None:
    u = unpack(source, client, t)
    if u is None:
        return None
    try:
        return _exclude(client, u)
    except (Refused, RecursionError):
        return None


def trace(source: str, client: str, t: Transfer) -> Path | None:
    """Any normal caller result must originate at one of these expressions."""
    e = exclude(source, client, t)
    if e is None:
        return None
    calls = origins(source, t.query, t.index)
    return Path(e, calls) if calls else None
