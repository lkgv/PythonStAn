"""CPython projection probes and soundness checks for folded tuple shapes."""

from __future__ import annotations

from dataclasses import replace
from itertools import product

import pytest

from pythonstan.graph.cfg_model import SourceSpan, StmtId
from pythonstan.tcb_core.ir_ops import IRUnpackSeq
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
    lattice_leq,
)
from pythonstan.tcb_core.local_refine.domains.tuple_seq_domain import (
    SubscriptOutcome,
    TupleDisjVal,
    TupleExact,
    TupleSummary,
    concat_tuples,
    eval_tuple_product_subscript,
    eval_tuple_subscript,
    eval_unpack_sequence,
    tracked_tuple_shape,
)
from pythonstan.tcb_core.options import AbstractInterpOptions, ContainerDomainLevel
from pythonstan.utils.immutable_map import immutable_map_from_pairs

_OPTS = AbstractInterpOptions()
_SPAN = SourceSpan("probe.py", 1, 0)


@pytest.fixture
def facts() -> tuple[SessionInternTable, ConstantQuotientNormalizer, tuple[ProductLatticeVal, ...]]:
    intern = SessionInternTable()
    values = tuple(
        ProductLatticeVal.from_exact_atom(
            intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, name))
        )
        for name in ("HandlerA", "HandlerB", "HandlerC", "HandlerD", "HandlerE")
    )
    return intern, ConstantQuotientNormalizer(intern), values


def _targets(before: int, after: int, starred: bool) -> IRUnpackSeq:
    return IRUnpackSeq(
        StmtId(1),
        _SPAN,
        tuple(f"before{i}" for i in range(before)),
        "star" if starred else None,
        tuple(f"after{i}" for i in range(after)),
        "source",
    )


@pytest.mark.parametrize("length", range(6))
def test_exact_index_and_slice_match_cpython(
    facts: tuple[SessionInternTable, ConstantQuotientNormalizer, tuple[ProductLatticeVal, ...]],
    length: int,
) -> None:
    _, norm, values = facts
    concrete = values[:length]
    abstract = TupleDisjVal.from_elems(concrete, _OPTS, norm)
    indices = (*range(-8, 8), True, False, 10**80, -(10**80))
    slices = tuple(
        slice(start, stop, step) for start, stop, step in product((None, -8, -1, 0, 2, 8), repeat=3)
    )
    for index in (*indices, *slices):
        result = eval_tuple_subscript(abstract, index, _OPTS, norm)
        try:
            actual = concrete[index]
        except (IndexError, ValueError) as error:
            assert result == SubscriptOutcome(None, frozenset({type(error)}))
        else:
            expected = TupleDisjVal((TupleExact(actual),)) if isinstance(actual, tuple) else actual
            assert result == SubscriptOutcome(expected)


def test_mandatory_zero_open_star_and_negative_index(
    facts: tuple[SessionInternTable, ConstantQuotientNormalizer, tuple[ProductLatticeVal, ...]],
) -> None:
    _, norm, elems = facts
    a, b = elems[:2]
    pair = TupleDisjVal.from_elems((a, b), _OPTS, norm)
    unpacked = eval_unpack_sequence(pair, _targets(1, 0, True), _OPTS, norm)
    assert unpacked.errors == frozenset()
    (binding,) = unpacked.normal
    assert binding.before == (a,)
    assert binding.star == TupleDisjVal((TupleExact((b,)),))
    assert binding.after == ()
    outcome = eval_tuple_subscript(pair, -1, _OPTS, norm)
    assert outcome == SubscriptOutcome(b)
    assert binding.before[0].is_closed_exact() and b.is_closed_exact()


