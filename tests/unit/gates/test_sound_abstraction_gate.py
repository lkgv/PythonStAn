"""Check that watchdog coarsening and context merging preserve sound updates."""

from __future__ import annotations

from dataclasses import replace

import pytest

from pythonstan.tcb_core.gates.sound_abstraction_gate import (
    SoundAbstractionGate,
    is_monotone_coarsening,
    lift_merged_context_counts,
)
from pythonstan.tcb_core.lattice.intern_table import AtomDescriptor, AtomKind, SessionInternTable
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine.local_state import (
    AllocCount,
    LocalExecState,
    can_strong_update,
)
from pythonstan.tcb_core.protocols import PartitionStrategy
from pythonstan.utils.immutable_map import ImmutableMap


def test_partition_choices_follow_coarsening_relation() -> None:
    """Every accepted name and watchdog transition stays in the allowed lattice."""
    gate = SoundAbstractionGate()
    top = PartitionStrategy.ZERO_INSENSITIVE
    dense = PartitionStrategy.RECV_AND_CONST_KEY
    recv = PartitionStrategy.ONE_RECV_CLS
    key = PartitionStrategy.CONST_KEY
    for strategy in PartitionStrategy:
        assert gate.validate_initial_strategy(strategy.value) is strategy
        coarsened = gate.coarsen_on_watchdog(strategy)
        assert coarsened is (recv if strategy is dense else top)
        assert is_monotone_coarsening(strategy, coarsened)
        assert is_monotone_coarsening(strategy, strategy)
    assert is_monotone_coarsening(dense, key)
    assert not is_monotone_coarsening(dense, PartitionStrategy.ARG_ORIGIN)
    assert not is_monotone_coarsening(key, recv)
    assert gate.validate_initial_strategy("2-CFA-Magic") is top


def test_partition_merge_blocks_strong_update_after_two_allocations() -> None:
    """Two contexts with the same allocation site cannot be merged as unique."""
    intern = SessionInternTable()
    main = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "pkg.C", class_qualname="pkg.C"))
    other = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "pkg.D", class_qualname="pkg.D"))
    norm = ConstantQuotientNormalizer(intern)
    gate = SoundAbstractionGate()
    lone = LocalExecState(
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty().put(main, AllocCount.ONE),
        ImmutableMap.empty(),
    )
    next_state = replace(lone, alloc_counts=lone.alloc_counts.put(other, AllocCount.ONE))
    probe = ProductLatticeVal.from_exact_atom(main)
    assert can_strong_update(lone, probe, "value", None, False, intern) is not None
    merged, widened = gate.merge_partition_states((lone, next_state), (4, 2), norm)
    assert merged.alloc_counts.get(main) is AllocCount.OMEGA
    assert merged.alloc_counts.get(other) is AllocCount.ONE
    assert can_strong_update(merged, probe, "value", None, False, intern) is None
    assert widened == 4
    assert gate.merge_partition_states((lone,), (), norm) == (lone, 0)
    assert len(lift_merged_context_counts(())) == 0
    with pytest.raises(ValueError, match="at least one"):
        gate.merge_partition_states((), (), norm)
