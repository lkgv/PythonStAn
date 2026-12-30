"""Verify dictionary presence, mutation, caps, and partial view projections."""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import product

import pytest

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.lattice.intern_table import (
    NONE_ATOM_ID,
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal as Val,
)
from pythonstan.tcb_core.local_refine.domains.dict_view_domain import (
    DictMapVal,
    DictSlotEntry,
    DictViewState,
    KeySig,
    Presence,
    project_live_view_elements,
)
from pythonstan.tcb_core.local_refine.domains.tuple_seq_domain import TupleExact
from pythonstan.tcb_core.options import AbstractInterpOptions, ContainerDomainLevel
from pythonstan.utils.immutable_map import ImmutableMap, immutable_map_from_pairs


@dataclass
class _Domain:
    opts: AbstractInterpOptions = field(default_factory=AbstractInterpOptions)
    intern: SessionInternTable = field(default_factory=SessionInternTable)
    norm: ConstantQuotientNormalizer = field(init=False)

    def __post_init__(self) -> None:
        self.norm = ConstantQuotientNormalizer(self.intern)

    def arg(self, item: str | int | bool) -> tuple[KeySig, Val]:
        if isinstance(item, str):
            kind = AtomKind.CONST_STR
        else:
            kind = AtomKind.CONST_BOOL if isinstance(item, bool) else AtomKind.CONST_INT
        atom = self.intern.intern_atom(AtomDescriptor(kind, repr(item), const_val=item))
        signature = KeySig.from_atom(atom, self.intern)
        assert signature is not None
        return signature, Val.from_exact_atom(atom)

    def value(self, item: str | int | bool) -> Val:
        return self.arg(item)[1]

    def store(self, state: DictMapVal, key: str | int | bool, value: str) -> DictMapVal:
        sign, original = self.arg(key)
        return state.store(sign, original, self.value(value), self.opts, self.norm)


def test_presence_join_and_meet_are_the_four_element_lattice() -> None:
    meaning = {
        Presence.BOT: set(),
        Presence.PRESENT: {True},
        Presence.ABSENT: {False},
        Presence.MAY: {True, False},
    }
    for first, second in product(Presence, repeat=2):
        assert meaning[first.join(second)] == meaning[first] | meaning[second]
        assert meaning[first.meet(second)] == meaning[first] & meaning[second]
        for extra in Presence:
            if meaning[first] <= meaning[second]:
                assert meaning[first.join(extra)] <= meaning[second.join(extra)]
                assert meaning[first.meet(extra)] <= meaning[second.meet(extra)]


def test_signature_tracks_identity_and_python_equal_bool_and_int_tuple_parts() -> None:
    dom = _Domain()
    for atom_kind, signature_kind in ((AtomKind.CLASS, "class"), (AtomKind.FUNCTION, "callable")):
        left, right = [
            dom.intern.intern_atom(AtomDescriptor(atom_kind, "qualified.same", StmtId(i)))
            for i in (11, 12)
        ]
        assert KeySig.from_atom(left, dom.intern) != KeySig.from_atom(right, dom.intern)
        key = KeySig.from_atom(left, dom.intern)
        assert key is not None and key.kind == signature_kind and key.payload == left
    assert dom.arg(True)[0] == dom.arg(1)[0]
    key_a = KeySig.from_tuple(TupleExact((dom.value(True), dom.value("one"))), dom.intern)
    key_b = KeySig.from_tuple(TupleExact((dom.value(1), dom.value("one"))), dom.intern)
    assert key_a == key_b and key_a is not None and key_a.kind == "tuple"
    assert key_a != dom.arg("one")[0]


def test_invalid_or_unknown_keys_are_not_forged_exact() -> None:
    dom = _Domain()
    with pytest.raises(TypeError, match="Invalid payload"):
        KeySig("tuple", "not a tuple")
    assert KeySig.from_atom(NONE_ATOM_ID, dom.intern) is None
    none = Val.from_exact_atom(NONE_ATOM_ID)
    amb = dom.value("first").join(dom.value("second"), dom.norm)
    port = dom.intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, StmtId(42)))
    other = dom.value("first").join(Val.from_open_port(port), dom.norm)
    for element in (Val.bottom(), none, amb, other):
        assert KeySig.from_tuple(TupleExact((element,)), dom.intern) is None
    impossible = DictSlotEntry(Presence.BOT, none, none)
    assert impossible.value == impossible.key_value == Val.bottom()


