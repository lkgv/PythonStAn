"""Prefer a distinct caller and target before repeating a fallback choice."""

from __future__ import annotations

from unittest.mock import patch

from scripts.v31.native_report import fingerprint

from pythonstan.untrusted_llm import routed_seed as router
from pythonstan.untrusted_llm.clue_sanitizer import validate_qualname_format


def rank(proposals, limit):
    """Return original indices. Keep both groups stable and never invent a proposal."""
    if type(limit) is not int or limit < 0:
        raise ValueError("Expected a non-negative admission count")
    first = {}
    again = []
    for index, pair in enumerate(proposals):
        if pair in first:
            again.append(index)
        else:
            first[pair] = index
    take = set((list(first.values()) + again)[:limit])
    return [i for i in range(len(proposals)) if i in take] + [
        i for i in range(len(proposals)) if i not in take
    ]


def read(stream, window):
    pool = []
    ordered = []
    for entry in stream:
        current = entry.menu[0] if entry.evidence_count and entry.menu else None
        pool.append(entry)
        if current and validate_qualname_format(current):
            ordered.append((len(pool) - 1, (entry.scope, current)))
        if len(ordered) == window:
            break
    return pool, ordered


def rearrange(stream, limit, window, observations):
    if not 0 <= limit <= window or window < 1:
        raise ValueError("Expected a positive window covering the remaining quota")
    pool, ordered = read(stream, window)
    pairs = [pair for _, pair in ordered]
    priority = rank(pairs, limit)
    positions = [i for i, _ in ordered]
    assert sorted(priority) == list(range(len(ordered)))
    prefix = pairs[:limit]
    chosen = [pairs[i] for i in priority[:limit]]
    observations.update(
        cap=limit,
        scanned=len(pool),
        window=window,
        qualified=len(ordered),
        original_unique=len(set(prefix)),
        preferred_unique=len(set(chosen)),
        substitutions=len(set(priority[:limit]) - set(range(min(limit, len(ordered))))),
        before=fingerprint(pairs),
        after=fingerprint([pairs[i] for i in priority]),
    )
    replacement = {k: pool[positions[j]] for k, j in zip(positions, priority, strict=True)}
    for pos, item in enumerate(pool):
        yield replacement.get(pos, item)
    yield from stream


class Adjust:
    def __init__(self, limit):
        self.window = limit
        self.log = {}

    def adapt(self, original):
        def verify(injector, ports, symbols, intern, norm):
            if injector.choices is not None or self.log:
                raise ValueError("Expected one ordinary top-choice fallback stream")
            rows = router.route_rows

            def changed(index, items, clues):
                stream = iter(rows(index, items, clues))
                return rearrange(stream, injector.limit, self.window, self.log)

            with patch.object(router, "route_rows", changed):
                return original(injector, ports, symbols, intern, norm)

        return verify
