"""Bridge scalar domains and the atom product used by local interpretation."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TypeAlias

from pythonstan.tcb_core import ir_ops as ops
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine.domains import scalar_domains as scalar
from pythonstan.tcb_core.options import AbstractInterpOptions, ScalarDomainLevel

ScalarLiteral: TypeAlias = int | str | bytes | bool | float | None
_POSITIONAL_STRING_PERCENT = re.compile(r"((?:[^%]|%%)*)%s((?:[^%]|%%)*)")
_FLOAT_KINDS = frozenset({ids.AtomKind.CONST_FLOAT, ids.AtomKind.FLOAT_TOP})


def merge_scalar_facts(
    left: scalar.ScalarFactBundle,
    right: scalar.ScalarFactBundle,
    *,
    opts: AbstractInterpOptions,
    widen: bool,
) -> scalar.ScalarFactBundle:
    """Join dimensions with the effective scalar mode and loop policy."""
    full = opts.scalar_domain_level is ScalarDomainLevel.CONSTS_PLUS_INTERVAL_AND_STR_PATTERN
    if widen and full:
        ints = left.int_val.widen(right.int_val)
        strings = left.str_val.widen(right.str_val, opts.max_const_strs)
    else:
        ints = left.int_val.join(right.int_val, opts.max_const_ints)
        strings = left.str_val.join(right.str_val, opts.max_const_strs)
    if not full and ints.consts is None:
        ints = scalar.IntLattice()
    if not full and strings.consts is None:
        strings = scalar.StrLattice()
    return scalar.ScalarFactBundle(
        left.bool_val | right.bool_val, ints, strings, left.float_known or right.float_known
    )


def literal_atom(value: ScalarLiteral, intern: ids.SessionInternTable) -> ids.AtomId:
    """Intern a literal or the closed float type representative."""
    if value is None:
        return ids.NONE_ATOM_ID
    if isinstance(value, bool):
        return ids.TRUE_ATOM_ID if value else ids.FALSE_ATOM_ID
    if isinstance(value, float):
        return intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.FLOAT_TOP, "builtins.float"))
    kind = ids.AtomKind(f"Const{type(value).__name__.title()}")
    try:
        label = repr(value)
    except ValueError:
        assert isinstance(value, int)
        label = hex(value)
    return intern.intern_atom(ids.AtomDescriptor(kind, label, const_val=value))


def _boolean_facet(
    kinds: set[ids.AtomKind], atoms: tuple[ids.AtomDescriptor, ...]
) -> scalar.BoolLattice:
    result = (
        scalar.BoolLattice.FALSE if ids.AtomKind.CONST_NONE in kinds else scalar.BoolLattice.BOT
    )
    for desc in atoms:
        if desc.kind is ids.AtomKind.CONST_BOOL:
            result |= scalar.BoolLattice.TRUE if desc.const_val else scalar.BoolLattice.FALSE
    return result


def _literal_facets(
    atoms: tuple[ids.AtomDescriptor, ...], opts: AbstractInterpOptions
) -> tuple[scalar.IntLattice, scalar.StrLattice]:
    kind = ids.AtomKind
    ints = scalar.IntLattice.finite(
        (a.const_val for a in atoms if a.kind is kind.CONST_INT and isinstance(a.const_val, int)),
        opts.max_const_ints,
    )
    strings = scalar.StrLattice.finite(
        (a.const_val for a in atoms if a.kind is kind.CONST_STR and isinstance(a.const_val, str)),
        opts.max_const_strs,
    )
    return ints, strings


def _scalar_kinds(
    atoms: tuple[ids.AtomDescriptor, ...],
    *,
    truth_only: bool,
    strict_builtin_strings: bool,
) -> set[ids.AtomKind] | None:
    kinds = {desc.kind for desc in atoms}
    kind = ids.AtomKind
    integer = {kind.CONST_INT, kind.INT_TOP}
    string = {kind.CONST_STR, kind.STR_TOP}
    supported = integer | string | _FLOAT_KINDS | {kind.CONST_BOOL}
    if truth_only:
        supported.add(kind.CONST_NONE)
    if not kinds <= supported:
        return None
    if (
        strict_builtin_strings
        and kind.CONST_STR in kinds
        and any(desc.kind is kind.CONST_STR and type(desc.const_val) is not str for desc in atoms)
    ):
        return None
    return kinds


def scalar_operand(
    value: ProductLatticeVal,
    intern: ids.SessionInternTable,
    opts: AbstractInterpOptions,
    *,
    truth_only: bool = False,
    strict_builtin_strings: bool = False,
) -> scalar.ScalarFactBundle | None:
    """Accept only nonempty, closed builtin scalar supports.

    An operand with open or non-scalar alternatives requires protocol transfer.
    """
    if not value.is_closed_exact() or value.v_exact.is_empty():
        return None
    atoms = tuple(intern.get_atom(ids.AtomId(a)) for a in value.v_exact)
    kinds = _scalar_kinds(
        atoms, truth_only=truth_only, strict_builtin_strings=strict_builtin_strings
    )
    if kinds is None:
        return None
    kind = ids.AtomKind
    ints, strings = _literal_facets(atoms, opts)
    return scalar.ScalarFactBundle(
        _boolean_facet(kinds, atoms),
        scalar.IntLattice() if kind.INT_TOP in kinds else ints,
        scalar.StrLattice() if kind.STR_TOP in kinds else strings,
        bool(kinds & _FLOAT_KINDS),
    )


def scalar_product(
    result: scalar.ScalarFactBundle,
    intern: ids.SessionInternTable,
    norm: ConstantQuotientNormalizer,
) -> ProductLatticeVal:
    """Project symbolic facts through the session's existing constant quotient."""
    atoms = []
    if result.bool_val & scalar.BoolLattice.TRUE:
        atoms.append(ids.TRUE_ATOM_ID)
    if result.bool_val & scalar.BoolLattice.FALSE:
        atoms.append(ids.FALSE_ATOM_ID)
    if result.int_val.consts is None:
        atoms.append(ids.INT_TOP_ID)
    if result.str_val.consts is None:
        atoms.append(ids.STR_TOP_ID)
    if result.float_known:
        atoms.append(literal_atom(0.0, intern))
    atoms.extend(literal_atom(v, intern) for v in sorted(result.int_val.consts or ()))
    atoms.extend(literal_atom(v, intern) for v in sorted(result.str_val.consts or ()))
    return ProductLatticeVal(v_exact=norm.normalize_atoms(bitset_from_ints(atoms)))


