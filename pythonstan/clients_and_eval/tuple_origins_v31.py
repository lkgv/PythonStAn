"""Conditionally connect individual tuple expressions to unpack and index operations.

Each result carries the identity of the returning body and its Boolean premises.
The caller must establish dispatch, argument binding and a normal return. Name
agreement is only a prefilter. No solver fact or global assignment is emitted.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations

from pythonstan.tcb_core.gates.tuple_results_v31 import (
    Body,
    Certificate,
    Field,
    Guard,
    Refused,
    Span,
    derive,
)


@dataclass(frozen=True, slots=True, order=True)
class Position:
    index: int
    sources: tuple[Field, ...]


@dataclass(frozen=True, slots=True)
class Relation:
    premise: Certificate
    positions: tuple[Position, ...]
    excludes_non_null: tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class Selection:
    mode: str
    names: tuple[str, ...]
    indices: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Transfer:
    relation: Relation
    caller_source: str
    call: Span
    operation: Selection


def _incompatible(cert: Certificate, i: int, j: int) -> bool:
    """Rule out a simultaneous pair only if every row forces at least one None."""
    if any(not r.fields[i].always_none and not r.fields[j].always_none for r in cert.rows):
        return False
    return all(any(not r.fields[k].always_none for r in cert.rows) for k in (i, j))


def _relation(cert: Certificate) -> Relation:
    positions = tuple(
        Position(i, tuple(sorted({r.fields[i] for r in cert.rows}))) for i in range(cert.width)
    )
    exclusions = tuple(
        (i, j) for i, j in combinations(range(cert.width), 2) if _incompatible(cert, i, j)
    )
    return Relation(cert, positions, exclusions)


def origins(source: str, body: Body, when: Guard = ()) -> Relation | None:
    """Report conditional sources. Unproved coordinates stay unknown."""
    try:
        return _relation(derive(source, body, when))
    except Refused:
        return None


def _spelling(fn: ast.expr) -> str | None:
    if isinstance(fn, ast.Name):
        return fn.id
    return fn.attr if isinstance(fn, ast.Attribute) else None


def _unpack(node: ast.Assign, width: int) -> Selection | None:
    if len(node.targets) != 1 or not isinstance(node.targets[0], (ast.List, ast.Tuple)):
        return None
    left = node.targets[0].elts
    names = tuple(x.id for x in left if isinstance(x, ast.Name))
    if len(left) != len(set(names)) or len(names) != width:
        return None
    return Selection("unpack", names, tuple(range(width)))


def _index(operation: ast.Subscript, width: int) -> Selection | None:
    key = operation.slice
    sign = 1
    if isinstance(key, ast.UnaryOp) and isinstance(key.op, ast.USub):
        sign = -1
        key = key.operand
    if not isinstance(key, ast.Constant) or type(key.value) is not int:
        return None
    index = sign * key.value
    if not -width <= index < width:
        return None
    return Selection("index", (), (index % width,))


def _invocations(
    tree: ast.Module, name: str
) -> Iterator[tuple[ast.Call, ast.Assign | ast.Subscript]]:
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Assign, ast.Subscript)) or not isinstance(
            node.value, ast.Call
        ):
            continue
        if isinstance(node, ast.Subscript) and not isinstance(node.ctx, ast.Load):
            continue
        if _spelling(node.value.func) == name:
            yield node.value, node


def _literal_guards(call: ast.Call) -> Mapping[str, bool]:
    return {
        k.arg: k.value.value
        for k in call.keywords
        if k.arg is not None and isinstance(k.value, ast.Constant) and type(k.value.value) is bool
    }


def _matches(call: ast.Call, when: Guard) -> bool:
    if any(isinstance(v, ast.Starred) for v in call.args):
        return False
    names = [item.arg for item in call.keywords]
    if None in names or len(set(names)) != len(names):
        return False
    actual = _literal_guards(call)
    return all(actual.get(k) is value for k, value in when)


def _uses(tree: ast.Module, key: str, relation: Relation) -> Iterator[Transfer]:
    cert = relation.premise
    name = cert.body.name.rsplit(".", 1)[-1]
    for call, node in _invocations(tree, name):
        if not _matches(call, cert.when) or call.end_lineno is None or call.end_col_offset is None:
            continue
        picked = (
            _unpack(node, cert.width) if isinstance(node, ast.Assign) else _index(node, cert.width)
        )
        if picked:
            site = call.lineno, call.col_offset, call.end_lineno, call.end_col_offset
            yield Transfer(relation, key, site, picked)


def uses(producer: str, body: Body, consumer: str, when: Guard = ()) -> tuple[Transfer, ...]:
    """Return guarded operations, never a guarantee of dynamic target or local value.

    Positions describe what a successful simple unpack or index reads before
    any later assignment. Conditional cases require explicit Boolean keywords.
    No inference from mutable defaults or from the spelling of a method alone.
    """
    relation = origins(producer, body, when)
    if relation is None:
        return ()
    try:
        tree = ast.parse(consumer)
        key = sha256(consumer.encode("utf-8")).hexdigest()
        return tuple(_uses(tree, key, relation))
    except (SyntaxError, ValueError, RecursionError):
        return ()
