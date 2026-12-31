"""Persistent maps and sets with deterministic traversal and copy-on-write shards."""

from __future__ import annotations

import importlib.util
from operator import itemgetter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Final, Generic, Protocol, Self, TypeVar, cast

try:
    from immutables import Map as _CHamtMap
except ImportError:
    _CHamtMap = None  # type: ignore[assignment,misc]

SMALL_DICT_THRESHOLD: Final[int] = 64
SHARD_COUNT: Final[int] = 32
SHARD_MASK: Final[int] = 0x1F


class Comparable(Protocol):
    """A hashable key with a stable total order."""

    def __lt__(self, other: Self, /) -> bool: ...
    def __eq__(self, other: object, /) -> bool: ...
    def __hash__(self) -> int: ...


K = TypeVar("K", bound=Comparable)
V = TypeVar("V")


class MapBackendKind(Enum):
    """Storage used by an immutable map instance."""

    SHARDED_CDICT = "sharded_cdict"
    C_HAMT = "c_hamt"


class _HamtMutation(Protocol[K, V]):
    def __setitem__(self, key: K, value: V, /) -> None: ...
    def finish(self) -> Mapping[K, V]: ...


class _HamtOperations(Protocol[K, V]):
    def set(self, key: K, value: V, /) -> Mapping[K, V]: ...
    def delete(self, key: K, /) -> Mapping[K, V]: ...
    def mutate(self) -> _HamtMutation[K, V]: ...


def _shard(key: K) -> int:
    return hash(key) & SHARD_MASK


def _flatten(buckets: tuple[Mapping[K, V], ...]) -> dict[K, V]:
    return {key: value for bucket in buckets for key, value in bucket.items()}


@dataclass(frozen=True, slots=True)
class _ShardedCowStorage(Generic[K, V]):
    """Map-owned dictionaries shared by reference until a write copies one.

    Invariants:
        Exactly one storage field is populated. A small dictionary promotes
        at 65 keys, and a sharded dictionary demotes at 32 keys. Stored
        dictionaries are never handed out through the public map interface.
    """

    small: Mapping[K, V] | None
    buckets: tuple[Mapping[K, V], ...] | None
    size: int

    @classmethod
    def from_dict(cls, entries: dict[K, V]) -> _ShardedCowStorage[K, V]:
        size = len(entries)
        if size <= SMALL_DICT_THRESHOLD:
            return cls(entries, None, size)
        buckets: list[dict[K, V]] = [{} for _ in range(SHARD_COUNT)]
        for key, value in entries.items():
            buckets[_shard(key)][key] = value
        return cls(None, tuple(buckets), size)

    def bucket(self, key: K) -> Mapping[K, V]:
        if self.small is not None:
            return self.small
        assert self.buckets is not None
        return self.buckets[_shard(key)]

    def replace_bucket(self, key: K, updated: dict[K, V], size: int) -> _ShardedCowStorage[K, V]:
        if self.buckets is None:
            return self.from_dict(updated)
        index = _shard(key)
        buckets = (*self.buckets[:index], updated, *self.buckets[index + 1 :])
        if size <= SHARD_COUNT:
            return _ShardedCowStorage(_flatten(buckets), None, size)
        return _ShardedCowStorage(None, buckets, size)

    def raw_items(self) -> Iterable[tuple[K, V]]:
        if self.small is not None:
            return self.small.items()
        assert self.buckets is not None
        return (pair for bucket in self.buckets for pair in bucket.items())


