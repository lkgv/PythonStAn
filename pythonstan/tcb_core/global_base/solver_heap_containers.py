"""Read built-in tuple and dictionary partitions and their coarse fallbacks."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import TYPE_CHECKING

from pythonstan.tcb_core.global_base import builtin_summaries as summaries
from pythonstan.tcb_core.global_base.constraint_builder import (
    ConstraintKind,
    DictionaryLiteralLayout,
    InclusionConstraint,
)
from pythonstan.tcb_core.global_base.solver_invalidation import EdgeKind
from pythonstan.tcb_core.lattice import product_lattice as lattice
from pythonstan.tcb_core.lattice.intern_table import (
    AtomId,
    AtomKind,
    SlotDescriptor,
    SlotId,
    SlotKind,
)
from pythonstan.tcb_core.options import (
    ContainerSensitivityMode,
)

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver


_Value = lattice.ProductLatticeVal
_BOTTOM = lattice.ProductLatticeVal.bottom()


_ASYNC_GENERATOR_HOOKS = frozenset(("__aiter__", "__anext__"))


_DICT_VIEW_METHODS = frozenset(("keys", "values", "items"))


_DICT_VIEW_CALLS = frozenset(f"builtins.dict.{method}" for method in _DICT_VIEW_METHODS)


_NATIVE_DICT_MEMBERS = _DICT_VIEW_METHODS | {"get", "setdefault", "update"}


def _single_closed_atom(value: _Value) -> AtomId | None:
    if len(value.v_exact) != 1 or not value.is_closed_exact():
        return None
    return AtomId(next(iter(value.v_exact)))


def _read_deferred_dictionary(
    self: IncrementalPointsToSolver, value: _Value, fallback: SlotId, elements: tuple[SlotId, ...]
) -> _Value:
    coarse = _BOTTOM
    for element in elements:
        coarse = coarse.join(self._slot(element), self._norm)
    if (
        self._options.container_sensitivity
        is not ContainerSensitivityMode.FULL_INDEX_AND_IDENTITY_KEY
        or not self._options.enable_dict_identity_keys
    ):
        self._derive(fallback, coarse, *elements)
    return value.join(coarse, self._norm)


def _load_index_partition(self: IncrementalPointsToSolver, item: InclusionConstraint, known: _Value) -> bool:
    if item.kind is not ConstraintKind.LOAD_SUBSCR or item.index_slot is None:
        return False
    return self._load_tuple_partition(item, known) or self._load_dictionary_partition(
        item, known
    )


def _load_tuple_partition(self: IncrementalPointsToSolver, item: InclusionConstraint, known: _Value) -> bool:
    index = self._slot(item.index_slot)
    if index.omega_open and any(
        AtomId(atom) in self._tuple_layouts for atom in known.all_known_atoms()
    ):
        self._derive(
            item.dst_slot, _Value(omega_open=index.omega_open), item.src_slot, item.index_slot
        )
    selection = self._exact_tuple_selection(known, index)
    if selection is None:
        return False
    partition, element = selection
    exact_slot = self._intern.intern_slot(partition)
    self.add_edge(element, exact_slot, EdgeKind.BASE_INCLUSION)
    value = self._slot(exact_slot)
    if value == _BOTTOM:
        return False
    wildcard = self._field(AtomId(partition.owner_id), "*")
    value = value.join(_Value(omega_open=self._slot(wildcard).omega_open), self._norm)
    self._derive(item.dst_slot, value, item.src_slot, item.index_slot, exact_slot, wildcard)
    return True


def _exact_tuple_selection(
    self: IncrementalPointsToSolver, known: _Value, index: _Value
) -> tuple[SlotDescriptor, SlotId] | None:
    owner = _single_closed_atom(known)
    index_atom = _single_closed_atom(index)
    if (
        owner is None
        or index_atom is None
        or (elements := self._tuple_layouts.get(owner)) is None
    ):
        return None
    offset = self._intern.get_atom(index_atom)
    if offset.kind not in {AtomKind.CONST_INT, AtomKind.CONST_BOOL} or not isinstance(
        offset.const_val, int
    ):
        return None
    position = int(offset.const_val)
    partition = self._containers.tuple_partition(owner, position, len(elements))
    if partition is None or partition.kind is not SlotKind.TUPLE_IDX:
        return None
    return partition, elements[position]


def _is_dictionary(self: IncrementalPointsToSolver, owner: AtomId) -> bool:
    atom = self._intern.get_atom(owner)
    return atom.kind is AtomKind.INSTANCE and atom.class_qualname == "builtins.dict"


def _is_list_literal(self: IncrementalPointsToSolver, owner: AtomId) -> bool:
    atom = self._intern.get_atom(owner)
    allocation = (
        self._container_literal_sites.get(atom.alloc_stmt_id)
        if atom.alloc_stmt_id is not None
        else None
    )
    return (
        atom.kind is AtomKind.INSTANCE
        and atom.class_qualname == "builtins.list"
        and allocation is not None
        and allocation.alloc_kind == "list"
    )


def _native_object_member(self: IncrementalPointsToSolver, owner: AtomId, key: str) -> bool:
    if key == "append":
        return self._is_list_literal(owner)
    if key in _ASYNC_GENERATOR_HOOKS:
        return owner in self._native_async_generators
    return key in _NATIVE_DICT_MEMBERS and owner in self._native_dictionary_births


def _dictionary_key_boundary(self: IncrementalPointsToSolver, item: InclusionConstraint, index: _Value) -> None:
    known = _single_closed_atom(index)
    opened = _Value(omega_open=index.omega_open)
    if index != _BOTTOM and (
        known is None
        or (
            known not in self._dictionary_identity_births
            and not summaries.is_immutable_builtin_kind(self._intern.get_atom(known).kind)
        )
    ):
        opened = opened.join(self._open(item.stmt_id), self._norm)
    self._derive(item.dst_slot, opened, item.src_slot, item.index_slot)


def _load_dictionary_partition(self: IncrementalPointsToSolver, item: InclusionConstraint, known: _Value) -> bool:
    index = self._slot(item.index_slot)
    if any(self._is_dictionary(AtomId(atom)) for atom in known.all_known_atoms()):
        self._dictionary_key_boundary(item, index)
    owner = _single_closed_atom(known)
    if owner is None or (layout := self._dictionary_layouts.get(owner)) is None:
        return False
    if self._options.container_sensitivity is ContainerSensitivityMode.COARSE_ELEM:
        return False
    return self._read_partitioned_dictionary(item, owner, layout, index)


def _read_partitioned_dictionary(
    self: IncrementalPointsToSolver,
    item: InclusionConstraint,
    owner: AtomId,
    layout: DictionaryLiteralLayout,
    index: _Value,
) -> bool:
    partitions = self._dictionary_partitions(owner, layout)
    if partitions is None:
        self._derive(item.dst_slot, self._open(item.stmt_id), item.src_slot, item.index_slot)
        return False
    exact, residual = partitions
    if layout.defer_initial_fields:
        self._publish_dictionary_partitions(exact, layout)
    partition = self._partition_dictionary_key(owner, index, exact)
    element = exact.get(partition)
    if element is not None and layout.defer_initial_fields:
        element = self._intern.intern_slot(partition)
    if element is None or self._slot(element) == _BOTTOM:
        return False
    self._read_dictionary_element(item, owner, layout, element, residual)
    return True


def _dictionary_partitions(
    self: IncrementalPointsToSolver, owner: AtomId, layout: DictionaryLiteralLayout
) -> tuple[dict[SlotDescriptor, SlotId], dict[SlotDescriptor, SlotId]] | None:
    if any(self._canonical_dictionary_key(owner, key) is None for key in layout.read_keys):
        return None
    exact: dict[SlotDescriptor, SlotId] = {}
    residual: dict[SlotDescriptor, SlotId] = {}
    folded_identity = False
    for key, value in layout.entries:
        canonical = self._canonical_dictionary_key(owner, key)
        if canonical is None:
            return None
        if canonical.kind is SlotKind.FIELD_ANY:
            folded_identity = True
            continue
        partition = self._partition_dictionary_key(owner, self._slot(key), exact)
        if partition.kind is SlotKind.FIELD_ANY:
            residual[canonical] = value
        else:
            exact[partition] = value
    return ({}, {}) if folded_identity else (exact, residual)


def _partition_dictionary_key(
    self: IncrementalPointsToSolver, owner: AtomId, key: _Value, occupied: Collection[SlotDescriptor]
) -> SlotDescriptor:
    identity = _single_closed_atom(key)
    return self._containers.dict_partition(
        owner,
        key,
        occupied,
        trusted_identity=identity is not None and identity in self._dictionary_identity_births,
    )


def _canonical_dictionary_key(self: IncrementalPointsToSolver, owner: AtomId, key: SlotId) -> SlotDescriptor | None:
    evidence = self._slot(key)
    canonical = self._partition_dictionary_key(owner, evidence, ())
    if canonical.kind is not SlotKind.FIELD_ANY:
        return canonical
    identity = _single_closed_atom(evidence)
    return canonical if identity in self._dictionary_identity_births else None


def _publish_dictionary_partitions(
    self: IncrementalPointsToSolver, exact: Mapping[SlotDescriptor, SlotId], layout: DictionaryLiteralLayout
) -> None:
    keys = tuple(key for key, _ in layout.entries)
    for partition, element in exact.items():
        slot = self._intern.intern_slot(partition)
        self._derive(slot, self._slot(element), element, *keys)


def _read_dictionary_element(
    self: IncrementalPointsToSolver,
    item: InclusionConstraint,
    owner: AtomId,
    layout: DictionaryLiteralLayout,
    element: SlotId,
    residual: Mapping[SlotDescriptor, SlotId],
) -> None:
    fallback = self._field(owner, "*")
    value = _Value(omega_open=self._slot(fallback).omega_open)
    sources = (element, *residual.values())
    for source in sources:
        value = value.join(self._slot(source), self._norm)
    keys = tuple(key for key, _ in layout.entries)
    self._derive(
        item.dst_slot,
        value,
        item.src_slot,
        item.index_slot,
        fallback,
        *sources,
        *keys,
        *layout.read_keys,
    )
