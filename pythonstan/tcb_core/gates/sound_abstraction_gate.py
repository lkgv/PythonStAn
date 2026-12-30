"""Validate partition choices and conservatively merge their allocation counts."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Final

from pythonstan.tcb_core.lattice.intern_table import AtomId
from pythonstan.tcb_core.lattice.product_lattice import ConstantQuotientNormalizer
from pythonstan.tcb_core.local_refine.local_state import (
    AllocCount,
    LocalExecState,
    join_local_states,
)
from pythonstan.tcb_core.protocols import PartitionStrategy
from pythonstan.utils.immutable_map import ImmutableMap

_RECEIVER_COARSENINGS: Final = frozenset(
    (PartitionStrategy.ONE_RECV_CLS, PartitionStrategy.CONST_KEY)
)


class SoundAbstractionGate:
    """Keep policy suggestions within the allowed analysis strategy lattice."""

    def validate_initial_strategy(self, raw_choice: str) -> PartitionStrategy:
        """Return the named strategy or the context-insensitive default for unknown names."""
        try:
            return PartitionStrategy(raw_choice)
        except ValueError:
            return PartitionStrategy.ZERO_INSENSITIVE

    def coarsen_on_watchdog(self, current: PartitionStrategy) -> PartitionStrategy:
        """Drop a receiver-key distinction or fall back to the top strategy."""
        if current is PartitionStrategy.RECV_AND_CONST_KEY:
            return PartitionStrategy.ONE_RECV_CLS
        return PartitionStrategy.ZERO_INSENSITIVE

    def merge_partition_states(
        self,
        states: Sequence[LocalExecState],
        widen_iters: Sequence[int],
        norm: ConstantQuotientNormalizer,
    ) -> tuple[LocalExecState, int]:
        """Join local facts and add counts across co-existing context partitions.

        Args:
            states: Nonempty partitions being collapsed.
            widen_iters: Previous widening progress to preserve.
            norm: Session value normalizer used by the state join.

        Returns:
            The merged state and greatest previous widening iteration counter.

        Raises:
            ValueError: No partition states were supplied.
        """
        if not states:
            raise ValueError("A partition merge requires at least one state")
        merged = states[0]
        for state in states[1:]:
            combined = join_local_states(merged, state, norm)
            assert combined is not None
            merged = combined
        counts = lift_merged_context_counts([state.alloc_counts for state in states])
        return replace(merged, alloc_counts=counts), max(widen_iters, default=0)


def is_monotone_coarsening(prev: PartitionStrategy, nxt: PartitionStrategy) -> bool:
    """Check whether the next strategy retains or drops prior context distinctions."""
    return (
        prev is nxt
        or nxt is PartitionStrategy.ZERO_INSENSITIVE
        or (prev is PartitionStrategy.RECV_AND_CONST_KEY and nxt in _RECEIVER_COARSENINGS)
    )


def lift_merged_context_counts(
    per_ctx_maps: Sequence[ImmutableMap[AtomId, AllocCount]],
) -> ImmutableMap[AtomId, AllocCount]:
    """Sum per-allocation counts with saturation across merged contexts.

    Invariants:
        Two distinct partitions carrying ONE for the same atom combine to OMEGA.
    """
    result: ImmutableMap[AtomId, AllocCount] = ImmutableMap.empty()
    for counts in per_ctx_maps:
        for atom, count in counts.items():
            previous = result.get(atom, AllocCount.ZERO) or AllocCount.ZERO
            result = result.put(atom, previous.sat_add(count))
    return result
