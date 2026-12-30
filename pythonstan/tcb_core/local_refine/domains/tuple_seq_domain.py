"""Finite tuple shapes and conservative sequence operations."""

from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import chain
from typing import TYPE_CHECKING, TypeAlias

from pythonstan.tcb_core.lattice.intern_table import AtomId, AtomKind
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.options import AbstractInterpOptions, ContainerDomainLevel

if TYPE_CHECKING:
    from collections.abc import Iterable

    from pythonstan.tcb_core.ir_ops import IRUnpackSeq
    from pythonstan.tcb_core.lattice.intern_table import SessionInternTable
    from pythonstan.tcb_core.lattice.product_lattice import ConstantQuotientNormalizer
    from pythonstan.utils.immutable_map import ImmutableMap


@dataclass(frozen=True, slots=True)
class TupleExact:
    """An exact number of positional product values."""

    elems: tuple[ProductLatticeVal, ...]


@dataclass(frozen=True, slots=True)
class TupleSummary:
    """Fixed prefix and a homogeneous tail with inclusive length bounds."""

    prefix: tuple[ProductLatticeVal, ...]
    rest: ProductLatticeVal
    min_tail: int = 0
    max_tail: int | None = None

    def __post_init__(self) -> None:
        if self.min_tail < 0 or (self.max_tail is not None and self.max_tail < self.min_tail):
            raise ValueError("invalid tuple summary tail bounds")


Shape: TypeAlias = TupleExact | TupleSummary


def _prefix(shape: Shape) -> tuple[ProductLatticeVal, ...]:
    return shape.elems if isinstance(shape, TupleExact) else shape.prefix


def _tail(shape: Shape) -> tuple[ProductLatticeVal, ...]:
    return (shape.rest,) if isinstance(shape, TupleSummary) and shape.max_tail != 0 else ()


def _length(shape: Shape) -> tuple[int, int | None]:
    if isinstance(shape, TupleExact):
        return len(shape.elems), len(shape.elems)
    size = len(shape.prefix)
    return size + shape.min_tail, None if shape.max_tail is None else size + shape.max_tail


def _join(
    values: Iterable[ProductLatticeVal], norm: ConstantQuotientNormalizer
) -> ProductLatticeVal:
    result = ProductLatticeVal.bottom()
    for value in values:
        result = result.join(value, norm)
    return result


def _cap(opts: AbstractInterpOptions) -> int:
    if opts.container_domain_level is ContainerDomainLevel.HEAP_SLOTS_ONLY:
        return 0
    return opts.max_tuple_len_exact


def _summary(
    prefix: tuple[ProductLatticeVal, ...],
    rest: ProductLatticeVal,
    low: int,
    high: int | None,
) -> TupleSummary:
    size = len(prefix)
    return TupleSummary(prefix, rest, low - size, None if high is None else high - size)


def _collapse(
    shapes: tuple[Shape, ...], cap: int, norm: ConstantQuotientNormalizer
) -> TupleSummary:
    prefixes = tuple(map(_prefix, shapes))
    common = min(cap, min(map(len, prefixes)))
    prefix = tuple(
        _join(column, norm) for column in zip(*(p[:common] for p in prefixes), strict=True)
    )
    rest = _join(
        chain.from_iterable(p[common:] + _tail(s) for p, s in zip(prefixes, shapes, strict=True)),
        norm,
    )
    lows, highs = zip(*map(_length, shapes), strict=True)
    high = max((h for h in highs if h is not None), default=0)
    return _summary(prefix, rest, min(lows), None if None in highs else high)


