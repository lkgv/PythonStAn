"""Pure abstract state leakage difference computation for inductive proof checks."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Literal, TypeAlias

from pythonstan.tcb_core.ir_nodes import IRScopeUnit, ScopeKind
from pythonstan.tcb_core.lattice.intern_table import (
    AtomId,
    OpenPortKind,
    PortId,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
    lattice_leq,
    uncovered_atom_ids,
)
from pythonstan.tcb_core.local_refine.domains.dict_view_domain import KeySig, Presence
from pythonstan.tcb_core.local_refine.local_state import (
    AllocCount,
    FieldSlotKey,
    LocalExecState,
    join_local_states,
)
from pythonstan.tcb_core.protocols import LeakageSlotDiff

_Obligation: TypeAlias = Literal["initiation", "consecution", "exit_entailment"]
_DictBound: TypeAlias = tuple[AtomId, str]
_DictKeySet: TypeAlias = tuple[AtomId, frozenset[str]]
_EntryBounds: TypeAlias = Mapping[FieldSlotKey, Sequence[ProductLatticeVal]]
_SlotCheck: TypeAlias = tuple[str, ProductLatticeVal, ProductLatticeVal]
_UNBOUND_LOCAL = (OpenPortKind.UNBOUND_LOCAL.value,)


def _port_label(port: int, intern: SessionInternTable) -> str:
    desc = intern.get_port(PortId(port))
    label = f"{desc.kind.value}@{desc.site_stmt_id}"
    return label if desc.target_atom is None else f"{label}:{desc.target_atom}"


def _slot_diff(
    obligation: _Obligation,
    label: str,
    left: ProductLatticeVal,
    right: ProductLatticeVal,
    intern: SessionInternTable,
) -> LeakageSlotDiff | None:
    if lattice_leq(left, right, intern):
        return None
    opened = left.omega_open.difference(right.omega_open)
    missing = (
        *uncovered_atom_ids(left.v_exact, right.v_exact, intern),
        *uncovered_atom_ids(left.v_heur, right.v_heur, intern),
    )
    atoms = tuple(sorted({intern.get_atom(atom).qualname for atom in missing}))
    ports = tuple(sorted({_port_label(port, intern) for port in opened}))
    return LeakageSlotDiff(obligation, label, atoms, ports)


def _uncovered_object_facts(lhs: LocalExecState, rhs: LocalExecState) -> Iterable[str]:
    for atom, classes in lhs.live_class_map.items():
        upper = rhs.live_class_map.get(atom)
        if not classes.is_empty() and (upper is None or not classes.issubset(upper)):
            yield f"live_class:{atom}"
    for atom, phases in lhs.gen_phase_map.items():
        upper_phases = rhs.gen_phase_map.get(atom)
        if any(
            upper_phases is None or not upper_phases.contains(phase) for phase in phases.to_tuple()
        ):
            yield f"generator:{atom}"


def _uncovered_write_events(lhs: LocalExecState, rhs: LocalExecState) -> Iterable[str]:
    for slot, (_, writes) in lhs.heap_ver_map.items():
        known = rhs.heap_ver_map.get(slot)
        if any(known is None or not known[1].contains(event) for event in writes.to_tuple()):
            yield f"write_events:heap:{slot.owner_atom}:{slot.key_kind}:{slot.key_name}"
    for cell, (_, writes) in lhs.cell_map.items():
        known = rhs.cell_map.get(cell)
        if any(known is None or not known[1].contains(event) for event in writes.to_tuple()):
            yield f"write_events:cell:{cell}"


def _uncovered_composite(
    lhs: LocalExecState,
    rhs: LocalExecState,
    norm: ConstantQuotientNormalizer,
) -> Iterable[str]:
    if not (rhs.scalar_map or rhs.tuple_map or rhs.dict_map):
        return
    joined = join_local_states(lhs, rhs, norm)
    assert joined is not None
    for (scope, name), scalar in rhs.scalar_map.items():
        if joined.scalar_map.get((scope, name)) != scalar:
            yield f"scalar:{scope}:{name}"
    for atom, tuple_shape in rhs.tuple_map.items():
        if joined.tuple_map.get(atom) != tuple_shape:
            yield f"tuple:{atom}"
    for atom, dictionary in rhs.dict_map.items():
        if joined.dict_map.get(atom) != dictionary:
            yield f"dict:{atom}"


def _other_state_diffs(lhs: LocalExecState, rhs: LocalExecState) -> list[str]:
    """Find losses in effects, counts, classes, continuations, or guard assumptions."""
    labels = [
        f"allocation:{atom}"
        for atom, count in lhs.alloc_counts.items()
        if count > (rhs.alloc_counts.get(atom) or AllocCount.ZERO)
    ]
    labels.extend(_uncovered_object_facts(lhs, rhs))
    labels.extend(_uncovered_write_events(lhs, rhs))
    if lhs.path_guards[: len(rhs.path_guards)] != rhs.path_guards:
        labels.append("path_guards")
    if rhs.partition_tag and lhs.partition_tag != rhs.partition_tag:
        labels.append("partition_tag")
    return labels


def _omitted_local_bindings(
    observed: LocalExecState, candidate: LocalExecState, scope: IRScopeUnit
) -> Iterable[str]:
    if scope.kind is not ScopeKind.FUNCTION:
        return
    locals_only = scope.local_vars - scope.global_vars - scope.cell_vars - scope.free_vars
    bottom = ProductLatticeVal.bottom()
    for name in locals_only:
        location = scope.scope_id, name
        if not name.isidentifier() or observed.env_map.get(location, bottom) != bottom:
            continue
        claimed = candidate.env_map.get(location)
        if claimed is not None and claimed.v_exact and claimed.is_closed_exact():
            yield f"variable:{scope.scope_id}:{name}"


def _compared_bindings(lhs: LocalExecState, rhs: LocalExecState) -> Iterable[_SlotCheck]:
    bottom = ProductLatticeVal.bottom()
    for (scope, name), value in lhs.env_map.items():
        yield f"variable:{scope}:{name}", value, rhs.env_map.get((scope, name)) or bottom
    for cell, (value, _) in lhs.cell_map.items():
        upper = rhs.cell_map.get(cell)
        yield f"cell:{cell}", value, upper[0] if upper is not None else bottom


def _compared_values(
    lhs: LocalExecState,
    rhs: LocalExecState,
    norm: ConstantQuotientNormalizer,
    dict_bounds: Iterable[_DictBound],
    entry_bounds: _EntryBounds,
) -> Iterable[_SlotCheck]:
    bottom = ProductLatticeVal.bottom()
    yield from _compared_bindings(lhs, rhs)
    heap_values = {slot: value for slot, (value, _) in lhs.heap_ver_map.items()}
    for owner, key in dict_bounds:
        if (shape := lhs.dict_map.get(owner)) is not None:
            actual, presence = shape.lookup_getitem(KeySig("str", key), norm)
            if presence & Presence.PRESENT:
                slot = FieldSlotKey(owner, "const_key", repr(key))
                previous = heap_values.get(slot)
                heap_values[slot] = actual if previous is None else previous.join(actual, norm)
    for slot, value in heap_values.items():
        upper = rhs.heap_ver_map.get(slot)
        label = f"heap:{slot.owner_atom}:{slot.key_kind}:{slot.key_name}"
        upper_value = upper[0] if upper is not None else bottom
        yield label, value, upper_value
        for claim in entry_bounds.get(slot, ()):
            if claim != upper_value:
                yield label, value, claim


def _excluded_dict_keys(
    state: LocalExecState, key_sets: Iterable[_DictKeySet]
) -> Iterable[tuple[str, ProductLatticeVal]]:
    bottom = ProductLatticeVal.bottom()
    for owner, allowed in key_sets:
        shape = state.dict_map.get(owner)
        if shape is None:
            continue
        for key, entry in shape.entries.items():
            excluded = key.kind != "str" or key.payload not in allowed
            if excluded and entry.presence & Presence.PRESENT:
                kind = "const_key" if key.kind == "str" else f"{key.kind}_key"
                yield f"heap:{owner}:{kind}:{key.payload!r}", entry.value
        if shape.unknown_key_val != bottom or shape.unknown_key_domain != bottom:
            yield f"heap:{owner}:any_key:*", bottom


def _missing_dict_shapes(
    state: LocalExecState, owners: Iterable[AtomId], intern: SessionInternTable
) -> Iterable[str]:
    for owner in owners:
        if state.dict_map.get(owner) is not None:
            continue
        identity = intern.get_atom(owner)
        legacy = identity.alloc_stmt_id is None and state.alloc_counts.get(owner) is AllocCount.ONE
        if identity.class_qualname == "builtins.dict" and not legacy:
            yield f"heap:{owner}:any_key:*"


def compute_state_leakage_diff(
    obligation: _Obligation,
    lhs: LocalExecState,
    rhs: LocalExecState,
    intern: SessionInternTable,
    *,
    norm: ConstantQuotientNormalizer | None = None,
    lexical_scope: IRScopeUnit | None = None,
    dict_bounds: Iterable[_DictBound] = (),
    dict_key_sets: Iterable[_DictKeySet] = (),
    entry_bounds: _EntryBounds | None = None,
) -> tuple[LeakageSlotDiff, ...]:
    """Report uncovered observed facts and unprovable dictionary claims in slot order."""
    effective = norm or ConstantQuotientNormalizer(intern)
    labels = [*_other_state_diffs(lhs, rhs), *_uncovered_composite(lhs, rhs, effective)]
    diffs = [LeakageSlotDiff(obligation, label, (), ()) for label in labels]
    if lexical_scope is not None:
        missing = _omitted_local_bindings(lhs, rhs, lexical_scope)
        diffs.extend(LeakageSlotDiff(obligation, label, (), _UNBOUND_LOCAL) for label in missing)
    bottom = ProductLatticeVal.bottom()
    bounds, key_sets = tuple(dict_bounds), tuple(dict_key_sets)
    owners = {owner for owner, _ in (*bounds, *key_sets)}
    excluded = dict.fromkeys(_missing_dict_shapes(lhs, owners, intern), bottom)
    excluded.update(_excluded_dict_keys(lhs, key_sets))
    for label, value, upper in _compared_values(lhs, rhs, effective, bounds, entry_bounds or {}):
        result = _slot_diff(obligation, label, value, upper, intern)
        if result is not None:
            excluded.pop(label, None)
            diffs.append(result)
    diffs.extend(
        _slot_diff(obligation, label, value, bottom, intern)
        or LeakageSlotDiff(obligation, label, (), ())
        for label, value in excluded.items()
    )
    return tuple(sorted(dict.fromkeys(diffs), key=lambda diff: diff.slot_label))
