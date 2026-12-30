"""Assert scalar precision and soundness over concrete Python witnesses."""

from collections.abc import Callable, Iterator
from itertools import product
from typing import SupportsIndex

import pytest

from pythonstan.graph.cfg_model import SourceSpan, StmtId
from pythonstan.tcb_core.ir_ops import BinOpKind, IRBinOp, IRUnaryOp, UnaryOpKind
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine import domains as scalar_bridge
from pythonstan.tcb_core.local_refine.domains import (
    advance_range_cursor,
    exact_integer_values,
    literal_atom,
    merge_scalar_facts,
    scalar_domains,
    scalar_operand,
    scalar_product,
    transfer_scalar_instruction,
)
from pythonstan.tcb_core.local_refine.domains.scalar_domains import (
    BoolLattice,
    IntLattice,
    Parity,
    ScalarFactBundle,
    StrLattice,
    eval_scalar_binop,
    eval_scalar_unaryop,
    expand_bounded_range,
)
from pythonstan.tcb_core.options import AbstractInterpOptions, ScalarDomainLevel


def test_exact_integer_values_reject_nonconcrete_or_open_support() -> None:
    intern = ids.SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    empty = ProductLatticeVal.bottom()
    first, second = (ProductLatticeVal.from_exact_atom(literal_atom(n, intern)) for n in (-2, 3))
    joined = first.join(second, norm)
    boolean = ProductLatticeVal.from_exact_atom(ids.TRUE_ATOM_ID)
    top = ProductLatticeVal.from_exact_atom(ids.INT_TOP_ID)
    unknown = intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, StmtId(7)))
    assert exact_integer_values(joined, intern) == (-2, 3)
    assert exact_integer_values(empty, intern) is None
    assert exact_integer_values(top, intern) is None
    assert exact_integer_values(joined.join(boolean, norm), intern) is None
    assert (
        exact_integer_values(joined.join(ProductLatticeVal.from_open_port(unknown), norm), intern)
        is None
    )


def test_range_cursor_projection_tracks_both_native_alternatives() -> None:
    intern = ids.SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    normal, cursor, stopped = advance_range_cursor((1, 3), 3, None, intern, norm)
    assert stopped and exact_integer_values(normal, intern) == (1,)
    assert exact_integer_values(cursor, intern) == (2,)
    default = ProductLatticeVal.from_exact_atom(literal_atom("finished", intern))
    normal, cursor, stopped = advance_range_cursor((1, 3), 3, default, intern, norm)
    concrete = {next(iter(range(1, 3)), "finished"), next(iter(range(3, 3)), "finished")}
    assert (
        stopped and {intern.get_atom(ids.AtomId(a)).const_val for a in normal.v_exact} == concrete
    )
    assert exact_integer_values(cursor, intern) == (2, 3)
    empty = ProductLatticeVal.bottom()
    assert advance_range_cursor((3,), 3, None, intern, norm) == (empty, empty, True)
    assert advance_range_cursor((), 3, default, intern, norm) == (empty, empty, False)


def integer(*values: int) -> ScalarFactBundle:
    return ScalarFactBundle(int_val=IntLattice.finite(values, 32))


def text(*values: str) -> ScalarFactBundle:
    return ScalarFactBundle(str_val=StrLattice.finite(values, 12))


@pytest.mark.parametrize("widen", [False, True])
def test_scalar_product_merge_retains_available_loop_facts(widen: bool) -> None:
    left = ScalarFactBundle(BoolLattice.TRUE, integer(0).int_val, text("mod_get").str_val)
    right = ScalarFactBundle(
        BoolLattice.FALSE, integer(0, 2).int_val, text("mod_get", "mod_set").str_val, True
    )
    bounded = AbstractInterpOptions(
        scalar_domain_level=ScalarDomainLevel.BOUNDED_CONSTS, max_const_ints=1, max_const_strs=1
    )
    full = AbstractInterpOptions(
        scalar_domain_level=ScalarDomainLevel.CONSTS_PLUS_INTERVAL_AND_STR_PATTERN,
        max_const_ints=1,
        max_const_strs=1,
    )
    coarse = merge_scalar_facts(left, right, opts=bounded, widen=widen)
    precise = merge_scalar_facts(left, right, opts=full, widen=widen)
    native = ("mod_" + selection for selection in ("get", "set"))
    assert coarse == ScalarFactBundle(BoolLattice.TOP, IntLattice(), StrLattice(), True)
    assert all(precise.str_val.contains(value) for value in native)
    assert precise.int_val.lo == 0
    assert precise.int_val.hi == (None if widen else 2)
    assert precise.int_val.parity is Parity.EVEN
    assert precise.bool_val == BoolLattice.TOP and precise.float_known


