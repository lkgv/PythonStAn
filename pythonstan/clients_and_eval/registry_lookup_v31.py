"""Conditional lookup at one verified dictionary return, before a caller can mutate it."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TypeGuard

from pythonstan.clients_and_eval.normal_contracts_v31 import Body, identity
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.registry_v31 import (
    MAX_FIELDS,
    MAX_PATHS,
    Case,
    Certificate,
    Entry,
    OutsideFragment,
    Span,
    derive,
)

Decoded = tuple[tuple[str, ...], tuple[tuple[str, str], ...]]


class Verdict(StrEnum):
    OPEN = "unknown"
    PRESENT = "present"
    MISSING = "absent"
    BOTH = "varies by branch"


@dataclass(frozen=True, slots=True)
class Lookup:
    body: Body
    path: tuple[str, ...] | None
    key: str


@dataclass(frozen=True, slots=True)
class Conclusion:
    verdict: Verdict
    sources: tuple[Entry, ...] = ()
    premise: Lookup | None = None


def label(site: Span) -> str:
    line, col, end, last = site
    return f"{line}.{col}.{end}.{last}"


def path_of(case: Case) -> tuple[str, ...]:
    return tuple(label(span) + ("+" if side else "-") for span, side in case.path)


def encode(case: Case) -> dict[str, object]:
    return dict(when=list(path_of(case)), fields=[[e.key, label(e.site)] for e in case.entries])


def texts(values: object, bound: int) -> TypeGuard[list[str]]:
    return (
        type(values) is list
        and len(values) <= bound
        and all(type(x) is str and len(x) <= 192 for x in values)
    )


def decode(raw: object) -> Decoded | None:
    if type(raw) is not dict or len(raw) != 2 or any(type(k) is not str for k in raw):
        return None
    when = raw.get("when")
    rows = raw.get("fields")
    if not texts(when, MAX_PATHS) or type(rows) is not list or len(rows) > MAX_FIELDS:
        return None
    if not all(texts(row, 2) and len(row) == 2 for row in rows):
        return None
    return tuple(when), tuple(sorted((k, v) for k, v in rows))


def checked(cert: Certificate, hints: object) -> tuple[Case, ...]:
    if type(hints) is not list or len(hints) > MAX_PATHS:
        return ()
    candidates = []
    for hint in hints:
        parsed = decode(hint)
        if parsed is None:
            return ()
        candidates.append(parsed)
    if len({x[0] for x in candidates}) != len(candidates):
        return ()
    return tuple(c for c in cert.cases if decode(encode(c)) in candidates)


def _valid_body(index: Lens, body: Body) -> bool:
    if type(body) is not Body:
        return False
    if type(body.snapshot) is not str or type(body.definition_line) is not int:
        return False
    if type(body.scope) is not str or body.scope not in index.defs:
        return False
    return identity(index, body.scope) == body


def _premise(index: Lens, query: Lookup) -> bool:
    if type(query) is not Lookup or not _valid_body(index, query.body):
        return False
    if type(query.key) is not str or len(query.key) > 192:
        return False
    if query.path is None:
        return True
    return (
        type(query.path) is tuple
        and len(query.path) <= MAX_PATHS
        and texts(list(query.path), MAX_PATHS)
    )


def answer(
    index: Lens,
    query: Lookup,
    hints: object,
    *,
    closed_dispatch: bool = False,
    fresh_normal_return: bool = False,
) -> Conclusion:
    """Re-derive all feasible cases. The caller owns the two explicit premises.

    A path premise names an entire observed branch sequence. The default query
    includes every path. Unknown dispatch and possible mutation keep the query open.
    """
    unknown = Conclusion(Verdict.OPEN)
    if closed_dispatch is not True or fresh_normal_return is not True or not _premise(index, query):
        return unknown
    try:
        cert = derive(index, query.body.scope)
    except OutsideFragment:
        return unknown
    return _resolve(cert, query, hints)


def _resolve(cert: Certificate, query: Lookup, hints: object) -> Conclusion:
    unknown = Conclusion(Verdict.OPEN)
    paths = [c for c in cert.cases if query.path is None or query.path == path_of(c)]
    admitted = checked(cert, hints)
    if not paths or any(c not in admitted for c in paths):
        return unknown
    values = [e for c in paths for e in c.entries if e.key == query.key]
    if not values:
        return Conclusion(Verdict.MISSING, (), query)
    verdict = Verdict.PRESENT if len(values) == len(paths) else Verdict.BOTH
    return Conclusion(verdict, tuple(sorted(set(values))), query)
