"""Exercise per-session interning, constant quotients, and evidence boundaries."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import FrozenInstanceError, replace
from types import MethodType
from typing import cast

import pytest

from pythonstan.graph.cfg_model import BlockId, CellId, ScopeId, StmtId
from pythonstan.tcb_core import options, protocols
from pythonstan.tcb_core.errors import TCBInvariantViolationError
from pythonstan.tcb_core.ir_nodes import IRScopeUnit
from pythonstan.tcb_core.lattice.adaptive_bitset import AdaptiveBitSet, bitset_from_ints
from pythonstan.tcb_core.lattice.intern_table import (
    FALSE_ATOM_ID,
    INT_TOP_ID,
    NONE_ATOM_ID,
    ROOT_CTX_ID,
    STR_TOP_ID,
    TRUE_ATOM_ID,
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    PortId,
    SessionInternTable,
    SlotId,
    SlotKind,
    make_anchor_slot_desc,
    make_call_target_slot_desc,
    make_field_slot_desc,
    make_var_slot_desc,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    K_CONST_MAX,
    ConstantQuotientNormalizer,
    ProductLatticeVal,
    ProvTag,
    lattice_leq,
    make_environment_join,
    uncovered_atom_ids,
)
from pythonstan.tcb_core.local_refine.local_state import (
    FieldSlotKey,
    LocalExecState,
    WriteEventId,
    join_local_states,
)
from pythonstan.utils.immutable_map import ImmutableMap, ImmutableSet, immutable_map_from_pairs


def _string(intern: SessionInternTable, text: str) -> AtomId:
    return intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, repr(text), const_val=text))


def _integer(intern: SessionInternTable, number: int) -> AtomId:
    return intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, repr(number), const_val=number))


def test_super_proxy_identity_retains_its_lexical_runtime_and_receiver_atoms() -> None:
    intern = SessionInternTable()
    defining = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "app.Base"))
    runtime = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "app.Child"))
    first = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "child1"))
    second = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "child2"))
    proxy = intern.intern_super_proxy(defining, runtime, first)
    assert intern.intern_super_proxy(defining, runtime, first) == proxy
    assert intern.intern_super_proxy(runtime, runtime, first) != proxy
    assert intern.intern_super_proxy(defining, defining, first) != proxy
    assert intern.intern_super_proxy(defining, runtime, second) != proxy
    assert intern.get_atom(proxy) == AtomDescriptor(
        AtomKind.SUPER_PROXY,
        f"$super:{defining}:{runtime}",
        class_qualname="builtins.super",
        receiver_atom=first,
    )


@pytest.mark.parametrize("cap", (4, 8))
def test_six_string_union_obeys_its_session_bound(cap: int) -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern, cap)
    atoms = tuple(_string(intern, word) for word in ("a", "b", "c", "d", "e", "f"))
    empty = ProductLatticeVal.bottom()
    joined = empty
    for atom in atoms:
        joined = joined.join(ProductLatticeVal.from_exact_atom(atom), norm)
    assert tuple(joined.v_exact) == ((STR_TOP_ID,) if cap == 4 else atoms)
    assert joined.v_heur.is_empty() and joined.omega_open.is_empty()


def test_constant_masks_refresh_on_late_interning_without_absorbing_booleans() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern, 4)
    ints = [_integer(intern, n) for n in range(4)]
    booleans = [TRUE_ATOM_ID, FALSE_ATOM_ID]
    first = bitset_from_ints((*ints, *booleans))
    assert norm.normalize_atoms(first) == first
    assert intern.const_atom_count() == 4
    assert intern.const_str_atom_ids() == ()
    last = _integer(intern, 4)
    after = norm.normalize_atoms(first.add(last))
    assert intern.const_atom_count() == 5
    assert intern.const_int_atom_ids() == (*ints, last)
    assert after == bitset_from_ints((INT_TOP_ID, *booleans))
    assert norm.normalize_atoms(after.add(ints[1])) == after
    assert not lattice_leq(
        ProductLatticeVal.from_exact_atom(TRUE_ATOM_ID),
        ProductLatticeVal.from_exact_atom(INT_TOP_ID),
        intern,
    )


def test_quotient_witness_uses_the_same_constant_and_class_inclusion_as_the_lattice() -> None:
    intern = SessionInternTable()
    represented = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "instance", class_qualname="A")
    )
    other = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "other", class_qualname="B"))
    class_top = intern.intern_atom(AtomDescriptor(AtomKind.CLASS_REP, "A", class_qualname="A"))
    upper = bitset_from_ints((INT_TOP_ID, STR_TOP_ID, class_top))
    covered = bitset_from_ints((_integer(intern, 7), _string(intern, "text"), represented))
    mixed = covered.union(bitset_from_ints((TRUE_ATOM_ID, other)))
    assert not tuple(uncovered_atom_ids(covered, upper, intern))
    assert tuple(uncovered_atom_ids(mixed, upper, intern)) == (TRUE_ATOM_ID, other)
    for support in covered, mixed:
        assert lattice_leq(ProductLatticeVal(support), ProductLatticeVal(upper), intern) == (
            not tuple(uncovered_atom_ids(support, upper, intern))
        )


def test_join_quotients_evidence_planes_independently_and_keeps_open_ports() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern, 4)
    strings = tuple(_string(intern, str(n)) for n in range(5))
    ints = tuple(_integer(intern, n) for n in range(5))
    port = intern.intern_port(OpenBoundaryPort(OpenPortKind.DYNAMIC_EVAL, StmtId(17)))
    left = ProductLatticeVal(
        v_exact=bitset_from_ints(strings),
        v_heur=bitset_from_ints((strings[0], *ints)),
    )
    right = ProductLatticeVal(
        v_exact=bitset_from_ints((ints[1], TRUE_ATOM_ID)),
        omega_open=bitset_from_ints((port,)),
    )
    joined = left.join(right, norm)
    assert joined.v_exact == bitset_from_ints((STR_TOP_ID, ints[1], TRUE_ATOM_ID))
    assert joined.v_heur == bitset_from_ints((strings[0], INT_TOP_ID))
    assert joined.omega_open == right.omega_open
    assert lattice_leq(left, joined, intern) and lattice_leq(right, joined, intern)


def test_unchanged_join_reuses_evidence_only_after_normalization() -> None:
    intern = SessionInternTable()
    strings = tuple(_string(intern, text) for text in ("a", "b", "c"))
    raw = ProductLatticeVal(v_exact=bitset_from_ints(strings))
    empty = ProductLatticeVal.bottom()
    wide = ConstantQuotientNormalizer(intern, 4)
    tight = ConstantQuotientNormalizer(intern, 2)
    assert raw.join(raw, wide) is raw
    assert raw.join(empty, wide) == raw
    assert empty.join(raw, wide) == raw
    for pair in ((raw, empty), (empty, raw), (raw, raw)):
        result = pair[0].join(pair[1], tight)
        assert result == ProductLatticeVal.from_exact_atom(STR_TOP_ID)
        assert result is not raw


@pytest.mark.parametrize(
    ("left_ids", "right_ids"),
    (
        ((20,), (20,)),
        ((20,), (20, 50)),
        ((20, 50), (60, 4095)),
        ((20, 50, 4095), (4096, 8192)),
        ((20, 50, 4095, 4096, 8192), (60, 8192)),
        ((), (20, 4096)),
        ((), ()),
    ),
)
def test_small_supports_match_the_generic_union_in_every_plane(
    left_ids: tuple[int, ...], right_ids: tuple[int, ...]
) -> None:
    left = bitset_from_ints(left_ids)
    right = bitset_from_ints(right_ids)
    norm = ConstantQuotientNormalizer(SessionInternTable())
    forward = left.union(right)
    backward = right.union(left)
    actual = ProductLatticeVal(left, right, left).join(ProductLatticeVal(right, left, right), norm)
    assert actual == ProductLatticeVal(forward, backward, forward)
    assert (actual.omega_open is left) == (forward is left)
    assert (actual.omega_open is right) == (forward is right)


@pytest.mark.parametrize(
    ("right_ids", "reuse"),
    (
        ((), True),
        ((4096,), True),
        ((4096, 4099, 5000, 8191), True),
        ((4096, 4100), False),
        ((4095, 4096), False),
        ((8191, 8192), False),
    ),
)
def test_blocked_join_preserves_local_state_supports(
    right_ids: tuple[int, ...], reuse: bool
) -> None:
    left = bitset_from_ints((4096, 4097, 4099, 5000, 8191))
    right = bitset_from_ints(right_ids)
    generic = left.union(right)
    norm = ConstantQuotientNormalizer(SessionInternTable())
    left_value = ProductLatticeVal(left, left, left)
    right_value = ProductLatticeVal(right, right, right)
    expected = ProductLatticeVal(generic, generic, generic)
    direct = left_value.join(right_value, norm)
    assert direct == expected
    assert (direct is left_value) == reuse

    local = (ScopeId(1), "value")
    field = FieldSlotKey(AtomId(20), "attr", "field")
    cell = CellId(1)
    left_events = ImmutableSet.singleton(WriteEventId(1))
    right_events = ImmutableSet.singleton(WriteEventId(2))
    first = LocalExecState(
        immutable_map_from_pairs(((local, left_value),)),
        immutable_map_from_pairs(((field, (left_value, left_events)),)),
        immutable_map_from_pairs(((cell, (left_value, left_events)),)),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
    )
    second = replace(
        first,
        env_map=first.env_map.put(local, right_value),
        heap_ver_map=first.heap_ver_map.put(field, (right_value, right_events)),
        cell_map=first.cell_map.put(cell, (right_value, right_events)),
    )
    joined = join_local_states(first, second, norm)
    assert joined is not None
    assert joined.env_map.get(local) == expected
    assert joined.heap_ver_map.get(field) == (expected, left_events.union(right_events))
    assert joined.cell_map.get(cell) == (expected, left_events.union(right_events))


def test_blocked_join_normalizes_both_atom_planes_before_reuse() -> None:
    intern = SessionInternTable()
    strings = tuple(_string(intern, word) for word in ("a", "b", "c", "d"))
    ints = tuple(_integer(intern, n) for n in range(4))
    exact = bitset_from_ints((*strings, STR_TOP_ID))
    heuristic = bitset_from_ints((*ints, TRUE_ATOM_ID))
    left = ProductLatticeVal(exact, heuristic, exact)
    right = ProductLatticeVal(
        AdaptiveBitSet.singleton(strings[0]),
        AdaptiveBitSet.singleton(ints[0]),
        AdaptiveBitSet.singleton(strings[-1]),
    )
    events: list[tuple[int, ...]] = []

    class ObservedNormalizer(ConstantQuotientNormalizer):
        def normalize_atoms(self, atoms: AdaptiveBitSet) -> AdaptiveBitSet:
            events.append(tuple(atoms))
            return super().normalize_atoms(atoms)

    joined = left.join(right, ObservedNormalizer(intern, 2))
    assert events == [tuple(exact), tuple(heuristic)]
    assert tuple(joined.v_exact) == (STR_TOP_ID,)
    assert set(joined.v_heur) == {INT_TOP_ID, TRUE_ATOM_ID}
    assert joined.omega_open is exact


def test_blocked_join_preserves_custom_storage_and_integer_callbacks() -> None:
    events: list[str] = []

    class ObservedBlocks(tuple[tuple[int, int], ...]):
        def __iter__(self) -> Iterator[tuple[int, int]]:
            events.append("outer blocks")
            return super().__iter__()

    class ObservedPair(tuple[int, int]):
        def __iter__(self) -> Iterator[int]:
            events.append("nested block")
            return super().__iter__()

    class ObservedInline(tuple[int, ...]):
        def __iter__(self) -> Iterator[int]:
            events.append("inline")
            return super().__iter__()

    class ObservedInteger(int):
        def __rshift__(self, count: int) -> int:
            events.append("pack integer")
            return int(self) >> count

        def __or__(self, other: int) -> int:
            events.append("merge mask")
            return int(self) | other

    class ObservedSupport(AdaptiveBitSet):
        def is_empty(self) -> bool:
            events.append("inspect support")
            return super().is_empty()

    left = AdaptiveBitSet(blocks=((1, 31),))
    right = AdaptiveBitSet.singleton(4096)
    inline = AdaptiveBitSet.singleton(4096)
    object.__setattr__(inline, "inline", ObservedInline((4096,)))
    cases = (
        (AdaptiveBitSet(blocks=ObservedBlocks(left.blocks)), right, "outer blocks"),
        (AdaptiveBitSet(blocks=(ObservedPair((1, 31)),)), right, "nested block"),
        (left, inline, "inline"),
        (left, AdaptiveBitSet.singleton(ObservedInteger(4096)), "pack integer"),
        (AdaptiveBitSet(blocks=((1, ObservedInteger(31)),)), right, "merge mask"),
        (left, ObservedSupport(inline=(4096,)), "inspect support"),
    )
    norm = ConstantQuotientNormalizer(SessionInternTable())
    for lhs, rhs, required_callback in cases:
        events.clear()
        generic = lhs.union(rhs)
        expected = events.copy()
        assert required_callback in expected
        events.clear()
        joined = ProductLatticeVal(omega_open=lhs).join(ProductLatticeVal(omega_open=rhs), norm)
        assert events == expected
        assert tuple(joined.omega_open) == tuple(generic)


def test_empty_storage_subclass_retains_truth_callbacks() -> None:
    readings: list[bool] = []

    class TracedEmptyStorage(tuple[int, ...]):
        def __bool__(self) -> bool:
            readings.append(False)
            return False

    left = AdaptiveBitSet(inline=TracedEmptyStorage())
    right = AdaptiveBitSet.empty()
    readings.clear()
    norm = ConstantQuotientNormalizer(SessionInternTable())
    result = ProductLatticeVal(omega_open=left).join(ProductLatticeVal(omega_open=right), norm)
    assert result.omega_open is right
    assert readings == [False, False]


def test_small_supports_preserve_overridden_union_and_normalizer_callbacks() -> None:
    events: list[tuple[str, tuple[int, ...]]] = []
    intern = SessionInternTable()

    class TracedSupport(AdaptiveBitSet):
        def union(self, other: AdaptiveBitSet) -> AdaptiveBitSet:
            events.append(("union", tuple(self)))
            return super().union(other)

    class TracedNormalizer(ConstantQuotientNormalizer):
        def normalize_atoms(self, atoms: AdaptiveBitSet) -> AdaptiveBitSet:
            events.append(("normalize", tuple(atoms)))
            _integer(intern, len(events))
            return super().normalize_atoms(atoms)

    exact = TracedSupport(inline=(20,))
    heuristic = AdaptiveBitSet.singleton(30)
    opened = TracedSupport(inline=(4095,))
    right = ProductLatticeVal(
        AdaptiveBitSet.singleton(25), TracedSupport(inline=(30,)), AdaptiveBitSet.singleton(4096)
    )
    actual = ProductLatticeVal(exact, heuristic, opened).join(right, TracedNormalizer(intern))
    assert events == [
        ("union", (20,)),
        ("normalize", (20, 25)),
        ("normalize", (30,)),
        ("union", (4095,)),
    ]
    assert actual == ProductLatticeVal(
        bitset_from_ints((20, 25)), heuristic, bitset_from_ints((4095, 4096))
    )
    assert actual.v_heur is not heuristic
    assert [intern.get_atom(atom).const_val for atom in intern.const_int_atom_ids()] == [2, 3]


def test_small_supports_keep_generic_numeric_id_coercion() -> None:
    norm = ConstantQuotientNormalizer(SessionInternTable())
    left = ProductLatticeVal(omega_open=AdaptiveBitSet.singleton(True))
    right = ProductLatticeVal(omega_open=AdaptiveBitSet.singleton(4096))
    actual = left.join(right, norm).omega_open
    assert tuple(actual) == (1, 4096)
    assert all(type(value) is int for value in actual)


@pytest.mark.parametrize("exact_ids", [(), (20,), (20, 4095, 4096, 8192), tuple(range(22))])
def test_empty_heuristic_support_is_covered_by_native_layouts(exact_ids: tuple[int, ...]) -> None:
    exact = bitset_from_ints(exact_ids)
    heuristic = AdaptiveBitSet.empty()
    closed = ProductLatticeVal(exact, heuristic)
    assert not closed.relies_on_heuristic() and closed.is_closed_exact()
    assert not replace(closed, omega_open=AdaptiveBitSet.singleton(19)).is_closed_exact()
    additional = replace(closed, v_heur=AdaptiveBitSet.singleton(99))
    assert additional.relies_on_heuristic() and not additional.is_closed_exact()
    assert set(additional.all_known_atoms()) == {*exact_ids, 99}
    assert additional.effective_tag(AtomId(99)) is ProvTag.HEURISTIC_SEED
    assert additional.effective_tag(AtomId(100)) is None
    for atom in exact_ids:
        assert additional.effective_tag(AtomId(atom)) is ProvTag.EXACT


def test_heuristic_containment_keeps_custom_support_and_numeric_callbacks() -> None:
    observed: list[str] = []

    class ObservedId(int):
        def __rshift__(self, count: int) -> int:
            observed.append("pack_id")
            return int(self) >> count

    class ObservedSupport(AdaptiveBitSet):
        def issubset(self, other: AdaptiveBitSet) -> bool:
            observed.append("subset")
            return super().issubset(other)

    class ObservedInline(tuple[int, ...]):
        def __iter__(self) -> Iterator[int]:
            observed.append("visit_inline")
            return super().__iter__()

    custom_bitset = ProductLatticeVal(AdaptiveBitSet.singleton(1), ObservedSupport())
    custom_id = ProductLatticeVal(AdaptiveBitSet.singleton(ObservedId(4096)))
    custom_inline = ProductLatticeVal(AdaptiveBitSet(inline=ObservedInline()))
    assert not custom_bitset.relies_on_heuristic()
    assert not custom_id.relies_on_heuristic()
    assert not custom_inline.relies_on_heuristic()
    assert observed == ["subset", "pack_id", "visit_inline"]


def test_default_constructor_retains_the_inclusive_bound() -> None:
    assert K_CONST_MAX == 16
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    atoms = bitset_from_ints(_string(intern, str(n)) for n in range(16))
    assert norm.normalize_atoms(atoms) == atoms
    assert tuple(norm.normalize_atoms(atoms.add(_string(intern, "overflow")))) == (STR_TOP_ID,)


@pytest.mark.parametrize("cap", (True, False, 1, 65, 4.0, "4", None))
def test_dynamic_quotient_requires_a_supported_integer(cap: object) -> None:
    with pytest.raises(ValueError, match="integer between 2 and 64"):
        ConstantQuotientNormalizer(SessionInternTable(), cast("int", cap))


def test_context_ids_are_consecutive_reusable_and_reversible() -> None:
    intern = SessionInternTable()
    assert ROOT_CTX_ID == 0
    assert intern.intern_context(()) == ROOT_CTX_ID
    assert intern.get_context(ROOT_CTX_ID) == ()
    contexts = ((3,), (3, 5), (5, 3), (3, 3), (0,))
    for ctx_id, context in enumerate(contexts, 1):
        assert intern.intern_context(context) == ctx_id
        assert intern.get_context(ctx_id) == context
    for ctx_id, context in reversed(tuple(enumerate(contexts, 1))):
        assert intern.intern_context(context) == ctx_id
    assert intern.intern_context(()) == ROOT_CTX_ID
    for invalid in (-1, len(contexts) + 1):
        with pytest.raises(IndexError):
            intern.get_context(invalid)


def test_separate_sessions_allocate_in_their_own_first_seen_order() -> None:
    left, right = SessionInternTable(), SessionInternTable()
    assert left.intern_context((1,)) == right.intern_context((2,)) == 1
    assert left.intern_context((2,)) == right.intern_context((1,)) == 2
    assert left.get_context(1) == right.get_context(2) == (1,)
    assert left.get_context(2) == right.get_context(1) == (2,)


def test_allocating_contexts_preserves_existing_identity_namespaces() -> None:
    intern = SessionInternTable()
    assert intern.atom_count() == 5 and intern.slot_count() == 0
    assert intern.alloc_cert_id() == 1
    assert intern.intern_context((11, 22)) == 1
    assert intern.intern_atom(intern.get_atom(NONE_ATOM_ID)) == NONE_ATOM_ID
    assert intern.atom_count() == 5 and intern.alloc_cert_id() == 2
    var = make_var_slot_desc(ScopeId(0), "receiver")
    field = make_field_slot_desc(NONE_ATOM_ID, "method")
    any_field = make_field_slot_desc(NONE_ATOM_ID, None)
    assert (var.kind, field.kind, any_field.kind) == (
        SlotKind.VAR,
        SlotKind.FIELD_CONST,
        SlotKind.FIELD_ANY,
    )
    assert tuple(intern.intern_slot(desc) for desc in (var, field, any_field)) == (0, 1, 2)
    assert intern.slot_count() == 3
    assert intern.get_context(ROOT_CTX_ID) == ()
    with pytest.raises(IndexError):
        intern.get_atom(AtomId(-1))
    with pytest.raises(IndexError):
        intern.get_slot(SlotId(-1))
    with pytest.raises(IndexError):
        intern.get_port(PortId(-1))


def test_new_atom_kinds_keep_distinct_lattice_identities() -> None:
    kinds = (
        (AtomKind.COROUTINE, "Coroutine"),
        (AtomKind.DICT_VIEW, "DictView"),
        (AtomKind.SUPER_PROXY, "SuperProxy"),
        (AtomKind.PARTIAL_CALLABLE, "PartialCallable"),
        (AtomKind.OPERATOR_CALLABLE, "OperatorCallable"),
        (AtomKind.PROPERTY_DESC, "PropertyDesc"),
        (AtomKind.CLASSMETHOD_DESC, "ClassMethodDesc"),
        (AtomKind.STATICMETHOD_DESC, "StaticMethodDesc"),
        (AtomKind.FLOAT_TOP, "FloatTop"),
    )
    intern = SessionInternTable()
    atoms: list[AtomId] = []
    for kind, serialized in kinds:
        assert kind.value == serialized
        descriptor = AtomDescriptor(kind, "same_name")
        atom = intern.intern_atom(descriptor)
        assert intern.get_atom(atom) == descriptor
        atoms.append(atom)
    assert len(set(atoms)) == len(kinds)
    exact = bitset_from_ints(atoms)
    assert ConstantQuotientNormalizer(intern, 4).normalize_atoms(exact) == exact


def test_call_target_slot_is_distinct_from_its_statement_producer() -> None:
    assert SlotKind.CLOSURE_CELL.value == "ClosureCell"
    assert SlotKind.DICT_IDENTITY_KEY.value == "DictIdentityKey"
    assert SlotKind.CALL_TARGET_ANCHOR.value == "CallTargetAnchor"
    intern = SessionInternTable()
    site = StmtId(71)
    descriptor = make_call_target_slot_desc(site)
    assert descriptor.kind is SlotKind.CALL_TARGET_ANCHOR
    assert descriptor.owner_id == site and descriptor.version_tag == ()
    slot = intern.intern_slot(descriptor)
    assert intern.intern_slot(make_call_target_slot_desc(site)) == slot
    assert intern.intern_slot(make_anchor_slot_desc(site)) != slot
    assert intern.intern_slot(make_call_target_slot_desc(StmtId(72))) != slot
    assert intern.get_slot(slot) == descriptor


def test_new_open_port_kinds_keep_separate_source_evidence() -> None:
    assert OpenPortKind.SYNTAX_RESIDUAL.value == "SyntaxResidual"
    assert OpenPortKind.DESERIALIZE_TAINT.value == "DeserializeTaint"
    intern = SessionInternTable()
    syntax = OpenBoundaryPort(OpenPortKind.SYNTAX_RESIDUAL, StmtId(12))
    taint = OpenBoundaryPort(OpenPortKind.DESERIALIZE_TAINT, syntax.site_stmt_id)
    syntax_id, taint_id = intern.intern_port(syntax), intern.intern_port(taint)
    assert syntax_id != taint_id
    assert intern.intern_port(syntax) == syntax_id
    assert intern.get_port(syntax_id) == syntax and intern.get_port(taint_id) == taint
    unbound = OpenBoundaryPort(OpenPortKind.UNBOUND_LOCAL, syntax.site_stmt_id)
    external = OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, syntax.site_stmt_id)
    assert intern.intern_port(unbound) != intern.intern_port(external)
    assert intern.get_port(intern.intern_port(unbound)) == unbound


def test_heap_context_is_orthogonal_to_the_original_allocation_identity() -> None:
    intern = SessionInternTable()
    canonical = AtomDescriptor(AtomKind.INSTANCE, "fixture.C", StmtId(9), "fixture.C")
    left, right = (intern.intern_context((site,)) for site in (10, 20))
    first = replace(canonical, heap_context_id=left)
    second = replace(canonical, heap_context_id=right)
    root, first_id, second_id = map(intern.intern_atom, (canonical, first, second))

    assert intern.intern_atom(replace(canonical, heap_context_id=ROOT_CTX_ID)) == root
    assert intern.intern_atom(first) == first_id
    assert len({root, first_id, second_id}) == 3
    for atom, context in ((root, ROOT_CTX_ID), (first_id, left), (second_id, right)):
        desc = intern.get_atom(atom)
        assert (desc.qualname, desc.alloc_stmt_id, desc.class_qualname) == (
            "fixture.C",
            StmtId(9),
            "fixture.C",
        )
        assert desc.heap_context_id == context
    for context in (-1, right + 1):
        with pytest.raises(IndexError):
            intern.intern_atom(replace(canonical, heap_context_id=context))


@pytest.mark.parametrize("reverse", [False, True])
def test_native_sparse_subset_gives_normalizer_fresh_support(reverse: bool) -> None:
    intern = SessionInternTable()
    atoms = tuple(_string(intern, str(value)) for value in range(9))
    wide = bitset_from_ints(atoms)
    narrow = bitset_from_ints(atoms[:6])
    events: list[AdaptiveBitSet] = []

    class ObservingNormalizer(ConstantQuotientNormalizer):
        def normalize_atoms(self, support: AdaptiveBitSet) -> AdaptiveBitSet:
            events.append(support)
            if support is wide:
                return AdaptiveBitSet.singleton(STR_TOP_ID)
            return super().normalize_atoms(support)

    large = ProductLatticeVal(v_exact=wide, omega_open=wide)
    small = ProductLatticeVal(v_exact=narrow, omega_open=narrow)
    left, right = (small, large) if reverse else (large, small)
    joined = left.join(right, ObservingNormalizer(intern))
    assert joined.v_exact == joined.omega_open == wide
    assert tuple(events) == (wide, AdaptiveBitSet.empty())
    for result in (events[0], joined.v_exact, joined.omega_open):
        assert result is not wide and result is not narrow
        assert result.blocks is not wide.blocks and result.blocks[0] is not wide.blocks[0]


def test_equal_native_sparse_support_keeps_the_left_wrapper() -> None:
    left_bits = bitset_from_ints(range(20, 29))
    right_bits = AdaptiveBitSet(blocks=left_bits.blocks)
    left = ProductLatticeVal(omega_open=left_bits)
    right = ProductLatticeVal(omega_open=right_bits)
    assert left_bits is not right_bits and left_bits == right_bits
    assert left.join(right, ConstantQuotientNormalizer(SessionInternTable())) is left


def test_sparse_subset_leaves_foreign_mask_callback_on_the_generic_path() -> None:
    effects: list[int] = []

    class ForeignMask(int):
        def __or__(self, other: int, /) -> int:
            effects.append(other)
            raise ValueError("foreign mask")

    left = ProductLatticeVal(omega_open=AdaptiveBitSet(blocks=((0, ForeignMask(511)),)))
    right = ProductLatticeVal(omega_open=AdaptiveBitSet(blocks=((0, 63),)))
    with pytest.raises(ValueError, match="foreign mask"):
        left.join(right, ConstantQuotientNormalizer(SessionInternTable()))
    assert effects == [63]


def test_environment_join_shares_incoming_only_after_normalization() -> None:
    intern = SessionInternTable()
    atoms = tuple(_string(intern, str(value)) for value in range(6))
    open_prior = bitset_from_ints(range(35_860, 35_865))
    open_incoming = open_prior.add(35_865)
    prior = ProductLatticeVal(omega_open=open_prior)
    incoming = ProductLatticeVal(v_exact=bitset_from_ints(atoms), omega_open=open_incoming)

    precise = ConstantQuotientNormalizer(intern, 8)
    public = prior.join(incoming, precise)
    assert public == incoming and public is not incoming
    assert public.omega_open.blocks[0][1] is not open_incoming.blocks[0][1]
    assert make_environment_join(precise)(prior, incoming) is incoming

    quotient = ConstantQuotientNormalizer(intern, 4)
    normalized = make_environment_join(quotient)(prior, incoming)
    assert normalized == prior.join(incoming, quotient)
    assert normalized is not incoming and tuple(normalized.v_exact) == (STR_TOP_ID,)
    assert normalized.omega_open == open_incoming


def test_environment_join_rechecks_normalizer_after_foreign_slot() -> None:
    norm = ConstantQuotientNormalizer(SessionInternTable())
    original = norm.normalize_atoms
    calls: list[tuple[int, ...]] = []

    def recording(
        _self: ConstantQuotientNormalizer,
        atoms: AdaptiveBitSet,
    ) -> AdaptiveBitSet:
        calls.append(tuple(atoms))
        return original(atoms)

    class ForeignProduct(ProductLatticeVal):
        def join(
            self,
            other: ProductLatticeVal,
            normalizer: ConstantQuotientNormalizer,
        ) -> ProductLatticeVal:
            normalizer.normalize_atoms = MethodType(recording, normalizer)  # type: ignore[method-assign]
            return super().join(other, normalizer)

    narrow = bitset_from_ints(range(35_860, 35_865))
    wide = narrow.add(35_865)
    join = make_environment_join(norm)
    first = join(ForeignProduct(omega_open=narrow), ProductLatticeVal(omega_open=wide))
    assert first.omega_open == wide
    incoming = ProductLatticeVal(omega_open=wide)
    result = join(ProductLatticeVal(omega_open=narrow), incoming)
    assert result == incoming and result is not incoming
    assert calls == [(), (), (), ()]


class _NoSeedCandidates:
    def propose_verified_seeds(
        self,
        unresolved_ports: Sequence[tuple[SlotId, StmtId, str]],
        sym_index: protocols.SymbolIndexView,
        intern: SessionInternTable,
        norm: ConstantQuotientNormalizer,
    ) -> tuple[protocols.VerifiedSeedReceipt, ...]:
        return ()


class _NoLoopSummary:
    def synthesize_verified_loop(
        self,
        scope: IRScopeUnit,
        header_block: BlockId,
        loop_source_snippet: str,
        check_fn: Callable[
            [protocols.RelInvProposal], tuple[bool, tuple[protocols.LeakageSlotDiff, ...], str]
        ],
    ) -> protocols.RelInvProposal | None:
        return None


class _FixedPartitionAdvisor:
    def select_strategy(
        self, telemetry: protocols.SliceTelemetryDTO
    ) -> protocols.PartitionStrategy:
        return protocols.PartitionStrategy.CONST_KEY


def test_session_configuration_accepts_protocol_collaborators_by_identity() -> None:
    seed, loop, advisor = _NoSeedCandidates(), _NoLoopSummary(), _FixedPartitionAdvisor()
    config = protocols.SessionConfiguration(
        seed_injector=seed, loop_summarizer=loop, partition_advisor=advisor
    )
    protocols.DEFAULT_SESSION_CONFIGURATION.validate_collaborators()
    config.validate_collaborators()
    assert config.seed_injector is seed
    assert config.loop_summarizer is loop
    assert config.partition_advisor is advisor


@pytest.mark.parametrize(
    ("config", "protocol_name"),
    [
        (
            protocols.SessionConfiguration(
                seed_injector=cast(protocols.GatedSeedInjector, object())
            ),
            "GatedSeedInjector",
        ),
        (
            protocols.SessionConfiguration(
                loop_summarizer=cast(protocols.GatedLoopSummarizer, object())
            ),
            "GatedLoopSummarizer",
        ),
        (
            protocols.SessionConfiguration(
                partition_advisor=cast(protocols.GatedPartitionAdvisor, object())
            ),
            "GatedPartitionAdvisor",
        ),
    ],
)
def test_session_configuration_reports_each_incompatible_collaborator(
    config: protocols.SessionConfiguration, protocol_name: str
) -> None:
    with pytest.raises(TCBInvariantViolationError) as error:
        config.validate_collaborators()
    assert error.value.code == "PROTOCOL_MISMATCH"
    assert error.value.location == protocols.__name__
    assert error.value.detail == f"object does not implement {protocol_name}"


@pytest.mark.parametrize(
    ("enable_global_base", "enable_backfill", "expected"),
    [(False, False, False), (False, True, False), (True, False, False), (True, True, True)],
)
def test_session_backfill_follows_both_stage_switches(
    enable_global_base: bool, enable_backfill: bool, expected: bool
) -> None:
    config = protocols.SessionConfiguration(
        enable_global_base=enable_global_base, enable_backfill=enable_backfill
    )
    assert config.can_backfill is expected


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (options.InterprocSliceMode.ROOT_SCOPE_ONLY, (31, None)),
        (options.InterprocSliceMode.BOTTOM_UP_SUMMARIES, (31, 127)),
        (options.InterprocSliceMode.BOUNDED_INLINE_PLUS_SUMMARIES, (31, 127)),
    ],
)
def test_session_smt_uses_configured_limits_in_each_interprocedural_mode(
    mode: options.InterprocSliceMode, expected: tuple[int, int | None]
) -> None:
    config = protocols.SessionConfiguration(smt_branch_timeout_ms=31, smt_chain_timeout_ms=127)
    assert config.smt_timeouts(mode) == expected
    assert replace(config, enable_smt=False).smt_timeouts(mode) is None


@pytest.mark.parametrize(
    ("mode", "guided"),
    [
        (options.TracePartitionMode.UNPARTITIONED, False),
        (options.TracePartitionMode.HEURISTIC_FIXED, False),
        (options.TracePartitionMode.GALOIS_STRAT_GUIDED, True),
    ],
)
def test_session_uses_the_supplied_advisor_for_guided_partition_only(
    mode: options.TracePartitionMode, guided: bool
) -> None:
    advisor = _FixedPartitionAdvisor()
    config = protocols.SessionConfiguration(partition_advisor=advisor)
    assert config.partition_for(mode) is (advisor if guided else None)
    assert protocols.DEFAULT_SESSION_CONFIGURATION.partition_for(mode) is None


def test_slice_budget_uses_both_limits_of_the_frozen_session() -> None:
    pointer = options.PointerAnalysisOptions(max_const_quotient_k=8)
    ai = options.AbstractInterpOptions(enable_narrowing=False)
    config = protocols.SessionConfiguration(
        max_slice_funcs=3, max_slice_stmts=47, pointer_opts=pointer, ai_opts=ai
    )
    assert config.slice_budget == (3, 47)
    assert replace(config, max_slice_stmts=59).slice_budget == (3, 59)
    assert protocols.DEFAULT_SESSION_CONFIGURATION.slice_budget == (25, 4000)
    assert config.pointer_opts is pointer and config.ai_opts is ai
    with pytest.raises(FrozenInstanceError):
        config.max_slice_funcs = 12  # type: ignore[misc]  # Exercise the runtime guard.