ScalarInstruction: TypeAlias = ops.IRBinOp | ops.IRAugAssign | ops.IRUnaryOp


@dataclass(frozen=True, slots=True)
class ScalarTransfer:
    normal: ProductLatticeVal
    errors: frozenset[str] = frozenset()


def _percent_affixes(templates: frozenset[str]) -> list[tuple[str, str]] | None:
    pairs = []
    for template in templates:
        match = _POSITIONAL_STRING_PERCENT.fullmatch(template)
        if match is None:
            return None
        head, tail = match.groups()
        pairs.append((head.replace("%%", "%"), tail.replace("%%", "%")))
    return pairs


def _interpolate_percent(
    affixes: list[tuple[str, str]], argument: scalar.StrLattice, limit: int
) -> scalar.StrLattice:
    literals = argument.consts
    if literals is not None:
        return scalar.StrLattice.finite(
            (head + literal + tail for head, tail in affixes for literal in literals),
            limit,
        )
    result = scalar.StrLattice.finite((), limit)
    for head, tail in affixes:
        start = scalar.StrLattice.finite((head,), limit)
        end = scalar.StrLattice.finite((tail,), limit)
        result = result.join(start.concat(argument, limit).concat(end, limit), limit)
    samples = {head + item + tail for head, tail in affixes for item in argument.residual_consts}
    return replace(result, residual_consts=frozenset(sorted(samples)[:limit]))


def _builtin_string_percent(
    left: scalar.ScalarFactBundle, right: scalar.ScalarFactBundle, opts: AbstractInterpOptions
) -> scalar.ScalarFactBundle | None:
    """Interpolate plain strings with one positional %s and literal %% escapes."""
    template, argument = left.str_val, right.str_val
    if not template.consts or argument.is_bot:
        return None
    if (left, right) != (
        scalar.ScalarFactBundle(str_val=template),
        scalar.ScalarFactBundle(str_val=argument),
    ):
        return None
    affixes = _percent_affixes(template.consts)
    if affixes is None:
        return None
    level = opts.scalar_domain_level
    if level is ScalarDomainLevel.ATOMS_ONLY:
        return scalar.ScalarFactBundle(str_val=scalar.StrLattice())
    result = _interpolate_percent(affixes, argument, opts.max_const_strs)
    if level is ScalarDomainLevel.BOUNDED_CONSTS and result.consts is None:
        result = scalar.StrLattice()
    return scalar.ScalarFactBundle(str_val=result)