@dataclass(frozen=True, slots=True)
class TupleDisjVal:
    """Bounded disjunction of exact lengths with a summary for folded shapes."""

    exact_alts: tuple[TupleExact, ...] = ()
    summary: TupleSummary | None = None

    def _shapes(self) -> tuple[Shape, ...]:
        return self.exact_alts if self.summary is None else (*self.exact_alts, self.summary)

    @classmethod
    def from_elems(
        cls,
        elems: tuple[ProductLatticeVal, ...],
        opts: AbstractInterpOptions,
        norm: ConstantQuotientNormalizer,
    ) -> TupleDisjVal:
        """Construct a tuple from positional operands under the active budgets."""
        return _bounded((TupleExact(elems),), opts, norm)

    def element_support(self, norm: ConstantQuotientNormalizer) -> ProductLatticeVal:
        """Join all elements that iteration can yield from these shapes."""
        return _join(
            (value for shape in self._shapes() for value in (*_prefix(shape), *_tail(shape))), norm
        )

    def join(
        self, other: TupleDisjVal, opts: AbstractInterpOptions, norm: ConstantQuotientNormalizer
    ) -> TupleDisjVal:
        """Union shapes, merging equal lengths pointwise."""
        return _bounded(self._shapes() + other._shapes(), opts, norm)

    def widen(
        self, other: TupleDisjVal, opts: AbstractInterpOptions, norm: ConstantQuotientNormalizer
    ) -> TupleDisjVal:
        """Drop a growing summary upper bound."""
        joined = self.join(other, opts, norm)
        if self.summary is None or joined.summary is None:
            return joined
        old, new = _length(self.summary)[1], _length(joined.summary)[1]
        if old is not None and new is not None and old < new:
            return replace(joined, summary=replace(joined.summary, max_tail=None))
        return joined


def _bounded(
    shapes: Iterable[Shape], opts: AbstractInterpOptions, norm: ConstantQuotientNormalizer
) -> TupleDisjVal:
    cap = _cap(opts)
    exact: dict[int, TupleExact] = {}
    summaries: list[Shape] = []
    for shape in shapes:
        if cap and isinstance(shape, TupleExact) and len(shape.elems) <= opts.max_tuple_len_exact:
            size = len(shape.elems)
            previous = exact.get(size)
            if previous is not None:
                shape = TupleExact(
                    tuple(a.join(b, norm) for a, b in zip(previous.elems, shape.elems, strict=True))
                )
            exact[size] = shape
        else:
            summaries.append(shape)
    if len(exact) > opts.max_tuple_alts or any(_length(s)[0] <= cap for s in summaries):
        summaries.extend(exact.values())
        exact.clear()
    folded = _collapse(tuple(summaries), cap, norm) if summaries else None
    return TupleDisjVal(tuple(exact[k] for k in sorted(exact)), folded)


@dataclass(frozen=True, slots=True)
class SubscriptOutcome:
    """A successful value or slice plus independently possible exceptions."""

    normal: ProductLatticeVal | TupleDisjVal | None
    errors: frozenset[type[Exception]] = frozenset()
    needs_index_protocol: bool = False


def _at(
    prefix: tuple[ProductLatticeVal, ...], index: int, rest: ProductLatticeVal
) -> ProductLatticeVal:
    return prefix[index] if index < len(prefix) else rest


def _index(
    shape: Shape, index: int, norm: ConstantQuotientNormalizer
) -> tuple[ProductLatticeVal | None, bool]:
    low, high = _length(shape)
    required = -index if index < 0 else index + 1
    if high is not None and high < required:
        return None, True
    if isinstance(shape, TupleExact):
        return shape.elems[index], False
    if index >= 0:
        return _at(shape.prefix, index, shape.rest), low < required
    start = max(0, low + index)
    end = None if high is None else high + index + 1
    tail = _tail(shape) if end is None or end > len(shape.prefix) else ()
    return _join(shape.prefix[start:end] + tail, norm), low < required


def _middle(
    shape: Shape, before: int, after: int, norm: ConstantQuotientNormalizer
) -> TupleSummary:
    low, high = _length(shape)
    skip = before + after
    keep = max(0, low - skip)
    values = _prefix(shape)
    prefix = values[before : before + keep]
    end = None if high is None else max(0, high - after)
    rest = _join(values[before + len(prefix) : end] + _tail(shape), norm)
    return _summary(prefix, rest, keep, None if high is None else max(0, high - skip))


