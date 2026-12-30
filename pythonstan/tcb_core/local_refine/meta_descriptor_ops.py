"""Resolve local class order, descriptor precedence, and super reads."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from pythonstan.tcb_core.global_base.oop_mro_processor import linearize_c3_bases
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    AtomKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine.local_state import (
    FieldSlotKey,
    LocalExecState,
    _unique_exact,
)

if TYPE_CHECKING:
    from pythonstan.tcb_core.local_refine.local_meta_ai import _MetaView

_State = LocalExecState
_Value = ProductLatticeVal
_BOTTOM = ProductLatticeVal.bottom()
_exact = ProductLatticeVal.from_exact_atom


_IMPLICIT_MEMBERS = (
    "__annotations__",
    "__class__",
    "__classcell__",
    "__dict__",
    "__doc__",
    "__firstlineno__",
    "__module__",
    "__qualname__",
    "__static_attributes__",
    "__weakref__",
)


class DescriptorKind(Enum):
    """Descriptor precedence relative to an instance's own dictionary."""

    DATA_DESCRIPTOR = "data_desc"
    NON_DATA_DESCRIPTOR = "non_data_desc"
    PLAIN_VALUE = "plain_val"


@dataclass(frozen=True, slots=True)
class MROLinearizationResult:
    """Known class order together with the strength of its evidence."""

    mro_classes: tuple[AtomId, ...]
    is_exact_closed: bool


def c3_linearize_mro(
    cls_atom: AtomId, bases_lookup: Callable[[AtomId], tuple[AtomId, ...]]
) -> tuple[AtomId, ...] | None:
    """Compute Python C3 or return None for a cycle or incompatible order."""
    return linearize_c3_bases(cls_atom, bases_lookup)


def classify_descriptor_slot(
    slot_atoms: Sequence[AtomDescriptor], class_has_dunder: Callable[[str, str], bool]
) -> DescriptorKind:
    """Classify function and user-defined descriptor slots."""
    if any(atom.kind is AtomKind.FUNCTION for atom in slot_atoms):
        return DescriptorKind.NON_DATA_DESCRIPTOR
    result = DescriptorKind.PLAIN_VALUE
    for atom in slot_atoms:
        cls = atom.class_qualname
        if cls is not None and class_has_dunder(cls, "__get__"):
            if class_has_dunder(cls, "__set__") or class_has_dunder(cls, "__delete__"):
                return DescriptorKind.DATA_DESCRIPTOR
            result = DescriptorKind.NON_DATA_DESCRIPTOR
    return result


def _atoms(value: _Value) -> tuple[AtomId, ...]:
    return tuple(map(AtomId, value.all_known_atoms()))


def _attr(state: _State, owner: AtomId, name: str) -> _Value:
    item = state.heap_ver_map.get(FieldSlotKey(owner, "attr", name))
    return _BOTTOM if item is None else item[0]


def _class_ids(
    state: _State, atom: AtomId, intern: SessionInternTable, *, infer: bool = True
) -> tuple[AtomId, ...]:
    descriptor = intern.get_atom(atom)
    if descriptor.kind is AtomKind.CLASS:
        return (atom,)
    live = state.live_class_map.get(atom)
    if live is not None or descriptor.class_qualname is None or not infer:
        return tuple(map(AtomId, live or ()))
    cls = AtomDescriptor(AtomKind.CLASS, descriptor.class_qualname)
    return (intern.intern_atom(cls),)


def _bases(state: _State, cls: AtomId) -> tuple[tuple[AtomId, ...], bool]:
    total = state.heap_ver_map.get(FieldSlotKey(cls, "attr", "__bases__"))
    bases: list[AtomId] = []
    position = 0
    exact = FieldSlotKey(cls, "any_key", "*") not in state.heap_ver_map
    lookup = state.heap_ver_map.get
    while (slot := lookup(FieldSlotKey(cls, "tuple_idx", f"tuple#{position}"))) is not None:
        value = slot[0]
        known = _atoms(value)
        bases.extend(known)
        exact &= value.is_closed_exact() and len(known) == 1
        position += 1
    if total is None:
        return tuple(bases), exact and position > 0
    candidates = _atoms(total[0])
    ordered = set(candidates) == set(bases) if position else len(candidates) <= 1
    exact &= total[0].is_closed_exact() and ordered
    return tuple(bases + [candidate for candidate in candidates if candidate not in bases]), exact


