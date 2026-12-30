"""Tests for bounded supports and independent provenance components."""

from __future__ import annotations

from functools import reduce

import pytest

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.lattice.adaptive_bitset import AdaptiveBitSet, bitset_from_ints
from pythonstan.tcb_core.lattice.intern_table import (
    INT_TOP_ID,
    NONE_ATOM_ID,
    STR_TOP_ID,
    AtomDescriptor,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    K_CONST_MAX,
    WIDE_SLOT_CAP,
    ConstantQuotientNormalizer,
    ProductLatticeVal,
    ProvTag,
    lattice_leq,
)

pytestmark = pytest.mark.tier0


@pytest.mark.tier1
@pytest.mark.parametrize(
    ("kind", "top"), [(AtomKind.CONST_STR, STR_TOP_ID), (AtomKind.CONST_INT, INT_TOP_ID)]
)
def test_constant_quotient_join_is_associative_and_commutative(kind: AtomKind, top: int) -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    atoms = [
        intern.intern_atom(
            AtomDescriptor(
                kind, str(index), const_val=str(index) if kind is AtomKind.CONST_STR else index
            )
        )
        for index in range(K_CONST_MAX + 1)
    ]
    left = [ProductLatticeVal.from_exact_atom(aid) for aid in atoms]

    def join(a: ProductLatticeVal, b: ProductLatticeVal) -> ProductLatticeVal:
        return a.join(b, norm)

    assert len(reduce(join, left[:-1]).v_exact) == K_CONST_MAX
    forward = reduce(join, left)
    assert forward == reduce(join, reversed(left))
    assert forward == join(reduce(join, left[:15]), reduce(join, left[15:]))
    assert tuple(forward.v_exact) == (top,)
    assert join(forward, left[0]) == forward
    assert lattice_leq(left[0], forward, intern)
    assert not lattice_leq(forward, left[0], intern)


def test_product_preserves_open_ports_and_exact_provenance() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    atom = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "C@1", class_qualname="C"))
    port = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, StmtId(1)))
    exact = ProductLatticeVal.from_exact_atom(atom)
    open_value = ProductLatticeVal.from_open_port(port)
    heuristic = ProductLatticeVal(v_heur=AdaptiveBitSet.singleton(atom))
    duplicate = exact.join(heuristic, norm)
    assert duplicate.is_closed_exact()
    merged = duplicate.join(open_value, norm)
    assert merged.v_exact == merged.v_heur == merged.all_known_atoms() == exact.v_exact
    assert merged.omega_open == open_value.omega_open
    assert merged.effective_tag(atom) is ProvTag.EXACT
    assert merged.effective_tag(NONE_ATOM_ID) is None
    assert heuristic.effective_tag(atom) is ProvTag.HEURISTIC_SEED
    assert not heuristic.is_closed_exact()
    assert not merged.is_closed_exact()
    assert not merged.relies_on_heuristic()
    assert merged.diff_delta(duplicate) == open_value
    assert merged.diff_delta(ProductLatticeVal.bottom()) == merged
    assert lattice_leq(heuristic, merged, intern)
    assert not lattice_leq(heuristic, exact, intern)
    assert not lattice_leq(open_value, exact, intern)


def test_wide_instances_collapse_by_known_class_and_keep_other_kinds() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    atoms = [
        intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, f"C@{i}", StmtId(i), "pkg.C"))
        for i in range(WIDE_SLOT_CAP + 1)
    ]
    unknown = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "unknown"))
    other = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "pkg.f"))
    exact = ProductLatticeVal(v_exact=bitset_from_ints([*atoms, unknown, other]))
    widened = exact.join(ProductLatticeVal.bottom(), norm)
    assert len(widened.v_exact) == 3
    assert widened.v_exact.contains(unknown)
    assert widened.v_exact.contains(other)
    assert lattice_leq(exact, widened, intern)
    assert not lattice_leq(widened, exact, intern)
    assert widened == widened.join(ProductLatticeVal.bottom(), norm)
