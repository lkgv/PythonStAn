"""Presence-tracked dictionary partitions and views of the current store."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from enum import IntEnum
from typing import Literal, TypeAlias

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.lattice.intern_table import (
    AtomId,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer as _Norm,
    ProductLatticeVal as _Val,
)
from pythonstan.tcb_core.local_refine.domains.tuple_seq_domain import TupleExact
from pythonstan.tcb_core.options import AbstractInterpOptions, ContainerDomainLevel
from pythonstan.utils.immutable_map import ImmutableMap, immutable_map_from_pairs

_Kind: TypeAlias = Literal["str", "int", "tuple", "class", "callable"]
_ViewKind: TypeAlias = Literal["keys", "values", "items"]
_BOT = _Val.bottom()


class Presence(IntEnum):
    """Possible presence and absence on reachable paths."""

    BOT = 0
    PRESENT = 1
    ABSENT = 2
    MAY = 3

    def join(self, other: Presence) -> Presence:
        return Presence(self | other)

    def meet(self, other: Presence) -> Presence:
        return Presence(self & other)


@dataclass(frozen=True, slots=True, order=True)
class KeySig:
    """Canonical equality bucket for a supported key with a trusted protocol."""

    kind: _Kind
    payload: str | int | tuple[str, ...]

    def __post_init__(self) -> None:
        expected = {"str": str, "int": int, "tuple": tuple, "class": int, "callable": int}
        if not isinstance(self.payload, expected[self.kind]):
            raise TypeError(f"Invalid payload for dictionary key kind {self.kind}")

    @classmethod
    def from_atom(cls, atom: AtomId, intern: SessionInternTable) -> KeySig | None:
        """Sign a trusted literal, class or function atom in the current session."""
        desc = intern.get_atom(atom)
        if desc.kind is AtomKind.CLASS:
            return cls("class", atom)
        if desc.kind is AtomKind.FUNCTION:
            return cls("callable", atom)
        if desc.kind is AtomKind.CONST_STR and isinstance(desc.const_val, str):
            return cls("str", desc.const_val)
        if desc.kind in (AtomKind.CONST_INT, AtomKind.CONST_BOOL) and isinstance(
            desc.const_val, int
        ):
            return cls("int", int(desc.const_val))
        return None

    @classmethod
    def from_builtin_value(cls, value: _Val, intern: SessionInternTable) -> KeySig | None:
        """Recognize proven builtin keys without assuming a user identity protocol."""
        if not value.is_closed_exact() or len(value.v_exact) != 1:
            return None
        atom = AtomId(next(iter(value.v_exact)))
        kind = intern.get_atom(atom).kind
        if kind not in (AtomKind.CONST_BOOL, AtomKind.CONST_INT, AtomKind.CONST_STR):
            return None
        return cls.from_atom(atom, intern)

    @classmethod
    def from_tuple(cls, value: TupleExact, intern: SessionInternTable) -> KeySig | None:
        """Sign a fixed tuple of exact supported atoms."""
        tokens = []
        for elem in value.elems:
            if len(elem.v_exact) != 1 or not elem.is_closed_exact():
                return None
            part = cls.from_atom(AtomId(next(iter(elem.v_exact))), intern)
            if part is None:
                return None
            tokens.append(f"{part.kind}:{part.payload!r}")
        return cls("tuple", tuple(tokens))


@dataclass(frozen=True, slots=True)
class DictSlotEntry:
    """Presence and associated value, with the original key object for views."""

    presence: Presence
    value: _Val
    key_value: _Val = _BOT

    def __post_init__(self) -> None:
        if not self.presence & Presence.PRESENT:
            object.__setattr__(self, "value", _BOT)
            object.__setattr__(self, "key_value", _BOT)

    def join(self, other: DictSlotEntry, norm: _Norm) -> DictSlotEntry:
        return DictSlotEntry(
            self.presence.join(other.presence),
            self.value.join(other.value, norm),
            self.key_value.join(other.key_value, norm),
        )

    def store(self, key: _Val, value: _Val, norm: _Norm, strong: bool) -> DictSlotEntry:
        raw_key = (
            self.key_value if self.presence is Presence.PRESENT else self.key_value.join(key, norm)
        )
        presence = Presence.PRESENT if strong else self.presence.join(Presence.PRESENT)
        return DictSlotEntry(presence, value if strong else self.value.join(value, norm), raw_key)

    def updated_by(self, other: DictSlotEntry, norm: _Norm) -> DictSlotEntry:
        if other.presence & Presence.PRESENT:
            return self.store(
                other.key_value, other.value, norm, other.presence is Presence.PRESENT
            )
        return self


_ABSENT = DictSlotEntry(Presence.ABSENT, _BOT)


@dataclass(frozen=True, slots=True)
class DictMapVal:
    """Explicit key partitions override the conservative residual for untracked keys."""

    entries: ImmutableMap[KeySig, DictSlotEntry]
    unknown_key_val: _Val = _BOT
    unknown_key_domain: _Val = _BOT

    @classmethod
    def empty(cls) -> DictMapVal:
        return cls(ImmutableMap.empty())

    @classmethod
    def from_literal_pairs(
        cls,
        pairs: Iterable[tuple[_Val, _Val]],
        opts: AbstractInterpOptions,
        norm: _Norm,
        intern: SessionInternTable,
    ) -> DictMapVal | None:
        """Build a fresh dict in source order when hashing is guaranteed builtin."""
        state = cls.empty()
        for key, value in pairs:
            signature = KeySig.from_builtin_value(key, intern)
            if signature is None:
                return None
            state = state.store(signature, key, value, opts, norm)
        return state

    def _residual(self) -> DictSlotEntry:
        if self.unknown_key_val == self.unknown_key_domain == _BOT:
            return _ABSENT
        return DictSlotEntry(Presence.MAY, self.unknown_key_val, self.unknown_key_domain)

    def _entry(self, key: KeySig) -> DictSlotEntry:
        return self.entries.get(key) or self._residual()

    def _parts(self) -> tuple[DictSlotEntry, ...]:
        return tuple(
            entry for _, entry in self.entries.items() if entry.presence & Presence.PRESENT
        )

    def _summary(self, norm: _Norm) -> DictSlotEntry:
        entry = self._residual()
        for part in self._parts():
            entry = entry.join(part, norm)
        return entry

    def _bounded(self, opts: AbstractInterpOptions, norm: _Norm) -> DictMapVal:
        if not self.entries or (
            opts.container_domain_level is not ContainerDomainLevel.HEAP_SLOTS_ONLY
            and len(self.entries) <= opts.max_dict_parts
        ):
            return self
        summary = self._summary(norm)
        return DictMapVal(ImmutableMap.empty(), summary.value, summary.key_value)

    def store(
        self,
        key: KeySig | None,
        key_value: _Val,
        value: _Val,
        opts: AbstractInterpOptions,
        norm: _Norm,
        *,
        strong: bool = True,
    ) -> DictMapVal:
        """Write through a trusted exact key or conservatively update possible matches."""
        if key is not None:
            entry = self._entry(key).store(key_value, value, norm, strong)
            updated = replace(self, entries=self.entries.put(key, entry))
            return updated._bounded(opts, norm)
        parts = immutable_map_from_pairs(
            (key, entry.store(key_value, value, norm, False)) for key, entry in self.entries.items()
        )
        updated = DictMapVal(
            parts,
            self.unknown_key_val.join(value, norm),
            self.unknown_key_domain.join(key_value, norm),
        )
        return updated._bounded(opts, norm)

    def lookup_getitem(self, key: KeySig | None, norm: _Norm) -> tuple[_Val, Presence]:
        """Return normal value evidence and presence for the caller's KeyError route."""
        entry = self._summary(norm) if key is None else self._entry(key)
        return entry.value, entry.presence

    def lookup_get_with_default(self, key: KeySig | None, default: _Val, norm: _Norm) -> _Val:
        value, present = self.lookup_getitem(key, norm)
        return value.join(default, norm) if present & Presence.ABSENT else value

    def apply_setdefault(
        self,
        key: KeySig | None,
        key_value: _Val,
        default: _Val,
        opts: AbstractInterpOptions,
        norm: _Norm,
        *,
        strong: bool = True,
    ) -> tuple[DictMapVal, _Val]:
        value, present = self.lookup_getitem(key, norm)
        if not present & Presence.ABSENT:
            return self, value
        result = value.join(default, norm)
        return self.store(key, key_value, result, opts, norm, strong=strong), result

    def apply_pop(
        self, key: KeySig | None, norm: _Norm, default: _Val | None = None, *, strong: bool = True
    ) -> tuple[DictMapVal, _Val, Presence]:
        """Return the post-pop store, return value, and prior presence."""
        value, present = self.lookup_getitem(key, norm)
        if default is not None and present & Presence.ABSENT:
            value = value.join(default, norm)
        if key is None:
            weakened = ((k, entry.join(_ABSENT, norm)) for k, entry in self.entries.items())
            return replace(self, entries=immutable_map_from_pairs(weakened)), value, present
        current = self.entries.get(key)
        if current is None:
            return self, value, present
        entry = _ABSENT if strong else current.join(_ABSENT, norm)
        return replace(self, entries=self.entries.put(key, entry)), value, present

    def apply_update(
        self, other: DictMapVal, opts: AbstractInterpOptions, norm: _Norm
    ) -> DictMapVal:
        """Apply right-hand writes after the left dictionary's existing entries."""
        keys = set(self.entries.keys()) | set(other.entries.keys())
        entries = ((key, self._entry(key).updated_by(other._entry(key), norm)) for key in keys)
        summary = self._residual().join(other._residual(), norm)
        updated = DictMapVal(immutable_map_from_pairs(entries), summary.value, summary.key_value)
        return updated._bounded(opts, norm)

    def join(self, other: DictMapVal, opts: AbstractInterpOptions, norm: _Norm) -> DictMapVal:
        keys = set(self.entries.keys()) | set(other.entries.keys())
        entries = ((key, self._entry(key).join(other._entry(key), norm)) for key in keys)
        summary = self._residual().join(other._residual(), norm)
        joined = DictMapVal(immutable_map_from_pairs(entries), summary.value, summary.key_value)
        return joined._bounded(opts, norm)


