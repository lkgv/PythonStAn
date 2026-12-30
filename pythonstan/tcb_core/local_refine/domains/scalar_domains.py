"""Bounded scalar facts for Python literal operations."""

from __future__ import annotations

import operator
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from enum import IntFlag
from itertools import chain, product, takewhile
from types import MappingProxyType

from pythonstan.tcb_core.ir_ops import BinOpKind as B, UnaryOpKind as U
from pythonstan.tcb_core.options import AbstractInterpOptions, ScalarDomainLevel


class Parity(IntFlag):
    BOT = 0
    EVEN = 1
    ODD = 2
    TOP = EVEN | ODD


class BoolLattice(IntFlag):
    BOT = 0
    TRUE = 1
    FALSE = 2
    TOP = TRUE | FALSE


def _parity(value: int) -> Parity:
    return Parity.ODD if value % 2 else Parity.EVEN


@dataclass(frozen=True, slots=True)
class IntLattice:
    consts: frozenset[int] | None = None
    lo: int | None = None
    hi: int | None = None
    parity: Parity = Parity.TOP
    is_bot: bool = False

    @classmethod
    def finite(cls, values: Iterable[int], limit: int) -> IntLattice:
        exact = frozenset(values)
        if not exact:
            return cls.bottom()
        parity = Parity(sum({_parity(value) for value in exact}))
        return cls(exact if len(exact) <= limit else None, min(exact), max(exact), parity)

    @classmethod
    def bottom(cls) -> IntLattice:
        return cls(frozenset(), parity=Parity.BOT, is_bot=True)

    @classmethod
    def interval(cls, lo: int | None, hi: int | None, parity: Parity) -> IntLattice:
        lo = None if lo is None else lo + (not (_parity(lo) & parity))
        hi = None if hi is None else hi - (not (_parity(hi) & parity))
        if not parity or (lo is not None and hi is not None and lo > hi):
            return cls.bottom()
        return cls(frozenset({lo}) if lo is not None and lo == hi else None, lo, hi, parity)

    def contains(self, value: int) -> bool:
        if self.consts is not None:
            return value in self.consts
        return bool(_parity(value) & self.parity) and (
            (self.lo is None or self.lo <= value) and (self.hi is None or value <= self.hi)
        )

    def join(self, rhs: IntLattice, max_consts: int) -> IntLattice:
        if self.is_bot or rhs.is_bot:
            return rhs if self.is_bot else self
        if self.consts is not None and rhs.consts is not None:
            return self.finite(self.consts | rhs.consts, max_consts)
        lo = min(self.lo, rhs.lo) if self.lo is not None and rhs.lo is not None else None
        hi = max(self.hi, rhs.hi) if self.hi is not None and rhs.hi is not None else None
        return self.interval(lo, hi, self.parity | rhs.parity)

    def widen(self, rhs: IntLattice) -> IntLattice:
        if self.is_bot or rhs.is_bot or self == rhs:
            return rhs if self.is_bot else self
        joined = self.join(rhs, 0)
        lo = self.lo if self.lo == joined.lo else None
        hi = self.hi if self.hi == joined.hi else None
        return self.interval(lo, hi, joined.parity)

    def narrow(self, rhs: IntLattice) -> IntLattice:
        if self.consts is not None or rhs.consts is not None:
            finite, other = (rhs, self) if self.consts is None else (self, rhs)
            assert finite.consts is not None
            return self.finite((v for v in finite.consts if other.contains(v)), len(finite.consts))
        interval = self.interval
        lo = max((bound for bound in (self.lo, rhs.lo) if bound is not None), default=None)
        hi = min((bound for bound in (self.hi, rhs.hi) if bound is not None), default=None)
        return interval(lo, hi, self.parity & rhs.parity)

    def meet_cmp(self, op: str, bound: IntLattice) -> IntLattice:
        if bound.is_bot:
            return bound
        if op == "==":
            return self.narrow(bound)
        if op == "!=":
            if bound.lo is not None and bound.lo == bound.hi and self.consts is not None:
                return self.finite(self.consts - {bound.lo}, len(self.consts))
            return self
        if op in ("<", "<="):
            hi = _sum_bounds(bound.hi, -(op == "<"), 1)
            return self.narrow(self.interval(None, hi, Parity.TOP))
        if op in (">", ">="):
            lo = _sum_bounds(bound.lo, op == ">", 1)
            return self.narrow(self.interval(lo, None, Parity.TOP))
        raise ValueError(f"unknown comparison {op!r}")

    def eval_binop(self, op: B, rhs: IntLattice, max_consts: int) -> IntLattice:
        if self.is_bot or rhs.is_bot:
            return self.bottom()
        exact = _exact_integers(op, self.consts, rhs.consts)
        if exact is not None:
            return self.finite(exact[0], max_consts)
        if op not in (B.ADD, B.SUB):
            return self.bottom() if (op, rhs.lo, rhs.hi) == (B.FLOORDIV, 0, 0) else IntLattice()
        lower, upper = (rhs.lo, rhs.hi) if op is B.ADD else (rhs.hi, rhs.lo)
        parity = Parity.EVEN if self.parity == rhs.parity else Parity.ODD
        if Parity.TOP in (self.parity, rhs.parity):
            parity = Parity.TOP
        sign = 1 if op is B.ADD else -1
        return self.interval(
            _sum_bounds(self.lo, lower, sign), _sum_bounds(self.hi, upper, sign), parity
        )


