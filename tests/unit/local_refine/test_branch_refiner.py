"""Signed local refinements and their sound fallbacks."""

from __future__ import annotations

from dataclasses import replace
from typing import cast

import pytest

from pythonstan.frontend.symbol_index import ProjectSymbolIndex
from pythonstan.graph.cfg_model import (
    BlockId,
    CFGEdge,
    EdgeChannel,
    EdgeGuardSpec,
    GuardPredKind,
    ScopeId,
    SourceSpan,
    StmtId,
)
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.intern_table import (
    FALSE_ATOM_ID,
    INT_TOP_ID,
    NONE_ATOM_ID,
    STR_TOP_ID,
    TRUE_ATOM_ID,
    AtomDescriptor,
    AtomId,
    AtomKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine.branch_refiner import (
    BranchStateRefiner,
    is_comparison_operator,
    signed_comparison_sites,
)
from pythonstan.tcb_core.local_refine.domains.dict_view_domain import (
    DictMapVal,
    DictSlotEntry,
    KeySig,
    Presence,
)
from pythonstan.tcb_core.local_refine.domains.scalar_domains import (
    IntLattice,
    Parity,
    ScalarFactBundle,
    StrLattice,
)
from pythonstan.tcb_core.local_refine.local_state import AllocCount, FieldSlotKey, LocalExecState
from pythonstan.tcb_core.options import AbstractInterpOptions, ScalarDomainLevel
from pythonstan.tcb_core.smt_seal.safety_exemptions import check_predicate_safety_exemption
from pythonstan.utils.immutable_map import ImmutableMap, ImmutableSet, immutable_map_from_pairs

_K = GuardPredKind
_V = ProductLatticeVal
_KEY = ScopeId(5), "x"
_OPTS = AbstractInterpOptions()


def test_comparison_operator_classification_preserves_the_typed_boundary() -> None:
    comparisons = {"==", "!=", "<", "<=", ">", ">="}
    assert {op.value for op in ops.BinOpKind if is_comparison_operator(op)} == comparisons
    assert not is_comparison_operator(cast("ops.BinOpKind", "=="))


def test_comparison_sites_depend_on_the_signed_jump_and_its_condition() -> None:
    span = SourceSpan("probe.py", 1, 0)
    compare = ops.IRBinOp(StmtId(1), span, "cond", ops.BinOpKind.LT, "x", "bound")
    arithmetic = replace(compare, stmt_id=StmtId(2), op=ops.BinOpKind.ADD)
    other = replace(compare, stmt_id=StmtId(3), target="other_cond")
    jump = ir.IRJumpCond(StmtId(4), span, "cond", "truth", (), BlockId(5), BlockId(6))
    other_jump = replace(jump, stmt_id=StmtId(5), cond_var="other_cond")
    scope = ir.IRScopeUnit(
        ScopeId(1),
        None,
        ir.ScopeKind.FUNCTION,
        "f",
        "probe",
        span.file_path,
        None,
        (compare, arithmetic, other, jump, other_jump),
        frozenset(),
        frozenset(),
        (),
        (),
    )
    signed = EdgeGuardSpec(jump.stmt_id, _K.CMP_ORDER, True, "x", "bound", "<")
    truth = EdgeGuardSpec(other_jump.stmt_id, _K.TRUTH, True, "other_cond")
    assert signed_comparison_sites(scope, (signed, truth)) == {compare.stmt_id}
    assert not signed_comparison_sites(scope, (replace(signed, jump_stmt_id=StmtId(99)), truth))
    assert not signed_comparison_sites(scope, ())


def _edge(kind: GuardPredKind, polarity: bool, rhs: str | None = None, op: str = "") -> CFGEdge:
    guard = EdgeGuardSpec(StmtId(4), kind, polarity, "x", rhs, op)
    return CFGEdge(BlockId(1), BlockId(2), EdgeChannel.NORMAL, guard_spec=guard)


def _value(*atoms: AtomId) -> _V:
    return _V(v_exact=bitset_from_ints(atoms))


def _state(**bindings: _V) -> LocalExecState:
    empty = LocalExecState(*(ImmutableMap.empty(),) * 6)
    env = immutable_map_from_pairs(((_KEY[0], name), value) for name, value in bindings.items())
    return replace(empty, env_map=env)


@pytest.fixture
def refiner() -> BranchStateRefiner:
    intern = SessionInternTable()
    return BranchStateRefiner(intern, ConstantQuotientNormalizer(intern))


def _literal(refiner: BranchStateRefiner, value: int | str) -> AtomId:
    kind = AtomKind.CONST_INT if isinstance(value, int) else AtomKind.CONST_STR
    return refiner.intern.intern_atom(AtomDescriptor(kind, repr(value), const_val=value))


def _run(
    refiner: BranchStateRefiner,
    state: LocalExecState,
    edge: CFGEdge,
    opts: AbstractInterpOptions = _OPTS,
) -> LocalExecState | None:
    return refiner.refine_edge_state(state, _KEY[0], edge, opts)


@pytest.mark.parametrize(("kind", "sign"), [(_K.IS_NONE, True), (_K.IS_NOT_NONE, False)])
def test_identity_targets_none_and_retains_open_provenance(
    refiner: BranchStateRefiner, kind: GuardPredKind, sign: bool
) -> None:
    unknown = refiner.intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "opaque"))
    representative = refiner.intern.intern_atom(
        AtomDescriptor(AtomKind.CLASS_REP, "builtins.NoneType", class_qualname="builtins.NoneType")
    )
    one = _literal(refiner, 1)
    opened = bitset_from_ints((24,))
    value = _V(
        v_exact=bitset_from_ints((NONE_ATOM_ID, one, unknown, representative)), omega_open=opened
    )
    state = _state(x=value)
    yes = _run(refiner, state, _edge(kind, sign))
    no = _run(refiner, state, _edge(kind, not sign))
    assert yes is not None and no is not None
    assert yes.env_map.get(_KEY) == replace(
        _value(NONE_ATOM_ID, unknown, representative), omega_open=opened
    )
    assert no.env_map.get(_KEY) == replace(_value(one, unknown), omega_open=opened)
    assert _run(refiner, _state(x=_value(one)), _edge(kind, sign)) is None