def _identity_result(
    lhs: ProductLatticeVal, rhs: ProductLatticeVal, op: ops.BinOpKind
) -> ScalarTransfer:
    canonical = frozenset({ids.NONE_ATOM_ID, ids.TRUE_ATOM_ID, ids.FALSE_ATOM_ID})
    left, right = frozenset(lhs.v_exact), frozenset(rhs.v_exact)
    known = lhs.is_closed_exact() and rhs.is_closed_exact() and left and right
    if not known or not (left | right) <= canonical:
        return ScalarTransfer(
            ProductLatticeVal(v_exact=bitset_from_ints(canonical - {ids.NONE_ATOM_ID}))
        )
    same, different = bool(left & right), len(left | right) > 1
    if op is ops.BinOpKind.IS_NOT:
        same, different = different, same
    atoms = tuple(
        atom
        for atom, possible in ((ids.TRUE_ATOM_ID, same), (ids.FALSE_ATOM_ID, different))
        if possible
    )
    return ScalarTransfer(ProductLatticeVal(v_exact=bitset_from_ints(atoms)))


def _eval_binary(
    op: ops.BinOpKind,
    left: ProductLatticeVal,
    right: ProductLatticeVal,
    intern: ids.SessionInternTable,
    opts: AbstractInterpOptions,
) -> tuple[scalar.ScalarFactBundle | None, frozenset[str]]:
    if op is ops.BinOpKind.POW and any(
        exact_integer_values(value, intern) is None for value in (left, right)
    ):
        return None, frozenset()
    percent = op is ops.BinOpKind.MOD
    strict_str = percent or op in (ops.BinOpKind.EQ, ops.BinOpKind.NE)
    lhs = scalar_operand(left, intern, opts, strict_builtin_strings=strict_str)
    rhs = scalar_operand(right, intern, opts, strict_builtin_strings=strict_str)
    if lhs is None or rhs is None:
        return None, frozenset()
    result, errors = scalar.eval_scalar_binop(op, lhs, rhs, opts)
    if percent and result is None:
        result = _builtin_string_percent(lhs, rhs, opts)
    return result, errors


def transfer_scalar_instruction(
    stmt: ScalarInstruction,
    read: Callable[[str], ProductLatticeVal],
    intern: ids.SessionInternTable,
    norm: ConstantQuotientNormalizer,
    opts: AbstractInterpOptions,
) -> ScalarTransfer | None:
    """Evaluate proven builtin scalar operands and keep Python exceptions separate."""
    if isinstance(stmt, ops.IRUnaryOp):
        truth = stmt.op in (ops.UnaryOpKind.TRUTH, ops.UnaryOpKind.NOT)
        operand = scalar_operand(read(stmt.operand_var), intern, opts, truth_only=truth)
        if operand is None:
            return None
        result, errors = scalar.eval_scalar_unaryop(stmt.op, operand, opts)
    else:
        names = (
            (stmt.left_var, stmt.right_var)
            if isinstance(stmt, ops.IRBinOp)
            else (stmt.base_var, stmt.rhs_var)
        )
        left, right = read(names[0]), read(names[1])
        if isinstance(stmt, ops.IRBinOp) and stmt.op in (ops.BinOpKind.IS, ops.BinOpKind.IS_NOT):
            return _identity_result(left, right, stmt.op)
        result, errors = _eval_binary(stmt.op, left, right, intern, opts)
    return None if result is None else ScalarTransfer(scalar_product(result, intern, norm), errors)


def exact_integer_values(
    value: ProductLatticeVal, intern: ids.SessionInternTable
) -> tuple[int, ...] | None:
    """Decode closed, concrete integer atoms without accepting booleans or a top."""
    if not value.is_closed_exact() or not value.v_exact:
        return None
    numbers = []
    for atom in map(ids.AtomId, value.v_exact):
        desc = intern.get_atom(atom)
        if desc.kind is not ids.AtomKind.CONST_INT or type(desc.const_val) is not int:
            return None
        numbers.append(desc.const_val)
    return tuple(numbers)


def advance_range_cursor(
    positions: tuple[int, ...],
    end: int,
    default: ProductLatticeVal | None,
    intern: ids.SessionInternTable,
    norm: ConstantQuotientNormalizer,
) -> tuple[ProductLatticeVal, ProductLatticeVal, bool]:
    """Produce successful next values and cursor values at the exact bound."""
    advances = tuple(position for position in positions if position < end)
    stopped = len(advances) != len(positions)
    normal = ProductLatticeVal.bottom()
    cursor = ProductLatticeVal.bottom()
    for position in advances:
        normal = normal.join(
            ProductLatticeVal.from_exact_atom(literal_atom(position, intern)), norm
        )
        cursor = cursor.join(
            ProductLatticeVal.from_exact_atom(literal_atom(position + 1, intern)), norm
        )
    if stopped and default is not None:
        normal = normal.join(default, norm)
        cursor = cursor.join(ProductLatticeVal.from_exact_atom(literal_atom(end, intern)), norm)
    return normal, cursor, stopped