@dataclass(frozen=True, slots=True)
class ImmutableMap(Generic[K, V]):
    """A persistent mapping from totally ordered keys to values.

    Invariants:
        A write preserves the receiver and all previously returned maps.
        Sorting uses key order regardless of backend or process hash seed.
    """

    _backend: MapBackendKind
    _cow: _ShardedCowStorage[K, V] | None
    _hamt: Mapping[K, V] | None

    __hash__ = None  # type: ignore[assignment]

    @classmethod
    def empty(cls, prefer_c_hamt: bool = True) -> ImmutableMap[K, V]:
        """Create an empty map, permitting the optional C backend."""
        if prefer_c_hamt and is_c_hamt_available() and _CHamtMap is not None:
            return cls(MapBackendKind.C_HAMT, None, _CHamtMap())
        return cls(MapBackendKind.SHARDED_CDICT, _ShardedCowStorage({}, None, 0), None)

    def _bucket(self, key: K) -> Mapping[K, V]:
        if self._hamt is not None:
            return self._hamt
        assert self._cow is not None
        return self._cow.bucket(key)

    def _hamt_ops(self) -> _HamtOperations[K, V]:
        assert self._hamt is not None
        return cast("_HamtOperations[K, V]", self._hamt)

    def get(self, key: K, default: V | None = None) -> V | None:
        """Return the value for key or the requested default if it is absent."""
        return self._bucket(key).get(key, default)

    def put(self, key: K, value: V) -> ImmutableMap[K, V]:
        """Return a map with the requested value, sharing unchanged storage."""
        bucket = self._bucket(key)
        present = key in bucket
        if present and (bucket[key] is value or bucket[key] == value):
            return self
        if self._hamt is not None:
            return ImmutableMap(self._backend, None, self._hamt_ops().set(key, value))
        assert self._cow is not None
        updated = dict(bucket)
        updated[key] = value
        storage = self._cow.replace_bucket(key, updated, self._cow.size + (0 if present else 1))
        return ImmutableMap(self._backend, storage, None)

    def remove(self, key: K) -> ImmutableMap[K, V]:
        """Return a map without key, preserving identity when key is absent."""
        bucket = self._bucket(key)
        if key not in bucket:
            return self
        if self._hamt is not None:
            return ImmutableMap(self._backend, None, self._hamt_ops().delete(key))
        assert self._cow is not None
        updated = dict(bucket)
        del updated[key]
        storage = self._cow.replace_bucket(key, updated, self._cow.size - 1)
        return ImmutableMap(self._backend, storage, None)

    def items(self) -> tuple[tuple[K, V], ...]:
        """Return key-value pairs in ascending key order."""
        if self._hamt is not None:
            pairs: Iterable[tuple[K, V]] = self._hamt.items()
        else:
            assert self._cow is not None
            pairs = self._cow.raw_items()
        return tuple(sorted(pairs, key=itemgetter(0)))

    def keys(self) -> tuple[K, ...]:
        """Return keys in ascending order."""
        return tuple(key for key, _ in self.items())

    def backend_kind(self) -> MapBackendKind:
        """Return the storage backend used by this map."""
        return self._backend

    def __contains__(self, key: K) -> bool:
        return key in self._bucket(key)

    def __len__(self) -> int:
        if self._hamt is not None:
            return len(self._hamt)
        assert self._cow is not None
        return self._cow.size

    def __eq__(self, other: object) -> bool:
        if self is other:
            return True
        if not isinstance(other, ImmutableMap) or len(self) != len(other):
            return False
        if self._hamt is not None and other._hamt is not None:
            return self._hamt == other._hamt
        if self._cow is not None and other._cow is not None:
            if (self._cow.small is None) == (other._cow.small is None):
                return self._cow == other._cow
        return self.items() == other.items()


@dataclass(frozen=True, slots=True)
class ImmutableSet(Generic[K]):
    """A persistent set that iterates in ascending key order."""

    _map: ImmutableMap[K, bool]

    @classmethod
    def empty(cls, prefer_c_hamt: bool = True) -> ImmutableSet[K]:
        """Create an empty set with the requested backend preference."""
        return cls(ImmutableMap.empty(prefer_c_hamt))

    @classmethod
    def singleton(cls, item: K, prefer_c_hamt: bool = True) -> ImmutableSet[K]:
        """Create a set with one member."""
        return cls.empty(prefer_c_hamt).add(item)

    def add(self, item: K) -> ImmutableSet[K]:
        """Return a set containing item."""
        mapping = self._map.put(item, True)
        return self if mapping is self._map else ImmutableSet(mapping)

    def remove(self, item: K) -> ImmutableSet[K]:
        """Return a set without item."""
        mapping = self._map.remove(item)
        return self if mapping is self._map else ImmutableSet(mapping)

    def contains(self, item: K) -> bool:
        """Return whether item is a member."""
        return item in self._map

    def union(self, other: ImmutableSet[K]) -> ImmutableSet[K]:
        """Return the set containing members from both operands."""
        mapping = merge_immutable_maps(self._map, other._map, lambda left, right: left or right)
        return self if mapping is self._map else ImmutableSet(mapping)

    def to_tuple(self) -> tuple[K, ...]:
        """Return all members in ascending order."""
        return self._map.keys()

    def __len__(self) -> int:
        return len(self._map)


_ORIG_FIND_SPEC = importlib.util.find_spec
_CACHED_C_HAMT: bool | None = None