def test_disabled_missing_and_non_normal_edges_preserve_the_input(
    refiner: BranchStateRefiner,
) -> None:
    state = _state(x=_value(NONE_ATOM_ID))
    edge = _edge(_K.IS_NONE, False)
    assert _run(refiner, _state(), edge) == _state()
    assert _run(refiner, state, edge, replace(_OPTS, enable_branch_refinement=False)) is state
    assert _run(refiner, state, replace(edge, guard_spec=None)) is state
    for channel in (EdgeChannel.EXCEPTION, EdgeChannel.YIELD_SUSPEND):
        assert _run(refiner, state, replace(edge, channel=channel)) is state
    assert _run(refiner, state, replace(edge, channel=EdgeChannel.LOOP_BACK)) is None


def test_unvalidated_heuristic_does_not_disprove_identity_edge(refiner: BranchStateRefiner) -> None:
    guess = _V(v_heur=bitset_from_ints((NONE_ATOM_ID,)))
    state = _state(x=guess)
    assert _run(refiner, state, _edge(_K.IS_NONE, False)) is state
    opened = replace(guess, omega_open=bitset_from_ints((9,)))
    narrowed = _run(refiner, _state(x=opened), _edge(_K.IS_NONE, False))
    assert narrowed is not None
    assert narrowed.env_map.get(_KEY) == _V(omega_open=opened.omega_open)


@pytest.mark.parametrize("op", ("is", "is_not"))
@pytest.mark.parametrize("sign", (True, False))
@pytest.mark.parametrize("literal", (TRUE_ATOM_ID, FALSE_ATOM_ID))
def test_boolean_identity_does_not_use_numeric_equality(
    refiner: BranchStateRefiner, op: str, sign: bool, literal: AtomId
) -> None:
    number = _literal(refiner, int(literal == TRUE_ATOM_ID))
    different = FALSE_ATOM_ID if literal == TRUE_ATOM_ID else TRUE_ATOM_ID
    state = _state(x=_value(literal, different, number), rhs=_value(literal))
    edge = _edge(_K.EQ_CONST, sign, "rhs", op)
    assert _run(refiner, state, edge) is state
    proven = replace(
        refiner,
        modeled_predicate=lambda guard, operands, _state: (
            guard == edge.guard_spec and operands[-1] == _value(literal)
        ),
    )
    narrowed = _run(proven, state, edge)
    assert narrowed is not None
    match = sign == (op == "is")
    assert narrowed.env_map.get(_KEY) == (_value(literal) if match else _value(different, number))
    numeric = _state(x=_value(number), rhs=_value(literal))
    assert _run(proven, numeric, edge) is (None if match else numeric)
    assert _run(refiner, numeric, _edge(_K.EQ_CONST, True, "rhs", "==")) is not None
    assert _run(proven, state, edge, replace(_OPTS, enable_branch_refinement=False)) is state


