"""Validate proposed symbols and retain open boundaries during seed injection."""

from __future__ import annotations

from pythonstan.tcb_core.errors import TCBInvariantViolationError
from pythonstan.tcb_core.lattice.intern_table import (
    AtomId,
    OpenBoundaryPort,
    OpenPortKind,
    PortId,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.protocols import SeedCandidateDTO, SymbolIndexView, VerifiedSeedReceipt


class SymbolIndexGate:
    """Admit a proposed seed only when the project symbol index resolves it."""

    def verify_and_prepare_seed(
        self,
        cand: SeedCandidateDTO,
        current_val: ProductLatticeVal,
        sym_index: SymbolIndexView,
        intern: SessionInternTable,
        norm: ConstantQuotientNormalizer,
    ) -> VerifiedSeedReceipt:
        """Return a seed receipt with the validated, still-open lattice value.

        Args:
            cand: Proposed symbol, target slot, and source site.
            current_val: Existing lattice value for the target.
            sym_index: Trusted symbol resolution for this project.
            intern: Analysis session's table for boundary port identifiers.
            norm: Analysis session's atom normalization.

        Returns:
            A rejection on closure or failed resolution, or the verified
            atom and a value with heuristic support.

        Invariants:
            Rejected candidates allocate no boundary ports.
        """
        # Bottom is a cold proposal slot. Once it contains a closed target
        # the proposer cannot invent a boundary, even for a different name.
        if current_val.v_exact and current_val.is_closed_exact():
            return VerifiedSeedReceipt(False, cand.target_slot, None, None)
        sym_atom = sym_index.resolve_qualname(cand.proposed_qualname)
        if sym_atom is None:
            return VerifiedSeedReceipt(False, cand.target_slot, None, None)
        fallback_port = intern.intern_port(
            OpenBoundaryPort(OpenPortKind.UNRESOLVED_CONFIG, cand.site_stmt_id)
        )
        injected = gate_inject_heuristic_seed(current_val, sym_atom, fallback_port, norm)
        return VerifiedSeedReceipt(True, cand.target_slot, sym_atom, injected)


def gate_inject_heuristic_seed(
    current: ProductLatticeVal,
    sym_atom: AtomId,
    fallback_port: PortId,
    norm: ConstantQuotientNormalizer,
) -> ProductLatticeVal:
    """Prepare a value with a validated seed and an unresolved boundary.

    Args:
        current: Existing value at the seed target.
        sym_atom: Verified atom from the trusted symbol index.
        fallback_port: Port to use when the current value has no open ports.
        norm: Quotient normalizer for the heuristic atom set.

    Returns:
        A populated closed target is unchanged. Otherwise the heuristic
        support is joined while preserving the original or fallback port.

    Raises:
        TCBInvariantViolationError: A newly seeded value has no open boundary.
    """
    if current.v_exact and current.is_closed_exact():
        return current
    ports = current.omega_open
    if ports.is_empty():
        ports = ports.add(fallback_port)
    result = ProductLatticeVal(
        current.v_exact, norm.normalize_atoms(current.v_heur.add(sym_atom)), ports
    )
    if result.omega_open.is_empty():
        raise TCBInvariantViolationError(
            "OMEGA_OPEN_DROPPED", str(sym_atom), "Heuristic seed must never close open port"
        )
    return result