def is_c_hamt_available() -> bool:
    """Return whether the optional HAMT module can be used."""
    global _CACHED_C_HAMT
    if importlib.util.find_spec is _ORIG_FIND_SPEC:
        if _CACHED_C_HAMT is None:
            _CACHED_C_HAMT = _ORIG_FIND_SPEC("immutables") is not None
        return _CACHED_C_HAMT
    return importlib.util.find_spec("immutables") is not None


def immutable_map_from_pairs(
    pairs: Iterable[tuple[K, V]], prefer_c_hamt: bool = True
) -> ImmutableMap[K, V]:
    """Batch-build a persistent mapping, taking the last value for each key."""
    result: ImmutableMap[K, V] = ImmutableMap.empty(prefer_c_hamt)
    if result._hamt is not None:
        editor = result._hamt_ops().mutate()
        for key, value in pairs:
            editor[key] = value
        return ImmutableMap(MapBackendKind.C_HAMT, None, editor.finish())
    storage = _ShardedCowStorage.from_dict(dict(pairs))
    return ImmutableMap(MapBackendKind.SHARDED_CDICT, storage, None)


def _merge_updates(
    left: Mapping[K, V], incoming: Iterable[tuple[K, V]], join_fn: Callable[[V, V], V]
) -> Iterable[tuple[K, V]]:
    for key, value in incoming:
        if key in left:
            previous = left[key]
            if previous is value:
                continue
            value = join_fn(previous, value)
            if previous is value or previous == value:
                continue
        yield key, value


def _merge_bucket(
    left: Mapping[K, V], right: Mapping[K, V], join_fn: Callable[[V, V], V]
) -> Mapping[K, V]:
    if left is right:
        return left
    incoming = sorted(right.items(), key=itemgetter(0))
    updates = dict(_merge_updates(left, incoming, join_fn))
    return {**left, **updates} if updates else left


def _merge_shards(
    left: _ShardedCowStorage[K, V],
    right: _ShardedCowStorage[K, V],
    join_fn: Callable[[V, V], V],
) -> _ShardedCowStorage[K, V]:
    assert left.buckets is not None and right.buckets is not None
    if left.buckets is right.buckets:
        return left
    buckets = tuple(
        _merge_bucket(before, incoming, join_fn)
        for before, incoming in zip(left.buckets, right.buckets, strict=True)
    )
    if all(before is after for before, after in zip(left.buckets, buckets, strict=True)):
        return left
    return _ShardedCowStorage(None, buckets, sum(len(bucket) for bucket in buckets))


def _merge_hamt(
    left: ImmutableMap[K, V], right: ImmutableMap[K, V], join_fn: Callable[[V, V], V]
) -> ImmutableMap[K, V]:
    assert left._hamt is not None
    if left._hamt is right._hamt:
        return left
    editor = None
    for key, value in _merge_updates(left._hamt, right.items(), join_fn):
        if editor is None:
            editor = left._hamt_ops().mutate()
        editor[key] = value
    return (
        left if editor is None else ImmutableMap(MapBackendKind.C_HAMT, None, editor.finish())
    )


def _merge_cow(
    left: ImmutableMap[K, V], right: ImmutableMap[K, V], join_fn: Callable[[V, V], V]
) -> ImmutableMap[K, V]:
    assert left._cow is not None
    if left._cow.buckets is not None and right._cow is not None and right._cow.buckets is not None:
        storage = _merge_shards(left._cow, right._cow, join_fn)
        return left if storage is left._cow else ImmutableMap(left._backend, storage, None)
    original = left._cow.small if left._cow.small is not None else dict(left.items())
    incoming = (right._cow.small if right._cow is not None and right._cow.small is not None
                else dict(right.items()))
    entries = _merge_bucket(original, incoming, join_fn)
    if entries is original:
        return left
    return immutable_map_from_pairs(entries.items(), prefer_c_hamt=False)


def merge_immutable_maps(
    left: ImmutableMap[K, V], right: ImmutableMap[K, V], join_fn: Callable[[V, V], V]
) -> ImmutableMap[K, V]:
    """Join common values and retain keys present in only one operand.

    Args:
        left: Left map and preferred result backend.
        right: Right map supplying additional values.
        join_fn: Idempotent value join, invoked in left-right order.

    Returns:
        A map representing the union of both key domains.

    Invariants:
        Shared values and storage can be reused because joining an input
        with itself leaves it unchanged. Each shard joins in ascending key order.
    """
    if left is right or not right:
        return left
    if not left and left._backend is right._backend:
        return right
    if left._hamt is not None:
        return _merge_hamt(left, right, join_fn)
    return _merge_cow(left, right, join_fn)
