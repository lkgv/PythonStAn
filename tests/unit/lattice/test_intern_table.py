"""Tests for predictable session-local identities and descriptor helpers."""

from __future__ import annotations

import pytest

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core.lattice.intern_table import (
    FALSE_ATOM_ID,
    INT_TOP_ID,
    NONE_ATOM_ID,
    STR_TOP_ID,
    TRUE_ATOM_ID,
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    PortId,
    SessionInternTable,
    SlotDescriptor,
    SlotId,
    SlotKind,
    make_anchor_slot_desc,
    make_field_slot_desc,
    make_var_slot_desc,
)

pytestmark = pytest.mark.tier0


def test_reserved_atoms_and_ordered_constants_are_session_local() -> None:
    intern = SessionInternTable()
    assert intern.atom_count() == 5
    assert tuple(map(int, (NONE_ATOM_ID, TRUE_ATOM_ID, FALSE_ATOM_ID, STR_TOP_ID, INT_TOP_ID))) == (
        0,
        1,
        2,
        3,
        4,
    )
    assert intern.intern_atom(AtomDescriptor(AtomKind.CONST_NONE, "None")) == NONE_ATOM_ID
    assert intern.get_atom(TRUE_ATOM_ID).const_val is True
    assert intern.get_atom(FALSE_ATOM_ID).const_val is False
    assert intern.get_atom(STR_TOP_ID).kind is AtomKind.STR_TOP
    assert intern.get_atom(INT_TOP_ID).kind is AtomKind.INT_TOP
    first = intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, "a", const_val="a"))
    second = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "1", const_val=1))
    third = intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, "b", const_val="b"))
    assert (first, second, third) == (5, 6, 7)
    assert intern.intern_atom(intern.get_atom(first)) == first
    assert intern.const_str_atom_ids() == (first, third)
    assert intern.const_int_atom_ids() == (second,)
    assert SessionInternTable().atom_count() == 5


def test_slot_and_port_interning_and_certificate_progress() -> None:
    intern = SessionInternTable()
    slot = make_var_slot_desc(ScopeId(8), "value")
    assert slot == SlotDescriptor(SlotKind.VAR, 8, "value")
    assert make_anchor_slot_desc(StmtId(3)) == SlotDescriptor(SlotKind.PRODUCER_ANCHOR, 3, "anchor")
    assert make_field_slot_desc(TRUE_ATOM_ID, None) == SlotDescriptor(SlotKind.FIELD_ANY, 1, "*")
    assert make_field_slot_desc(TRUE_ATOM_ID, "*") == SlotDescriptor(SlotKind.FIELD_CONST, 1, "*")
    sid = intern.intern_slot(slot)
    assert sid == intern.intern_slot(slot) == 0
    assert intern.slot_count() == 1
    assert intern.get_slot(sid) == slot
    boundary = OpenBoundaryPort(OpenPortKind.UNRESOLVED_CONFIG, StmtId(3), FALSE_ATOM_ID)
    pid = intern.intern_port(boundary)
    assert pid == intern.intern_port(boundary) == 0
    assert intern.get_port(pid) == boundary
    assert (
        intern.alloc_cert_id(),
        intern.alloc_cert_id(),
        SessionInternTable().alloc_cert_id(),
    ) == (
        1,
        2,
        1,
    )


def test_negative_ids_do_not_alias_list_indices() -> None:
    intern = SessionInternTable()
    with pytest.raises(IndexError):
        intern.get_atom(AtomId(-1))
    with pytest.raises(IndexError):
        intern.get_slot(SlotId(-1))
    with pytest.raises(IndexError):
        intern.get_port(PortId(-1))