@pytest.mark.parametrize("length", range(6))
def test_unpack_arity_and_middle_match_cpython(
    facts: tuple[SessionInternTable, ConstantQuotientNormalizer, tuple[ProductLatticeVal, ...]],
    length: int,
) -> None:
    _, norm, values = facts
    concrete = values[:length]
    value = TupleDisjVal.from_elems(concrete, _OPTS, norm)
    try:
        first, *mid, last = concrete
    except ValueError:
        result = eval_unpack_sequence(value, _targets(1, 1, True), _OPTS, norm)
        assert not result.normal and result.errors == {ValueError}
    else:
        result = eval_unpack_sequence(value, _targets(1, 1, True), _OPTS, norm)
        (bind,) = result.normal
        assert not result.errors
        assert (bind.before, bind.star, bind.after) == (
            (first,),
            TupleDisjVal((TupleExact(tuple(mid)),)),
            (last,),
        )

    for before, after in ((0, 0), (0, 2), (2, 0), (2, 2)):
        count = before + after
        for starred in (False, True):
            outcome = eval_unpack_sequence(value, _targets(before, after, starred), _OPTS, norm)
            fits = length >= count if starred else length == count
            assert bool(outcome.normal) == fits
            assert bool(outcome.errors) != fits
            if fits:
                (items,) = outcome.normal
                assert items.before == concrete[:before]
                assert items.after == concrete[length - after :]
                if starred:
                    assert items.star == TupleDisjVal(
                        (TupleExact(concrete[before : length - after]),)
                    )
                else:
                    assert items.star is None


def test_join_and_alternative_overflow_are_monotone(
    facts: tuple[SessionInternTable, ConstantQuotientNormalizer, tuple[ProductLatticeVal, ...]],
) -> None:
    intern, norm, values = facts
    a, b, c = values[:3]
    opts = replace(_OPTS, max_tuple_alts=2)
    first = TupleDisjVal.from_elems((a,), opts, norm)
    second = TupleDisjVal.from_elems((b, c), opts, norm)
    same_len = TupleDisjVal.from_elems((c,), opts, norm)
    third = TupleDisjVal.from_elems((c, a, b), opts, norm)
    merged = first.join(same_len, opts, norm)
    assert merged.exact_alts == (TupleExact((a.join(c, norm),)),)
    split = merged.join(second, opts, norm)
    assert len(split.exact_alts) == 2 and split.summary is None
    collapsed = split.join(third, opts, norm)
    assert collapsed.exact_alts == ()
    assert collapsed.summary == TupleSummary(
        (a.join(b, norm).join(c, norm),), a.join(b, norm).join(c, norm), 0, 2
    )

    for index in range(-5, 6):
        larger = eval_tuple_subscript(collapsed, index, opts, norm)
        for old in (split, third):
            smaller = eval_tuple_subscript(old, index, opts, norm)
            assert smaller.errors <= larger.errors
            if isinstance(smaller.normal, ProductLatticeVal):
                assert isinstance(larger.normal, ProductLatticeVal)
                assert lattice_leq(smaller.normal, larger.normal, intern)

    assert collapsed == third.join(second.join(merged, opts, norm), opts, norm)
    assert collapsed.join(collapsed, opts, norm) == collapsed
    stable = merged.join(merged, opts, norm)
    assert stable.widen(merged, opts, norm) == stable


def test_length_overflow_keeps_prefix_and_fixed_empty_or_failed_cases(
    facts: tuple[SessionInternTable, ConstantQuotientNormalizer, tuple[ProductLatticeVal, ...]],
) -> None:
    _, norm, elems = facts
    a, b, c, d = elems[:4]
    opts = replace(_OPTS, max_tuple_len_exact=2)
    exact_or_folded = TupleDisjVal.from_elems((a, b, c, d), opts, norm)
    cotail = c.join(d, norm)
    assert exact_or_folded.summary == TupleSummary((a, b), cotail, 2, 2)
    for i, expected in ((0, a), (1, b), (2, cotail), (-1, cotail), (-3, b), (-4, a)):
        assert eval_tuple_subscript(exact_or_folded, i, opts, norm) == SubscriptOutcome(expected)
    for i in (-5, 4):
        assert eval_tuple_subscript(exact_or_folded, i, opts, norm) == SubscriptOutcome(
            None, frozenset({IndexError})
        )
    reverse_prefix = eval_tuple_subscript(exact_or_folded, slice(1, None, -1), opts, norm)
    assert reverse_prefix == SubscriptOutcome(TupleDisjVal((TupleExact((b, a)),)))
    empty = eval_tuple_subscript(exact_or_folded, slice(3, 2), opts, norm)
    assert empty == SubscriptOutcome(TupleDisjVal((TupleExact(()),)))
    wide = eval_tuple_subscript(exact_or_folded, slice(None, None, -1), opts, norm)
    assert wide == SubscriptOutcome(
        TupleDisjVal(summary=TupleSummary((cotail, cotail), a.join(b, norm), 2, 2))
    )
    split = exact_or_folded.join(TupleDisjVal((TupleExact((a,)),)), opts, norm)
    assert len(split.exact_alts) == 1 and split.summary == exact_or_folded.summary


