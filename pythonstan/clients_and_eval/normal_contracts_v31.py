"""Checked normal-exit and dictionary-key queries scoped to exact body identities.

A guard denotes the immutable, indexed body itself. A matching name on a heuristic edge
does not establish this identity. This module never rewrites native slots or call edges.
"""

from __future__ import annotations

from dataclasses import dataclass

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.houdini_v31 import joint


@dataclass(frozen=True, order=True, slots=True)
class Body:
    snapshot: str
    scope: str
    definition_line: int


@dataclass(frozen=True, order=True, slots=True)
class Lookup:
    caller: Body
    return_line: int
    literal: str
    direct_body: Body


@dataclass(frozen=True, slots=True)
class Results:
    shapes: tuple[tuple[Body, str], ...]
    aliases: tuple[tuple[Body, str], ...]
    lookups: tuple[Lookup, ...]

    def outer_type(self, body):
        """The lexical body's normal-result kind. Other effects remain open."""
        return dict(self.shapes).get(body)

    def entry_identity(self, body):
        return dict(self.aliases).get(body)

    def missing_key_possible(
        self, caller, return_line, literal, direct_bodies, *, dispatch_open=True
    ):
        """Require all possible direct body returns to be covered. Unknown and empty stay open."""
        if dispatch_open is not False or not direct_bodies:
            return True
        targets = frozenset(direct_bodies)
        return not targets or any(
            Lookup(caller, return_line, literal, target) not in self.lookups for target in targets
        )


def identity(index: Lens, q: str) -> Body:
    return Body(index.digest, q, index.defs[q].node.lineno)


def evaluate(index, proposals):
    """Recheck proposed facts from syntax. A serialized proof is never itself authority."""
    shapes, aliases, lookups = [], [], []
    proof = joint(index, proposals)
    for c in proof.survivors:
        if c.is_head:
            continue
        body = identity(index, c.scope)
        kind, value, *_ = c.fact
        if kind == "outer":
            shapes.append((body, "builtins." + value))
        if kind == "arg":
            aliases.append((body, value))
        if kind == "lookup":
            line = index.defs[c.scope].node.body[-1].lineno
            lookups.append(Lookup(body, line, c.fact[2], identity(index, value)))
    return proof, Results(tuple(shapes), tuple(aliases), tuple(lookups))
