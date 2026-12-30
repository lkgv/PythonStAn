"""Non-absorbing product of exact evidence, heuristic evidence, and open ports."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from enum import Enum
from types import MethodType
from typing import Final

from pythonstan.tcb_core.lattice.adaptive_bitset import (
    BLOCK_MASK,
    BLOCK_SHIFT,
    AdaptiveBitSet,
    bitset_from_ints,
)
from pythonstan.tcb_core.lattice.intern_table import (
    INT_TOP_ID,
    STR_TOP_ID,
    AtomDescriptor,
    AtomId,
    AtomKind,
    PortId,
    SessionInternTable,
)

K_CONST_MAX: Final[int] = 16
WIDE_SLOT_CAP: Final[int] = 2048
_EMPTY_SUPPORT: Final = AdaptiveBitSet.empty()
_EMPTY_SUPPORT_STORAGE: Final[tuple[()]] = ()


class ProvTag(Enum):
    """Record whether a known atom rests on exact or heuristic evidence."""

    EXACT = "@Exact"
    HEURISTIC_SEED = "@HeuristicSeed"


class ConstantQuotientNormalizer:
    """Map finite supports to their bounded constant quotient representatives."""

    def __init__(self, intern: SessionInternTable, k_const_max: int = K_CONST_MAX) -> None:
        if type(k_const_max) is not int or not 2 <= k_const_max <= 64:
            raise ValueError("k_const_max must be an integer between 2 and 64")
        self._intern = intern
        self._k_const_max = k_const_max
        self._const_count = 0
        self._str_mask = self._int_mask = AdaptiveBitSet.empty()

    def _refresh_masks(self) -> None:
        count = self._intern.const_atom_count()
        if count != self._const_count:
            self._str_mask = bitset_from_ints(self._intern.const_str_atom_ids())
            self._int_mask = bitset_from_ints(self._intern.const_int_atom_ids())
            self._const_count = count

    def _collapse_constants(
        self, atoms: AdaptiveBitSet, mask: AdaptiveBitSet, top: AtomId
    ) -> AdaptiveBitSet:
        if mask.is_empty():
            return atoms
        concrete = atoms.intersection(mask)
        if concrete.is_empty():
            return atoms
        if len(concrete) > self._k_const_max or atoms.contains(top):
            return atoms.difference(concrete).add(top)
        return atoms

    def normalize_atoms(self, atoms: AdaptiveBitSet) -> AdaptiveBitSet:
        """Collapse excessive constants and widened instance sets."""
        if not atoms.blocks:
            ids = atoms.inline
            if len(ids) <= self._k_const_max and STR_TOP_ID not in ids and INT_TOP_ID not in ids:
                return atoms
        elif (
            len(atoms) <= self._k_const_max
            and not atoms.contains(STR_TOP_ID)
            and not atoms.contains(INT_TOP_ID)
        ):
            return atoms
        self._refresh_masks()
        result = self._collapse_constants(atoms, self._str_mask, STR_TOP_ID)
        result = self._collapse_constants(result, self._int_mask, INT_TOP_ID)
        if len(result) > WIDE_SLOT_CAP:
            return collapse_wide_atoms_to_class_rep(result, self._intern)
        return result


def _native_single_block(blocks: tuple[tuple[int, int], ...]) -> tuple[int, int] | None:
    """Read one validated sparse block without invoking a foreign layout."""
    if type(blocks) is not tuple or len(blocks) != 1:
        return None
    (pair,) = blocks
    if type(pair) is not tuple or len(pair) != 2:
        return None
    block, mask = pair
    return pair if type(block) is type(mask) is int else None


_NORMALIZE_ATOMS = ConstantQuotientNormalizer.normalize_atoms


def _single_block_covers_inline(blocks: tuple[tuple[int, int], ...], right: AdaptiveBitSet) -> bool:
    """Prove native inline containment with one sparse block's membership mask."""
    rhs = right.inline
    if type(rhs) is not tuple or not rhs or right.blocks is not _EMPTY_SUPPORT_STORAGE:
        return False
    native = _native_single_block(blocks)
    if native is None:
        return False
    block, mask = native
    for value in rhs:
        if (
            type(value) is not int
            or value >> BLOCK_SHIFT != block
            or not mask & (1 << (value & BLOCK_MASK))
        ):
            return False
    return True