def _stable_indices(low: int, high: int | None, key: slice) -> range | None:
    # The normalized endpoints are monotone in length. For unbounded
    # lengths compare past both explicit clipping thresholds.
    limit = high if high is not None else max(low, abs(key.start or 0), abs(key.stop or 0)) + 1
    indices = key.indices(low)
    return range(*indices) if indices == key.indices(limit) else None


def _range_size(indices: range) -> int:
    span = indices.stop - indices.start
    return max(0, -(-span // indices.step))


def _project_slice(
    shape: TupleSummary, picks: range, cap: int, norm: ConstantQuotientNormalizer
) -> Shape:
    prefix = tuple(_at(shape.prefix, i, shape.rest) for i in picks[:cap])
    size = _range_size(picks)
    if size <= cap:
        return TupleExact(prefix)
    remaining = picks[cap:]
    known = tuple(v for i, v in enumerate(shape.prefix) if i in remaining)
    tail = _tail(shape) if len(known) < size - cap else ()
    return _summary(prefix, _join(known + tail, norm), size, size)


def _slice(shape: Shape, key: slice, cap: int, norm: ConstantQuotientNormalizer) -> Shape:
    if isinstance(shape, TupleExact):
        return TupleExact(shape.elems[key])
    low, high = _length(shape)
    picks = _stable_indices(low, high, key)
    if picks is None:
        before, after = key.start or 0, -(key.stop or 0)
        if key.step in (1, None) and before >= 0 and (key.stop is None or after > 0):
            return _middle(shape, before, after, norm)
        return TupleSummary((), _join(shape.prefix + _tail(shape), norm), 0, high)
    return _project_slice(shape, picks, cap, norm)


def _index_outcome(
    shapes: tuple[Shape, ...], index: int, norm: ConstantQuotientNormalizer
) -> SubscriptOutcome:
    trials = tuple(_index(shape, index, norm) for shape in shapes)
    hits = tuple(hit for hit, _ in trials if hit is not None)
    errors = frozenset({IndexError}) if any(failed for _, failed in trials) else frozenset()
    return SubscriptOutcome(_join(hits, norm) if hits else None, errors)


_INDEX_LITERALS = frozenset({int, bool, str, bytes, float, complex, tuple, type(None)})


def eval_tuple_subscript(
    value: TupleDisjVal,
    index: object,
    opts: AbstractInterpOptions,
    norm: ConstantQuotientNormalizer,
) -> SubscriptOutcome:
    """Evaluate a built-in integer or slice without invoking object protocols."""
    shapes = value._shapes()
    if not shapes:
        return SubscriptOutcome(None)
    if type(index) is int or type(index) is bool:
        return _index_outcome(shapes, index, norm)
    if not isinstance(index, slice):
        if type(index) in _INDEX_LITERALS:
            return SubscriptOutcome(None, frozenset({TypeError}))
        return SubscriptOutcome(None, needs_index_protocol=True)
    parts = (index.start, index.stop, index.step)
    if any(type(part) not in _INDEX_LITERALS for part in parts):
        return SubscriptOutcome(None, needs_index_protocol=True)
    if any(type(part) not in (int, bool, type(None)) for part in parts):
        return SubscriptOutcome(None, frozenset({TypeError}))
    if index.step == 0:
        return SubscriptOutcome(None, frozenset({ValueError}))
    return SubscriptOutcome(
        _bounded((_slice(s, index, _cap(opts), norm) for s in shapes), opts, norm)
    )


def _concat(left: Shape, right: Shape, norm: ConstantQuotientNormalizer) -> Shape:
    if isinstance(left, TupleExact) and isinstance(right, TupleExact):
        return TupleExact(left.elems + right.elems)
    a, b = _length(left)
    c, d = _length(right)
    prefix = _prefix(left)
    extra = _prefix(right)
    if a == b == len(prefix):
        prefix, extra = prefix + extra, ()
    rest = _join(_tail(left) + extra + _tail(right), norm)
    return _summary(prefix, rest, a + c, None if b is None or d is None else b + d)


def concat_tuples(
    left: TupleDisjVal,
    right: TupleDisjVal,
    opts: AbstractInterpOptions,
    norm: ConstantQuotientNormalizer,
) -> TupleDisjVal:
    """Concatenate all feasible pairs of operand shapes."""
    return _bounded(
        (_concat(a, b, norm) for a in left._shapes() for b in right._shapes()), opts, norm
    )


@dataclass(frozen=True, slots=True)
class UnpackedSequence:
    """One normal assignment alternative, with optional list contents."""

    before: tuple[ProductLatticeVal, ...]
    star: TupleDisjVal | None
    after: tuple[ProductLatticeVal, ...]


@dataclass(frozen=True, slots=True)
class UnpackOutcome:
    """Normal assignment alternatives and independently possible exceptions."""

    normal: tuple[UnpackedSequence, ...] = ()
    errors: frozenset[type[Exception]] = frozenset()


def _guaranteed_index(
    shape: Shape, index: int, norm: ConstantQuotientNormalizer
) -> ProductLatticeVal:
    result, _ = _index(shape, index, norm)
    assert result is not None
    return result


def _arity(low: int, high: int | None, count: int, starred: bool) -> tuple[bool, bool]:
    if starred:
        return high is None or high >= count, low < count
    return low <= count and (high is None or high >= count), low != count or high != count


def _unpack(
    shape: Shape, stmt: IRUnpackSeq, opts: AbstractInterpOptions, norm: ConstantQuotientNormalizer
) -> tuple[UnpackedSequence | None, bool]:
    before, after = len(stmt.before_targets), len(stmt.after_targets)
    count = before + after
    low, high = _length(shape)
    starred = stmt.star_target is not None
    fits, failure = _arity(low, high, count, starred)
    if not fits:
        return None, failure
    if isinstance(shape, TupleSummary):
        shape = _summary(shape.prefix, shape.rest, max(low, count), high if starred else count)
    head = tuple(_guaranteed_index(shape, i, norm) for i in range(before))
    tail = tuple(_guaranteed_index(shape, i, norm) for i in range(-after, 0))
    star = None
    if starred:
        key = slice(before, -after if after else None)
        contents = _slice(shape, key, _cap(opts), norm)
        star = _bounded((contents,), opts, norm)
    return UnpackedSequence(head, star, tail), failure


def eval_unpack_sequence(
    value: TupleDisjVal,
    stmt: IRUnpackSeq,
    opts: AbstractInterpOptions,
    norm: ConstantQuotientNormalizer,
) -> UnpackOutcome:
    """Bind exact sequence positions and report arity errors separately."""
    outcomes = tuple(_unpack(shape, stmt, opts, norm) for shape in value._shapes())
    errors = frozenset({ValueError}) if any(failure for _, failure in outcomes) else frozenset()
    return UnpackOutcome(tuple(normal for normal, _ in outcomes if normal is not None), errors)


def tracked_tuple_shape(
    shapes: ImmutableMap[AtomId, TupleDisjVal],
    receiver: ProductLatticeVal,
    opts: AbstractInterpOptions,
    norm: ConstantQuotientNormalizer,
) -> TupleDisjVal | None:
    """Combine shapes only when every possible receiver is tracked."""
    if not receiver.is_closed_exact() or receiver.v_exact.is_empty():
        return None
    merged = TupleDisjVal()
    for raw in receiver.v_exact:
        shape = shapes.get(AtomId(raw))
        if shape is None:
            return None
        merged = merged.join(shape, opts, norm)
    return merged


def eval_tuple_product_subscript(
    shape: TupleDisjVal,
    key: ProductLatticeVal,
    intern: SessionInternTable,
    opts: AbstractInterpOptions,
    norm: ConstantQuotientNormalizer,
) -> SubscriptOutcome | None:
    """Resolve a proven literal index. Other operands need protocol dispatch."""
    if not key.is_closed_exact() or len(key.v_exact) != 1:
        return None
    desc = intern.get_atom(AtomId(next(iter(key.v_exact))))
    if desc.const_val is None and desc.kind is not AtomKind.CONST_NONE:
        return None
    return eval_tuple_subscript(shape, desc.const_val, opts, norm)