def _sum_bounds(a: int | None, b: int | None, sign: int) -> int | None:
    return None if a is None or b is None else a + sign * b


def _powers_fit(lhs: frozenset[int], rhs: frozenset[int]) -> bool:
    if type(lhs) is type(rhs) is frozenset and all(type(item) is int for item in chain(lhs, rhs)):
        bits = max(map(int.bit_length, lhs), default=1) or 1
        return bool(lhs and rhs) and min(rhs) >= 0 and max(rhs) <= 4096 // bits
    return False


def _exact_integers(
    op: B, left: frozenset[int] | None, right: frozenset[int] | None
) -> tuple[set[int], frozenset[str]] | None:
    if left is None or right is None or op not in _INTEGER:
        return None
    if op is B.LSHIFT and max(right, default=0) > 4096:
        return None
    if op is B.POW and not _powers_fit(left, right):
        return None
    values: set[int] = set()
    errors: set[str] = set()
    for a, b in product(left, right):
        try:
            values.add(_INTEGER[op](a, b))
        except (ZeroDivisionError, ValueError) as error:
            errors.add(type(error).__name__)
    return values, frozenset(errors)


@dataclass(frozen=True, slots=True)
class StrLattice:
    consts: frozenset[str] | None = None
    prefixes: frozenset[str] = frozenset()
    suffixes: frozenset[str] = frozenset()
    is_bot: bool = False
    residual_consts: frozenset[str] = frozenset()

    @classmethod
    def finite(cls, values: Iterable[str], limit: int) -> StrLattice:
        exact = frozenset(values)
        if len(exact) <= limit:
            return cls(exact, is_bot=not exact)
        samples = frozenset(sorted(exact)[:limit])
        return cls(None, _affix(exact), _affix(exact, True), residual_consts=samples)

    def enumerable_consts(self, limit: int) -> tuple[str, ...] | None:
        if self.consts is not None and len(self.consts) <= limit:
            return tuple(sorted(self.consts))
        return None

    def join(self, rhs: StrLattice, limit: int) -> StrLattice:
        if self.is_bot or rhs.is_bot:
            return rhs if self.is_bot else self
        if self.consts is not None and rhs.consts is not None:
            return self.finite(self.consts | rhs.consts, limit)
        samples = (self.consts or self.residual_consts) | (rhs.consts or rhs.residual_consts)
        return StrLattice(
            None,
            _affix(self._edges(False) | rhs._edges(False)),
            _affix(self._edges(True) | rhs._edges(True), True),
            residual_consts=frozenset(sorted(samples)[:limit]),
        )

    def _edges(self, trailing: bool) -> frozenset[str]:
        affixes = self.suffixes if trailing else self.prefixes
        return self.consts if self.consts is not None else affixes or frozenset({""})

    def widen(self, rhs: StrLattice, limit: int) -> StrLattice:
        return replace(self.join(rhs, limit), residual_consts=frozenset())

    def narrow(self, rhs: StrLattice) -> StrLattice:
        if rhs.consts is not None:
            return self.finite((s for s in rhs.consts if self.contains(s)), len(rhs.consts))
        return rhs if self == StrLattice() else self

    def contains(self, value: str) -> bool:
        if self.consts is not None:
            return value in self.consts
        return value.startswith(tuple(self.prefixes) or ("",)) and value.endswith(
            tuple(self.suffixes) or ("",)
        )

    def concat(self, rhs: StrLattice, limit: int) -> StrLattice:
        if self.is_bot or rhs.is_bot:
            return rhs if rhs.is_bot else self
        if self.consts is not None and rhs.consts is not None:
            return self.finite((a + b for a, b in product(self.consts, rhs.consts)), limit)
        return StrLattice(
            None, _concatenated_affix(self, rhs, False), _concatenated_affix(rhs, self, True)
        )

    def format_interp(self, argument: StrLattice, limit: int) -> StrLattice:
        if self.consts is None or any(t.count("{}") != 1 for t in self.consts):
            return StrLattice()
        result = self.finite((), limit)
        for template in self.consts:
            head, tail = template.split("{}", 1)
            if any(brace in head + tail for brace in "{}"):
                return StrLattice()
            prefix = self.finite((head,), limit)
            suffix = self.finite((tail,), limit)
            result = result.join(prefix.concat(argument, limit).concat(suffix, limit), limit)
        return result


