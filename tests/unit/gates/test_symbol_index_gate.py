"""Verify that symbol proposals add heuristic evidence and preserve openness."""

from __future__ import annotations

from dataclasses import replace
from typing import cast

import pytest

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.errors import TCBInvariantViolationError
from pythonstan.tcb_core.gates.symbol_index_gate import SymbolIndexGate, gate_inject_heuristic_seed
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    PortId,
    SessionInternTable,
    SlotId,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.protocols import SeedCandidateDTO, SymbolIndexView, VerifiedSeedReceipt


class _Lookup:
    def __init__(self, expected: str, atom: AtomId) -> None:
        self._expected = expected
        self._atom = atom

    def resolve_qualname(self, qual_spec: str) -> AtomId | None:
        return self._atom if qual_spec == self._expected else None


def test_gate_resolves_symbols_and_uses_canonical_site_port() -> None:
    """A verified candidate uses the session port, and a ghost yields no value."""
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    atom = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "pkg.Sample"))
    lookup = cast(SymbolIndexView, _Lookup("pkg:Sample", atom))
    candidate = SeedCandidateDTO(SlotId(4), StmtId(10), "pkg:Sample", "config")
    gate = SymbolIndexGate()
    current = ProductLatticeVal.bottom()
    ghost = replace(candidate, proposed_qualname="pkg:Ghost")
    rejected = gate.verify_and_prepare_seed(ghost, current, lookup, intern, norm)
    assert rejected == VerifiedSeedReceipt(False, candidate.target_slot, None, None)

    first = gate.verify_and_prepare_seed(candidate, current, lookup, intern, norm)
    assert first == gate.verify_and_prepare_seed(candidate, current, lookup, intern, norm)
    assert first.accepted and first.verified_atom == atom
    assert first.target_slot == candidate.target_slot
    assert first.injected_val is not None
    assert first.injected_val.relies_on_heuristic()
    assert not first.injected_val.is_closed_exact()
    assert first.injected_val.v_exact.is_empty()
    assert first.injected_val.v_heur.contains(atom)
    assert tuple(first.injected_val.omega_open) == (0,)
    assert intern.get_port(PortId(0)) == OpenBoundaryPort(
        OpenPortKind.UNRESOLVED_CONFIG, candidate.site_stmt_id
    )


def test_gate_retains_original_supports_and_open_ports() -> None:
    """A second seed adds heuristic support without modifying exact facts or ports."""
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    exact = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "pkg.Exact"))
    existing_seed = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "pkg.Existing"))
    added_seed = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "pkg.Added"))
    open_port = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, StmtId(1)))
    fallback = intern.intern_port(OpenBoundaryPort(OpenPortKind.UNRESOLVED_CONFIG, StmtId(2)))
    current = ProductLatticeVal.from_exact_atom(exact).join(
        ProductLatticeVal.from_open_port(open_port), norm
    )
    prior = gate_inject_heuristic_seed(current, existing_seed, fallback, norm)
    result = gate_inject_heuristic_seed(prior, added_seed, fallback, norm)
    assert tuple(result.v_exact) == (exact,)
    assert tuple(result.v_heur) == (existing_seed, added_seed)
    assert tuple(result.omega_open) == (open_port,)
    assert gate_inject_heuristic_seed(result, added_seed, fallback, norm) == result


def test_gate_detects_broken_port_invariant(monkeypatch: pytest.MonkeyPatch) -> None:
    """A faulty port insertion causes an invariant error before receipt creation."""
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    current = ProductLatticeVal.bottom()
    atom = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "pkg.Sample"))
    monkeypatch.setattr(type(current.omega_open), "add", lambda self, value: self)
    with pytest.raises(TCBInvariantViolationError) as caught:
        gate_inject_heuristic_seed(current, atom, PortId(0), norm)
    assert caught.value.code == "OMEGA_OPEN_DROPPED"