def test_boolean_identity_keeps_open_foreign_or_unproved_support(
    refiner: BranchStateRefiner,
) -> None:
    other = refiner.intern.intern_atom(
        AtomDescriptor(AtomKind.CLASS_REP, "foreign.Proxy", class_qualname="foreign.Proxy")
    )
    edge = _edge(_K.EQ_CONST, True, "rhs", "is")
    proven = replace(
        refiner, modeled_predicate=lambda guard, _operands, _state: guard == edge.guard_spec
    )
    exact = _state(x=_value(other), rhs=_value(TRUE_ATOM_ID))
    assert _run(proven, exact, edge) is exact
    open_value = replace(_value(FALSE_ATOM_ID), omega_open=bitset_from_ints((10,)))
    open_state = _state(x=open_value, rhs=_value(TRUE_ATOM_ID))
    assert _run(proven, open_state, edge) is open_state
    non_boolean = _state(x=_value(TRUE_ATOM_ID), rhs=_value(_literal(refiner, 1)))
    assert _run(proven, non_boolean, edge) is non_boolean
    veto = replace(refiner, modeled_predicate=lambda _guard, _operands, _state: False)
    assert _run(veto, _state(x=_value(FALSE_ATOM_ID), rhs=_value(TRUE_ATOM_ID)), edge) is not None


@pytest.mark.parametrize("sign", [True, False])
def test_signed_int_interval_and_finite_atom_refinement(
    refiner: BranchStateRefiner, sign: bool
) -> None:
    bound = _literal(refiner, 3)
    low, high = (0, 2) if sign else (3, 6)
    state = _state(x=_value(INT_TOP_ID), rhs=_value(bound))
    facts = ScalarFactBundle(int_val=IntLattice.interval(0, 6, Parity.TOP))
    state = replace(state, scalar_map=state.scalar_map.put(_KEY, facts))
    edge = _edge(_K.CMP_ORDER, sign, "rhs", "<")
    result = _run(refiner, state, edge)
    assert result is not None
    got = result.scalar_map.get(_KEY)
    assert got is not None and got.int_val == IntLattice.interval(low, high, Parity.TOP)
    for level in (ScalarDomainLevel.ATOMS_ONLY, ScalarDomainLevel.BOUNDED_CONSTS):
        assert _run(refiner, state, edge, replace(_OPTS, scalar_domain_level=level)) is state
    one = _literal(refiner, 1)
    finite = _state(x=_value(one, bound), rhs=_value(bound))
    narrowed = _run(refiner, finite, edge)
    assert narrowed is not None
    assert narrowed.env_map.get(_KEY) == _value(one if sign else bound)
    assert _run(refiner, _state(x=_value(bound if sign else one), rhs=_value(bound)), edge) is None


def test_string_overlap_and_unsupported_comparison_labels(refiner: BranchStateRefiner) -> None:
    start, stop = _literal(refiner, "start"), _literal(refiner, "stop")
    state = _state(x=_value(start, stop), rhs=_value(start))
    false = _run(refiner, state, _edge(_K.EQ_CONST, False, "rhs"))
    assert false is not None and false.env_map.get(_KEY) == _value(stop)
    got = false.scalar_map.get(_KEY)
    assert got is not None and got.str_val == StrLattice.finite(("stop",), 1)
    top = _state(x=_value(STR_TOP_ID), rhs=_value(start))
    expected = _run(refiner, top, _edge(_K.EQ_CONST, True, "rhs"))
    assert expected is not None
    got = expected.scalar_map.get(_KEY)
    assert got is not None and got.str_val.consts == frozenset({"start"})
    assert _run(refiner, top, _edge(_K.EQ_CONST, False, "rhs")) is not None
    for edge in (
        _edge(_K.EQ_CONST, True, "rhs", "<=>"),
        _edge(_K.EQ_CONST, True, "rhs", "<"),
        _edge(_K.CMP_ORDER, True, "rhs", "<"),
        _edge(_K.EQ_CONST, True, "missing"),
    ):
        assert _run(refiner, state, edge) is state