def _covered_block_union(left: AdaptiveBitSet, right: AdaptiveBitSet) -> AdaptiveBitSet | None:
    """Handle covered inline and sparse supports with an exact blocked left operand."""
    if right.inline is not _EMPTY_SUPPORT_STORAGE:
        return left if _single_block_covers_inline(left.blocks, right) else None
    if right.blocks is _EMPTY_SUPPORT_STORAGE:
        return None
    lhs, rhs = _native_single_block(left.blocks), _native_single_block(right.blocks)
    if lhs is None or rhs is None or lhs[0] != rhs[0]:
        return None
    block, left_mask = lhs
    right_mask = rhs[1]
    if left_mask == right_mask:
        return left
    merged = left_mask | right_mask
    if merged not in (left_mask, right_mask):
        return None
    # A strict subset still yields a fresh wrapper and block tuple.
    return AdaptiveBitSet(blocks=((block, merged),))


def _union_support(left: AdaptiveBitSet, right: AdaptiveBitSet) -> AdaptiveBitSet:
    """Combine native supports directly when their layout proves the union."""
    if type(left) is type(right) is AdaptiveBitSet:
        lhs, rhs = left.inline, right.inline
        if lhs and rhs:
            if lhs is rhs:
                return left
            ids = lhs + rhs
            for value in ids:
                if type(value) is not int:
                    break
            else:
                return left if lhs == rhs else AdaptiveBitSet(inline=ids)
        elif lhs is _EMPTY_SUPPORT_STORAGE:
            if left.blocks is _EMPTY_SUPPORT_STORAGE:
                return right
            if (covered := _covered_block_union(left, right)) is not None:
                return covered
    return left.union(right)


@dataclass(frozen=True, slots=True)
class ProductLatticeVal:
    """Carry exact and heuristic atom supports independently of open ports."""

    v_exact: AdaptiveBitSet = _EMPTY_SUPPORT
    v_heur: AdaptiveBitSet = _EMPTY_SUPPORT
    omega_open: AdaptiveBitSet = _EMPTY_SUPPORT

    @classmethod
    def bottom(cls) -> ProductLatticeVal:
        """Return the empty product lattice value."""
        return cls()

    @classmethod
    def from_exact_atom(cls, aid: AtomId) -> ProductLatticeVal:
        """Create a value with one exact atom."""
        return cls(v_exact=AdaptiveBitSet.singleton(aid))

    @classmethod
    def from_open_port(cls, pid: PortId) -> ProductLatticeVal:
        """Create a value with one unresolved port."""
        return cls(omega_open=AdaptiveBitSet.singleton(pid))

    def all_known_atoms(self) -> AdaptiveBitSet:
        """Return the union of exact and heuristic candidates."""
        return self.v_exact.union(self.v_heur)

    def relies_on_heuristic(self) -> bool:
        """Return whether some candidate has only heuristic support."""
        heuristic, exact = self.v_heur, self.v_exact
        if (
            type(heuristic) is type(exact) is AdaptiveBitSet
            and heuristic.inline is _EMPTY_SUPPORT_STORAGE
            and heuristic.blocks is exact.blocks is _EMPTY_SUPPORT_STORAGE
            and type(exact.inline) is tuple
        ):
            # An empty left support is covered without packing native inline IDs.
            for atom in exact.inline:
                if type(atom) is not int:
                    break
            else:
                return False
        return not heuristic.issubset(exact)

    def is_closed_exact(self) -> bool:
        """Return whether all evidence is exact and all boundaries closed."""
        return self.omega_open.is_empty() and not self.relies_on_heuristic()

    def effective_tag(self, aid: AtomId) -> ProvTag | None:
        """Select exact evidence in preference to heuristic evidence."""
        if self.v_exact.contains(aid):
            return ProvTag.EXACT
        if self.v_heur.contains(aid):
            return ProvTag.HEURISTIC_SEED
        return None

    def join(self, other: ProductLatticeVal, norm: ConstantQuotientNormalizer) -> ProductLatticeVal:
        """Join and normalize each atom support while retaining every open port."""
        exact = norm.normalize_atoms(_union_support(self.v_exact, other.v_exact))
        heuristic = norm.normalize_atoms(_union_support(self.v_heur, other.v_heur))
        opened = _union_support(self.omega_open, other.omega_open)
        if exact is self.v_exact and heuristic is self.v_heur and opened is self.omega_open:
            return self
        if exact is other.v_exact and heuristic is other.v_heur and opened is other.omega_open:
            return other
        return ProductLatticeVal(exact, heuristic, opened)

    def diff_delta(self, prev: ProductLatticeVal) -> ProductLatticeVal:
        """Return newly present IDs separately for each component."""
        return ProductLatticeVal(
            self.v_exact.difference(prev.v_exact),
            self.v_heur.difference(prev.v_heur),
            self.omega_open.difference(prev.omega_open),
        )