def test_widen_growth_preserves_opposite_bound_and_parity() -> None:
    initial = IntLattice.finite((0, 2), 8)
    growing = initial.join(IntLattice.finite((4,), 8), 8)
    widened = initial.widen(growing)
    assert widened == IntLattice(None, 0, None, Parity.EVEN)
    guard = widened.meet_cmp("<", IntLattice.finite((10,), 1))
    assert widened.narrow(guard) == IntLattice(None, 0, 8, Parity.EVEN)
    descending = initial.widen(IntLattice.finite((-2, 0, 2), 8))
    assert descending == IntLattice(None, None, 2, Parity.EVEN)


def test_integer_reduction_and_bounds() -> None:
    wide = IntLattice.finite((-4, -2, 0, 2), 2)
    assert wide.consts is None
    assert wide.parity is Parity.EVEN
    assert [v for v in range(-6, 5) if wide.contains(v)] == [-4, -2, 0, 2]
    assert wide.meet_cmp("==", IntLattice.finite((1, 2), 4)).consts == {2}
    assert wide.meet_cmp(">=", IntLattice.finite((3,), 4)).is_bot
    assert wide.meet_cmp("!=", IntLattice.finite((0,), 1)).contains(2)
    assert expand_bounded_range(wide, 3) == (0, 1)
    assert expand_bounded_range(wide, 1) is None
    assert expand_bounded_range(wide, AbstractInterpOptions(range_enum_window=2)) == (0, 1)
    assert expand_bounded_range(wide, AbstractInterpOptions(range_enum_window=1)) is None


