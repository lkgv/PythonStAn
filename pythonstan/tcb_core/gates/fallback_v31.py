"""A normal return comes from a designated argument or a fixed-width tuple.

This is a statement about executing a specific body under specific Boolean
bindings. It neither guesses the callee nor assumes the type of an omitted
argument. No inference here is valid with arbitrary frame or bytecode editing.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

from pythonstan.tcb_core.gates.tuple_results_v31 import (
    Body,
    Guard,
    Refused,
    Row,
    Span,
    _carriers,
    _exit,
    _parameters,
    _prefix,
    _span,
    _terminal,
    _writer,
    definitions,
    formals,
)


@dataclass(frozen=True, slots=True)
class Proposal:
    body: Body
    when: Guard
    formal: str
    width: int


@dataclass(frozen=True, slots=True)
class Alternatives:
    query: Proposal
    passthrough: tuple[Span, ...]
    displays: tuple[Row, ...]


def well_formed(body: Body) -> bool:
    return (
        type(body) is Body
        and type(body.module) is str
        and type(body.name) is str
        and type(body.source) is str
        and type(body.line) is int
        and body.line > 0
    )


def valid(q: Proposal) -> bool:
    if type(q) is not Proposal or not well_formed(q.body):
        return False
    if type(q.formal) is not str or type(q.width) is not int or not 1 <= q.width <= 32:
        return False
    return _guard_valid(q)


def _guard_valid(q: Proposal) -> bool:
    if type(q.when) is not tuple or len(q.when) > 2:
        return False
    for item in q.when:
        if (
            type(item) is not tuple
            or len(item) != 2
            or type(item[0]) is not str
            or type(item[1]) is not bool
        ):
            return False
    return True


def function(text: str, body: Body) -> ast.FunctionDef:
    if type(text) is not str or not well_formed(body):
        raise Refused("invalid source or identity")
    try:
        found = [f for b, f in definitions(body.module, text) if b == body]
    except (SyntaxError, ValueError, RecursionError, UnicodeError) as exc:
        raise Refused("invalid source") from exc
    if len(found) != 1:
        raise Refused("missing or stale body")
    return found[0]


def _through(stmt: ast.Return, formal: str) -> bool:
    return isinstance(stmt.value, ast.Name) and stmt.value.id == formal


def _verify(fn: ast.FunctionDef, q: Proposal) -> Alternatives:
    flags = _parameters(fn, q.when)
    if q.formal not in formals(fn) or q.formal in flags:
        raise Refused("expected a separate input formal")
    if not _terminal(fn.body, flags):
        raise Refused("possible fallthrough")
    active = list(_prefix(fn, flags))
    if any(_writer(x) == q.formal for x in active):
        raise Refused("input may be rebound")
    return _classify(fn, q, flags, active)


def _classify(
    fn: ast.FunctionDef, q: Proposal, flags: dict[str, bool], active: list[ast.AST]
) -> Alternatives:
    exits = [n for n in active if isinstance(n, ast.Return)]
    if not 2 <= len(exits) <= 64:
        raise Refused("need multiple normal exits")
    names = _carriers(fn, flags, active)
    forwarded = tuple(sorted(_span(n) for n in exits if _through(n, q.formal)))
    displays = tuple(sorted(_exit(n, names) for n in exits if not _through(n, q.formal)))
    if not forwarded or not displays or any(len(d.fields) != q.width for d in displays):
        raise Refused("need passthrough and one uniform display width")
    return Alternatives(q, forwarded, displays)


def verify(text: str, q: Proposal) -> Alternatives | None:
    """Check every live exit, including nested handlers and suppressed effects."""
    if not valid(q):
        return None
    try:
        return _verify(function(text, q.body), q)
    except (Refused, RecursionError):
        return None


def _local_origin(fn: ast.FunctionDef, nodes: list[ast.AST], field: Span) -> Span:
    loads = [x for x in nodes if isinstance(x, ast.Name) and _span(x) == field]
    if len(loads) != 1:
        raise Refused("not a name")
    name = loads[0].id
    args = fn.args
    if name in formals(fn) or args.vararg or args.kwarg:
        raise Refused("possibly the original argument")
    if sum(_writer(n) == name for n in nodes) != 1:
        raise Refused("need exactly one local binding")
    return _binding(nodes, name)


def _binding(nodes: list[ast.AST], name: str) -> Span:
    for stmt in nodes:
        if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
            continue
        lhs = stmt.targets[0]
        if isinstance(lhs, ast.Name) and lhs.id == name and isinstance(stmt.value, ast.Call):
            return _span(stmt.value)
    raise Refused("binding not supplied by a call")


def origins(text: str, q: Proposal, position: int) -> tuple[Span, ...] | None:
    """If a display produced the value, which calls can supply this field?

    A successfully loaded local must have a binding. A unique writer therefore
    suffices, even inside a loop. Nothing here proves the identity of that call.
    """
    summary = verify(text, q)
    if summary is None or type(position) is not int or not 0 <= position < q.width:
        return None
    try:
        fn = function(text, q.body)
        nodes = list(_prefix(fn, dict(q.when)))
        return tuple(
            sorted(
                {_local_origin(fn, nodes, r.fields[position].expression) for r in summary.displays}
            )
        )
    except (Refused, RecursionError):
        return None
