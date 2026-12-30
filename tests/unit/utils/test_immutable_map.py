"""Verify persistence, deterministic order, and both map backends."""

from __future__ import annotations

import os
import subprocess
import sys
from operator import or_
from pathlib import Path

import pytest

from pythonstan.utils import immutable_map
from pythonstan.utils.immutable_map import (
    SHARD_COUNT,
    SHARD_MASK,
    ImmutableMap,
    ImmutableSet,
    MapBackendKind,
    immutable_map_from_pairs,
    is_c_hamt_available,
    merge_immutable_maps,
)


@pytest.mark.parametrize("prefer_c_hamt", [False, True])
def test_persistence_and_missing_key_handling(prefer_c_hamt: bool) -> None:
    empty: ImmutableMap[str, list[int] | None] = ImmutableMap.empty(prefer_c_hamt)
    expected_backend = (
        MapBackendKind.C_HAMT
        if prefer_c_hamt and is_c_hamt_available()
        else MapBackendKind.SHARDED_CDICT
    )
    assert empty.backend_kind() is expected_backend
    assert empty.get("missing") is None
    assert empty.get("missing", [-1]) == [-1]
    assert empty.remove("missing") is empty

    stored = [1]
    with_values = empty.put("z", None).put("a", stored)
    assert len(empty) == 0
    assert len(with_values) == 2
    assert "z" in with_values and with_values.get("z", [2]) is None
    assert with_values.get("a") is stored
    assert with_values.put("a", stored) is with_values
    assert with_values.put("a", [1]) is with_values
    assert with_values.put("z", None) is with_values
    assert with_values.put("a", [2]).get("a") == [2]
    assert with_values.keys() == ("a", "z")
    assert with_values.items() == (("a", [1]), ("z", None))
    assert with_values.remove("a").items() == (("z", None),)
    assert with_values.remove("x") is with_values
    assert with_values.items() == (("a", [1]), ("z", None))
    assert with_values != (("a", [1]), ("z", None))


def test_sharded_map_promotes_and_demotes_at_separate_thresholds() -> None:
    mapping: ImmutableMap[int, int] = ImmutableMap.empty(prefer_c_hamt=False)
    for key in range(64):
        mapping = mapping.put(key, key)
    assert mapping._cow is not None and mapping._cow.buckets is None
    snapshot = mapping

    for key in range(64, 200):
        mapping = mapping.put(key, key)
    assert mapping._cow is not None and mapping._cow.buckets is not None
    assert len(mapping._cow.buckets) == SHARD_COUNT
    assert all(len(shard) <= 7 for shard in mapping._cow.buckets)
    assert mapping.get(77) == 77
    assert mapping.items() == tuple((key, key) for key in range(200))
    assert snapshot.keys() == tuple(range(64))

    for key in range(199, 32, -1):
        mapping = mapping.remove(key)
    assert len(mapping) == 33
    assert mapping._cow is not None and mapping._cow.buckets is not None
    assert mapping == immutable_map_from_pairs(((key, key) for key in range(33)), False)

    mapping = mapping.remove(32)
    assert mapping._cow is not None and mapping._cow.buckets is None
    assert mapping.keys() == tuple(range(32))
    assert mapping.remove(32) is mapping


def test_shard_merge_skips_untouched_buckets_and_commutes() -> None:
    baseline = immutable_map_from_pairs(((key, 1) for key in range(256)), False)
    left = baseline.put(2, 2).put(99, 2)
    right = baseline.put(4, 4).put(101, 4)
    visited: list[tuple[int, int]] = []

    def record_join(left_value: int, right_value: int) -> int:
        visited.append((left_value, right_value))
        return left_value | right_value

    merged = merge_immutable_maps(left, right, record_join)
    assert merged == merge_immutable_maps(right, left, or_)
    assert merged.get(2) == 3 and merged.get(4) == 5
    assert merged.get(99) == 3 and merged.get(101) == 5
    assert merged.get(42) == 1
    assert visited == [(2, 1), (2, 1), (1, 4), (1, 4)]
    assert merged.keys() == tuple(range(256))

    assert baseline._cow is not None and baseline._cow.buckets is not None
    assert merged._cow is not None and merged._cow.buckets is not None
    touched = {key & SHARD_MASK for key in (2, 4, 99, 101)}
    assert all(
        left_shard is merged_shard
        for index, (left_shard, merged_shard) in enumerate(
            zip(baseline._cow.buckets, merged._cow.buckets, strict=True)
        )
        if index not in touched
    )
    assert merge_immutable_maps(merged, merged, or_) is merged
    shared = ImmutableMap(merged.backend_kind(), merged._cow, None)
    assert merge_immutable_maps(merged, shared, or_) is merged
    assert merge_immutable_maps(merged, merged.put(2, 1), or_) is merged


