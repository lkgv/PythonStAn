"""Tests for five-factor updates, path joins, and generator state ordering."""

from __future__ import annotations

from dataclasses import replace

import pytest

from pythonstan.graph.cfg_model import CellId, ScopeId, StmtId
from pythonstan.tcb_core.lattice.adaptive_bitset import AdaptiveBitSet
from pythonstan.tcb_core.lattice.intern_table import (
    STR_TOP_ID,
    AtomDescriptor,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine.local_state import (
    AllocCount,
    FieldSlotKey,
    GenActivationPhase,
    GenPhaseKind,
    LocalExecState,
    ThreeChannelExit,
    WriteEventId,
    can_strong_update,
    join_local_states,
    widen_local_states,
)
from pythonstan.utils.immutable_map import ImmutableMap, ImmutableSet

pytestmark = pytest.mark.tier0


def empty_state() -> LocalExecState:
    return LocalExecState(
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
    )


@pytest.mark.tier1
def test_allocation_count_distinguishes_choice_and_coexistence() -> None:
    assert AllocCount.ONE.sat_add(AllocCount.ONE) is AllocCount.OMEGA
    assert AllocCount.ZERO.sat_add(AllocCount.ONE) is AllocCount.ONE
    assert AllocCount.ONE.join_max(AllocCount.ONE) is AllocCount.ONE
    assert AllocCount.OMEGA.join_max(AllocCount.ONE) is AllocCount.OMEGA


def test_five_independent_strong_update_guards() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    first = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "first", class_qualname="C"))
    second = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "second", class_qualname="C"))
    key = intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, "key", const_val="key"))
    recv = ProductLatticeVal.from_exact_atom(first)
    named = ProductLatticeVal.from_exact_atom(key)
    blank = empty_state()
    ready = replace(blank, alloc_counts=blank.alloc_counts.put(first, AllocCount.ONE))
    external = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXTERNAL_MUT, StmtId(2)))
    unresolved = intern.intern_port(OpenBoundaryPort(OpenPortKind.UNRESOLVED_CONFIG, StmtId(3)))
    unknown_field = FieldSlotKey(first, "any_key", "*")
    target_field = FieldSlotKey(first, "const_key", "'key'")
    assert can_strong_update(ready, recv, None, named, False, intern) == target_field
    assert can_strong_update(ready, recv, "key", None, False, intern) == FieldSlotKey(
        first, "attr", "key"
    )
    assert can_strong_update(blank, recv, None, named, False, intern) is None
    for port, expected in ((external, None), (unresolved, target_field)):
        entry = (ProductLatticeVal.from_open_port(port), ImmutableSet.empty())
        state = replace(ready, heap_ver_map=ready.heap_ver_map.put(unknown_field, entry))
        assert can_strong_update(state, recv, None, named, False, intern) == expected
    many = recv.join(ProductLatticeVal.from_exact_atom(second), norm)
    assert can_strong_update(ready, many, "key", None, False, intern) is None
    assert (
        can_strong_update(
            ready, recv, None, ProductLatticeVal.from_exact_atom(STR_TOP_ID), False, intern
        )
        is None
    )
    assert can_strong_update(ready, recv, None, None, False, intern) is None
    assert can_strong_update(ready, recv, None, many, False, intern) is None
    assert can_strong_update(ready, recv, None, named, True, intern) is None


def test_join_retains_both_branches_and_their_write_events() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    atoms = tuple(
        intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, str(x), const_val=x)) for x in (1, 2)
    )
    blank = empty_state()
    var = (ScopeId(0), "x")
    field = FieldSlotKey(atoms[0], "attr", "x")
    cell = CellId(1)
    phases = (
        GenActivationPhase(GenPhaseKind.CREATED),
        GenActivationPhase(GenPhaseKind.SUSPENDED, StmtId(4)),
    )

    def branch(index: int) -> LocalExecState:
        atom = atoms[index]
        value = ProductLatticeVal.from_exact_atom(atom)
        events = ImmutableSet.singleton(WriteEventId(index))
        return LocalExecState(
            blank.env_map.put(var, value),
            blank.heap_ver_map.put(field, (value, events)),
            blank.cell_map.put(cell, (value, events)),
            blank.gen_phase_map.put(atoms[0], ImmutableSet.singleton(phases[index])),
            blank.alloc_counts.put(atoms[0], AllocCount.ONE),
            blank.live_class_map.put(atoms[0], AdaptiveBitSet.singleton(atom)),
            (StmtId(0), StmtId(index + 1)),
        )

    left, right = branch(0), branch(1)
    combined = join_local_states(left, right, norm)
    assert combined is not None
    joined_value = ProductLatticeVal(v_exact=AdaptiveBitSet(inline=atoms))
    events = ImmutableSet.singleton(WriteEventId(0)).add(WriteEventId(1))
    assert combined.env_map.get(var) == joined_value
    assert combined.heap_ver_map.get(field) == combined.cell_map.get(cell) == (joined_value, events)
    assert combined.live_class_map.get(atoms[0]) == joined_value.v_exact
    assert combined.gen_phase_map.get(atoms[0]) == ImmutableSet.singleton(phases[1]).add(phases[0])
    assert combined.alloc_counts.get(atoms[0]) is AllocCount.ONE
    assert combined.path_guards == (StmtId(0),)
    assert join_local_states(None, left, norm) is left
    assert join_local_states(left, None, norm) is left
    assert ThreeChannelExit(normal=combined).suspended_yield is None


def test_generator_continuations_are_hashable_and_sort_by_state() -> None:
    env = ImmutableMap.empty().put("x", ProductLatticeVal.bottom())
    value = GenActivationPhase(GenPhaseKind.SUSPENDED, StmtId(4), env)
    alternatives = (
        GenActivationPhase(GenPhaseKind.CREATED),
        GenActivationPhase(GenPhaseKind.SUSPENDED, None, env),
        GenActivationPhase(GenPhaseKind.SUSPENDED, StmtId(2), env),
    )
    assert tuple(sorted((value, *alternatives))) == (*alternatives, value)
    assert len(set([value, *alternatives, value])) == 4


def test_widening_preserves_value_union_and_promotes_new_allocations() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    owner = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "new"))
    old_owner = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "old"))
    any_key = FieldSlotKey(owner, "any_key", "*")
    stable = FieldSlotKey(old_owner, "attr", "x")
    empty = empty_state()
    value = ProductLatticeVal.from_exact_atom(owner)
    entry = (value, ImmutableSet.singleton(WriteEventId(8)))
    with_old = replace(empty, alloc_counts=empty.alloc_counts.put(old_owner, AllocCount.ONE))
    counts = with_old.alloc_counts.put(owner, AllocCount.ONE)
    untouched = replace(with_old, alloc_counts=counts)
    assert (
        widen_local_states(with_old, untouched, 3, norm).alloc_counts.get(owner) is AllocCount.OMEGA
    )
    heap = empty.heap_ver_map.put(stable, entry)
    for index in range(17):
        heap = heap.put(FieldSlotKey(owner, "const_key", str(index)), entry)
    many = replace(untouched, heap_ver_map=heap)
    assert len(widen_local_states(with_old, many, 2, norm).heap_ver_map) == 18
    result = widen_local_states(with_old, many, 3, norm)
    assert result.heap_ver_map.items() == tuple(sorted(((stable, entry), (any_key, entry))))
    assert result.alloc_counts.get(old_owner) is AllocCount.ONE
    prior = replace(with_old, heap_ver_map=with_old.heap_ver_map.put(any_key, entry))
    folded = widen_local_states(prior, many, 3, norm)
    assert folded.heap_ver_map.get(any_key) == entry
