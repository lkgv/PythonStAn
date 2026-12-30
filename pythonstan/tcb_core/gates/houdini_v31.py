"""Descending, simultaneous Houdini over function-local bindings and fresh normal results.

Only the masked body is checked. No object code, descriptor, provider or observation runs here.
The call-edge guard on lookup clauses is part of their meaning and must survive consumption.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core.gates.claims_v31 import (
    Claim,
    allowed_fact,
    args_of,
    direct_facts,
    eligible,
    guarded_by,
    legal_position,
    use,
)


@dataclass(frozen=True, slots=True)
class Proof:
    snapshot: str
    survivors: tuple[Claim, ...]
    dropped: tuple[tuple[int, Claim, str], ...]
    rounds: int


def _valid(c):
    return (
        type(c) is Claim
        and type(c.scope) is str
        and type(c.subject) is str
        and type(c.line) is int
        and c.line >= 0
        and allowed_fact(c.fact)
        and legal_position(c.line, c.subject, c.fact[0])
    )


def _names(target):
    return {
        n.id for n in ast.walk(target) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
    }


def _forget(env, target):
    for n in _names(target):
        env.pop(n, None)


def _read(expr, env):
    if isinstance(expr, ast.Name):
        return env.get(expr.id, frozenset())
    return direct_facts(expr)


def _bind(target, value, before, after):
    # A key set is only certified at creation on the final return, never carried in the store.
    if isinstance(target, ast.Name):
        after[target.id] = frozenset(f for f in _read(value, before) if f[0] != "keys")
    elif _aligned(target, value):
        for t, v in zip(target.elts, value.elts, strict=True):
            _bind(t, v, before, after)
    else:
        _forget(after, target)


def _aligned(t, v):
    seq = (ast.List, ast.Tuple)
    return (
        isinstance(t, seq)
        and isinstance(v, seq)
        and len(t.elts) == len(v.elts)
        and all(not isinstance(item, ast.Starred) for item in (*t.elts, *v.elts))
    )


def _common(left, right):
    if left is None:
        return right
    if right is None:
        return left
    return {x: left[x] & right[x] for x in left.keys() & right.keys()}


def _iterate(node, env, heads, failed):
    head = dict(env)
    _forget(head, node)
    clauses = heads.get(node.lineno, ())
    for c in clauses:
        if c.fact not in env.get(c.subject, ()):
            failed[c] = "initiation"
        head[c.subject] = head.get(c.subject, frozenset()) | {c.fact}
    entry = dict(head)
    if isinstance(node, ast.For):
        _forget(entry, node.target)
    step = _flow(node.body, entry, heads, failed)
    for c in clauses:
        if step is None or c.fact not in step.get(c.subject, ()):
            if failed.get(c) == "unvisited":
                failed[c] = "consecution"
        elif failed.get(c) == "unvisited":
            del failed[c]
    return _flow(node.orelse, head, heads, failed)


def _assignment(node, env):
    """Only the first target can unpack a literal before the RHS has escaped."""
    before = dict(env)
    for pos, target in enumerate(node.targets):
        if pos and not isinstance(target, ast.Name):
            # Earlier targets may publish the object or call a descriptor that
            # mutates its contents. This includes lists nested in a tuple.
            _forget(env, target)
        else:
            _bind(target, node.value, before, env)


def _flow(body, initial, heads, failed):
    env = dict(initial)
    for n in body:
        if isinstance(n, ast.Assign):
            _assignment(n, env)
        elif isinstance(n, ast.AugAssign):
            _forget(env, n.target)
        elif isinstance(n, ast.If):
            env = _common(_flow(n.body, env, heads, failed), _flow(n.orelse, env, heads, failed))
        elif isinstance(n, (ast.For, ast.While)):
            env = _iterate(n, env, heads, failed)
        elif isinstance(n, ast.Raise):
            return None
        elif not isinstance(n, (ast.Pass, ast.Expr, ast.Assert)):
            raise ValueError("outside the local transfer")
        if env is None:
            return None
    return env


def _assess(fn, local, assumed):
    n = fn.node
    heads = defaultdict(set)
    failed = {}
    for c in local:
        if c.is_head:
            heads[c.line].add(c)
            failed[c] = "unvisited"
    entry = {x: frozenset({("arg", x)}) for x in args_of(n)}
    env = _flow(n.body[:-1], entry, heads, failed)
    for c in local:
        if c.is_head:
            continue
        if env is None:
            failed[c] = "no checked return"
        elif c.is_use:
            if use(fn) != c.fact or not guarded_by(c.fact, assumed):
                failed[c] = "dispatch guard or key contract missing"
        elif c.fact not in _read(n.body[-1].value, env):
            failed[c] = "not entailed on normal return"
    return failed


def _check(index, current):
    groups = defaultdict(set)
    for c in current:
        groups[c.scope].add(c)
    failed = {}
    for scope, local in groups.items():
        fn = eligible(index, scope)
        if fn is None:
            failed.update(dict.fromkeys(local, "unsupported body"))
            continue
        try:
            failed.update(_assess(fn, local, current))
        except (RecursionError, ValueError):
            failed.update(dict.fromkeys(local, "transfer refused"))
    return failed


def joint(index, claims):
    """Malformed objects are never assumed. Check all remaining candidates each round."""
    current = {c for c in claims if _valid(c)}
    dropped = []
    for step in range(1, len(current) + 2):
        failed = _check(index, current)
        if not failed:
            return Proof(index.digest, tuple(sorted(current)), tuple(dropped), step)
        dropped.extend((step, c, failed[c]) for c in sorted(failed))
        current.difference_update(failed)
    raise RuntimeError("non-descending retention operator")
