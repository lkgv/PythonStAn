"""Reconstruct requested fallback guards from the current two bodies.

These checks produce conditional source facts only. A successful identity
comparison still needs the actual callee, a stable sentinel and value origins.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
from itertools import combinations

from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates.fallback_v31 import Proposal
from pythonstan.tcb_core.gates.proof_index_v31 import Unit
from pythonstan.tcb_core.gates.recent_object_v31 import Refused as TooLarge, statements
from pythonstan.tcb_core.gates.sentinel_v31 import (
    Transfer, _assignment, _display, _identity, _name, trace,
)
from pythonstan.tcb_core.gates.tuple_results_v31 import Refused, definitions, formals
from pythonstan.tcb_core.options import ContractKind, ContractQuery


@dataclass(frozen=True, slots=True)
class GuardedCall:
    service: Unit
    wrapper: Unit
    query: ContractQuery
    node: ast.Call
    omitted: tuple[tuple[str, bool], ...]


def _check(condition):
    if not condition:
        raise Refused("no unique guard")


def _body(fn):
    # Reparse just the selected definition for the existing conditional prover.
    # Its coordinates never identify native instructions.
    text = ast.unparse(fn)
    [(body, _)] = definitions("local", text)
    return text, body


def _bindings(server, call):
    spec = server.args
    keys = [x.arg for x in (*spec.posonlyargs, *spec.args)]
    actual = dict(zip(reversed(keys), reversed(spec.defaults), strict=False))
    actual.update({x.arg: y for x, y in zip(spec.kwonlyargs, spec.kw_defaults, strict=True)})
    actual.update({k.arg: k.value for k in call.keywords})
    choices = [(k, v.value) for k, v in actual.items() if k and
               isinstance(v, ast.Constant) and type(v.value) is bool]
    _check(len(choices) <= 6)
    for n in range(3):
        yield from combinations(sorted(choices), n)


def _tuple(server, client, call, formal, position, sentinel, width):
    text, body = _body(server)
    source, use = _body(client)
    for when in _bindings(server, call):
        query = Proposal(body, when, formal, width)
        path = trace(text, source, Transfer(use, query, position))
        if path and path.excluded.sentinel == sentinel:
            return path.excluded.unpack.omitted
    raise Refused("unproved tuple origin")


def inspect(server, client, formal, index, sentinel):
    """Return a guarded call and any assumed flags. No authority to modify a slot."""
    _check(isinstance(server, ast.FunctionDef) and isinstance(client, ast.FunctionDef))
    _check(formal in formals(server) and sentinel.isidentifier())
    block = statements(client)
    _check(len(block) == (3 if index == -1 else 4))
    left, call = _assignment(block[-3])
    _check(isinstance(call, ast.Call))
    short = call.func.attr if isinstance(call.func, ast.Attribute) else _name(call.func)
    _check(short == server.name)
    args = [x.value for x in call.keywords if x.arg == formal]
    _check(len(args) == 1)
    if index == -1:
        selected = _name(left)
        _check(selected != sentinel and _name(args[0]) == sentinel)
        _identity(block[-2], selected, sentinel)
        _check(isinstance(block[-1], ast.Return) and _name(block[-1].value) == selected)
        return call, ()
    _check(isinstance(left, ast.Tuple) and 0 <= index < len(left.elts) <= 16)
    width = len(left.elts)
    _display(left, width)
    return call, _tuple(server, client, call, formal, index, sentinel, width)


def _resolve(ctx, u, q):
    _check(len(q.members) == 3)
    related, number, sentinel = q.members
    _check(number in {str(i) for i in range(-1, 16)})
    options = [ctx.signed(s) for s in {related, "src." + related}]
    found = [item for item in options if item]
    _check(len(found) == 1)
    wrapper = found[0]
    call, flags = inspect(ck.source(ctx, u), ck.source(ctx, wrapper),
                          q.subject, int(number), sentinel)
    return GuardedCall(u, wrapper, q, call, flags)


def prepare(ctx):
    rows = []
    for u, q in ck.requested(ctx, ContractKind.SENTINEL):
        ctx.count("sentinel_checked")
        try:
            row = _resolve(ctx, u, q)
        except (Refused, TooLarge, ValueError, RecursionError, SyntaxError):
            ctx.count("sentinel_refused")
            continue
        rows.append(row)
        ctx.count("sentinel_omitted" if row.omitted else "sentinel_guard")
    return tuple(rows)