def _affix(values: Iterable[str], trailing: bool = False) -> frozenset[str]:
    columns = zip(*(value[::-1] if trailing else value for value in values), strict=False)
    prefix = "".join(column[0] for column in takewhile(lambda chars: len(set(chars)) == 1, columns))
    return frozenset({prefix[::-1] if trailing else prefix}) if prefix else frozenset()


def _concatenated_affix(first: StrLattice, second: StrLattice, trailing: bool) -> frozenset[str]:
    if first.consts is None:
        return _affix(first._edges(trailing), trailing)
    pairs = product(first.consts, second._edges(trailing))
    return _affix((b + a if trailing else a + b for a, b in pairs), trailing)


@dataclass(frozen=True, slots=True)
class ScalarFactBundle:
    bool_val: BoolLattice = BoolLattice.BOT
    int_val: IntLattice = field(default_factory=IntLattice.bottom)
    str_val: StrLattice = StrLattice(frozenset(), is_bot=True)
    float_known: bool = False

    def eval_truth_facets(self) -> tuple[bool, bool]:
        i, s = self.int_val, self.str_val
        may_false = self.float_known or bool(self.bool_val & BoolLattice.FALSE)
        may_true = self.float_known or bool(self.bool_val & BoolLattice.TRUE)
        may_false |= i.contains(0) or s.contains("")
        may_true |= not i.is_bot and i.consts != frozenset({0})
        may_true |= not s.is_bot and s.consts != frozenset({""})
        return may_true, may_false


_INTEGER: Mapping[B, Callable[[int, int], int]] = MappingProxyType(
    {
        B.ADD: operator.add,
        B.SUB: operator.sub,
        B.MUL: operator.mul,
        B.MOD: operator.mod,
        B.FLOORDIV: operator.floordiv,
        B.POW: operator.pow,
        B.LSHIFT: operator.lshift,
        B.RSHIFT: operator.rshift,
        B.BIT_OR: operator.or_,
        B.BIT_XOR: operator.xor,
        B.BIT_AND: operator.and_,
    }
)
_UNARY: Mapping[U, Callable[[int], int]]
_UNARY = MappingProxyType({U.UADD: operator.pos, U.USUB: operator.neg, U.INVERT: operator.invert})
_Outcome = tuple[ScalarFactBundle | None, frozenset[str]]


