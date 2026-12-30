"""Conditional dictionary path queries at the instant an indexed body returns.

Dispatch alternatives are premises, never a prediction. Returned conclusions
include all premises they used. No native type, graph or store is updated.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from enum import Enum

from pythonstan.clients_and_eval.normal_contracts_v31 import Body, identity
from pythonstan.tcb_core.gates.claims_v31 import keys_of
from pythonstan.tcb_core.gates.houdini_v31 import joint


class Answer(str, Enum):
    PRESENT = "present"
    MISSING = "missing"
    OPEN = "open"


@dataclass(frozen=True, slots=True, order=True)
class Site:
    """One value expression in the literal returned by the caller."""

    caller: Body
    key: str
    span: tuple[int, int, int, int]


@dataclass(frozen=True, slots=True)
class Dispatch:
    """Premise for a specific direct invocation. Unknown overrides stay open."""

    site: Site
    direct: tuple[Body, ...]
    open: bool = True


@dataclass(frozen=True, slots=True)
class Consequence:
    root: Body
    path: tuple[str, ...]
    answer: Answer
    depth: int
    required: tuple[Dispatch, ...]


@dataclass(frozen=True, slots=True)
class Shape:
    body: Body
    keys: tuple[str, ...]
    sites: tuple[Site, ...]


def _shape(index, claim):
    body = identity(index, claim.scope)
    expr = index.defs[claim.scope].node.body[-1].value
    if not isinstance(expr, ast.Dict) or keys_of(expr) != claim.fact[1:]:
        return None
    sites = []
    for key, value in zip(expr.keys, expr.values, strict=True):
        if isinstance(value, ast.Call) and value.end_lineno and value.end_col_offset is not None:
            span = value.lineno, value.col_offset, value.end_lineno, value.end_col_offset
            sites.append(Site(body, key.value, span))
    return Shape(body, claim.fact[1:], tuple(sorted(sites)))


def _valid_body(body):
    return (
        type(body) is Body
        and type(body.snapshot) is str
        and type(body.scope) is str
        and type(body.definition_line) is int
    )


def _valid(premise):
    if type(premise) is not Dispatch or type(premise.site) is not Site:
        return False
    return _valid_site(premise.site) and _valid_choices(premise)


def _valid_site(site):
    if not _valid_body(site.caller) or type(site.key) is not str:
        return False
    if (
        type(site.span) is not tuple
        or len(site.span) != 4
        or any(type(n) is not int for n in site.span)
    ):
        return False
    return True


def _valid_choices(premise):
    return (
        premise.open is False
        and type(premise.direct) is tuple
        and 0 < len(premise.direct) <= 16
        and all(_valid_body(b) for b in premise.direct)
    )


def _child(shapes, bodies, key, given, used):
    children = set()
    for body in sorted(bodies):
        site = next((s for s in shapes[body].sites if s.key == key), None)
        choice = given.get(site)
        if choice is None or any(b not in shapes for b in choice.direct):
            return frozenset()
        children.update(choice.direct)
        used.append(choice)
    return frozenset(children)


def _valid_path(path):
    return type(path) is tuple and 1 <= len(path) <= 3 and all(type(k) is str for k in path)


def _check(shapes, root, path, premises):
    if not _valid_body(root) or root not in shapes:
        return Answer.OPEN, 0, ()
    if not _valid_path(path):
        return Answer.OPEN, 0, ()
    if type(premises) is not tuple or len(premises) > 32 or not all(_valid(p) for p in premises):
        return Answer.OPEN, 0, ()
    given = {p.site: p for p in premises}
    if len(given) != len(premises):
        return Answer.OPEN, 0, ()
    return _project(shapes, root, path, given)


def _project(shapes, root, path, given):
    active = frozenset((root,))
    used = []
    for level, key in enumerate(path, start=1):
        verdicts = {key in shapes[b].keys for b in active}
        if len(verdicts) != 1:
            return Answer.OPEN, level - 1, ()
        if False in verdicts:
            return Answer.MISSING, level, tuple(used)
        if level == len(path):
            return Answer.PRESENT, level, tuple(used)
        active = _child(shapes, active, key, given, used)
        if not active:
            return Answer.OPEN, level, ()
    raise ValueError("Empty projection")


@dataclass(frozen=True, slots=True)
class Queries:
    shapes: tuple[Shape, ...]

    def under(self, root, path, premises=()):
        """Presence or first missing key under all listed direct-body alternatives.

        Use the same premise on every visit to a site. No inference is made
        that a method name or a label at that site establishes this premise.
        An OPEN answer conveys no certificate, including for a partial path.
        """
        shapes = {s.body: s for s in self.shapes}
        value, depth, required = _check(shapes, root, path, premises)
        return Consequence(root, path, value, depth, required)


def verify(index, proposals):
    """Redo the simultaneous proof. A stored key list cannot stand in for the AST."""
    proof = joint(index, proposals)
    shapes = []
    for c in proof.survivors:
        if c.is_return and c.fact[0] == "keys":
            shape = _shape(index, c)
            if shape is not None:
                shapes.append(shape)
    return Queries(tuple(shapes))