def test_overwrite_keeps_first_equal_key_object_and_excludes_default() -> None:
    dom = _Domain()
    initial = dom.store(DictMapVal.empty(), True, "old")
    known = dom.store(initial, 1, "new")
    sign = dom.arg(1)[0]
    default = Val.from_exact_atom(NONE_ATOM_ID)
    assert known.lookup_getitem(sign, dom.norm) == (dom.value("new"), Presence.PRESENT)
    assert known.lookup_get_with_default(sign, default, dom.norm) == dom.value("new")
    assert project_live_view_elements(known, "keys", dom.intern, dom.norm) == (dom.value(True),)
    assert initial.lookup_getitem(sign, dom.norm)[0] == dom.value("old")
    state = DictMapVal.empty().apply_update(initial, dom.opts, dom.norm)
    state = state.apply_update(dom.store(DictMapVal.empty(), 1, "new"), dom.opts, dom.norm)
    assert state == known


def test_weak_store_and_branch_join_keep_absence_and_old_values() -> None:
    dom = _Domain()
    sign, original = dom.arg("key")
    empty = DictMapVal.empty()
    first = dom.value("first")
    second = dom.value("second")
    possibly = empty.store(sign, original, first, dom.opts, dom.norm, strong=False)
    assert possibly.lookup_getitem(sign, dom.norm) == (first, Presence.MAY)
    guaranteed = empty.store(sign, original, first, dom.opts, dom.norm)
    merged = guaranteed.store(sign, original, second, dom.opts, dom.norm, strong=False)
    combined = first.join(second, dom.norm)
    assert merged.lookup_getitem(sign, dom.norm) == (combined, Presence.PRESENT)
    assert guaranteed.join(empty, dom.opts, dom.norm) == possibly
    assert empty.lookup_getitem(sign, dom.norm) == (Val.bottom(), Presence.ABSENT)


def test_setdefault_and_pop_follow_known_maybe_and_missing_branches() -> None:
    dom = _Domain()
    sign, key = dom.arg("key")
    missing = dom.value("default")
    active = dom.value("value")
    empty = DictMapVal.empty()
    known, result = empty.apply_setdefault(sign, key, active, dom.opts, dom.norm)
    assert result == active
    assert known.apply_setdefault(sign, key, missing, dom.opts, dom.norm) == (known, active)
    maybe = known.join(empty, dom.opts, dom.norm)
    mixed, result = maybe.apply_setdefault(sign, key, missing, dom.opts, dom.norm)
    assert result == active.join(missing, dom.norm)
    assert mixed.lookup_getitem(sign, dom.norm) == (result, Presence.PRESENT)

    removed, result, prior = known.apply_pop(sign, dom.norm, missing)
    assert result == active and prior is Presence.PRESENT
    assert removed.lookup_getitem(sign, dom.norm) == (Val.bottom(), Presence.ABSENT)
    assert empty.apply_pop(sign, dom.norm) == (empty, Val.bottom(), Presence.ABSENT)
    assert empty.apply_pop(sign, dom.norm, missing) == (empty, missing, Presence.ABSENT)
    weak, _, presence = known.apply_pop(sign, dom.norm, strong=False)
    assert presence is Presence.PRESENT
    assert weak.lookup_getitem(sign, dom.norm) == (active, Presence.MAY)
    unknown, result, prior = known.apply_pop(None, dom.norm, missing)
    assert result == active.join(missing, dom.norm) and prior is Presence.MAY
    assert unknown.lookup_getitem(sign, dom.norm) == (active, Presence.MAY)


def test_unknown_write_and_part_budget_preserve_all_evidence() -> None:
    dom = _Domain(AbstractInterpOptions(max_dict_parts=1))
    empty = DictMapVal.empty()
    sign_a, key_a = dom.arg("a")
    sign_b, key_b = dom.arg("b")
    item_a, item_b = dom.value("first"), dom.value("second")
    a = empty.store(sign_a, key_a, item_a, dom.opts, dom.norm)
    b = empty.store(sign_b, key_b, item_b, dom.opts, dom.norm)

    for overflow in (
        a.store(sign_b, key_b, item_b, dom.opts, dom.norm),
        a.join(b, dom.opts, dom.norm),
        a.apply_update(b, dom.opts, dom.norm),
    ):
        assert len(overflow.entries) <= 1
        assert overflow.unknown_key_val == item_a.join(item_b, dom.norm)
        assert overflow.unknown_key_domain == key_a.join(key_b, dom.norm)
        assert overflow.lookup_getitem(sign_a, dom.norm)[1] is Presence.MAY
        explicit = dom.store(overflow, "a", "later")
        assert explicit.lookup_getitem(sign_a, dom.norm) == (dom.value("later"), Presence.PRESENT)

    uncertain = a.store(None, key_b, item_b, dom.opts, dom.norm)
    assert uncertain.lookup_getitem(sign_a, dom.norm) == (
        item_a.join(item_b, dom.norm),
        Presence.PRESENT,
    )
    assert uncertain.lookup_getitem(sign_b, dom.norm) == (item_b, Presence.MAY)