def _keeps_precision(opts: AbstractInterpOptions, is_finite: bool) -> bool:
    level = opts.scalar_domain_level
    return level is ScalarDomainLevel.CONSTS_PLUS_INTERVAL_AND_STR_PATTERN or (
        level is ScalarDomainLevel.BOUNDED_CONSTS and is_finite
    )


def _integer_precision(value: IntLattice, opts: AbstractInterpOptions) -> ScalarFactBundle:
    precise = value.is_bot or _keeps_precision(opts, value.consts is not None)
    return ScalarFactBundle(int_val=value if precise else IntLattice())


def _eval_str_eq(is_eq: bool, s: StrLattice, t: StrLattice) -> BoolLattice:
    if s.consts is None or t.consts is None:
        return BoolLattice.TOP
    outcomes = {(a == b) == is_eq for a in s.consts for b in t.consts}
    mask = (BoolLattice.TRUE if True in outcomes else BoolLattice.BOT) | (
        BoolLattice.FALSE if False in outcomes else BoolLattice.BOT
    )
    return mask


def _eval_str_binop(
    op: B, lhs: ScalarFactBundle, rhs: ScalarFactBundle, opts: AbstractInterpOptions
) -> _Outcome:
    s, t = lhs.str_val, rhs.str_val
    if (lhs, rhs) != (ScalarFactBundle(str_val=s), ScalarFactBundle(str_val=t)):
        return None, frozenset()
    if op is B.ADD:
        res = s.concat(t, opts.max_const_strs)
        ok = res.is_bot or _keeps_precision(opts, res.consts is not None)
        return ScalarFactBundle(str_val=res if ok else StrLattice()), frozenset()
    if op in (B.EQ, B.NE) and not s.is_bot and not t.is_bot:
        return ScalarFactBundle(bool_val=_eval_str_eq(op is B.EQ, s, t)), frozenset()
    return None, frozenset()


def eval_scalar_binop(
    op: B, lhs: ScalarFactBundle, rhs: ScalarFactBundle, opts: AbstractInterpOptions
) -> _Outcome:
    a, b = lhs.int_val, rhs.int_val
    if (lhs, rhs) == (ScalarFactBundle(int_val=a), ScalarFactBundle(int_val=b)):
        exact = _exact_integers(op, a.consts, b.consts)
        if exact is not None:
            values, errors = exact
            return _integer_precision(a.finite(values, opts.max_const_ints), opts), errors
        if op in (B.ADD, B.SUB, B.MUL, B.FLOORDIV, B.MOD, B.BIT_AND, B.BIT_OR, B.BIT_XOR):
            may_divide_by_zero = op in (B.FLOORDIV, B.MOD) and not a.is_bot and b.contains(0)
            errors = frozenset({"ZeroDivisionError"} if may_divide_by_zero else ())
            return _integer_precision(a.eval_binop(op, b, opts.max_const_ints), opts), errors
    return _eval_str_binop(op, lhs, rhs, opts)


def eval_scalar_unaryop(op: U, value: ScalarFactBundle, opts: AbstractInterpOptions) -> _Outcome:
    if op in (U.NOT, U.TRUTH):
        may_true, may_false = value.eval_truth_facets()
        may_true, may_false = (may_false, may_true) if op is U.NOT else (may_true, may_false)
        return ScalarFactBundle(bool_val=BoolLattice(may_true | (may_false << 1))), frozenset()
    exact = value.int_val.consts
    if op in _UNARY and exact is not None and value == ScalarFactBundle(int_val=value.int_val):
        result = value.int_val.finite(map(_UNARY[op], exact), opts.max_const_ints)
        return _integer_precision(result, opts), frozenset()
    return None, frozenset()


def expand_bounded_range(
    stop_lat: IntLattice, window: int | AbstractInterpOptions
) -> tuple[int, ...] | None:
    stop = 0 if stop_lat.is_bot else stop_lat.hi
    if isinstance(window, AbstractInterpOptions):
        opts: AbstractInterpOptions = window
        return tuple(range(stop)) if stop is not None and stop <= opts.range_enum_window else None
    return tuple(range(stop)) if stop is not None and stop <= window else None
