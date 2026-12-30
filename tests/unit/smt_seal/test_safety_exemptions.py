"""Tests for exactness, type hooks, NaN, identity and truth-testing exemptions."""

from __future__ import annotations

import pytest

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.lattice.adaptive_bitset import AdaptiveBitSet
from pythonstan.tcb_core.lattice.intern_table import (
    NONE_ATOM_ID,
    AtomDescriptor,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.local_refine.local_state import AllocCount
from pythonstan.tcb_core.smt_seal.safety_exemptions import (
    ExemptionKind,
    ExemptionVerdict,
    check_predicate_safety_exemption,
    is_singleton_identity_safe,
)
from pythonstan.utils.immutable_map import ImmutableMap

pytestmark = pytest.mark.tier0


def test_open_and_heuristic_operands_cannot_prune() -> None:
    intern = SessionInternTable()
    external = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, StmtId(0)))
    for operand in (
        ProductLatticeVal.from_open_port(external),
        ProductLatticeVal(v_heur=AdaptiveBitSet.singleton(NONE_ATOM_ID)),
    ):
        result = check_predicate_safety_exemption(
            "eq", [operand], frozenset(), frozenset(), intern, ImmutableMap.empty()
        )
        assert result == ExemptionVerdict(True, ExemptionKind.UNCLOSED_OR_HEURISTIC, False)


def test_dynamic_type_hook_and_effectful_bool() -> None:
    intern = SessionInternTable()
    closed = [ProductLatticeVal.from_exact_atom(NONE_ATOM_ID)]
    dynamic = check_predicate_safety_exemption(
        "isinstance",
        closed,
        frozenset({"_is_runtime_protocol"}),
        frozenset(),
        intern,
        ImmutableMap.empty(),
    )
    assert dynamic == ExemptionVerdict(True, ExemptionKind.DYNAMIC_TYPE_HOOK, False)
    effects = check_predicate_safety_exemption(
        "truth", closed, frozenset(), frozenset({"__bool__"}), intern, ImmutableMap.empty()
    )
    assert effects == ExemptionVerdict(True, ExemptionKind.EFFECTFUL_CMP_OR_BOOL, True)


def test_nan_and_non_singleton_identity_keep_both_branches() -> None:
    intern = SessionInternTable()
    for predicate, descriptor in (
        ("ne", AtomDescriptor(AtomKind.CONST_FLOAT, "nan")),
        ("eq", AtomDescriptor(AtomKind.INSTANCE, "d", class_qualname="decimal.Decimal")),
        ("is", AtomDescriptor(AtomKind.CONST_INT, "257", const_val=257)),
        ("is_not", AtomDescriptor(AtomKind.CONST_STR, "a", const_val="a")),
    ):
        aid = intern.intern_atom(descriptor)
        value = [ProductLatticeVal.from_exact_atom(aid)]
        assert not is_singleton_identity_safe(descriptor, AllocCount.OMEGA)
        verdict = check_predicate_safety_exemption(
            predicate, value, frozenset(), frozenset(), intern, ImmutableMap.empty()
        )
        assert verdict == ExemptionVerdict(True, ExemptionKind.NAN_OR_NONSINGLETON_ID, False)


def test_exact_fresh_instance_identity_is_comparable() -> None:
    intern = SessionInternTable()
    descriptor = AtomDescriptor(AtomKind.INSTANCE, "fresh")
    aid = intern.intern_atom(descriptor)
    assert is_singleton_identity_safe(descriptor, AllocCount.ONE)
    assert not is_singleton_identity_safe(descriptor, AllocCount.OMEGA)
    assert is_singleton_identity_safe(intern.get_atom(NONE_ATOM_ID), AllocCount.ONE)
    verdict = check_predicate_safety_exemption(
        "is",
        [ProductLatticeVal.from_exact_atom(aid)],
        frozenset(),
        frozenset(),
        intern,
        ImmutableMap.empty().put(aid, AllocCount.ONE),
    )
    assert verdict == ExemptionVerdict(False, ExemptionKind.NONE, False)