@dataclass(frozen=True, slots=True)
class DictViewState:
    """A view refers to its owner, whose partitions may change before iteration."""

    dict_atom: AtomId
    view_kind: _ViewKind

    def project(
        self, dicts: ImmutableMap[AtomId, DictMapVal], intern: SessionInternTable, norm: _Norm
    ) -> tuple[_Val | TupleExact, ...] | None:
        """Resolve the current owner and distinguish a missing store from an empty view."""
        current = dicts.get(self.dict_atom)
        if current is None:
            return None
        return project_live_view_elements(current, self.view_kind, intern, norm)


def _view_component(value: _Val, intern: SessionInternTable, norm: _Norm) -> _Val:
    if value == _BOT:
        port = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, StmtId(0)))
        return _Val.from_open_port(port)
    return value.join(_BOT, norm)


def project_live_view_elements(
    dict_val: DictMapVal, view_kind: _ViewKind, intern: SessionInternTable, norm: _Norm
) -> tuple[_Val | TupleExact, ...]:
    """Return the current key/value elements or per-partition item alternatives."""
    parts = dict_val._parts()
    residual = dict_val._residual()
    if residual.presence is Presence.MAY:
        parts = (*parts, residual)
    if view_kind == "keys":
        return tuple(_view_component(entry.key_value, intern, norm) for entry in parts)
    if view_kind == "values":
        return tuple(_view_component(entry.value, intern, norm) for entry in parts)
    return tuple(
        TupleExact(
            (
                _view_component(entry.key_value, intern, norm),
                _view_component(entry.value, intern, norm),
            )
        )
        for entry in parts
    )
