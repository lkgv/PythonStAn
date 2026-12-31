"""Executable laws shared by the public offline replay and the solver tests.

The finite product spans every ordinary two-atom, one-port state. A second
universe exercises widened constants and the inline-to-block transition.
"""

from __future__ import annotations

from itertools import product

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.lattice.adaptive_bitset import AdaptiveBitSet, bitset_from_ints
from pythonstan.tcb_core.lattice.intern_table import (
    INT_TOP_ID,
    AtomDescriptor,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal as Value,
    ProvTag,
    lattice_leq,
    make_environment_join,
)


def domain():
    table = SessionInternTable()
    a, b = (
        table.intern_atom(AtomDescriptor(AtomKind.INSTANCE, x, class_qualname=x))
        for x in ("alpha.A", "beta.B")
    )
    port = table.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, StmtId(1)))
    sets = (
        AdaptiveBitSet.empty(),
        AdaptiveBitSet.singleton(a),
        AdaptiveBitSet.singleton(b),
        bitset_from_ints((a, b)),
    )
    ports = (AdaptiveBitSet.empty(), AdaptiveBitSet.singleton(port))
    return (
        table,
        ConstantQuotientNormalizer(table),
        tuple(Value(*t) for t in product(sets, sets, ports)),
    )


def test_join_laws():
    table, norm, states = domain()
    lookup = {(a, b): a.join(b, norm) for a, b in product(states, repeat=2)}
    fast = make_environment_join(norm)
    for (a, b), v in lookup.items():
        assert a.join(a, norm) == a and a.join(Value.bottom(), norm) == a
        assert v == lookup[b, a] == fast(a, b)
        assert lattice_leq(a, v, table) and lattice_leq(b, v, table)
        assert lattice_leq(a, b, table) == (v == b)
        for c in states:
            assert lookup[v, c] == lookup[a, lookup[b, c]]


def test_delta_reconstruction():
    _, norm, states = domain()
    for a, b in product(states, repeat=2):
        upper = a.join(b, norm)
        delta = upper.diff_delta(a)
        assert a.join(delta, norm) == upper
        assert upper.diff_delta(upper) == Value.bottom()
        assert delta.diff_delta(a) == delta
        assert delta.v_exact.issubset(b.v_exact)
        assert delta.v_heur.issubset(b.v_heur)
        assert delta.omega_open.issubset(b.omega_open)


def test_no_heuristic_promotion():
    _, norm, states = domain()
    for a, b in product(states, repeat=2):
        assumed = Value(v_heur=b.all_known_atoms(), omega_open=b.omega_open)
        result = a.join(assumed, norm)
        assert result.v_exact == a.v_exact
        assert result.v_heur == a.v_heur.union(b.all_known_atoms())
        for atom in result.all_known_atoms():
            tag = ProvTag.EXACT if atom in a.v_exact else ProvTag.HEURISTIC_SEED
            assert result.effective_tag(atom) is tag
        assert result.relies_on_heuristic() == (not result.v_heur.issubset(a.v_exact))


def test_ports_never_close_by_join():
    _, norm, states = domain()
    for a, b in product(states, repeat=2):
        result = a.join(b, norm)
        assert result.omega_open == a.omega_open.union(b.omega_open)
        if not a.omega_open.is_empty() or not b.omega_open.is_empty():
            assert not result.is_closed_exact()
        else:
            assert result.is_closed_exact() == result.v_heur.issubset(result.v_exact)


def test_independent_quotients():
    table = SessionInternTable()
    norm = ConstantQuotientNormalizer(table, k_const_max=3)
    ids = tuple(
        table.intern_atom(AtomDescriptor(AtomKind.CONST_INT, str(i), const_val=i))
        for i in range(256)
    )
    port = table.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, StmtId(9)))
    many = bitset_from_ints(ids)
    one = Value.from_exact_atom(ids[-1])
    opened = Value.from_open_port(port)
    value = one.join(Value(v_heur=many), norm).join(opened, norm)
    assert value.v_exact == one.v_exact
    assert tuple(value.v_heur) == (INT_TOP_ID,)
    assert not value.is_closed_exact()
    assert lattice_leq(Value(v_heur=many), value, table)
    assert not lattice_leq(Value(v_exact=many), value, table)
    moved = value.join(Value(v_exact=many), norm)
    assert tuple(moved.v_exact) == (INT_TOP_ID,)
    assert moved.v_heur == value.v_heur
    assert moved.omega_open == opened.omega_open
    assert value.join(moved.diff_delta(value), norm) == moved
    assert lattice_leq(value, moved, table)


def run_laws():
    if not __debug__:
        raise RuntimeError("Provenance checks require assertions")
    checks = (
        test_join_laws,
        test_delta_reconstruction,
        test_no_heuristic_promotion,
        test_ports_never_close_by_join,
        test_independent_quotients,
    )
    for check in checks:
        check()
    return len(checks)
