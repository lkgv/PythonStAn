"""Recover source operands from a single native shape-binding operation."""

from __future__ import annotations

from dataclasses import dataclass, field

from pythonstan.tcb_core.global_base.call_bind_processor import BoundArgument
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal


@dataclass(frozen=True, slots=True, kw_only=True)
class _Marker(BoundArgument):
    # A position belongs to this trial only. It is neither a producer slot
    # nor part of the abstract value compared by the argument binder.
    ordinal: int = field(compare=False, repr=False)


class OperandLinks:
    """Equal-valued operands must still point to their own source statements.

    The native binder returns the actual argument objects, including defaults,
    bound receivers and the elements of both packs. Check identity after the
    positional lookup so another trial's marker can never resolve here.
    """

    __slots__ = ("_bottom", "_entries")

    def __init__(self):
        self._bottom = ProductLatticeVal.bottom()
        self._entries = []

    def __len__(self):
        return len(self._entries)

    def mark(self, source):
        marker = _Marker(self._bottom, ordinal=len(self._entries))
        self._entries.append((marker, source))
        return marker

    def positional(self, items):
        return tuple(self._source(value) for value in items)

    def named(self, items):
        return tuple((name, self._source(value)) for name, value in items)

    def _source(self, marker: BoundArgument):
        if isinstance(marker, _Marker) and 0 <= marker.ordinal < len(self._entries):
            original, source = self._entries[marker.ordinal]
            if original is marker:
                return source
        raise KeyError("argument does not belong to this binding")
