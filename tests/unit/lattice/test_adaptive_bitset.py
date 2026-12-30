"""Tests for canonical sparse sets and their algebra."""

from __future__ import annotations

from collections.abc import Iterator
from random import Random

import pytest

from pythonstan.tcb_core.lattice.adaptive_bitset import (
    BLOCK_MASK,
    BLOCK_SHIFT,
    AdaptiveBitSet,
    bitset_from_ints,
    iter_set_bits_u4096,
    popcount_u4096,
)

pytestmark = pytest.mark.tier0


def test_large_ids_are_inline_or_confined_to_one_bounded_block() -> None:
    value = 1_000_000
    one = AdaptiveBitSet.singleton(value)
    assert one.inline == (value,)
    assert one.blocks == ()
    assert one.add(value) is one
    block = bitset_from_ints(range(value, value + 5))
    assert block.inline == ()
    assert block.blocks == ((244, 0b11111 << (value & BLOCK_MASK)),)
    assert block.blocks[0][1].bit_length() <= 1 << BLOCK_SHIFT
    assert block.contains(value)
    assert not block.contains(value - 1)
    assert not block.contains(value - (1 << BLOCK_SHIFT))
    assert not block.contains(value + (1 << BLOCK_SHIFT))
    assert tuple(block) == tuple(range(value, value + 5))


def test_crossing_threshold_preserves_canonical_fields_and_hash() -> None:
    five = bitset_from_ints([1, 2, 3, 4, 5])
    four = bitset_from_ints([4, 3, 4, 2, 1])
    assert four.add(5) == five
    assert five.difference(AdaptiveBitSet.singleton(5)) == four
    assert five.intersection(four) == four
    assert hash(five.difference(AdaptiveBitSet.singleton(5))) == hash(four)
    assert AdaptiveBitSet(blocks=((0, 0b11110),)) == four
    assert five.union(AdaptiveBitSet.empty()) == five
    assert five.difference(five).is_empty()
    assert not five.is_empty()


def test_add_updates_only_the_sparse_block_at_the_id() -> None:
    start = bitset_from_ints((1, 2, 3, 4, 10_000))
    assert tuple(start.add(5)) == (1, 2, 3, 4, 5, 10_000)
    assert tuple(start.add(4096)) == (1, 2, 3, 4, 4096, 10_000)
    assert tuple(start.add(20_000)) == (1, 2, 3, 4, 10_000, 20_000)
    assert tuple(start) == (1, 2, 3, 4, 10_000)


def test_fixed_mask_population_and_iteration() -> None:
    mask = (1 << 4095) | 0b1001
    assert popcount_u4096(mask) == 3
    assert tuple(iter_set_bits_u4096(8192, mask)) == (8192, 8195, 12287)
    assert popcount_u4096(0) == 0
    assert tuple(iter_set_bits_u4096(0, 0)) == ()


@pytest.mark.parametrize("bad_mask", [-1, 1 << 4096])
def test_invalid_masks_fail(bad_mask: int) -> None:
    with pytest.raises(ValueError, match="4096"):
        popcount_u4096(bad_mask)
    with pytest.raises(ValueError, match="4096"):
        tuple(iter_set_bits_u4096(0, bad_mask))


def test_invalid_values_fail_at_boundaries() -> None:
    bag = AdaptiveBitSet.empty()
    for fn in (bag.singleton, bag.add, bag.contains):
        with pytest.raises(ValueError, match="nonnegative"):
            fn(-1)
    with pytest.raises(ValueError, match="nonnegative"):
        bitset_from_ints([2, -1])
    with pytest.raises(ValueError, match="nonnegative"):
        tuple(iter_set_bits_u4096(-1, 1))
    with pytest.raises(ValueError, match="Specify"):
        AdaptiveBitSet(inline=(1,), blocks=((0, 0b1),))
    with pytest.raises(ValueError, match="indices"):
        AdaptiveBitSet(blocks=((1, 1), (0, 1)))
    with pytest.raises(ValueError, match="nonzero"):
        AdaptiveBitSet(blocks=((0, 0),))


def test_set_algebra_matches_two_hundred_reference_pairs() -> None:
    rng = Random(20261130)
    for _ in range(200):
        left = frozenset(rng.sample(range(20_001), rng.randrange(24)))
        right = frozenset(rng.sample(range(20_001), rng.randrange(24)))
        a, b = bitset_from_ints(left), bitset_from_ints(right)
        for result, expected in (
            (a.union(b), left | right),
            (a.intersection(b), left & right),
            (a.difference(b), left - right),
        ):
            assert tuple(result) == tuple(sorted(expected))
            assert result == bitset_from_ints(expected)
            assert len(result) == len(expected)
        assert a.issubset(b) == left.issubset(right)


def test_merge_preserves_the_rest_of_one_sparse_operand() -> None:
    wide = bitset_from_ints((0, 1, 2, 4096, 8192, 12288, 16384))
    other = AdaptiveBitSet.singleton(2)
    assert other.issubset(wide)
    assert not wide.issubset(other)
    assert other.union(wide) == wide.union(other) == wide


def test_negative_generator_id_stops_iteration() -> None:
    def values() -> Iterator[int]:
        yield 5
        yield -1
        pytest.fail("the remaining generator must be left unread")

    with pytest.raises(ValueError, match="nonnegative"):
        bitset_from_ints(values())


def test_union_reuses_existing_immutable_supports() -> None:
    value = bitset_from_ints(range(8))
    duplicate = bitset_from_ints(reversed(range(8)))
    empty = AdaptiveBitSet.empty()
    assert value is not duplicate
    assert value.union(duplicate) is value
    assert value.union(empty) is value
    assert empty.union(value) is value