@pytest.mark.parametrize(
    ("stop_lat", "window", "enumerated_stop"),
    [
        (IntLattice.bottom(), 1, 0),
        (IntLattice.finite((-2,), 1), 1, -2),
        (IntLattice.finite((1,), 1), 1, 1),
        (IntLattice.finite((2,), 1), 1, None),
        (IntLattice.interval(0, 8, Parity.TOP), 8, 8),
        (IntLattice.finite((64,), 1), 64, 64),
        (IntLattice.finite((65,), 1), 64, None),
        (IntLattice(), 64, None),
    ],
)
def test_bounded_range_uses_the_supplied_budget_before_enumeration(
    stop_lat: IntLattice,
    window: int,
    enumerated_stop: int | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[int] = []

    def observe_range(stop: int) -> range:
        calls.append(stop)
        return range(stop)

    monkeypatch.setattr(scalar_domains, "range", observe_range, raising=False)
    expected = None if enumerated_stop is None else tuple(range(enumerated_stop))
    for limit in (window, AbstractInterpOptions(range_enum_window=window)):
        calls.clear()
        assert expand_bounded_range(stop_lat, limit) == expected
        assert calls == ([] if enumerated_stop is None else [enumerated_stop])


@pytest.mark.parametrize(
    ("op", "native"),
    [
        (BinOpKind.ADD, lambda a, b: a + b),
        (BinOpKind.SUB, lambda a, b: a - b),
        (BinOpKind.MUL, lambda a, b: a * b),
        (BinOpKind.FLOORDIV, lambda a, b: a // b),
        (BinOpKind.MOD, lambda a, b: a % b),
        (BinOpKind.BIT_AND, lambda a, b: a & b),
        (BinOpKind.BIT_OR, lambda a, b: a | b),
        (BinOpKind.BIT_XOR, lambda a, b: a ^ b),
        (BinOpKind.LSHIFT, lambda a, b: a << b),
        (BinOpKind.RSHIFT, lambda a, b: a >> b),
    ],
)
def test_integral_operations_match_cpython(
    op: BinOpKind, native: Callable[[int, int], int]
) -> None:
    operands = (-5, -2, 0, 1, 4)
    for a, b in product(operands, repeat=2):
        result, errors = eval_scalar_binop(op, integer(a), integer(b), AbstractInterpOptions())
        assert result is not None
        try:
            expected = native(a, b)
        except (ValueError, ZeroDivisionError) as error:
            assert result.int_val.is_bot
            assert errors == {type(error).__name__}
        else:
            assert result.int_val.consts == {expected}
            assert not errors


def test_partial_exception_and_resource_boundary_are_distinct() -> None:
    opts = AbstractInterpOptions()
    value, errors = eval_scalar_binop(BinOpKind.FLOORDIV, integer(12), integer(0, 3), opts)
    assert value is not None and value.int_val.consts == {4}
    assert errors == {"ZeroDivisionError"}
    assert eval_scalar_binop(BinOpKind.LSHIFT, integer(1), integer(1_000_000_000), opts)[0] is None
    assert eval_scalar_binop(BinOpKind.ADD, text("prefix"), integer(1), opts)[0] is None


@pytest.mark.parametrize("level", list(ScalarDomainLevel))
def test_bounded_integer_power_matches_native_products(level: ScalarDomainLevel) -> None:
    opts = AbstractInterpOptions(scalar_domain_level=level)
    bases, exponents = (-3, -1, 0, 1, 2), (0, 1, 2, 3, 30)
    for base, exponent in product(bases, exponents):
        left, right = integer(base), integer(exponent)
        result, errors = eval_scalar_binop(BinOpKind.POW, left, right, opts)
        expected = IntLattice.finite((base**exponent,), opts.max_const_ints)
        assert not errors
        assert (
            left.int_val.eval_binop(BinOpKind.POW, right.int_val, opts.max_const_ints) == expected
        )
        assert result == ScalarFactBundle(
            int_val=IntLattice() if level is ScalarDomainLevel.ATOMS_ONLY else expected
        )

    left, right = integer(-3, 2), integer(2, 3)
    overflow_opts = AbstractInterpOptions(scalar_domain_level=level, max_const_ints=2)
    result, errors = eval_scalar_binop(BinOpKind.POW, left, right, overflow_opts)
    values = {base**exponent for base, exponent in product((-3, 2), (2, 3))}
    expected = (
        IntLattice.finite(values, 2)
        if level is ScalarDomainLevel.CONSTS_PLUS_INTERVAL_AND_STR_PATTERN
        else IntLattice()
    )
    assert not errors and result == ScalarFactBundle(int_val=expected)


def test_integer_power_does_not_run_overbudget_or_noninteger_operations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def prohibited(base: int, exponent: int) -> int:
        pytest.fail(f"out-of-domain operation {base} ** {exponent} reached the evaluator")

    opts = AbstractInterpOptions()
    assert type(2**-1) is float
    with pytest.raises(ZeroDivisionError):
        pow(0, -1)
    boundary, errors = eval_scalar_binop(BinOpKind.POW, integer(1 << 2047), integer(2), opts)
    assert boundary is not None and boundary.int_val.consts == {1 << 4094} and not errors

    monkeypatch.setattr(
        scalar_domains, "_INTEGER", {**scalar_domains._INTEGER, BinOpKind.POW: prohibited}
    )
    for left, right in (
        (integer(2), integer(-1)),
        (integer(2), integer(-1, 3)),
        (integer(0), integer(-1)),
        (ScalarFactBundle(), integer(3)),
        (integer(2), ScalarFactBundle()),
        (integer(2), integer(10**100)),
        (integer(1 << 2048), integer(2)),
        (integer(2), ScalarFactBundle(int_val=IntLattice())),
        (integer(2), ScalarFactBundle(int_val=IntLattice(None, 2, 4, Parity.EVEN))),
        (integer(2), ScalarFactBundle(float_known=True)),
        (integer(2), text("3")),
        (integer(2), ScalarFactBundle(bool_val=BoolLattice.TRUE, int_val=integer(3).int_val)),
    ):
        assert eval_scalar_binop(BinOpKind.POW, left, right, opts) == (None, frozenset())


@pytest.mark.parametrize("level", list(ScalarDomainLevel))
@pytest.mark.parametrize(
    ("divisor", "native_divisors"),
    [
        (IntLattice.finite((2,), 8), (2,)),
        (IntLattice.finite((0,), 8), (0,)),
        (IntLattice.finite((-3, 0, 2), 8), (-3, 0, 2)),
        (IntLattice.interval(-7, 7, Parity.ODD), (-7, -1, 1, 3, 7)),
        (IntLattice(), (-7, -1, 0, 1, 7)),
    ],
)
def test_floor_division_of_non_enumerable_integers_keeps_exception_channel(
    level: ScalarDomainLevel,
    divisor: IntLattice,
    native_divisors: tuple[int, ...],
) -> None:
    opts = AbstractInterpOptions(scalar_domain_level=level)
    numerator = ScalarFactBundle(int_val=IntLattice.interval(-64, 64, Parity.TOP))
    value, errors = eval_scalar_binop(
        BinOpKind.FLOORDIV, numerator, ScalarFactBundle(int_val=divisor), opts
    )
    assert value is not None
    native_errors = set()
    normal = []
    for left, right in product((-64, -7, -1, 0, 1, 7, 64), native_divisors):
        try:
            normal.append(left // right)
        except ZeroDivisionError as error:
            native_errors.add(type(error).__name__)
    assert all(value.int_val.contains(result) for result in normal)
    assert value.int_val.is_bot == (not normal)
    assert errors == native_errors


def test_floor_division_preserves_empty_and_unmodeled_operands() -> None:
    opts = AbstractInterpOptions()
    unknown_int = ScalarFactBundle(int_val=IntLattice())
    assert eval_scalar_binop(BinOpKind.FLOORDIV, ScalarFactBundle(), unknown_int, opts) == (
        ScalarFactBundle(),
        frozenset(),
    )
    assert eval_scalar_binop(BinOpKind.FLOORDIV, unknown_int, text("external"), opts) == (
        None,
        frozenset(),
    )


@pytest.mark.parametrize("level", list(ScalarDomainLevel))
def test_levels_choose_type_top_finite_sets_and_ranges(level: ScalarDomainLevel) -> None:
    opts = AbstractInterpOptions(scalar_domain_level=level, max_const_ints=2, max_const_strs=2)
    finite, _ = eval_scalar_binop(BinOpKind.ADD, integer(1), integer(2), opts)
    large, _ = eval_scalar_binop(BinOpKind.ADD, integer(0, 2), integer(4, 8), opts)
    names, _ = eval_scalar_binop(BinOpKind.ADD, text("handle_"), text("get", "set", "new"), opts)
    assert finite is not None and large is not None and names is not None
    if level is not ScalarDomainLevel.ATOMS_ONLY:
        assert finite.int_val.consts == {3}
    else:
        assert finite.int_val == IntLattice()
    if level is ScalarDomainLevel.CONSTS_PLUS_INTERVAL_AND_STR_PATTERN:
        assert large.int_val == IntLattice(None, 4, 10, Parity.EVEN)
        assert names.str_val.prefixes == {"handle_"}
    else:
        assert large.int_val == IntLattice()
        assert names.str_val == StrLattice()


def test_symbolic_strings_residuals_and_formatting() -> None:
    unknown = StrLattice()
    prefix = StrLattice.finite(("handle_",), 4)
    assert prefix.concat(unknown, 4).prefixes == {"handle_"}
    values = StrLattice.finite(("get", "set"), 4)
    assert prefix.concat(values, 4).enumerable_consts(4) == ("handle_get", "handle_set")
    template = StrLattice.finite(("call_{}_end",), 4)
    assert template.format_interp(values, 4).enumerable_consts(4) == (
        "call_get_end",
        "call_set_end",
    )
    patterned = template.format_interp(unknown, 4)
    assert patterned.prefixes == {"call_"} and patterned.suffixes == {"_end"}
    overflow = StrLattice.finite(("ab_tail", "ac_tail", "ad_tail"), 2)
    assert overflow.residual_consts == {"ab_tail", "ac_tail"}
    assert overflow.enumerable_consts(5) is None
    assert overflow.narrow(StrLattice.finite(("bad", "ae_tail"), 4)).consts == {"ae_tail"}


def test_unary_transfers_facets_and_float_type() -> None:
    opts = AbstractInterpOptions()
    result, errors = eval_scalar_unaryop(UnaryOpKind.INVERT, integer(0, 2), opts)
    assert result is not None and result.int_val.consts == {-1, -3} and not errors
    result, _ = eval_scalar_unaryop(UnaryOpKind.NOT, text("value"), opts)
    assert result is not None and result.bool_val is BoolLattice.FALSE
    result, _ = eval_scalar_unaryop(UnaryOpKind.TRUTH, ScalarFactBundle(float_known=True), opts)
    assert result is not None and result.bool_val is BoolLattice.TOP


def test_interval_transfers_cover_each_concrete_integer() -> None:
    left = IntLattice.finite((-4, -2, 0, 2), 2)
    right = IntLattice.finite((1, 3, 5), 2)
    opts = AbstractInterpOptions()
    for op, concrete in ((BinOpKind.ADD, lambda a, b: a + b), (BinOpKind.SUB, lambda a, b: a - b)):
        result, errors = eval_scalar_binop(
            op, ScalarFactBundle(int_val=left), ScalarFactBundle(int_val=right), opts
        )
        assert result is not None and not errors
        assert result.int_val.parity is Parity.ODD
        assert all(
            result.int_val.contains(concrete(a, b)) for a, b in product(range(-4, 3, 2), (1, 3, 5))
        )
    mixed = left.join(right, 2)
    assert mixed == IntLattice(None, -4, 5, Parity.TOP)
    assert left.eval_binop(BinOpKind.ADD, mixed, 2).parity is Parity.TOP
    assert left.eval_binop(BinOpKind.MUL, right, 2) == IntLattice()
    assert left.eval_binop(BinOpKind.ADD, IntLattice.bottom(), 2).is_bot
    assert left.eval_binop(BinOpKind.ADD, IntLattice.finite((1,), 2), 2).contains(3)
    assert IntLattice.finite((1,), 2).eval_binop(
        BinOpKind.ADD, IntLattice.finite((2,), 2), 2
    ).consts == {3}


def test_bottom_joins_and_guard_alternatives() -> None:
    bottom = IntLattice.bottom()
    finite = IntLattice.finite((1, 2, 3), 5)
    assert bottom.join(finite, 5) == finite.join(bottom, 5) == finite
    assert finite.widen(bottom) == bottom.widen(finite) == finite.widen(finite) == finite
    assert finite.meet_cmp("!=", IntLattice.finite((2,), 1)).consts == {1, 3}
    assert finite.meet_cmp("<", bottom) == bottom
    assert finite.meet_cmp(">", IntLattice.finite((2,), 1)).consts == {3}
    with pytest.raises(ValueError, match="unknown comparison"):
        finite.meet_cmp("<=>", finite)


def test_symbolic_strings_in_both_positions() -> None:
    left = StrLattice(None, frozenset({"start_"}), frozenset({"_left"}))
    right = StrLattice(None, frozenset({"middle_"}), frozenset({"_end"}))
    bottom = StrLattice.finite((), 2)
    exact = StrLattice.finite(("_exact",), 2)
    assert left.join(bottom, 2) == bottom.join(left, 2) == left
    joined = right.join(StrLattice.finite(("middle_other_end",), 2), 2)
    assert joined.contains("middle_value_end")
    assert joined.residual_consts == {"middle_other_end"}
    assert not right.widen(joined, 2).residual_consts
    assert StrLattice().narrow(right) == right
    assert left.narrow(right) == left
    assert left.concat(bottom, 2) == bottom.concat(left, 2) == bottom
    assert left.concat(right, 2).contains("start_a_leftmiddle_b_end")
    assert left.concat(exact, 2).suffixes == {"_left_exact"}
    assert right.format_interp(exact, 2) == StrLattice()
    assert StrLattice.finite(("{{}}",), 2).format_interp(exact, 2) == StrLattice()


def test_unmodeled_unary_preserves_need_for_external_dispatch() -> None:
    assert eval_scalar_unaryop(UnaryOpKind.ITER_INIT, text("value"), AbstractInterpOptions()) == (
        None,
        frozenset(),
    )


def test_scalar_product_bridge_uses_session_quotient_and_canonical_builtins() -> None:
    intern = ids.SessionInternTable()
    norm = ConstantQuotientNormalizer(intern, k_const_max=2)
    opts = AbstractInterpOptions()
    assert literal_atom(None, intern) == ids.NONE_ATOM_ID
    assert literal_atom(True, intern) == ids.TRUE_ATOM_ID
    assert literal_atom(False, intern) == ids.FALSE_ATOM_ID
    absent = ProductLatticeVal.from_exact_atom(ids.NONE_ATOM_ID)
    assert scalar_operand(absent, intern, opts) is None
    result = scalar_operand(absent, intern, opts, truth_only=True)
    assert result == ScalarFactBundle(bool_val=BoolLattice.FALSE)
    mixed = ScalarFactBundle(
        BoolLattice.TOP, IntLattice.finite((1, 2, 3), 4), StrLattice(), float_known=True
    )
    projected = scalar_product(mixed, intern, norm)
    assert projected.is_closed_exact()
    assert set(projected.v_exact) == {
        ids.INT_TOP_ID,
        ids.STR_TOP_ID,
        ids.TRUE_ATOM_ID,
        ids.FALSE_ATOM_ID,
        literal_atom(1.5, intern),
    }
    restored = scalar_operand(projected, intern, opts)
    assert restored == ScalarFactBundle(BoolLattice.TOP, IntLattice(), StrLattice(), True)


def test_scalar_product_bridge_rejects_non_builtin_options_and_handles_large_integers() -> None:
    intern = ids.SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    opts = AbstractInterpOptions()
    assert scalar_operand(ProductLatticeVal.bottom(), intern, opts) is None
    opaque = intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, "project.C"))
    assert scalar_operand(ProductLatticeVal.from_exact_atom(opaque), intern, opts) is None
    huge = 1 << 15000
    facts = ScalarFactBundle(int_val=IntLattice.finite((huge,), 2))
    assert scalar_operand(scalar_product(facts, intern, norm), intern, opts) == facts


def test_product_scalar_instruction_preserves_identity_and_error_channels() -> None:
    intern = ids.SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    opts = AbstractInterpOptions()
    site, span = StmtId(1), SourceSpan("sample.py", 1, 0)
    operands = {
        name: ProductLatticeVal.from_exact_atom(literal_atom(value, intern))
        for name, value in (("left", None), ("right", None))
    }
    is_same = IRBinOp(site, span, "out", BinOpKind.IS, "left", "right")
    decided = transfer_scalar_instruction(is_same, operands.__getitem__, intern, norm, opts)
    assert decided is not None and set(decided.normal.v_exact) == {ids.TRUE_ATOM_ID}
    assert not decided.errors
    operands["right"] = ProductLatticeVal.from_exact_atom(literal_atom(99, intern))
    approximated = transfer_scalar_instruction(is_same, operands.__getitem__, intern, norm, opts)
    assert approximated is not None and approximated.normal.is_closed_exact()
    assert set(approximated.normal.v_exact) == {ids.TRUE_ATOM_ID, ids.FALSE_ATOM_ID}
    negated = IRUnaryOp(site, span, "out", UnaryOpKind.NOT, "left")
    truth = transfer_scalar_instruction(negated, operands.__getitem__, intern, norm, opts)
    assert truth is not None and set(truth.normal.v_exact) == {ids.TRUE_ATOM_ID}
    operands["left"] = operands["right"]
    operands["right"] = ProductLatticeVal.from_exact_atom(literal_atom(0, intern))
    divide = IRBinOp(site, span, "out", BinOpKind.FLOORDIV, "left", "right")
    failed = transfer_scalar_instruction(divide, operands.__getitem__, intern, norm, opts)
    assert failed is not None and failed.normal == ProductLatticeVal.bottom()
    assert failed.errors == {"ZeroDivisionError"}


def test_power_transfer_checks_closed_native_operands_before_scalar_decoding() -> None:
    callbacks: list[str] = []

    class Custom(int):
        def __pow__(self, exponent: object, modulus: object = None) -> int:
            callbacks.append("pow")
            return 19

        def __rpow__(self, base: object, modulus: object = None) -> int:
            callbacks.append("rpow")
            return 23

        def __mod__(self, divisor: object) -> int:
            pytest.fail("a foreign integer reached scalar decoding")

    intern = ids.SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    opts = AbstractInterpOptions()
    normal_left = ProductLatticeVal.from_exact_atom(literal_atom(2, intern))
    normal_right = ProductLatticeVal.from_exact_atom(literal_atom(30, intern))
    stmt = IRBinOp(StmtId(4), SourceSpan("fixture.py", 1, 0), "out", BinOpKind.POW, "lhs", "rhs")
    args = {"lhs": normal_left, "rhs": normal_right}
    result = transfer_scalar_instruction(stmt, args.__getitem__, intern, norm, opts)
    assert result is not None and result.errors == frozenset()
    assert exact_integer_values(result.normal, intern) == (2**30,)

    foreign_int = Custom(4)
    assert foreign_int**2 == 19 and 2**foreign_int == 23
    assert callbacks == ["pow", "rpow"]
    callbacks.clear()
    custom = ProductLatticeVal.from_exact_atom(
        intern.intern_atom(
            ids.AtomDescriptor(ids.AtomKind.CONST_INT, "Custom", const_val=foreign_int)
        )
    )
    external = ProductLatticeVal.from_open_port(
        intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, stmt.stmt_id))
    )
    for lhs, rhs in (
        (custom, normal_right),
        (normal_left, custom),
        (normal_left.join(custom, norm), normal_right),
        (normal_left, normal_right.join(external, norm)),
        (normal_left, ProductLatticeVal.from_exact_atom(ids.INT_TOP_ID)),
        (normal_left, ProductLatticeVal.from_exact_atom(ids.NONE_ATOM_ID)),
    ):
        operands = {"lhs": lhs, "rhs": rhs}
        assert transfer_scalar_instruction(stmt, operands.__getitem__, intern, norm, opts) is None
    concrete_subtype = ScalarFactBundle(int_val=IntLattice(frozenset({foreign_int})))
    assert eval_scalar_binop(BinOpKind.POW, concrete_subtype, integer(2), opts)[0] is None
    assert eval_scalar_binop(BinOpKind.POW, integer(2), concrete_subtype, opts)[0] is None
    assert not callbacks