def _mro(cls: AtomId, state: _State, intern: SessionInternTable) -> MROLinearizationResult:
    known: dict[AtomId, tuple[AtomId, ...]] = {}
    pending = [cls]
    exact = True
    while pending:
        atom = pending.pop()
        if atom in known:
            continue
        bases, closed = _bases(state, atom)
        known[atom] = bases
        desc = intern.get_atom(atom)
        exact &= desc.kind is AtomKind.CLASS and (closed or desc.qualname == "builtins.object")
        pending.extend(reversed(bases))
    order = c3_linearize_mro(cls, known.__getitem__)
    return MROLinearizationResult(order or tuple(known), exact and order is not None)


def _descriptor(self: _MetaView, atom: AtomId) -> DescriptorKind:
    return classify_descriptor_slot((self.intern.get_atom(atom),), self.declared)


def _lookup(self: _MetaView, mro: MROLinearizationResult, name: str) -> _Value:
    value = _BOTTOM
    for cls in mro.mro_classes:
        member = self.member(cls, name)
        value = value.join(member, self.norm)
        if _atoms(member) and mro.is_exact_closed:
            break
    return value


def _verified_member(self: _MetaView, suffix: tuple[AtomId, ...], name: str) -> _Value:
    for cls in suffix:
        events = self.state.class_namespace_events(cls)
        if events is None:
            return self.opened(cls)
        entry = self.state.heap_ver_map.get(FieldSlotKey(cls, "attr", name))
        # A later write or path merge is not proof of the original namespace entry.
        if entry is not None:
            return entry[0] if entry[1] == events else self.opened(cls)
    return _BOTTOM


def _super_order(self: _MetaView, receiver: AtomId) -> tuple[AtomId, ...]:
    heap = self.state.heap_ver_map
    if (
        FieldSlotKey(receiver, "any_key", "*") in heap
        or FieldSlotKey(receiver, "attr", "__class__") in heap
    ):
        return ()
    classes = _class_ids(self.state, receiver, self.intern, infer=False)
    if len(classes) != 1 or self.intern.get_atom(receiver).kind not in (
        AtomKind.INSTANCE,
        AtomKind.CLASS,
    ):
        return ()
    mro = _mro(classes[0], self.state, self.intern)
    if not mro.is_exact_closed:
        return ()
    for cls in mro.mro_classes:
        publication = self.state.class_namespace_events(cls)
        if publication is None or self.member(cls, "__init_subclass__") != _BOTTOM:
            return ()
    return mro.mro_classes


def _read_super(self: _MetaView, proxy: AtomId, name: str) -> _Value:
    desc = self.intern.get_atom(proxy)
    owner = desc.receiver_atom
    if owner is None or name in _IMPLICIT_MEMBERS or desc.class_qualname != "builtins.super":
        return self.opened(proxy)
    order = self.super_order(owner)
    start = next(
        (i for i, cls in enumerate(order) if desc.qualname == f"$super:{cls}:{order[0]}"), None
    )
    if start is None:
        return self.opened(proxy)
    member = self.verified_member(order[start + 1 :], name)
    if (atom := _unique_exact(member)) is None:
        return _Value(omega_open=member.omega_open).join(self.opened(proxy), self.norm)
    return self.bind_super(atom, owner, order[0])


