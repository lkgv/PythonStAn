"""Local composite state with the existing positional constructor contract."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from types import MethodType
from typing import ClassVar, cast

import pytest
from tests.fixtures.contract_mocks import StubSymbolIndexView

from pythonstan.graph.cfg_model import EdgeGuardSpec, GuardPredKind, ScopeId, SourceSpan, StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine.domains.dict_view_domain import DictMapVal, KeySig, Presence
from pythonstan.tcb_core.local_refine.domains.scalar_domains import (
    BoolLattice,
    IntLattice,
    ScalarFactBundle,
    StrLattice,
)
from pythonstan.tcb_core.local_refine.domains.tuple_seq_domain import (
    TupleDisjVal,
    TupleExact,
    TupleSummary,
)
from pythonstan.tcb_core.local_refine.local_meta_ai import LocalMetaInterpreter, c3_linearize_mro
from pythonstan.tcb_core.local_refine.local_state import (
    AllocCount,
    FieldSlotKey,
    GenActivationPhase,
    GenPhaseKind,
    LocalExecState,
    WriteEventId,
    can_strong_update,
    classify_subscript_write,
    initial_atom_alloc_count,
    join_local_states,
    narrow_local_states,
    record_allocation,
    weaken_allocations,
    widen_local_states,
)
from pythonstan.tcb_core.options import (
    AbstractInterpOptions,
    ExceptionPrecisionMode,
    ScalarDomainLevel,
)
from pythonstan.utils.immutable_map import (
    ImmutableMap,
    ImmutableSet,
    MapBackendKind,
    immutable_map_from_pairs,
    is_c_hamt_available,
)

_OWNER = AtomId(5)
_OTHER = AtomId(6)
_SCOPE = ScopeId(0)
_OPTIONS = AbstractInterpOptions(max_tuple_len_exact=1, max_tuple_alts=1)
_FIRST = ProductLatticeVal.from_exact_atom(AtomId(0))
_SECOND = ProductLatticeVal.from_exact_atom(AtomId(1))


def _original(guards: tuple[StmtId, ...] = ()) -> LocalExecState:
    return LocalExecState(
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        guards,
    )


def _one(shape: TupleDisjVal, *, aid: AtomId = _OWNER, tag: str = "") -> LocalExecState:
    return replace(
        _original(), tuple_map=immutable_map_from_pairs(((aid, shape),)), partition_tag=tag
    )


@pytest.mark.parametrize("prefer_c_hamt", [False, True])
def test_typed_exception_reads_only_the_committed_lexical_capture(
    prefer_c_hamt: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    label = "$saved_exception"
    other_scope = ScopeId(17)
    captures = immutable_map_from_pairs(
        (((_SCOPE, label), _FIRST), ((other_scope, label), _SECOND)),
        prefer_c_hamt=prefer_c_hamt,
    )
    state = replace(_original(), env_map=captures)
    typed = replace(
        _OPTIONS, exception_precision_mode=ExceptionPrecisionMode.TYPED_MRO_EXCEPTION_ROUTING
    )
    coarse = replace(_OPTIONS, exception_precision_mode=ExceptionPrecisionMode.COARSE_CATCH_ALL)
    assert state.read_typed_exception(typed, _SCOPE, label) is _FIRST
    assert state.read_typed_exception(typed, other_scope, label) is _SECOND
    assert state.read_typed_exception(typed, _SCOPE, "$exception") is None
    assert state.env_map is captures

    def unavailable(
        _env: ImmutableMap[tuple[ScopeId, str], ProductLatticeVal],
        _key: tuple[ScopeId, str],
    ) -> ProductLatticeVal:
        msg = "unexpected lexical exception read"
        raise RuntimeError(msg)

    monkeypatch.setattr(ImmutableMap, "get", unavailable)
    assert state.read_typed_exception(coarse, _SCOPE, label) is None
    with pytest.raises(RuntimeError, match="unexpected lexical exception read"):
        state.read_typed_exception(typed, _SCOPE, label)


def test_path_history_keeps_common_signed_edges_and_drops_opposite_polarities() -> None:
    norm = ConstantQuotientNormalizer(SessionInternTable())
    before = EdgeGuardSpec(StmtId(1), GuardPredKind.TRUTH, True, "flag")
    current = EdgeGuardSpec(StmtId(2), GuardPredKind.CMP_ORDER, True, "payload", "bound", "<")
    shared = (StmtId(0), before)
    left = replace(_original(), path_guards=(*shared, current))
    right = replace(left, path_guards=(*shared, replace(current, polarity=False)))
    legacy = replace(left, path_guards=(*shared, current.jump_stmt_id))

    same = join_local_states(left, left, norm)
    assert same is not None and same.path_guards == left.path_guards
    for incoming in (right, legacy):
        joined = join_local_states(left, incoming, norm)
        assert joined is not None and joined.path_guards == shared
        widened = widen_local_states(left, incoming, 999, norm)
        assert widened.path_guards == shared


@pytest.mark.parametrize("prefer_c_hamt", [False, True])
def test_local_join_shares_proven_incoming_environment_values(prefer_c_hamt: bool) -> None:
    norm = ConstantQuotientNormalizer(SessionInternTable())
    base = bitset_from_ints(range(35_860, 35_865))
    old = ProductLatticeVal(omega_open=base)
    new = ProductLatticeVal(omega_open=base.add(35_865))
    name = (_SCOPE, "value")
    before = replace(
        _original(), env_map=immutable_map_from_pairs(((name, old),), prefer_c_hamt=prefer_c_hamt)
    )
    after = replace(before, env_map=before.env_map.put(name, new))

    joined = join_local_states(before, after, norm)
    assert joined == after and joined is not None
    assert joined.env_map.get(name) is new
    assert joined.env_map.backend_kind() is before.env_map.backend_kind()
    dominated = join_local_states(after, before, norm)
    assert dominated is not None and dominated.env_map is after.env_map


def test_join_unreachable_path_keeps_false_valued_feasible_state() -> None:
    class FalsyState(LocalExecState):
        def __bool__(self) -> bool:
            return False

    empty = _original()
    state = FalsyState(
        empty.env_map,
        empty.heap_ver_map,
        empty.cell_map,
        empty.gen_phase_map,
        empty.alloc_counts,
        empty.live_class_map,
    )
    norm = ConstantQuotientNormalizer(SessionInternTable())
    assert not state
    assert join_local_states(state, None, norm) is state
    assert join_local_states(None, state, norm) is state


def test_tuple_join_drops_unknown_alias_but_not_unreachable_branch() -> None:
    norm = ConstantQuotientNormalizer(SessionInternTable())
    shape = TupleDisjVal((TupleExact((_FIRST,)),))
    alias = ProductLatticeVal.from_exact_atom(_OWNER)
    known = replace(
        _one(shape, tag="true"),
        env_map=immutable_map_from_pairs((((_SCOPE, "alias"), alias),)),
    )
    unknown = replace(
        _original((StmtId(1),)),
        env_map=known.env_map,
        partition_tag="false",
    )
    assert join_local_states(known, None, norm) is known
    assert join_local_states(None, known, norm) is known
    result = join_local_states(known, unknown, norm)
    assert result is not None and result.tuple_map.get(_OWNER) is None
    assert result.env_map == unknown.env_map and result.partition_tag == ""
    same_shape = replace(known, path_guards=(StmtId(2),))
    result = join_local_states(known, same_shape, norm)
    assert result is not None and result.tuple_map is known.tuple_map
    assert result.partition_tag == "true" and not result.path_guards


def test_tuple_join_uses_options_and_intersects_distinct_maps() -> None:
    norm = ConstantQuotientNormalizer(SessionInternTable())
    shape_a = TupleDisjVal((TupleExact((_FIRST,)),))
    shape_b = TupleDisjVal((TupleExact((_SECOND, _FIRST)),))
    left = replace(
        _one(shape_a), tuple_map=immutable_map_from_pairs(((_OWNER, shape_a), (_OTHER, shape_b)))
    )
    same_shape_by_identity = join_local_states(left, _one(shape_a), norm, opts=_OPTIONS)
    assert same_shape_by_identity is not None
    assert same_shape_by_identity.tuple_map.items() == ((_OWNER, shape_a),)
    joined = join_local_states(left, _one(shape_b), norm, opts=_OPTIONS)
    assert joined is not None and joined.tuple_map.get(_OTHER) is None
    assert joined.tuple_map.get(_OWNER) == TupleDisjVal(
        (TupleExact((_FIRST,)),), summary=TupleSummary((_SECOND,), _FIRST, 1, 1)
    )


def test_tuple_widen_respects_delay_and_preserves_old_abi() -> None:
    norm = ConstantQuotientNormalizer(SessionInternTable())
    prior = _one(TupleDisjVal(summary=TupleSummary((_FIRST,), _SECOND, 1, 1)), tag="loop")
    incoming = _one(TupleDisjVal(summary=TupleSummary((_FIRST,), _SECOND, 2, 2)), tag="loop")
    incoming = replace(incoming, alloc_counts=immutable_map_from_pairs(((_OTHER, AllocCount.ONE),)))
    early = widen_local_states(prior, incoming, 2, norm, opts=_OPTIONS)
    late = widen_local_states(prior, incoming, 3, norm, opts=_OPTIONS)
    delayed = replace(_OPTIONS, widening_delay=5)
    assert widen_local_states(prior, incoming, 3, norm, opts=delayed) == early
    assert widen_local_states(prior, incoming, 3, norm, 2, opts=delayed) == late
    assert early.alloc_counts.get(_OTHER) is AllocCount.ONE
    assert late.alloc_counts.get(_OTHER) is AllocCount.OMEGA
    assert late.partition_tag == early.partition_tag == "loop"
    assert early.tuple_map.get(_OWNER) == TupleDisjVal(
        summary=TupleSummary((_FIRST,), _SECOND, 1, 2)
    )
    assert late.tuple_map.get(_OWNER) == TupleDisjVal(summary=TupleSummary((_FIRST,), _SECOND, 1))
    assert not widen_local_states(prior, _original(), 12, norm).tuple_map.items()
    assert widen_local_states(_original(), _original(), 3, norm) == _original()


def test_narrow_recovers_only_compatible_tuple_image_facts() -> None:
    norm = ConstantQuotientNormalizer(SessionInternTable())
    before = TupleDisjVal(summary=TupleSummary((_FIRST,), _SECOND, 1))
    recovered = TupleDisjVal(summary=TupleSummary((_FIRST,), _SECOND, 1, 2))
    too_wide = TupleDisjVal(summary=TupleSummary((_FIRST,), _SECOND, 0))
    widened = _one(before, tag="loop")
    assert narrow_local_states(widened, _one(too_wide), norm, opts=_OPTIONS) == widened
    narrowed = narrow_local_states(widened, _one(recovered), norm, opts=_OPTIONS)
    assert narrowed.tuple_map.get(_OWNER) == recovered and narrowed.partition_tag == "loop"
    known_other = narrow_local_states(widened, _one(recovered, aid=_OTHER), norm, opts=_OPTIONS)
    assert known_other.tuple_map.get(_OTHER) == recovered
    assert known_other.tuple_map.get(_OWNER) == before


_SLOT = (_SCOPE, "fact")
_HANDLER = KeySig("str", "handler")


def _composite(scalar: ScalarFactBundle, mapping: DictMapVal) -> LocalExecState:
    return replace(
        _original(),
        scalar_map=immutable_map_from_pairs(((_SLOT, scalar),)),
        dict_map=immutable_map_from_pairs(((_OWNER, mapping),)),
    )


def test_composite_join_widen_and_narrow_preserve_all_three_domains() -> None:
    norm = ConstantQuotientNormalizer(SessionInternTable())
    left = _composite(
        ScalarFactBundle(
            BoolLattice.TRUE, IntLattice.finite((0,), 8), StrLattice.finite(("ab",), 8)
        ),
        DictMapVal.empty(),
    )
    handler = DictMapVal.empty().store(_HANDLER, _FIRST, _SECOND, _OPTIONS, norm)
    right = _composite(
        ScalarFactBundle(
            BoolLattice.FALSE, IntLattice.finite((2,), 8), StrLattice.finite(("ac",), 8), True
        ),
        handler,
    )
    joined = join_local_states(left, right, norm, opts=_OPTIONS)
    assert joined is not None
    facts = joined.scalar_map.get(_SLOT)
    assert facts is not None
    assert facts.int_val.consts == frozenset({0, 2})
    assert facts.str_val.consts == frozenset({"ab", "ac"})
    assert facts.bool_val == BoolLattice.TRUE | BoolLattice.FALSE and facts.float_known
    joined_dict = joined.dict_map.get(_OWNER)
    assert joined_dict is not None
    assert joined_dict.lookup_getitem(_HANDLER, norm) == (_SECOND, Presence.MAY)
    widened = widen_local_states(left, right, 3, norm, opts=_OPTIONS)
    fact = widened.scalar_map.get(_SLOT)
    assert fact is not None
    assert fact.int_val.lo == 0 and fact.int_val.hi is None
    assert fact.int_val.contains(2) and fact.str_val.contains("ac")
    narrow = narrow_local_states(widened, right, norm, opts=_OPTIONS)
    narrowed_dict = narrow.dict_map.get(_OWNER)
    narrowed_scalar = narrow.scalar_map.get(_SLOT)
    assert narrowed_dict is not None and narrowed_scalar is not None
    assert narrowed_dict.lookup_getitem(_HANDLER, norm) == (_SECOND, Presence.PRESENT)
    assert narrowed_scalar.int_val.consts == frozenset({2})
    no_fact = join_local_states(left, _original(), norm)
    assert no_fact is not None and not no_fact.dict_map and not no_fact.scalar_map


def test_scalar_precision_tiers_apply_during_state_join() -> None:
    norm = ConstantQuotientNormalizer(SessionInternTable())
    left = _composite(
        ScalarFactBundle(int_val=IntLattice.finite((0,), 8), str_val=StrLattice.finite(("ab",), 8)),
        DictMapVal.empty(),
    )
    right = _composite(
        ScalarFactBundle(int_val=IntLattice.finite((2,), 8), str_val=StrLattice.finite(("ac",), 8)),
        DictMapVal.empty(),
    )
    bounded = replace(
        _OPTIONS,
        scalar_domain_level=ScalarDomainLevel.BOUNDED_CONSTS,
        max_const_ints=1,
        max_const_strs=1,
    )
    result = join_local_states(left, right, norm, opts=bounded)
    assert result is not None
    scalar = result.scalar_map.get(_SLOT)
    assert scalar is not None
    assert scalar.int_val == IntLattice()
    assert scalar.str_val == StrLattice()
    atoms_only = replace(bounded, scalar_domain_level=ScalarDomainLevel.ATOMS_ONLY)
    without_scalars = join_local_states(left, right, norm, opts=atoms_only)
    assert without_scalars is not None and not without_scalars.scalar_map
    assert narrow_local_states(without_scalars, right, norm, opts=atoms_only) == without_scalars


def test_seed_uses_unique_execution_and_loop_veto_for_strong_update() -> None:
    intern = SessionInternTable()
    site = StmtId(19)
    descriptor = AtomDescriptor(AtomKind.INSTANCE, "cfg", site, "Config")
    owner = intern.intern_atom(descriptor)
    recv = ProductLatticeVal.from_exact_atom(owner)
    assert initial_atom_alloc_count(descriptor, frozenset()) is AllocCount.OMEGA
    assert (
        initial_atom_alloc_count(
            descriptor, frozenset({site}), unique_alloc_sites=frozenset({site})
        )
        is AllocCount.OMEGA
    )
    count = initial_atom_alloc_count(descriptor, frozenset(), unique_alloc_sites=frozenset({site}))
    seeded = replace(_original(), alloc_counts=immutable_map_from_pairs(((owner, count),)))
    key = can_strong_update(seeded, recv, "handler", None, False, intern)
    assert key == FieldSlotKey(owner, "attr", "handler")
    old = ProductLatticeVal.from_exact_atom(
        intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "OldHandler"))
    )
    new = ProductLatticeVal.from_exact_atom(
        intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "NewHandler"))
    )
    writes: ImmutableSet[WriteEventId] = ImmutableSet.empty()
    before = seeded.heap_ver_map.put(key, (old, writes.add(WriteEventId(1))))
    after = before.put(key, (new, writes.add(WriteEventId(2))))
    current = after.get(key)
    assert current is not None and current[0] == new and old != new
    assert can_strong_update(seeded, recv, "handler", None, True, intern) is None


def test_allocation_seeds_respect_descriptor_kinds() -> None:
    site = StmtId(19)
    for kind in (AtomKind.MODULE, AtomKind.CONST_NONE, AtomKind.CONST_INT):
        assert (
            initial_atom_alloc_count(AtomDescriptor(kind, "stable"), frozenset()) is AllocCount.ONE
        )
    for kind in (AtomKind.CLASS, AtomKind.FUNCTION):
        local = AtomDescriptor(kind, "definition", site)
        assert initial_atom_alloc_count(local, frozenset()) is AllocCount.OMEGA
        assert (
            initial_atom_alloc_count(local, frozenset(), unique_alloc_sites=frozenset({site}))
            is AllocCount.ONE
        )
    summary = AtomDescriptor(AtomKind.CLASS_REP, "aggregate", site)
    assert (
        initial_atom_alloc_count(summary, frozenset(), unique_alloc_sites=frozenset({site}))
        is AllocCount.OMEGA
    )


def test_strong_subscript_update_requires_a_unique_key_and_an_unmutated_owner() -> None:
    intern = SessionInternTable()
    exact = ProductLatticeVal.from_exact_atom
    site = StmtId(19)
    owner = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "builtins.dict", site, "builtins.dict")
    )
    recv = exact(owner)
    state = record_allocation(_original(), owner)
    native = {None: "old"}
    native[None] = "new"
    assert native == {None: "new"}
    assert can_strong_update(state, recv, None, _FIRST, False, intern) == FieldSlotKey(
        owner, "const_key", "None"
    )
    pointer_key = exact(owner)
    for candidate in (None, ProductLatticeVal.bottom(), pointer_key):
        assert can_strong_update(state, recv, None, candidate, False, intern) is None
    unknown = ProductLatticeVal.from_open_port(
        intern.intern_port(OpenBoundaryPort(OpenPortKind.EXTERNAL_MUT, site, owner))
    )
    assert (
        can_strong_update(
            state,
            recv.join(unknown, ConstantQuotientNormalizer(intern)),
            None,
            _FIRST,
            False,
            intern,
        )
        is None
    )
    any_key = FieldSlotKey(owner, "any_key", "*")
    escaped = replace(state, heap_ver_map=state.heap_ver_map.put(any_key, (unknown, _events(19))))
    assert can_strong_update(escaped, recv, None, _FIRST, False, intern) is None
    repeated = record_allocation(state, owner)
    assert repeated.alloc_counts.get(owner) is AllocCount.OMEGA
    assert can_strong_update(repeated, recv, None, _FIRST, False, intern) is None


@pytest.mark.parametrize(
    ("new_container", "failure"), [(dict, None), (list, IndexError), (tuple, TypeError)]
)
def test_subscript_write_distinguishes_pristine_allocations_from_unknown_content(
    new_container: type,
    failure: type[Exception] | None,
) -> None:
    intern = SessionInternTable()
    name = f"builtins.{new_container.__name__}"
    plain = AtomDescriptor(AtomKind.INSTANCE, name, StmtId(19), name)
    exact = ProductLatticeVal.from_exact_atom
    owner = intern.intern_atom(plain)
    recv = exact(owner)
    slot = FieldSlotKey(owner, "const_key", "0")
    native = new_container()
    if failure is None:
        native[0] = 3
        assert native[0] == 3
        assert classify_subscript_write(recv, slot, intern) == (slot, False)
    else:
        with pytest.raises(failure):
            native[0] = 3
        assert classify_subscript_write(recv, slot, intern) == (None, True)
    named = exact(intern.intern_atom(replace(plain, qualname="passed_from_caller")))
    unlocated = exact(intern.intern_atom(replace(plain, alloc_stmt_id=None)))
    for uncertain in (named, unlocated, ProductLatticeVal.bottom()):
        assert classify_subscript_write(uncertain, None, intern) == (None, False)


@pytest.mark.parametrize("prefer_hamt", (False, True), ids=("cow", "hamt"))
def test_list_write_requires_current_empty_shape_for_a_guaranteed_failure(
    prefer_hamt: bool,
) -> None:
    if prefer_hamt and not is_c_hamt_available():
        pytest.skip("optional HAMT backend is unavailable")
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    site = StmtId(19)
    label = "builtins.list"
    descriptor = AtomDescriptor(AtomKind.INSTANCE, label, site, label)
    owner = intern.intern_atom(descriptor)
    exact = ProductLatticeVal.from_exact_atom
    recv = exact(owner)
    index = exact(intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "0", const_val=0)))
    payload = exact(intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "23", const_val=23)))
    shape_map: ImmutableMap[AtomId, TupleDisjVal] = ImmutableMap.empty(prefer_c_hamt=prefer_hamt)
    expected_backend = MapBackendKind.C_HAMT if prefer_hamt else MapBackendKind.SHARDED_CDICT
    assert shape_map.backend_kind() is expected_backend
    start = record_allocation(_original(), owner)
    start = replace(start, env_map=start.env_map.put((_SCOPE, "alias"), recv), tuple_map=shape_map)
    empty_shape = TupleDisjVal.from_elems((), _OPTIONS, norm)
    empty = replace(start, tuple_map=start.tuple_map.put(owner, empty_shape))
    extended = replace(
        empty,
        tuple_map=empty.tuple_map.put(owner, TupleDisjVal.from_elems((payload,), _OPTIONS, norm)),
    )
    alias = extended.env_map.get((_SCOPE, "alias"))
    assert alias is recv

    def classify(state: LocalExecState) -> tuple[FieldSlotKey | None, bool]:
        strong = can_strong_update(state, alias, None, index, False, intern)
        return classify_subscript_write(alias, strong, intern, state=state)

    native: list[int] = []
    native_alias = native
    with pytest.raises(IndexError):
        native_alias[0] = 99
    assert classify(empty) == (None, True)
    native += (23,)
    native_alias[0] = 99
    assert native is native_alias and native == [99]
    assert classify(extended) == (None, False)
    assert empty.tuple_map.get(owner) == empty_shape
    assert extended.tuple_map.backend_kind() is expected_backend
    assert empty.alloc_counts is extended.alloc_counts
    assert extended.alloc_counts.get(owner) is AllocCount.ONE

    for opts in (_OPTIONS, replace(_OPTIONS, max_tuple_alts=4)):
        conditional = join_local_states(empty, extended, norm, opts=opts)
        assert conditional is not None and conditional.tuple_map.get(owner) is not None
        assert classify(conditional) == (None, False)
        assert classify(widen_local_states(empty, extended, 6, norm, opts=opts)) == (None, False)
    assert join_local_states(empty, None, norm) is empty
    assert classify(narrow_local_states(extended, empty, norm, opts=_OPTIONS)) == (None, False)

    present_slot = FieldSlotKey(owner, "const_key", "0")
    heap_only = replace(
        start, heap_ver_map=start.heap_ver_map.put(present_slot, (payload, _events(20)))
    )
    assert classify(heap_only) == (None, False)
    one_sided = join_local_states(empty, heap_only, norm, opts=_OPTIONS)
    assert one_sided is not None and one_sided.tuple_map.get(owner) is None
    assert present_slot in one_sided.heap_ver_map
    assert classify(one_sided) == (None, False)

    escaped_value = ProductLatticeVal.from_open_port(
        intern.intern_port(OpenBoundaryPort(OpenPortKind.EXTERNAL_MUT, site, owner))
    )
    wildcard = FieldSlotKey(owner, "any_key", "*")
    escaped = replace(
        empty, heap_ver_map=empty.heap_ver_map.put(wildcard, (escaped_value, _events(21)))
    )
    assert classify(escaped) == (None, False)
    assert classify(weaken_allocations(empty)) == (None, False)
    assert classify(record_allocation(empty, owner)) == (None, False)
    assert classify(replace(empty, tuple_map=empty.tuple_map.put(owner, TupleDisjVal()))) == (
        None,
        False,
    )

    normalized_empty = TupleDisjVal(summary=TupleSummary((), ProductLatticeVal.bottom(), 0, 0))
    assert classify(replace(empty, tuple_map=empty.tuple_map.put(owner, normalized_empty))) == (
        None,
        True,
    )
    for opaque in (
        replace(descriptor, qualname="external"),
        replace(descriptor, alloc_stmt_id=None),
    ):
        other = intern.intern_atom(opaque)
        state = record_allocation(empty, other)
        state = replace(state, tuple_map=state.tuple_map.put(other, empty_shape))
        strong = can_strong_update(state, exact(other), None, index, False, intern)
        assert strong is not None
        assert classify_subscript_write(exact(other), strong, intern, state=state) == (None, False)


def _events(*sites: int) -> ImmutableSet[WriteEventId]:
    result: ImmutableSet[WriteEventId] = ImmutableSet.empty()
    for site in sites:
        result = result.add(WriteEventId(site))
    return result


@pytest.mark.parametrize("new_keys", (16, 17))
def test_heap_widening_folds_only_growing_key_families_and_preserves_sources(new_keys: int) -> None:
    norm = ConstantQuotientNormalizer(SessionInternTable())
    initial = FieldSlotKey(_OWNER, "const_key", "0")
    unrelated = FieldSlotKey(_OTHER, "const_key", "42")
    metadata = FieldSlotKey(_OWNER, "attr", "kind")
    env_slot = (_SCOPE, "value")
    before = replace(
        record_allocation(_original((StmtId(1), StmtId(2))), _OWNER),
        heap_ver_map=immutable_map_from_pairs(((initial, (_FIRST, _events(1))),)),
        env_map=immutable_map_from_pairs(((env_slot, _FIRST),)),
    )
    incoming = replace(
        before,
        path_guards=(StmtId(1), StmtId(3)),
        heap_ver_map=immutable_map_from_pairs(
            (
                *(
                    (FieldSlotKey(_OWNER, "const_key", str(i)), (_SECOND, _events(2, i + 10)))
                    for i in range(new_keys + 1)
                ),
                (unrelated, (_SECOND, _events(3))),
                (metadata, (_FIRST, _events(4))),
            )
        ),
        env_map=immutable_map_from_pairs(((env_slot, _SECOND),)),
    )
    before_delay = widen_local_states(before, incoming, 2, norm)
    widened = widen_local_states(before, incoming, 3, norm)
    assert before_delay.heap_ver_map.get(initial) == (_FIRST.join(_SECOND, norm), _events(1, 2, 10))
    assert widened.alloc_counts.get(_OWNER) is AllocCount.ONE
    assert widened.path_guards == (StmtId(1),)
    assert widened.env_map.get(env_slot) == _FIRST.join(_SECOND, norm)
    for key in (unrelated, metadata):
        assert widened.heap_ver_map.get(key) == incoming.heap_ver_map.get(key)
    if new_keys == 16:
        assert widened == before_delay
    else:
        wildcard = FieldSlotKey(_OWNER, "any_key", "*")
        assert widened.heap_ver_map.get(wildcard) == (
            _FIRST.join(_SECOND, norm),
            _events(1, 2, *range(10, new_keys + 11)),
        )
        assert initial not in widened.heap_ver_map and wildcard not in before_delay.heap_ver_map


def test_join_keeps_distinct_generator_resumptions_and_their_saved_bindings() -> None:
    norm = ConstantQuotientNormalizer(SessionInternTable())
    at_first = GenActivationPhase(
        GenPhaseKind.SUSPENDED, StmtId(10), immutable_map_from_pairs((("choice", _FIRST),))
    )
    at_second = GenActivationPhase(
        GenPhaseKind.SUSPENDED, StmtId(20), immutable_map_from_pairs((("choice", _SECOND),))
    )
    base = _original()
    before = replace(
        base, gen_phase_map=base.gen_phase_map.put(_OWNER, ImmutableSet.singleton(at_first))
    )
    after = replace(
        base, gen_phase_map=base.gen_phase_map.put(_OWNER, ImmutableSet.singleton(at_second))
    )
    joined = join_local_states(before, after, norm)
    assert joined is not None
    phases = joined.gen_phase_map.get(_OWNER)
    assert phases is not None and phases.to_tuple() == (at_first, at_second)
    assert {at_first, at_second} == set(phases.to_tuple())
    assert before.gen_phase_map.get(_OWNER) == ImmutableSet.singleton(at_first)


@pytest.mark.parametrize("prefer_c_hamt", [False, True])
def test_allocation_weakening_preserves_saturated_state(prefer_c_hamt: bool) -> None:
    entries = ((_OWNER, AllocCount.ONE), (_OTHER, AllocCount.OMEGA), (AtomId(10), AllocCount.ZERO))
    counts = immutable_map_from_pairs(entries, prefer_c_hamt=prefer_c_hamt)
    original = replace(_original((StmtId(11),)), alloc_counts=counts)
    weakened = weaken_allocations(original)
    expected = immutable_map_from_pairs((atom, count.sat_add(count)) for atom, count in entries)

    assert weakened == replace(original, alloc_counts=expected)
    assert weakened.alloc_counts.backend_kind() is expected.backend_kind()
    assert original.alloc_counts is counts and counts.items() == entries
    assert weaken_allocations(weakened) is weakened


class _SuperRoot:
    def work(self) -> tuple[str, ...]:
        return ("root",)

    @property
    def token(self) -> object:
        return self


class _SuperLeft(_SuperRoot):
    def work(self) -> tuple[str, ...]:
        return ("left", *super().work())


class _SuperRight(_SuperRoot):
    def work(self) -> tuple[str, ...]:
        return ("right", *super().work())


class _SuperDiamond(_SuperLeft, _SuperRight):
    def work(self) -> tuple[str, ...]:
        return ("diamond", *super().work())


_SuperFixture = tuple[
    LocalMetaInterpreter,
    StubSymbolIndexView,
    SessionInternTable,
    ConstantQuotientNormalizer,
    LocalExecState,
    dict[type[_SuperRoot], AtomId],
    AtomId,
]


@pytest.fixture
def super_state() -> _SuperFixture:
    native_classes = (_SuperRoot, _SuperLeft, _SuperRight, _SuperDiamond)
    meta, sym, intern = LocalMetaInterpreter(), StubSymbolIndexView(), SessionInternTable()
    norm, state = ConstantQuotientNormalizer(intern), _original()
    class_ids = {
        cls: intern.intern_atom(AtomDescriptor(AtomKind.CLASS, cls.__name__))
        for cls in native_classes
    }
    exact = ProductLatticeVal.from_exact_atom
    state = replace(
        state,
        env_map=immutable_map_from_pairs(
            ((_SCOPE, cls.__name__), exact(atom)) for cls, atom in class_ids.items()
        ),
    )
    span = SourceSpan("fixture.py", 1, 0, 1, 1)
    for i, cls in enumerate(native_classes, 1):
        sid, stmt = ScopeId(i), StmtId(i)
        defn = ir.IRFuncDef(StmtId(i + 10), span, "work", ScopeId(i + 20), False)
        sym.scope_units[sid] = ir.IRScopeUnit(
            sid,
            _SCOPE,
            ir.ScopeKind.CLASS,
            cls.__name__,
            "fixture",
            "fixture.py",
            None,
            (defn,),
            frozenset({"work"}),
            frozenset(),
            (),
            (),
        )
        base_names = tuple(base.__name__ for base in cls.__bases__ if base is not object)
        body = ir.IRClassDef(stmt, span, cls.__name__, sid, base_names, None)
        state = meta.materialize_metaclass_effects(
            class_ids[cls], body, state, sym, intern, norm, namespace_metadata_complete=True
        )
    recv = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "diamond instance", class_qualname="_SuperDiamond")
    )
    live_classes = state.live_class_map.put(recv, exact(class_ids[_SuperDiamond]).v_exact)
    return meta, sym, intern, norm, replace(state, live_class_map=live_classes), class_ids, recv


def test_super_strict_suffix_follows_native_diamond_and_keeps_receiver(
    super_state: _SuperFixture,
) -> None:
    meta, sym, intern, norm, state, class_ids, recv = super_state
    exact = ProductLatticeVal.from_exact_atom
    native = _SuperDiamond()
    make_super: Callable[[type, object], object] = super
    key = "work"
    assert native.work() == ("diamond", "left", "right", "root")
    shadow = (exact(recv), ImmutableSet.singleton(WriteEventId(StmtId(50))))
    state = replace(
        state, heap_ver_map=state.heap_ver_map.put(FieldSlotKey(recv, "attr", key), shadow)
    )
    for defining in (_SuperDiamond, _SuperLeft, _SuperRight):
        proxy, raises = meta.resolve_super(
            exact(class_ids[defining]), exact(recv), state, sym, intern, norm
        )
        assert not raises and proxy.is_closed_exact()
        assert len(proxy.all_known_atoms()) == 1
        desc = intern.get_atom(AtomId(next(iter(proxy.all_known_atoms()))))
        assert desc == AtomDescriptor(
            AtomKind.SUPER_PROXY,
            f"$super:{class_ids[defining]}:{class_ids[_SuperDiamond]}",
            class_qualname="builtins.super",
            receiver_atom=recv,
        )
        result, raises = meta.resolve_attribute_read(proxy, key, state, sym, intern, norm)
        method = getattr(make_super(defining, native), key)
        assert not raises and result.is_closed_exact()
        assert isinstance(method, MethodType) and method.__self__ is native
        expected = method.__func__.__qualname__.split(".")[-2:]
        descriptor = AtomDescriptor(AtomKind.BOUND_METHOD, ".".join(expected), receiver_atom=recv)
        assert result == exact(intern.intern_atom(descriptor))
    proxy, raises = meta.resolve_super(
        exact(class_ids[_SuperLeft]), exact(class_ids[_SuperDiamond]), state, sym, intern, norm
    )
    assert not raises
    method = getattr(make_super(_SuperLeft, _SuperDiamond), key)
    assert method is _SuperRight.work
    assert meta.resolve_attribute_read(proxy, key, state, sym, intern, norm) == (
        exact(intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "_SuperRight.work"))),
        False,
    )


def test_legacy_local_c3_callback_stops_before_unvisited_siblings() -> None:
    root, cyclic, unrelated = AtomId(1), AtomId(2), AtomId(3)
    graph = {root: (cyclic, unrelated), cyclic: (root,)}
    assert c3_linearize_mro(root, bases_lookup=graph.__getitem__) is None


def test_ordinary_lookup_keeps_native_nondata_descriptor_precedence(
    super_state: _SuperFixture,
) -> None:
    meta, sym, intern, norm, state, _, recv = super_state
    exact = ProductLatticeVal.from_exact_atom
    native = _SuperDiamond()
    key = "work"
    method = getattr(native, key)
    assert isinstance(method, MethodType) and method.__self__ is native
    qualname = method.__func__.__qualname__
    descriptor = AtomDescriptor(AtomKind.BOUND_METHOD, qualname, receiver_atom=recv)
    bound = exact(intern.intern_atom(descriptor))
    assert meta.resolve_attribute_read(exact(recv), key, state, sym, intern, norm) == (bound, False)

    native.__dict__[key] = 41
    assert getattr(native, key) == 41
    observed = exact(intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "41", const_val=41)))
    slot = FieldSlotKey(recv, "attr", key)
    shadow = observed, ImmutableSet.singleton(WriteEventId(StmtId(60)))
    updated = replace(state, heap_ver_map=state.heap_ver_map.put(slot, shadow))
    assert meta.resolve_attribute_read(exact(recv), key, updated, sym, intern, norm) == (
        observed,
        False,
    )


def test_super_requires_live_class_and_closed_namespace_writes(
    super_state: _SuperFixture,
) -> None:
    meta, sym, intern, norm, state, class_ids, recv = super_state
    exact = ProductLatticeVal.from_exact_atom
    left, right, runtime = (class_ids[c] for c in (_SuperLeft, _SuperRight, _SuperDiamond))
    proxy, raises = meta.resolve_super(exact(left), exact(recv), state, sym, intern, norm)
    assert not raises
    extra_port = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXTERNAL_MUT, StmtId(60), recv))
    known_open = exact(recv).join(ProductLatticeVal.from_open_port(extra_port), norm)
    bad_runtime_states = (
        replace(state, live_class_map=ImmutableMap.empty()),
        replace(
            state,
            live_class_map=state.live_class_map.put(
                recv, exact(left).join(exact(runtime), norm).v_exact
            ),
        ),
    )
    cases = tuple((current, exact(recv)) for current in bad_runtime_states)
    for current, owner in (*cases, (state, known_open)):
        result, raises = meta.resolve_super(exact(left), owner, current, sym, intern, norm)
        assert raises and result.omega_open and not result.all_known_atoms()
        if owner == known_open:
            assert result.omega_open.contains(extra_port)
    for field in (
        FieldSlotKey(right, "attr", "work"),
        FieldSlotKey(runtime, "attr", "__bases__"),
        FieldSlotKey(recv, "attr", "__class__"),
    ):
        old = state.heap_ver_map.get(field)
        value = old[0] if old is not None else exact(left)
        other_event = ImmutableSet.singleton(WriteEventId(StmtId(61)))
        changed = replace(state, heap_ver_map=state.heap_ver_map.put(field, (value, other_event)))
        result, raises = meta.resolve_attribute_read(proxy, "work", changed, sym, intern, norm)
        assert raises and result.omega_open and not result.all_known_atoms()
    for name in ("unknown", "__class__"):
        result, raises = meta.resolve_attribute_read(proxy, name, state, sym, intern, norm)
        assert raises and result.omega_open and not result.all_known_atoms()


def test_super_stops_at_an_original_but_unmaterialized_descriptor(
    super_state: _SuperFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    meta, sym, intern, norm, state, class_ids, recv = super_state

    def unavailable(_receiver: object) -> object:
        raise AttributeError("the first descriptor raised")

    monkeypatch.setattr(_SuperRight, "work", property(unavailable))
    with pytest.raises(AttributeError, match="the first descriptor raised"):
        _ = super(_SuperLeft, _SuperDiamond()).work

    exact = ProductLatticeVal.from_exact_atom
    proxy, raises = meta.resolve_super(
        exact(class_ids[_SuperLeft]), exact(recv), state, sym, intern, norm
    )
    assert not raises
    key = FieldSlotKey(class_ids[_SuperRight], "attr", "work")
    member = state.heap_ver_map.get(key)
    assert member is not None
    entry = ProductLatticeVal.bottom(), member[1]
    unmaterialized = replace(state, heap_ver_map=state.heap_ver_map.put(key, entry))
    result, raises = meta.resolve_attribute_read(proxy, "work", unmaterialized, sym, intern, norm)
    assert raises and result.omega_open and not result.all_known_atoms()


_HOOK_SPAN = SourceSpan("hooks.py", 1, 0)


def _hook_scope(
    sid: int, qualname: str, params: tuple[str, ...] | None, *stmts: ir.IRStmt
) -> ir.IRScopeUnit:
    kind = ir.ScopeKind.FUNCTION if params is not None else ir.ScopeKind.CLASS
    signature = None if params is None else ir.ParamSigSpec((), params, None, (), None, ())
    return ir.IRScopeUnit(
        ScopeId(sid),
        _SCOPE,
        kind,
        qualname,
        "hooks",
        "hooks.py",
        signature,
        stmts,
        frozenset(),
        frozenset(),
        (),
        (),
    )


def _run_native_namespace_hooks() -> tuple[int, str, str, int]:
    class RegistryMeta(type):
        @classmethod
        def __prepare__(
            cls, name: str, bases: tuple[type, ...], /, **options: object
        ) -> dict[str, object]:
            # A type namespace accepts a non-string key at runtime.
            return cast("dict[str, object]", {"prepared": 42, 1: "opaque key"})

    class NamedEntry:
        assigned_name: str

        def __set_name__(self, owner: type, name: str) -> None:
            self.assigned_name = name

    class Base:
        prepared: ClassVar[int]

        def __init_subclass__(cls) -> None:
            cls.prepared = 7

    entry = NamedEntry()

    class Child(Base, metaclass=RegistryMeta):
        member = entry
        computed = int("3")

    opaque = cast("Mapping[object, object]", Child.__dict__)[1]
    assert isinstance(opaque, str)
    return Child.prepared, entry.assigned_name, opaque, Child.computed


def _namespace_hook_index() -> tuple[ir.IRClassDef, StubSymbolIndexView]:
    span = _HOOK_SPAN
    preparation = _hook_scope(
        2,
        "hooks.RegistryMeta.__prepare__",
        ("meta", "name", "bases"),
        ir.IRAssignConst(StmtId(2), span, "$name", ir.LiteralKind.STR, "prepared"),
        ir.IRAssignConst(StmtId(3), span, "$initial", ir.LiteralKind.INT, 42),
        ir.IRAssignConst(StmtId(4), span, "$opaque_key", ir.LiteralKind.INT, 1),
        ir.IRAssignConst(StmtId(5), span, "$opaque_val", ir.LiteralKind.STR, "opaque key"),
        ir.IRAllocObj(
            StmtId(6),
            span,
            "$prepared",
            "dict",
            ("$initial", "$opaque_val"),
            ("$name", "$opaque_key"),
        ),
        ir.IRReturnStmt(StmtId(7), span, "$prepared"),
    )
    descriptor = _hook_scope(
        3,
        "hooks.NamedEntry.__set_name__",
        ("self", "owner", "name"),
        ir.IRCopyVar(StmtId(8), span, "$alias", "name"),
        ir.IRStoreAttr(StmtId(9), span, "self", "assigned_name", "$alias"),
    )
    post_class = _hook_scope(
        4,
        "hooks.Base.__init_subclass__",
        ("cls",),
        ir.IRAssignConst(StmtId(10), span, "$updated", ir.LiteralKind.INT, 7),
        ir.IRStoreAttr(StmtId(11), span, "cls", "prepared", "$updated"),
    )
    child = _hook_scope(
        1,
        "hooks.Child",
        None,
        ir.IRAssignConst(StmtId(12), span, "$arg", ir.LiteralKind.STR, "3"),
        ir.IRCallStmt(StmtId(13), span, "computed", "int", (("$arg", False),), ()),
    )
    scopes = (child, preparation, descriptor, post_class)
    defn = ir.IRClassDef(StmtId(1), span, "Child", child.scope_id, ("Base",), "RegistryMeta")
    return defn, StubSymbolIndexView(scope_units={scope.scope_id: scope for scope in scopes})


def test_class_hooks_publish_prepared_fields_and_a_subclass_write_with_distinct_sources() -> None:
    native_value, native_name, native_opaque_key, native_computed = _run_native_namespace_hooks()
    assert (native_value, native_name, native_opaque_key, native_computed) == (
        7,
        "member",
        "opaque key",
        3,
    )
    intern = SessionInternTable()
    exact = ProductLatticeVal.from_exact_atom
    class_id, meta_id, base_id = (
        intern.intern_atom(AtomDescriptor(AtomKind.CLASS, f"hooks.{name}"))
        for name in ("Child", "RegistryMeta", "Base")
    )
    descriptor = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "namespace entry", class_qualname="hooks.NamedEntry")
    )
    state = replace(
        _original(),
        env_map=immutable_map_from_pairs(
            (
                ((_SCOPE, "RegistryMeta"), exact(meta_id)),
                ((_SCOPE, "Base"), exact(base_id)),
                ((ScopeId(1), "member"), exact(descriptor)),
            )
        ),
    )
    defn, index = _namespace_hook_index()
    norm = ConstantQuotientNormalizer(intern)
    revised = LocalMetaInterpreter().materialize_metaclass_effects(
        class_id, defn, state, index, intern, norm
    )
    prepared = revised.heap_ver_map.get(FieldSlotKey(class_id, "attr", "prepared"))
    assert prepared is not None and prepared[1] == _events(6, 11)
    assert {intern.get_atom(AtomId(atom)).const_val for atom in prepared[0].v_exact} == {
        42,
        native_value,
    }
    named = revised.heap_ver_map.get(FieldSlotKey(descriptor, "attr", "assigned_name"))
    assert named is not None and named[1] == _events(9)
    assert tuple(intern.get_atom(AtomId(atom)).const_val for atom in named[0].v_exact) == (
        native_name,
    )
    wildcard = revised.heap_ver_map.get(FieldSlotKey(class_id, "any_key", "*"))
    computed = revised.heap_ver_map.get(FieldSlotKey(class_id, "attr", "computed"))
    assert wildcard is not None and wildcard[1] == _events(6, 13) and wildcard[0].omega_open
    assert computed is not None and computed[0].omega_open and not computed[0].v_exact
    assert FieldSlotKey(class_id, "attr", "$arg") not in revised.heap_ver_map
    assert not state.heap_ver_map


def _native_descriptor_slots() -> tuple[int, int, int, int]:
    class NonData:
        def __get__(self, owner: object, owner_type: type) -> int:
            return 13

    class Holder:
        nondata = NonData()

        @property
        def value(self) -> int:
            return 7

        def __getattr__(self, name: str) -> int:
            return 29

    inst = Holder()
    before = inst.nondata
    inst.__dict__.update(value=21, nondata=22)
    property_name = "value"
    with pytest.raises(AttributeError):
        setattr(inst, property_name, 100)
    fallback = inst.unknown
    del Holder.__getattr__
    with pytest.raises(AttributeError):
        assert inst.unknown
    return before, inst.value, inst.nondata, fallback


def _descriptor_state(
    intern: SessionInternTable,
) -> tuple[LocalExecState, AtomId, AtomId, AtomId, AtomId]:
    holder, nondata_cls = (
        intern.intern_atom(AtomDescriptor(AtomKind.CLASS, f"lookup.{name}"))
        for name in ("Holder", "NonData")
    )
    owner, prop, nondata = (
        intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, name, class_qualname=cls))
        for name, cls in (
            ("instance", "lookup.Holder"),
            ("property", "builtins.property"),
            ("nondata", "lookup.NonData"),
        )
    )
    get_hook, fallback = (
        intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, f"lookup.{name}"))
        for name in ("NonData.__get__", "Holder.__getattr__")
    )
    exact = ProductLatticeVal.from_exact_atom
    facts = (
        (holder, "__bases__", ProductLatticeVal.bottom()),
        (holder, "value", exact(prop)),
        (holder, "nondata", exact(nondata)),
        (holder, "__getattr__", exact(fallback)),
        (nondata_cls, "__bases__", ProductLatticeVal.bottom()),
        (nondata_cls, "__get__", exact(get_hook)),
    )
    state = replace(
        _original(),
        heap_ver_map=immutable_map_from_pairs(
            (FieldSlotKey(atom, "attr", attr), (value, _events(1))) for atom, attr, value in facts
        ),
    )
    return state, owner, holder, prop, nondata


def test_descriptor_precedence_and_getattr_keep_unreplayed_results_open() -> None:
    native_nondata, native_property, native_shadow, native_fallback = _native_descriptor_slots()
    intern = SessionInternTable()
    state, owner, holder, prop, nondata = _descriptor_state(intern)
    init = StubSymbolIndexView(), intern, ConstantQuotientNormalizer(intern)
    meta = LocalMetaInterpreter()
    recv = ProductLatticeVal.from_exact_atom(owner)
    for attribute in ("value", "nondata", "unknown"):
        value, may_error = meta.resolve_attribute_read(recv, attribute, state, *init)
        assert may_error and value.omega_open and not value.v_exact
    assert meta.has_intercepting_write_protocol(recv, "value", state, intern)
    assert not meta.has_intercepting_write_protocol(recv, "nondata", state, intern)

    def fact(number: int) -> ProductLatticeVal:
        return ProductLatticeVal.from_exact_atom(
            intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, repr(number), const_val=number))
        )

    # These results stand for supplied getter summaries. Without them the analysis abstains.
    completed = (
        (prop, "__get_result__", native_property),
        (nondata, "__get_result__", native_nondata),
        (owner, "__getattr_result__", native_fallback),
        (owner, "value", 21),
        (owner, "nondata", native_shadow),
    )
    heap = state.heap_ver_map
    for atom, attr, number in completed:
        heap = heap.put(FieldSlotKey(atom, "attr", attr), (fact(number), _events(2)))
    precise = replace(state, heap_ver_map=heap)
    heuristic = ProductLatticeVal(v_heur=recv.v_exact)
    for attr, expected in (
        ("value", native_property),
        ("nondata", native_shadow),
        ("unknown", native_fallback),
    ):
        assert meta.resolve_attribute_read(recv, attr, precise, *init) == (fact(expected), False)
        answer, error = meta.resolve_attribute_read(heuristic, attr, precise, *init)
        assert not error and answer.v_heur == fact(expected).v_exact and not answer.v_exact
    assert meta.has_intercepting_write_protocol(heuristic, "nondata", state, intern)
    no_fallback = heap.remove(FieldSlotKey(holder, "attr", "__getattr__"))
    missing = replace(precise, heap_ver_map=no_fallback)
    assert meta.resolve_attribute_read(recv, "unknown", missing, *init) == (
        ProductLatticeVal.bottom(),
        True,
    )


class _GetterBase:
    field = 50

    def __init__(self) -> None:
        self.field = 1


class _GetterOverride(_GetterBase):
    def __getattribute__(self, name: str) -> object:
        return 9 if name == "field" else super().__getattribute__(name)


class _GetterInherited(_GetterOverride):
    pass


class _GetterReset(_GetterOverride):
    __getattribute__ = object.__getattribute__


def _getter_facts(
    intern: SessionInternTable, cls: type[_GetterBase], *, quotient: bool
) -> tuple[LocalExecState, dict[type, AtomId], AtomId, ProductLatticeVal]:
    classes = {
        native: intern.intern_atom(AtomDescriptor(AtomKind.CLASS, f"getter.{native.__name__}"))
        for native in cls.__mro__
        if native is not object
    }
    exact = ProductLatticeVal.from_exact_atom
    qualname = f"getter.{cls.__name__}"
    descriptor = (
        AtomDescriptor(AtomKind.CLASS_REP, qualname, class_qualname=qualname)
        if quotient
        else AtomDescriptor(AtomKind.INSTANCE, "receiver", class_qualname=qualname)
    )
    owner = intern.intern_atom(descriptor)
    old = exact(intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "1", const_val=1)))
    class_value = exact(intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "50", const_val=50)))
    bases = (
        (
            FieldSlotKey(atom, "attr", "__bases__"),
            (
                exact(classes[native.__base__])
                if native.__base__ in classes
                else ProductLatticeVal.bottom(),
                _events(1),
            ),
        )
        for native, atom in classes.items()
    )
    fields = immutable_map_from_pairs(
        (
            *bases,
            (FieldSlotKey(owner, "attr", "field"), (old, _events(2))),
            (FieldSlotKey(classes[_GetterBase], "attr", "field"), (class_value, _events(1))),
        )
    )
    return replace(_original(), heap_ver_map=fields), classes, owner, old


@pytest.mark.parametrize(
    ("cls", "evidence", "native_result"),
    [
        (_GetterBase, "absent", 1),
        (_GetterBase, "instance-only", 1),
        (_GetterOverride, "indexed", 9),
        (_GetterInherited, "declared", 9),
        (_GetterInherited, "unknown", 9),
        (_GetterInherited, "heuristic", 9),
        (_GetterOverride, "quotient", 9),
        (_GetterReset, "builtin-reset", 1),
    ],
)
def test_local_getattribute_uses_class_precedence_without_closing_unmodeled_hooks(
    cls: type[_GetterBase], evidence: str, native_result: int
) -> None:
    instance = cls()
    intern = SessionInternTable()
    state, classes, owner, own_value = _getter_facts(intern, cls, quotient=evidence == "quotient")
    exact = ProductLatticeVal.from_exact_atom
    hook_name = "getter._GetterOverride.__getattribute__"
    hook = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, hook_name))
    index = StubSymbolIndexView()
    heap = state.heap_ver_map
    port = None
    if evidence == "instance-only":
        instance.__dict__["__getattribute__"] = lambda _: 99
        heap = heap.put(FieldSlotKey(owner, "attr", "__getattribute__"), (exact(hook), _events(3)))
    if _GetterOverride in classes:
        key = FieldSlotKey(classes[_GetterOverride], "attr", "__getattribute__")
        hook_value = exact(hook)
        if evidence == "unknown":
            port = intern.intern_port(OpenBoundaryPort(OpenPortKind.DYNAMIC_EVAL, StmtId(4), owner))
            hook_value = ProductLatticeVal.from_open_port(port)
        elif evidence == "heuristic":
            hook_value = ProductLatticeVal(v_heur=hook_value.v_exact)
        if evidence == "indexed":
            index.qualnames[hook_name] = hook
        else:
            heap = heap.put(key, (hook_value, _events(4)))
    if evidence == "builtin-reset":
        default = exact(
            intern.intern_atom(
                AtomDescriptor(AtomKind.BUILTIN_FUNC, "builtins.object.__getattribute__")
            )
        )
        heap = heap.put(
            FieldSlotKey(classes[cls], "attr", "__getattribute__"), (default, _events(5))
        )
    assert instance.field == native_result and cls.field == 50
    state = replace(state, heap_ver_map=heap)
    meta = LocalMetaInterpreter()
    init = index, intern, ConstantQuotientNormalizer(intern)
    answer, may_error = meta.resolve_attribute_read(exact(owner), "field", state, *init)
    if native_result == 1:
        assert answer == own_value and not may_error
    else:
        assert may_error and answer.omega_open and not answer.all_known_atoms()
    if port is not None:
        assert answer.omega_open.contains(port)
    class_answer, class_error = meta.resolve_attribute_read(
        exact(classes[cls]), "field", state, *init
    )
    assert not class_error and tuple(
        intern.get_atom(AtomId(atom)).const_val for atom in class_answer.v_exact
    ) == (50,)