def test_m28_can_veto_comparison_without_ordering_foreign_objects(
    refiner: BranchStateRefiner,
) -> None:
    zero = _literal(refiner, 0)
    foreign = refiner.intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "custom", class_qualname="m.Weird")
    )
    state = _state(x=_value(foreign, zero), rhs=_value(zero))
    calls = []

    def modeled(guard: EdgeGuardSpec, operands: tuple[_V, ...], current: LocalExecState) -> bool:
        calls.append(guard.polarity)
        return not check_predicate_safety_exemption(
            guard.pred_kind.value,
            operands,
            frozenset(),
            frozenset({"__eq__", "__bool__"}),
            refiner.intern,
            current.alloc_counts,
        ).exempted

    edge = _edge(_K.EQ_CONST, False, "rhs")
    assert _run(refiner, state, edge) is state
    assert _run(replace(refiner, modeled_predicate=modeled), state, edge) is state
    assert calls == [False]
    value = state.env_map.get(_KEY)
    assert value is not None and not refiner.safe_primitive_truth(value)


def test_truth_only_filters_known_side_effect_free_atoms(refiner: BranchStateRefiner) -> None:
    state = _state(x=_value(FALSE_ATOM_ID, TRUE_ATOM_ID, NONE_ATOM_ID, STR_TOP_ID))
    edge = _edge(_K.TRUTH, True)
    value = state.env_map.get(_KEY)
    assert value is not None and refiner.safe_primitive_truth(value)
    result = _run(refiner, state, edge)
    assert result is not None and result.env_map.get(_KEY) == _value(TRUE_ATOM_ID, STR_TOP_ID)
    disabled = replace(_OPTS, enable_short_circuit_cofactoring=False)
    assert _run(refiner, state, edge, disabled) is state
    opened = replace(value, omega_open=bitset_from_ints((4,)))
    assert not refiner.safe_primitive_truth(opened)
    assert not refiner.safe_primitive_truth(_V.bottom())


def test_builtin_introspection_distinguishes_type_subtype_and_callable(
    refiner: BranchStateRefiner,
) -> None:
    intern = refiner.intern
    integer = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "builtins.int"))
    boolean = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "builtins.bool"))
    function = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "m.fn"))
    one = _literal(refiner, 1)

    def modeled(guard: EdgeGuardSpec, operands: tuple[_V, ...], state: LocalExecState) -> bool:
        assert guard.pred_kind in (_K.TYPE_IS, _K.ISINSTANCE, _K.ISSUBCLASS, _K.CALLABLE)
        return not check_predicate_safety_exemption(
            guard.pred_kind.value, operands, frozenset(), frozenset(), intern, state.alloc_counts
        ).exempted

    typed = replace(refiner, modeled_predicate=modeled)
    state = _state(x=_value(TRUE_ATOM_ID, one), rhs=_value(integer))
    assert _run(refiner, state, _edge(_K.TYPE_IS, True, "rhs")) is state
    exact_type = _run(typed, state, _edge(_K.TYPE_IS, True, "rhs"))
    assert exact_type is not None and exact_type.env_map.get(_KEY) == _value(one)
    assert _run(typed, state, _edge(_K.ISINSTANCE, True, "rhs")) is state
    assert (
        _run(
            typed,
            _state(x=_value(boolean), rhs=_value(integer)),
            _edge(_K.ISSUBCLASS, False, "rhs"),
        )
        is None
    )
    assert _run(typed, state, _edge(_K.ISSUBCLASS, False, "rhs")) is state
    callable_state = _run(typed, _state(x=_value(function, one)), _edge(_K.CALLABLE, True))
    assert callable_state is not None and callable_state.env_map.get(_KEY) == _value(function)


def test_hasattr_requires_an_effect_proof_and_attributed_member_information(
    refiner: BranchStateRefiner,
) -> None:
    plain = _literal(refiner, 1)
    label = _literal(refiner, "real")
    state = _state(x=_value(plain), rhs=_value(label))
    edge = _edge(_K.HASATTR, False, "rhs")

    def modeled(guard: EdgeGuardSpec, operands: tuple[_V, ...], inner: LocalExecState) -> bool:
        return (
            operands == (_value(plain), _value(label))
            and inner is state
            and guard.pred_kind is _K.HASATTR
        )

    def attribute(atom: AtomId, name: str, _: LocalExecState) -> bool | None:
        if atom == plain and name == "real":
            return True  # The exact builtin int implements this property without external effects.
        return None

    assert _run(refiner, state, edge) is state
    assert _run(replace(refiner, modeled_predicate=modeled), state, edge) is state
    assert (
        _run(replace(refiner, modeled_predicate=modeled, attribute_check=attribute), state, edge)
        is None
    )