def test_integer_power_declines_a_foreign_constant_set_before_iteration() -> None:
    class Foreign(frozenset[int]):
        def __iter__(self) -> Iterator[int]:
            pytest.fail("a foreign constant set reached enumeration")

    foreign = ScalarFactBundle(int_val=IntLattice(Foreign((2,)), lo=2, hi=2))
    opts = AbstractInterpOptions()
    for left, right in ((foreign, integer(3)), (integer(3), foreign)):
        assert eval_scalar_binop(BinOpKind.POW, left, right, opts) == (None, frozenset())


def test_string_contains_uses_tuple_operands_and_short_circuits() -> None:
    class S(str):
        def startswith(
            self, prefix: str | tuple[str, ...], /, *bounds: SupportsIndex | None
        ) -> bool:
            return isinstance(prefix, tuple)

    class UnexpectedSuffix(frozenset[str]):
        def __iter__(self) -> Iterator[str]:
            raise AssertionError("suffix evaluated after prefix rejected the value")

    assert StrLattice().contains(S("x"))
    patterned = StrLattice(prefixes=frozenset({"different"}), suffixes=UnexpectedSuffix())
    assert not patterned.contains("x")


@pytest.mark.parametrize("level", list(ScalarDomainLevel))
def test_positional_string_percent_uses_native_operand_types(level: ScalarDomainLevel) -> None:
    intern = ids.SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    opts = AbstractInterpOptions(scalar_domain_level=level)
    stmt = IRBinOp(StmtId(2), SourceSpan("fixture.py", 1, 0), "out", BinOpKind.MOD, "lhs", "rhs")
    template, argument = "{%%}%%%s\n%%", "door%%s"
    args = {
        "lhs": ProductLatticeVal.from_exact_atom(literal_atom(template, intern)),
        "rhs": ProductLatticeVal.from_exact_atom(literal_atom(argument, intern)),
    }
    exact = transfer_scalar_instruction(stmt, args.__getitem__, intern, norm, opts)
    expected = (
        ids.STR_TOP_ID
        if level is ScalarDomainLevel.ATOMS_ONLY
        else literal_atom(template % argument, intern)
    )
    assert exact == scalar_bridge.ScalarTransfer(ProductLatticeVal.from_exact_atom(expected))
    args["rhs"] = ProductLatticeVal.from_exact_atom(ids.STR_TOP_ID)
    unknown = transfer_scalar_instruction(stmt, args.__getitem__, intern, norm, opts)
    assert unknown == scalar_bridge.ScalarTransfer(
        ProductLatticeVal.from_exact_atom(ids.STR_TOP_ID)
    )