def test_update_distinguishes_later_tombstone_and_maybe_partition() -> None:
    dom = _Domain()
    empty = DictMapVal.empty()
    signature, _ = dom.arg("a")
    old = dom.store(empty, "a", "old")
    updated = dom.store(empty, "a", "next")
    other_key = dom.value("external")
    wild = dom.value("wild")
    rhs = updated.store(None, other_key, wild, dom.opts, dom.norm)
    dropped, _, _ = rhs.apply_pop(signature, dom.norm)
    result = old.apply_update(dropped, dom.opts, dom.norm)
    assert result.lookup_getitem(signature, dom.norm) == (dom.value("old"), Presence.PRESENT)
    merged = old.apply_update(updated.join(empty, dom.opts, dom.norm), dom.opts, dom.norm)
    expected = dom.value("old").join(dom.value("next"), dom.norm)
    assert merged.lookup_getitem(signature, dom.norm) == (expected, Presence.PRESENT)


def test_view_distinguishes_empty_owner_and_opens_missing_projected_components() -> None:
    dom = _Domain()
    owner = dom.intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "dict"))
    view = DictViewState(owner, "items")
    stores: ImmutableMap[AtomId, DictMapVal] = ImmutableMap.empty()
    assert view.project(stores, dom.intern, dom.norm) is None
    assert view.project(stores.put(owner, DictMapVal.empty()), dom.intern, dom.norm) == ()
    slot = DictSlotEntry(Presence.PRESENT, Val.bottom(), dom.value("some"))
    mapping = DictMapVal(
        immutable_map_from_pairs(((KeySig("str", "some"), slot),)),
        unknown_key_val=dom.value("unpartitioned"),
    )
    result = view.project(stores.put(owner, mapping), dom.intern, dom.norm)
    assert result is not None
    known, residual = result
    assert isinstance(known, TupleExact) and isinstance(residual, TupleExact)
    assert known.elems[0] == dom.value("some") and not known.elems[1].is_closed_exact()
    assert not residual.elems[0].is_closed_exact() and residual.elems[1] == dom.value(
        "unpartitioned"
    )
    values = project_live_view_elements(mapping, "values", dom.intern, dom.norm)
    assert values == (known.elems[1], residual.elems[1])


def test_heap_only_mode_retains_residual_without_exact_partitions() -> None:
    dom = _Domain(
        AbstractInterpOptions(container_domain_level=ContainerDomainLevel.HEAP_SLOTS_ONLY)
    )
    sign, original = dom.arg("part")
    value = dom.value("value")
    coarse = DictMapVal.empty().store(sign, original, value, dom.opts, dom.norm)
    assert not coarse.entries
    assert (coarse.unknown_key_val, coarse.unknown_key_domain) == (value, original)
    assert coarse.lookup_getitem(sign, dom.norm) == (value, Presence.MAY)
    precise_opts = AbstractInterpOptions(
        container_domain_level=ContainerDomainLevel.EXACT_TUPLE_AND_DICT_PARTS,
    )
    exact = DictMapVal.empty().store(sign, original, value, precise_opts, dom.norm)
    assert exact.lookup_getitem(sign, dom.norm) == (value, Presence.PRESENT)
    assert exact.join(coarse, dom.opts, dom.norm) == coarse
    assert coarse.apply_update(exact, dom.opts, dom.norm) == coarse


def test_fresh_literal_dict_adapter_keeps_late_value_and_rejects_user_hash() -> None:
    domain = _Domain()
    first, late = domain.value("first"), domain.value("late")
    true, one = domain.value(True), domain.value(1)
    result = DictMapVal.from_literal_pairs(
        ((true, first), (one, late)), domain.opts, domain.norm, domain.intern
    )
    assert result is not None
    key = KeySig.from_builtin_value(true, domain.intern)
    assert result.lookup_getitem(key, domain.norm) == (late, Presence.PRESENT)
    user = domain.intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "project.MetaKey"))
    assert (
        DictMapVal.from_literal_pairs(
            ((Val.from_exact_atom(user), first),), domain.opts, domain.norm, domain.intern
        )
        is None
    )
