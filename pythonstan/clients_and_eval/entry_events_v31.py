"""Single-entry projections. Report function bodies and allocations as distinct event kinds."""

from dataclasses import dataclass

from pythonstan.tcb_core.gates.finite_extended_v31 import prove_extended


@dataclass(frozen=True, slots=True)
class Events:
    calls: frozenset[tuple[str, str]]
    allocations: tuple[tuple[str, str, int], ...]


def _split(pairs, proof):
    """Internal callback for a freshly checked certificate on this exact input."""
    if proof is None:
        return Events(frozenset(pairs), ())
    active, indexed = set(proof.scopes), set(proof.functions)
    constructed = {(caller, cls) for caller, cls, _ in proof.allocations}
    # An indexed body invoked by a descriptor or an initializer is still a function call.
    bodies = {(caller, callee) for caller, callee, _ in proof.calls}
    ordinary = {
        (a, b)
        for a, b in pairs
        if (a not in active or b not in indexed) and (a, b) not in constructed
    }
    return Events(frozenset(ordinary | bodies), proof.allocations)


def invocation_events(root, module, entry, pairs, *, fuel=4096):
    """Source-based query. Refusing specialization preserves the original graph."""
    proof, reason = prove_extended(root, module, entry, fuel=fuel)
    return _split(pairs, proof), reason