def _bind_super(self: _MetaView, atom: AtomId, owner: AtomId, runtime: AtomId) -> _Value:
    kind = self.intern.get_atom(atom).kind
    if kind is AtomKind.FUNCTION:
        return self.bind(atom, owner, DescriptorKind.NON_DATA_DESCRIPTOR)
    if kind is AtomKind.PROPERTY_DESC and self.intern.get_atom(owner).kind is AtomKind.CLASS:
        return _exact(atom)
    if kind.name.startswith("CONST_"):
        return _exact(atom)
    value = _attr(self.state, atom, f"$get_result:{owner}:{runtime}")
    return value if value != _BOTTOM else self.opened(atom)


def _bind(self: _MetaView, descriptor: AtomId, owner: AtomId, kind: DescriptorKind) -> _Value:
    if kind is DescriptorKind.PLAIN_VALUE or self.intern.get_atom(owner).kind is AtomKind.CLASS:
        return _exact(descriptor)
    desc = self.intern.get_atom(descriptor)
    if desc.kind is AtomKind.FUNCTION:
        bound = AtomDescriptor(AtomKind.BOUND_METHOD, desc.qualname, receiver_atom=owner)
        return _exact(self.intern.intern_atom(bound))
    value = _attr(self.state, descriptor, "__get_result__")
    return value if value != _BOTTOM else self.opened(descriptor)


def _read_class(
    self: _MetaView, mro: MROLinearizationResult, owner: AtomId, name: str, own: _Value
) -> _Value:
    members = self.lookup(mro, name)
    result = _Value(omega_open=members.omega_open)
    regular, has_data = _BOTTOM, False
    for desc in _atoms(members):
        kind = self.descriptor(desc)
        value = self.bind(desc, owner, kind)
        if kind is DescriptorKind.DATA_DESCRIPTOR:
            has_data = True
            result = result.join(value, self.norm)
        else:
            regular = regular.join(value, self.norm)
    if not has_data or regular != _BOTTOM or not mro.is_exact_closed:
        local = own if _atoms(own) else regular.join(own, self.norm)
        result = result.join(local, self.norm)
    if result == _BOTTOM:
        result = self.getattr_fallback(mro, owner)
    return result if mro.is_exact_closed else result.join(self.opened(owner), self.norm)


def _getattr_fallback(self: _MetaView, mro: MROLinearizationResult, owner: AtomId) -> _Value:
    if not _atoms(self.lookup(mro, "__getattr__")):
        return _BOTTOM
    value = _attr(self.state, owner, "__getattr_result__")
    return self.opened(owner) if value == _BOTTOM else value


def _getattribute_boundary(
    self: _MetaView, owner: AtomId, mro: MROLinearizationResult
) -> _Value | None:
    hook = self.lookup(mro, "__getattribute__")
    standard = all(
        desc.kind is AtomKind.BUILTIN_FUNC and desc.qualname == "builtins.object.__getattribute__"
        for desc in map(self.intern.get_atom, _atoms(hook))
    )
    if hook.is_closed_exact() and standard:
        return None
    return _Value(omega_open=hook.omega_open).join(self.opened(owner), self.norm)


def _read_receiver(
    self: _MetaView, owner: AtomId, name: str, linearize: Callable[[AtomId], MROLinearizationResult]
) -> _Value:
    kind = self.intern.get_atom(owner).kind
    if kind is AtomKind.SUPER_PROXY:
        return self.read_super(owner, name)
    wildcard = self.state.heap_ver_map.get(FieldSlotKey(owner, "any_key", "*"))
    own = _attr(self.state, owner, name)
    own = own.join(wildcard[0], self.norm) if wildcard is not None else own
    classes = _class_ids(self.state, owner, self.intern)
    value = own if not classes else _BOTTOM
    checks_getattribute = kind in (AtomKind.INSTANCE, AtomKind.CLASS_REP)
    for cls in classes:
        mro = linearize(cls)
        boundary = self.getattribute_boundary(owner, mro) if checks_getattribute else None
        member = self.read_class(mro, owner, name, own) if boundary is None else boundary
        value = value.join(member, self.norm)
    return value