def test_closed_mro_checks_every_live_class_and_rejects_incomplete_mro(
    refiner: BranchStateRefiner,
) -> None:
    intern = refiner.intern
    obj, base, child = (
        intern.intern_atom(AtomDescriptor(AtomKind.CLASS, name))
        for name in ("builtins.object", "m.Base", "m.Child")
    )
    receiver = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "receiver", class_qualname="m.Child")
    )
    value = _value(receiver)
    state = _state(x=value, rhs=_value(base))
    heap = state.heap_ver_map.put(
        FieldSlotKey(base, "attr", "__bases__"), (_value(obj), ImmutableSet.empty())
    ).put(FieldSlotKey(child, "attr", "__bases__"), (_value(base), ImmutableSet.empty()))
    state = replace(
        state,
        heap_ver_map=heap,
        live_class_map=state.live_class_map.put(receiver, bitset_from_ints((child,))),
    )

    def modeled(guard: EdgeGuardSpec, operands: tuple[_V, ...], current: LocalExecState) -> bool:
        assert guard.pred_kind in (_K.ISINSTANCE, _K.TYPE_IS)
        assert operands == (value, _value(base))
        return not check_predicate_safety_exemption(
            guard.pred_kind.value, operands, frozenset(), frozenset(), intern, current.alloc_counts
        ).exempted

    typed = replace(refiner, modeled_predicate=modeled, symbols=ProjectSymbolIndex())
    no_instance = _edge(_K.ISINSTANCE, False, "rhs")
    assert _run(typed, state, no_instance) is None
    assert _run(typed, state, _edge(_K.TYPE_IS, True, "rhs")) is None
    unknown = replace(state, heap_ver_map=heap.remove(FieldSlotKey(base, "attr", "__bases__")))
    assert _run(typed, unknown, no_instance) is unknown
    assert _run(replace(typed, symbols=None), state, no_instance) is state

    def relation(
        kind: GuardPredKind,
        atom: AtomId,
        target: AtomId,
        _: LocalExecState,
    ) -> bool | None:
        return True if (kind, atom, target) == (_K.ISINSTANCE, receiver, base) else None

    assert _run(replace(typed, type_relation=relation), unknown, no_instance) is None


@pytest.mark.parametrize("sign", [True, False])
def test_membership_meets_dict_presence_only_for_safe_unique_allocations(
    refiner: BranchStateRefiner, sign: bool
) -> None:
    atom = refiner.intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "dict-site", class_qualname="builtins.dict")
    )
    atom_key, atom_val = _literal(refiner, "name"), _literal(refiner, "value")
    key = KeySig("str", "name")
    present = DictSlotEntry(Presence.MAY, _value(atom_val), _value(atom_key))
    mapping = DictMapVal(immutable_map_from_pairs(((key, present),)))
    state = _state(x=_value(atom_key), rhs=_value(atom))
    state = replace(
        state,
        alloc_counts=state.alloc_counts.put(atom, AllocCount.ONE),
        dict_map=state.dict_map.put(atom, mapping),
    )
    edge = _edge(_K.IN_CONTAINER, sign, "rhs", "in")
    result = _run(refiner, state, edge)
    assert result is not None
    expected = Presence.PRESENT if sign else Presence.ABSENT
    narrowed_dict = result.dict_map.get(atom)
    assert narrowed_dict is not None
    assert narrowed_dict.lookup_getitem(key, refiner.norm)[1] is expected
    assert _run(refiner, result, edge) is result
    assert _run(refiner, result, _edge(_K.IN_CONTAINER, sign, "rhs", "not in")) is None
    shared = replace(state, alloc_counts=state.alloc_counts.put(atom, AllocCount.OMEGA))
    assert _run(refiner, shared, edge) is shared
    residual = replace(mapping, unknown_key_val=_value(atom_val))
    tainted = replace(state, dict_map=state.dict_map.put(atom, residual))
    assert _run(refiner, tainted, edge) is tainted