@pytest.mark.parametrize("template", ["%%s", "%s%s", "%(key)s", "%8s", "%d", "dangling %s%"])
def test_percent_transfer_retains_generic_dispatch_on_other_operators(template: str) -> None:
    intern = ids.SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    stmt = IRBinOp(StmtId(2), SourceSpan("fixture.py", 1, 0), "out", BinOpKind.MOD, "lhs", "rhs")
    args = {
        "lhs": ProductLatticeVal.from_exact_atom(literal_atom(template, intern)),
        "rhs": ProductLatticeVal.from_exact_atom(literal_atom("door", intern)),
    }
    assert (
        transfer_scalar_instruction(stmt, args.__getitem__, intern, norm, AbstractInterpOptions())
        is None
    )


def test_percent_transfer_rejects_a_string_subclass_inside_exact_support() -> None:
    class Custom(str):
        def __mod__(self, value: object) -> str:
            raise AssertionError("custom modulo invoked")

        def __str__(self) -> str:
            raise AssertionError("custom conversion invoked")

    intern = ids.SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    stmt = IRBinOp(StmtId(2), SourceSpan("fixture.py", 1, 0), "out", BinOpKind.MOD, "lhs", "rhs")
    normal_template = ProductLatticeVal.from_exact_atom(literal_atom("%s", intern))
    override = intern.intern_atom(
        ids.AtomDescriptor(ids.AtomKind.CONST_STR, "Custom", const_val=Custom("%s"))
    )
    exact_argument = ProductLatticeVal.from_exact_atom(literal_atom("door", intern))
    custom = ProductLatticeVal.from_exact_atom(override)
    for left, right in (
        (normal_template.join(custom, norm), exact_argument),
        (normal_template, custom),
    ):
        args = {"lhs": left, "rhs": right}
        assert (
            transfer_scalar_instruction(
                stmt, args.__getitem__, intern, norm, AbstractInterpOptions()
            )
            is None
        )


def test_widened_percent_facts_keep_affixes_and_samples_in_full_mode() -> None:
    format_string = "open_%s_end"
    template = text(format_string)
    alternatives = ("door", "gate", "window")
    input_facts = [
        ScalarFactBundle(str_val=StrLattice.finite(alternatives, 2)),
        text(*alternatives),
        ScalarFactBundle(str_val=StrLattice()),
    ]
    for argument in input_facts:
        full = AbstractInterpOptions(max_const_strs=2)
        result = scalar_bridge._builtin_string_percent(template, argument, full)
        assert result is not None
        strings = result.str_val
        assert strings.consts is None
        assert strings.prefixes == {"open_"} and strings.suffixes == {"_end"}
        concrete = {format_string % word for word in alternatives}
        assert all(strings.contains(concrete_value) for concrete_value in concrete)
        if argument.str_val != StrLattice():
            assert strings.residual_consts == {"open_door_end", "open_gate_end"}
        bounded = AbstractInterpOptions(
            max_const_strs=2, scalar_domain_level=ScalarDomainLevel.BOUNDED_CONSTS
        )
        assert scalar_bridge._builtin_string_percent(
            template, argument, bounded
        ) == ScalarFactBundle(str_val=StrLattice())
