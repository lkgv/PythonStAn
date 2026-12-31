"""Opt-in property access evidence for a closed, no-argument invocation."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from pythonstan.clients_and_eval.entry_events_v31 import Events, _split
from pythonstan.tcb_core.gates.finite_properties_v31 import Access, prove_descriptors


@dataclass(frozen=True, slots=True)
class DescriptorEvents:
    events: Events
    accesses: tuple[Access, ...]
    refusal: str | None


def descriptor_events(
    root: str | Path, module: str, entry: str, pairs: Iterable[tuple[str, str]], *, fuel: int = 4096
) -> DescriptorEvents:
    """A caller supplies source and its prior edges. Only a fresh proof may specialize them.

    Access records retain the definition line because a getter and a setter
    normally share the same qualified name. The result is entry-specific.
    It has no role in certifying project-wide negative reachability.
    """
    proof, reason = prove_descriptors(root, module, entry, fuel=fuel)
    if proof is None:
        return DescriptorEvents(_split(pairs, None), (), reason)
    return DescriptorEvents(_split(pairs, proof.invocation), proof.accesses, None)