def test_cross_backend_merge_and_duplicate_keys() -> None:
    entries = [(key, key) for key in range(256)] + [(2, 50), (2, 40)]
    cdict = immutable_map_from_pairs(entries, False)
    preferred = immutable_map_from_pairs(entries, True)
    assert cdict.items() == preferred.items()
    assert cdict == preferred
    assert cdict.get(2) == 40
    assert cdict.backend_kind() is MapBackendKind.SHARDED_CDICT

    update = immutable_map_from_pairs([(1, 30), (2, 3), (300, 20)], True)
    left_cdict = merge_immutable_maps(cdict, update, max)
    left_preferred = merge_immutable_maps(update, cdict, max)
    assert left_cdict == left_preferred
    assert left_cdict.get(1) == 30
    assert left_cdict.get(2) == 40
    assert left_cdict.get(300) == 20
    assert len(cdict) == 256

    if preferred.backend_kind() is MapBackendKind.C_HAMT:
        shared = ImmutableMap(preferred.backend_kind(), None, preferred._hamt)
        assert merge_immutable_maps(preferred, shared, max) is preferred
        assert left_preferred.backend_kind() is MapBackendKind.C_HAMT


def test_small_merge_and_set_operations() -> None:
    left = immutable_map_from_pairs([("a", 1), ("b", 2)], False)
    right = immutable_map_from_pairs([("a", 8), ("c", 9)], False)
    assert merge_immutable_maps(left, right, max).items() == (("a", 8), ("b", 2), ("c", 9))

    first = ImmutableSet.singleton("z", prefer_c_hamt=False)
    assert first.add("z") is first
    assert first.remove("a") is first
    assert first.contains("z")
    other = ImmutableSet.singleton("a", prefer_c_hamt=False).add("z")
    combined = first.union(other)
    assert combined.to_tuple() == ("a", "z")
    assert combined.union(combined) is combined
    assert combined.remove("a") == first
    assert len(other) == 2


def test_falls_back_when_hamt_spec_or_import_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(immutable_map.importlib.util, "find_spec", lambda name: None)
        assert not is_c_hamt_available()
        assert ImmutableMap.empty().backend_kind() is MapBackendKind.SHARDED_CDICT
    monkeypatch.setattr(immutable_map, "_CHamtMap", None)
    assert ImmutableMap.empty().backend_kind() is MapBackendKind.SHARDED_CDICT


def test_items_are_byte_identical_across_hash_seeds() -> None:
    repo = Path(immutable_map.__file__).resolve().parents[2]
    program = """
import json
from pythonstan.utils.immutable_map import immutable_map_from_pairs
keys = {f'key-{index}' for index in range(200)}
for prefer in (False, True):
    mapping = immutable_map_from_pairs(((key, key[::-1]) for key in keys), prefer)
    print(json.dumps(mapping.items()))
"""
    results = [
        subprocess.run(
            [sys.executable, "-c", program],
            cwd=repo,
            env={**os.environ, "PYTHONHASHSEED": seed},
            capture_output=True,
            check=True,
        ).stdout
        for seed in ("1", "99999")
    ]
    assert results[0] == results[1]
    assert b'"key-199"' in results[0]


@pytest.mark.parametrize(
    "left_hamt,right_hamt", [(False, False), (False, True), (True, False), (True, True)]
)
def test_merge_skips_shared_values_without_skipping_distinct_inputs(
    left_hamt: bool,
    right_hamt: bool,
) -> None:
    shared = frozenset({"shared"})
    original = frozenset({"equal"})
    separately_created = frozenset({"equal"})
    assert original == separately_created and original is not separately_created
    left_values = frozenset({"left"})
    right_values = frozenset({"right"})
    left = immutable_map_from_pairs(
        [("shared", shared), ("equal", original), ("different", left_values)], left_hamt
    )
    equivalent = immutable_map_from_pairs(
        [("shared", shared), ("equal", separately_created), ("different", left_values)], right_hamt
    )
    changed = equivalent.put("different", right_values)
    visited: list[tuple[frozenset[str], frozenset[str]]] = []

    def join(first: frozenset[str], second: frozenset[str]) -> frozenset[str]:
        visited.append((first, second))
        return first | second

    assert merge_immutable_maps(left, equivalent, join) is left
    assert len(visited) == 1
    assert visited[0][0] is original and visited[0][1] is separately_created

    visited.clear()
    merged = merge_immutable_maps(left, changed, join)
    assert merged.get("shared") is shared
    assert merged.get("different") == frozenset({"left", "right"})
    assert visited == [(left_values, right_values), (original, separately_created)]
