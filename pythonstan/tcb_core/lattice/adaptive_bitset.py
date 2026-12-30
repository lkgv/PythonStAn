"""Canonical immutable sets of nonnegative IDs with bounded block masks."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import Final, TypeAlias

INLINE_THRESHOLD: Final[int] = 4
BLOCK_SHIFT: Final[int] = 12
BLOCK_MASK: Final[int] = 0xFFF
_BITS_PER_BLOCK: Final[int] = 1 << BLOCK_SHIFT
_Blocks: TypeAlias = tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class AdaptiveBitSet:
    """Store up to four IDs inline and larger sets in sparse 4096-bit blocks."""

    inline: tuple[int, ...] = ()
    blocks: _Blocks = ()

    def __post_init__(self) -> None:
        if self.inline and self.blocks:
            raise ValueError("Specify inline IDs or blocks")
        if self.inline:
            inline = tuple(sorted(set(self.inline)))
            _validate_id(inline[0])
            if len(inline) > INLINE_THRESHOLD:
                object.__setattr__(self, "blocks", _group_ordered_ids(inline))
                inline = ()
            object.__setattr__(self, "inline", inline)
        elif self.blocks and _checked_block_size(self.blocks) <= INLINE_THRESHOLD:
            object.__setattr__(self, "inline", tuple(self))
            object.__setattr__(self, "blocks", ())

    @classmethod
    def empty(cls) -> AdaptiveBitSet:
        """Construct the canonical empty set."""
        return cls()

    @classmethod
    def singleton(cls, val: int) -> AdaptiveBitSet:
        """Construct an inline singleton, regardless of the ID's size."""
        return cls(inline=(val,))

    def is_empty(self) -> bool:
        """Return whether the set contains zero IDs."""
        return not self.inline and not self.blocks

    def contains(self, val: int) -> bool:
        """Check membership using binary search when the set is blocked."""
        _validate_id(val)
        if not self.blocks:
            return val in self.inline
        block = val >> BLOCK_SHIFT
        index = bisect_left(self.blocks, (block, 0))
        return (
            index < len(self.blocks)
            and self.blocks[index][0] == block
            and bool(self.blocks[index][1] & (1 << (val & BLOCK_MASK)))
        )

    def add(self, val: int) -> AdaptiveBitSet:
        """Return the set with the supplied ID included."""
        if self.contains(val):
            return self
        if not self.blocks:
            return AdaptiveBitSet(inline=(*self.inline, val))
        block = val >> BLOCK_SHIFT
        index = bisect_left(self.blocks, (block, 0))
        mask = 1 << (val & BLOCK_MASK)
        end = index
        if index < len(self.blocks) and self.blocks[index][0] == block:
            mask |= self.blocks[index][1]
            end += 1
        return AdaptiveBitSet(blocks=(*self.blocks[:index], (block, mask), *self.blocks[end:]))

    def union(self, other: AdaptiveBitSet) -> AdaptiveBitSet:
        """Return IDs present in either operand."""
        if self.is_empty():
            return other
        if other.is_empty() or self == other:
            return self
        return self._combine(other, lambda left, right: left | right)

    def intersection(self, other: AdaptiveBitSet) -> AdaptiveBitSet:
        """Return IDs present in both operands."""
        return self._combine(other, lambda left, right: left & right)

    def difference(self, other: AdaptiveBitSet) -> AdaptiveBitSet:
        """Return IDs in this set after removing those in the other."""
        return self._combine(other, lambda left, right: left & ~right)

    def issubset(self, other: AdaptiveBitSet) -> bool:
        """Check whether the other set covers every ID of this set."""
        return all(
            left & ~right == 0
            for _, left, right in _aligned_blocks(self._as_blocks(), other._as_blocks())
        )

    def __len__(self) -> int:
        """Return the cardinality."""
        return len(self.inline) + sum(popcount_u4096(mask) for _, mask in self.blocks)

    def __iter__(self) -> Iterator[int]:
        """Yield IDs in ascending numerical order."""
        yield from self.inline
        for block, mask in self.blocks:
            yield from iter_set_bits_u4096(block << BLOCK_SHIFT, mask)

    def _as_blocks(self) -> _Blocks:
        return self.blocks or _group_ordered_ids(self.inline)

    def _combine(self, other: AdaptiveBitSet, op: Callable[[int, int], int]) -> AdaptiveBitSet:
        blocks = []
        for block, left, right in _aligned_blocks(self._as_blocks(), other._as_blocks()):
            mask = op(left, right)
            if mask:
                blocks.append((block, mask))
        return AdaptiveBitSet(blocks=tuple(blocks))


def _validate_id(value: int) -> None:
    if value < 0:
        raise ValueError("IDs must be nonnegative")


def _validate_mask(mask: int) -> None:
    if mask < 0 or mask.bit_length() > _BITS_PER_BLOCK:
        raise ValueError("Block masks must be unsigned 4096-bit integers")


def popcount_u4096(mask: int) -> int:
    """Return the number of bits set in an unsigned block mask."""
    _validate_mask(mask)
    return mask.bit_count()


def iter_set_bits_u4096(base_offset: int, mask: int) -> Iterator[int]:
    """Yield absolute offsets of set bits in a block mask."""
    _validate_id(base_offset)
    _validate_mask(mask)
    while mask:
        lowest_bit = mask & -mask
        yield base_offset + lowest_bit.bit_length() - 1
        mask ^= lowest_bit


def bitset_from_ints(values: Iterable[int]) -> AdaptiveBitSet:
    """Collect IDs with deduplication and canonical storage."""
    checked = []
    for value in values:
        _validate_id(value)
        checked.append(value)
    return AdaptiveBitSet(inline=tuple(checked))


def _checked_block_size(blocks: _Blocks) -> int:
    size = 0
    previous = -1
    for index, mask in blocks:
        if index <= previous or mask == 0:
            raise ValueError("Block indices must increase and masks must be nonzero")
        previous = index
        size += popcount_u4096(mask)
    return size


def _group_ordered_ids(values: Iterable[int]) -> _Blocks:
    grouped: dict[int, int] = {}
    for value in values:
        block = value >> BLOCK_SHIFT
        grouped[block] = grouped.get(block, 0) | (1 << (value & BLOCK_MASK))
    return tuple(grouped.items())


def _aligned_blocks(left: _Blocks, right: _Blocks) -> Iterator[tuple[int, int, int]]:
    """Merge the sparse block streams, supplying zero for a missing operand."""
    left_iter, right_iter = iter(left), iter(right)
    left_item, right_item = next(left_iter, None), next(right_iter, None)
    while left_item is not None and right_item is not None:
        left_index, left_mask = left_item
        right_index, right_mask = right_item
        if left_index < right_index:
            yield left_index, left_mask, 0
            left_item = next(left_iter, None)
        elif right_index < left_index:
            yield right_index, 0, right_mask
            right_item = next(right_iter, None)
        else:
            yield left_index, left_mask, right_mask
            left_item, right_item = next(left_iter, None), next(right_iter, None)
    if left_item is not None:
        yield left_item[0], left_item[1], 0
        yield from ((index, mask, 0) for index, mask in left_iter)
    if right_item is not None:
        yield right_item[0], 0, right_item[1]
        yield from ((index, 0, mask) for index, mask in right_iter)