def test_summary_unpack_can_succeed_and_fail_with_refined_after_values(
    facts: tuple[SessionInternTable, ConstantQuotientNormalizer, tuple[ProductLatticeVal, ...]],
) -> None:
    _, norm, elems = facts
    a, b, c = elems[:3]
    value = TupleDisjVal(summary=TupleSummary((a, b), c, 0, 2))
    outcome = eval_unpack_sequence(value, _targets(1, 2, True), _OPTS, norm)
    assert outcome.errors == {ValueError}
    (normal,) = outcome.normal
    assert normal.before == (a,)
    assert normal.after == (b.join(c, norm), c)
    assert normal.star == TupleDisjVal(summary=TupleSummary((), b.join(c, norm), 0, 1))
    no_star = eval_unpack_sequence(value, _targets(1, 2, False), _OPTS, norm)
    (exact_count,) = no_star.normal
    assert no_star.errors == {ValueError}
    assert exact_count.before == (a,) and exact_count.after == (b, c)
    assert exact_count.star is None
    definitely_fails = eval_unpack_sequence(value, _targets(1, 4, True), _OPTS, norm)
    assert not definitely_fails.normal and definitely_fails.errors == {ValueError}
    fallback = eval_tuple_subscript(value, slice(None, None, -1), _OPTS, norm)
    assert fallback == SubscriptOutcome(
        TupleDisjVal(summary=TupleSummary((), a.join(b, norm).join(c, norm), 0, 4))
    )


def test_concat_and_widen_keep_open_evidence_and_upper_bound(
    facts: tuple[SessionInternTable, ConstantQuotientNormalizer, tuple[ProductLatticeVal, ...]],
) -> None:
    intern, norm, elems = facts
    a, b, c = elems[:3]
    open_value = ProductLatticeVal.from_open_port(
        intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, StmtId(2))),
    )
    opts = replace(_OPTS, max_tuple_len_exact=2)
    left = TupleDisjVal.from_elems((a,), opts, norm)
    right = TupleDisjVal.from_elems((b, open_value), opts, norm)
    merged = concat_tuples(left, right, opts, norm)
    assert merged.summary == TupleSummary((a, b), open_value, 1, 1)
    suffix = concat_tuples(merged, TupleDisjVal((TupleExact((c,)),)), opts, norm)
    assert suffix.summary == TupleSummary((a, b), c.join(open_value, norm), 2, 2)
    widened = merged.widen(suffix, opts, norm)
    assert widened.summary == TupleSummary((a, b), c.join(open_value, norm), 1, None)
    future = eval_tuple_subscript(widened, -8, opts, norm)
    assert future == SubscriptOutcome(
        a.join(b, norm).join(c, norm).join(open_value, norm), frozenset({IndexError})
    )
    assert widened.widen(suffix, opts, norm) == widened
    combined = concat_tuples(left, widened, opts, norm)
    assert combined.summary is not None and combined.summary.max_tail is None
    assert concat_tuples(TupleDisjVal(), widened, opts, norm) == TupleDisjVal()


def test_coarse_option_and_type_errors_keep_unreachable_distinct(
    facts: tuple[SessionInternTable, ConstantQuotientNormalizer, tuple[ProductLatticeVal, ...]],
) -> None:
    _, norm, elems = facts
    a, b = elems[:2]
    coarse = replace(_OPTS, container_domain_level=ContainerDomainLevel.HEAP_SLOTS_ONLY)
    pair = TupleDisjVal.from_elems((a, b), coarse, norm)
    assert pair.summary == TupleSummary((), a.join(b, norm), 2, 2)
    assert eval_tuple_subscript(pair, -1, coarse, norm) == SubscriptOutcome(a.join(b, norm))
    assert eval_tuple_subscript(pair, "key", coarse, norm) == SubscriptOutcome(
        None, frozenset({TypeError})
    )
    invalid = eval_tuple_subscript(pair, slice("invalid"), coarse, norm)
    assert invalid.errors == {TypeError} and invalid.normal is None
    assert eval_tuple_subscript(TupleDisjVal(), "key", coarse, norm) == SubscriptOutcome(None)
    assert eval_unpack_sequence(TupleDisjVal(), _targets(0, 0, True), coarse, norm).normal == ()


