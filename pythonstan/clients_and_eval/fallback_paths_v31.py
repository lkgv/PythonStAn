"""Descending joint check for finite, guarded cross-function return claims.

The dependency graph is deliberately acyclic. Each surviving conclusion is
also rederived directly from both bodies. The extra requirement of a complete
submitted chain prevents a consumer from silently inventing missing premises.
The answers are conditional, carry the call coordinates, bindings and sentinel,
and do not edit the native graph or publish parameter facts.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from pythonstan.tcb_core.gates.fallback_v31 import Alternatives, Proposal, valid, verify
from pythonstan.tcb_core.gates.sentinel_v31 import (
    Exclusion,
    Path,
    Transfer,
    Unpack,
    exclude,
    legal,
    trace,
    unpack,
)


class Step(Enum):
    RETURN = "returns"
    UNPACK = "unpack"
    EXCLUDE = "exclude"
    ORIGIN = "origin"


@dataclass(frozen=True, slots=True)
class Claim:
    step: Step
    shape: Proposal
    transfer: Transfer | None = None


Evidence = Alternatives | Unpack | Exclusion | Path


@dataclass(frozen=True, slots=True)
class Proof:
    survivors: tuple[tuple[Claim, Evidence], ...]
    eliminated: tuple[tuple[int, Claim, str], ...]
    rounds: int


def chain(t: Transfer) -> tuple[Claim, ...]:
    return (
        Claim(Step.RETURN, t.query),
        Claim(Step.UNPACK, t.query, t),
        Claim(Step.EXCLUDE, t.query, t),
        Claim(Step.ORIGIN, t.query, t),
    )


def _valid(claim: Claim) -> bool:
    if type(claim) is not Claim or type(claim.step) is not Step or not valid(claim.shape):
        return False
    if claim.step is Step.RETURN:
        return claim.transfer is None
    t = claim.transfer
    return t is not None and legal(t) and t.query == claim.shape


def _parent(claim: Claim) -> Claim | None:
    if claim.step is Step.RETURN:
        return None
    if claim.step is Step.UNPACK:
        return Claim(Step.RETURN, claim.shape)
    if claim.step is Step.EXCLUDE:
        return Claim(Step.UNPACK, claim.shape, claim.transfer)
    return Claim(Step.EXCLUDE, claim.shape, claim.transfer)


def _inspect(source: str, client: str, c: Claim) -> Evidence | None:
    if c.step is Step.RETURN:
        return verify(source, c.shape)
    if c.transfer is None:
        return None
    if c.step is Step.UNPACK:
        return unpack(source, client, c.transfer)
    if c.step is Step.EXCLUDE:
        return exclude(source, client, c.transfer)
    return trace(source, client, c.transfer)


def _reason(c: Claim, current: dict[Claim, Evidence | None]) -> str | None:
    parent = _parent(c)
    if parent is not None and parent not in current:
        return "missing dependency"
    if current[c] is None:
        return "body or premise refused"
    return None


def joint(source: str, client: str, claims: tuple[Claim, ...]) -> Proof | None:
    if type(claims) is not tuple or len(claims) > 128 or not all(map(_valid, claims)):
        return None
    unique = tuple(dict.fromkeys(claims))
    current = {c: _inspect(source, client, c) for c in unique}
    rejected = []
    rounds = 0
    while current:
        rounds += 1
        removed = [(c, reason) for c in current if (reason := _reason(c, current)) is not None]
        if not removed:
            break
        for c, why in removed:
            rejected.append((rounds, c, why))
            del current[c]
    survivors = tuple((c, v) for c, v in current.items() if v is not None)
    return Proof(survivors, tuple(rejected), rounds)
