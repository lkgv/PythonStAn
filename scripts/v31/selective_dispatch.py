"""Build only useful native OpenSeed jobs. This module performs no network I/O."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256

from scripts.v31.native import canonical
from scripts.v31.provider import MODEL, canonical as encoded

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.untrusted_llm.investigate_v31 import Investigator
from pythonstan.untrusted_llm.native_links_v31 import LinkedSeed

POLICIES = ("static", "original", "shield", "singleton", "abstain")


def priority(ticket):
    """Keep the original schedule, even where the shield frees a position."""
    return (-int(len(ticket.choices) > 1), -min(50, ticket.weights[0]), ticket.ident)


def action(policy, protected, count):
    if policy not in POLICIES or type(protected) is not bool or type(count) is not int or count < 1:
        raise ValueError("Unknown policy or invalid candidate inventory")
    if policy == "original":
        return "ask"
    if protected:
        return "skip"
    if policy == "static" or (count == 1 and policy == "singleton"):
        return "choose"
    if count == 1 and policy == "abstain":
        return "skip"
    return "ask"


def job(uid, chooser, ticket):
    return dict(
        label=f"lens.{uid}.{ticket.ident}.canonical.1",
        messages=chooser.prompt(ticket, "canonical", True),
        thinking=False,
        max_tokens=160,
    )


def digest(request):
    return sha256((MODEL + encoded(request)).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Scheduled:
    uid: int
    chooser: Investigator
    tickets: tuple
    protected: frozenset

    def routing(self, policy):
        for ticket in self.tickets:
            barrier = ticket.site.location in self.protected
            n = len(ticket.choices)
            if not barrier and policy in ("singleton", "abstain"):
                n = len(self.chooser.allowed(ticket))
            yield ticket, barrier, action(policy, barrier, n)

    def requests(self, policy="shield"):
        return [
            job(self.uid, self.chooser, t) for t, _, mode in self.routing(policy) if mode == "ask"
        ]

    def decode(self, answers, policy="shield"):
        """Consume only matching provider receipts. Retain ordinary refusals."""
        lookup = {}
        for answer in answers:
            key = answer["request_sha256"]
            if key in lookup:
                raise ValueError("Duplicate response")
            lookup[key] = answer
        decisions = []
        for ticket, barrier, mode in self.routing(policy):
            if mode == "skip":
                continue
            target = ticket.choices[0]
            if mode == "ask":
                key = digest(job(self.uid, self.chooser, ticket))
                if key not in lookup:
                    raise ValueError("Missing matching response")
                response = lookup.pop(key)
                if response["status"] != "ok":
                    continue
                target, _ = self.chooser.choose(ticket, response["content"], True)
            if target:
                decisions.append((ticket.site, target, barrier))
        if lookup:
            raise ValueError("Unexpected responses")
        return decisions

    def adapter(self, answers, policy="shield", binding="coarse"):
        return LinkedSeed(self.chooser.lens, self.decode(answers, policy), binding=binding)


def prepare(uid, source, edges):
    graph = tuple(edges)
    chooser = Investigator(Lens(source, legacy_locations=True), graph)
    rows = sorted(chooser.collect(), key=priority)
    keys = {r.ident for r in rows}
    if len(keys) != len(rows):
        raise ValueError("Ambiguous ticket identifier")
    protected = frozenset((canonical(u), line) for u, _, line, tag in graph if tag == "Exact")
    return Scheduled(uid, chooser, tuple(rows[:80]), protected)