def test_variable_length_summary_preserves_stable_slice_prefix(
    facts: tuple[SessionInternTable, ConstantQuotientNormalizer, tuple[ProductLatticeVal, ...]],
) -> None:
    _, norm, elems = facts
    a, b, c, d = elems[:4]
    value = TupleDisjVal(summary=TupleSummary((a, b, c), d))
    head = eval_tuple_subscript(value, slice(None, 2), _OPTS, norm)
    assert head == SubscriptOutcome(TupleDisjVal((TupleExact((a, b)),)))
    middle = eval_tuple_subscript(value, slice(1, -1), _OPTS, norm)
    assert middle == SubscriptOutcome(TupleDisjVal(summary=TupleSummary((b,), c.join(d, norm))))
    unbounded = eval_tuple_subscript(value, slice(None, None, -2), _OPTS, norm)
    assert unbounded == SubscriptOutcome(
        TupleDisjVal(summary=TupleSummary((), a.join(b, norm).join(c, norm).join(d, norm)))
    )
    assert eval_tuple_subscript(value, 3, _OPTS, norm) == SubscriptOutcome(
        d, frozenset({IndexError})
    )


def test_invalid_summary_bounds_are_rejected(
    facts: tuple[SessionInternTable, ConstantQuotientNormalizer, tuple[ProductLatticeVal, ...]],
) -> None:
    _, _, elems = facts
    with pytest.raises(ValueError, match="tail bounds"):
        TupleSummary((), elems[0], -1)
    with pytest.raises(ValueError, match="tail bounds"):
        TupleSummary((), elems[0], 2, 1)


def test_user_index_protocol_is_left_for_transfer(
    facts: tuple[SessionInternTable, ConstantQuotientNormalizer, tuple[ProductLatticeVal, ...]],
) -> None:
    _, norm, elems = facts

    class Last:
        def __index__(self) -> int:
            return -1

    concrete = elems[:2]
    pair = TupleDisjVal.from_elems(concrete, _OPTS, norm)
    external = Last()
    assert concrete[external] == elems[1]
    assert concrete[slice(external)] == (elems[0],)
    expected = SubscriptOutcome(None, needs_index_protocol=True)
    assert eval_tuple_subscript(pair, external, _OPTS, norm) == expected
    assert eval_tuple_subscript(pair, slice(external), _OPTS, norm) == expected


def test_tuple_iteration_support_keeps_prefix_tail_and_empty_alternatives(
    facts: tuple[SessionInternTable, ConstantQuotientNormalizer, tuple[ProductLatticeVal, ...]],
) -> None:
    _, norm, (first, second, tail, unavailable, _) = facts
    exact = TupleDisjVal((TupleExact(()), TupleExact((first, second))))
    assert exact.element_support(norm) == first.join(second, norm)
    bounded = TupleDisjVal(summary=TupleSummary((first,), tail, min_tail=1, max_tail=2))
    assert bounded.element_support(norm) == first.join(tail, norm)
    exhausted = TupleDisjVal(summary=TupleSummary((), unavailable, min_tail=0, max_tail=0))
    assert exhausted.element_support(norm) == ProductLatticeVal.bottom()


def test_tuple_product_projection_requires_a_known_shape_and_builtin_key(
    facts: tuple[SessionInternTable, ConstantQuotientNormalizer, tuple[ProductLatticeVal, ...]],
) -> None:
    intern, norm, (first, second, unknown, *_) = facts
    owner = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "tuple"))
    shapes = immutable_map_from_pairs(((owner, TupleDisjVal((TupleExact((first, second)),))),))
    exact = ProductLatticeVal.from_exact_atom(owner)
    shape = tracked_tuple_shape(shapes, exact, _OPTS, norm)
    assert shape is not None
    assert tracked_tuple_shape(shapes, exact.join(unknown, norm), _OPTS, norm) is None
    key = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "-1", const_val=-1))
    result = eval_tuple_product_subscript(
        shape, ProductLatticeVal.from_exact_atom(key), intern, _OPTS, norm
    )
    assert result == SubscriptOutcome(second)
    missing = ProductLatticeVal.from_exact_atom(AtomId(next(iter(unknown.v_exact))))
    assert eval_tuple_product_subscript(shape, missing, intern, _OPTS, norm) is None