def _reuse_incoming_mask(
    previous: ProductLatticeVal,
    incoming: ProductLatticeVal,
    joined: ProductLatticeVal,
) -> ProductLatticeVal:
    """Retain an incoming native slot once the completed join proves equal support."""
    if type(previous) is not ProductLatticeVal or type(incoming) is not ProductLatticeVal:
        return joined
    left, right, result = previous.omega_open, incoming.omega_open, joined.omega_open
    if not (type(left) is type(right) is type(result) is AdaptiveBitSet):
        return joined
    if not (left.inline is right.inline is result.inline is _EMPTY_SUPPORT_STORAGE):
        return joined
    if joined.v_exact is not incoming.v_exact or joined.v_heur is not incoming.v_heur:
        return joined
    incoming_block = _native_single_block(right.blocks)
    if _native_single_block(left.blocks) is None or incoming_block is None:
        return joined
    return incoming if _native_single_block(result.blocks) == incoming_block else joined


def _uses_original_normalizer(norm: ConstantQuotientNormalizer) -> bool:
    normalizer = norm.normalize_atoms if type(norm) is ConstantQuotientNormalizer else None
    return (
        type(normalizer) is MethodType
        and normalizer.__self__ is norm
        and normalizer.__func__ is _NORMALIZE_ATOMS
    )


def make_environment_join(
    norm: ConstantQuotientNormalizer,
) -> Callable[[ProductLatticeVal, ProductLatticeVal], ProductLatticeVal]:
    """Join local environment slots while sharing verified incoming mask storage."""

    def join(previous: ProductLatticeVal, incoming: ProductLatticeVal) -> ProductLatticeVal:
        native = _uses_original_normalizer(norm)
        joined = previous.join(incoming, norm)
        if (
            not native
            or type(joined) is not ProductLatticeVal
            or joined is previous
            or joined is incoming
        ):
            return joined
        reused = _reuse_incoming_mask(previous, incoming, joined)
        if reused is incoming and _uses_original_normalizer(norm):
            return incoming
        return joined

    return join


def lattice_leq(lhs: ProductLatticeVal, rhs: ProductLatticeVal, intern: SessionInternTable) -> bool:
    """Test componentwise inclusion in the constant and instance quotient."""
    return (
        lhs.omega_open.issubset(rhs.omega_open)
        and next(uncovered_atom_ids(lhs.v_exact, rhs.v_exact, intern), None) is None
        and next(uncovered_atom_ids(lhs.v_heur, rhs.v_heur, intern), None) is None
    )


def uncovered_atom_ids(
    lhs: AdaptiveBitSet, rhs: AdaptiveBitSet, intern: SessionInternTable
) -> Iterator[AtomId]:
    """Report every atom outside the same quotient inclusion used by the lattice."""
    missing = lhs.difference(rhs)
    if missing.is_empty():
        return
    has_str_top = rhs.contains(STR_TOP_ID)
    has_int_top = rhs.contains(INT_TOP_ID)
    classes: set[str] = set()
    for aid in rhs:
        desc = intern.get_atom(AtomId(aid))
        if desc.kind is AtomKind.CLASS_REP and desc.class_qualname is not None:
            classes.add(desc.class_qualname)
    for aid in missing:
        atom = AtomId(aid)
        desc = intern.get_atom(atom)
        if desc.kind is AtomKind.CONST_STR and has_str_top:
            continue
        if desc.kind is AtomKind.CONST_INT and has_int_top:
            continue
        if desc.kind is AtomKind.INSTANCE and desc.class_qualname in classes:
            continue
        yield atom


def collapse_wide_atoms_to_class_rep(
    atoms: AdaptiveBitSet, intern: SessionInternTable
) -> AdaptiveBitSet:
    """Replace typed instance atoms with one representative per known class."""
    result: list[AtomId] = []
    for aid in atoms:
        desc = intern.get_atom(AtomId(aid))
        name = desc.class_qualname
        if desc.kind is AtomKind.INSTANCE and name is not None:
            result.append(
                intern.intern_atom(AtomDescriptor(AtomKind.CLASS_REP, name, class_qualname=name))
            )
        else:
            result.append(AtomId(aid))
    return bitset_from_ints(result)
