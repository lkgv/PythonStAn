"""Tests for PEP 570 binding, conservative guards, and MustKill visibility."""

from __future__ import annotations

from dataclasses import replace

import pytest

from pythonstan.graph.cfg_model import BlockId, ScopeId, SourceSpan, StmtId
from pythonstan.tcb_core.ir_nodes import (
    IRCallStmt,
    IRJumpCond,
    IRLoadAttr,
    IRScopeUnit,
    ParamSigSpec,
    ScopeKind,
)
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.intern_table import (
    FALSE_ATOM_ID,
    NONE_ATOM_ID,
    TRUE_ATOM_ID,
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.local_refine.local_state import (
    AllocCount,
    FieldSlotKey,
    LocalExecState,
    WriteEventId,
)
from pythonstan.tcb_core.protocols import (
    DiffConstraint,
    DisjunctiveClause,
    EqLiteral,
    QFUFIDLFormula,
    SolveStatus,
)
from pythonstan.tcb_core.smt_seal.multi_hop_encoder import (
    CallChainHop,
    MultiHopFeasibilityEncoder,
    encode_heap_version_causality,
    encode_pep570_binding,
)
from pythonstan.tcb_core.smt_seal.qf_ufidl_native import NativeQFUFIDLSolver
from pythonstan.tcb_core.smt_seal.qf_ufidl_z3 import Z3QFUFIDLSolver
from pythonstan.utils.immutable_map import ImmutableMap, ImmutableSet, immutable_map_from_pairs

pytestmark = pytest.mark.tier0
SPAN = SourceSpan("fixture.py", 1, 0)
SIGNATURE = ParamSigSpec(("a",), ("b",), None, ("flag",), None, (("b", "d"), ("flag", "f")))


def _call(
    pos: tuple[tuple[str, bool], ...] = (),
    kw: tuple[tuple[str | None, str], ...] = (),
) -> IRCallStmt:
    return IRCallStmt(StmtId(1), SPAN, "target", "callee", pos, kw)


def _state() -> LocalExecState:
    env: ImmutableMap[tuple[ScopeId, str], ProductLatticeVal] = ImmutableMap.empty()
    env = env.put((ScopeId(1), "left"), ProductLatticeVal.from_exact_atom(TRUE_ATOM_ID))
    env = env.put((ScopeId(1), "right"), ProductLatticeVal.from_exact_atom(FALSE_ATOM_ID))
    return LocalExecState(
        env,
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
        ImmutableMap.empty(),
    )


def _exact_set(*atoms: AtomId) -> ProductLatticeVal:
    return ProductLatticeVal(
        bitset_from_ints(tuple(int(a) for a in atoms)),
        bitset_from_ints(()),
        bitset_from_ints(()),
    )


def _jump(op: str, *args: str) -> IRJumpCond:
    return IRJumpCond(StmtId(2), SPAN, "left", op, args, BlockId(3), BlockId(4))


def test_pep570_positional_only_allows_same_named_extra_kwarg() -> None:
    good = _call((("val", False),), (("a", "extra"),))
    assert encode_pep570_binding(good, replace(SIGNATURE, kwarg_name="kw"), False, None, None) == (
        True,
        None,
    )
    bad = _call(kw=(("a", "extra"),))
    assert encode_pep570_binding(bad, SIGNATURE, False, None, None) == (
        False,
        "POSONLY_PASSED_AS_KW",
    )


@pytest.mark.parametrize(
    ("call", "error"),
    [
        (_call(), "MISSING_REQUIRED_ARGUMENT"),
        (_call((("a", False), ("b", False), ("c", False))), "TOO_MANY_POSITIONAL_ARGUMENTS"),
        (_call((("a", False),), (("unknown", "v"),)), "UNEXPECTED_KEYWORD"),
        (_call((("a", False),), (("flag", "v"), ("flag", "w"))), "DUPLICATE_ARGUMENT"),
        (_call((("a", False), ("b", False)), (("b", "v"),)), "DUPLICATE_ARGUMENT"),
    ],
)
def test_explicit_binding_errors(call: IRCallStmt, error: str) -> None:
    assert encode_pep570_binding(call, SIGNATURE, False, None, None) == (False, error)


def test_receiver_and_unpacking() -> None:
    assert encode_pep570_binding(_call(), SIGNATURE, True, None, None) == (True, None)
    star = _call((("items", True),))
    assert encode_pep570_binding(star, SIGNATURE, False, None, None) == (True, None)
    assert encode_pep570_binding(star, SIGNATURE, False, 0, None) == (
        False,
        "MISSING_REQUIRED_ARGUMENT",
    )
    assert encode_pep570_binding(star, SIGNATURE, False, 2, None) == (True, None)
    dstar = _call((("a", False),), ((None, "mapping"),))
    assert encode_pep570_binding(dstar, SIGNATURE, False, None, None) == (True, None)
    assert encode_pep570_binding(dstar, SIGNATURE, False, None, frozenset({"flag"})) == (True, None)
    assert encode_pep570_binding(dstar, SIGNATURE, False, None, frozenset({"x"})) == (
        False,
        "UNEXPECTED_KEYWORD",
    )
    extras = _call((("a", False),), (("c", "v"),))
    assert encode_pep570_binding(
        extras, replace(SIGNATURE, kwarg_name="extra"), False, 5, frozenset({"x"})
    ) == (True, None)


def test_proven_strong_update_kills_old_write_only_on_must_paths() -> None:
    old, new = WriteEventId(1), WriteEventId(2)
    precedence = (DiffConstraint("w1", "w2", -1), DiffConstraint("w2", "r3", -1))
    solver = NativeQFUFIDLSolver()
    dead = encode_heap_version_causality(old, 3, ((new, True), (old, True)), precedence)
    live = encode_heap_version_causality(old, 3, ((new, False),), precedence)
    assert solver.solve(dead) is SolveStatus.UNSAT
    assert solver.solve(live) is SolveStatus.SAT


class _MockSolver:
    def __init__(self, status: SolveStatus) -> None:
        self.status = status
        self.formulas: list[QFUFIDLFormula] = []

    def solve(self, formula: QFUFIDLFormula, timeout_ms: int = 50) -> SolveStatus:
        self.formulas.append(formula)
        return self.status


def test_only_unsat_prunes_and_unknown_operands_abstain() -> None:
    intern = SessionInternTable()
    state = _state()
    native = MultiHopFeasibilityEncoder(NativeQFUFIDLSolver(), intern)
    assert native.is_branch_prunable(_jump("truth"), False, state, frozenset(), frozenset())
    assert not native.is_branch_prunable(_jump("truth"), True, state, frozenset(), frozenset())
    assert native.is_branch_prunable(_jump("not", "left"), True, state, frozenset(), frozenset())
    for op in ("is", "eq", "lt", "le", "gt", "ge", "other"):
        native.is_branch_prunable(
            _jump(op, "left", "right"), False, state, frozenset(), frozenset()
        )
    assert not native.is_branch_prunable(
        _jump("unknown", "missing"), False, state, frozenset(), frozenset()
    )
    solver = _MockSolver(SolveStatus.UNKNOWN)
    encoder = MultiHopFeasibilityEncoder(solver, intern)
    assert not encoder.is_branch_prunable(_jump("truth"), False, state, frozenset(), frozenset())
    port = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, StmtId(1)))
    opened = replace(
        state,
        env_map=state.env_map.put((ScopeId(1), "left"), ProductLatticeVal.from_open_port(port)),
    )
    assert not encoder.is_branch_prunable(_jump("truth"), False, opened, frozenset(), frozenset())
    assert len(solver.formulas) == 1


def test_chain_carries_guard_and_known_receiver_facts() -> None:
    intern = SessionInternTable()
    receiver = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "inst", class_qualname="pkg.C"))
    scope = IRScopeUnit(
        ScopeId(1),
        None,
        ScopeKind.FUNCTION,
        "f",
        "pkg",
        "f.py",
        SIGNATURE,
        (),
        frozenset(),
        frozenset(),
        (),
        (),
    )
    state = _state()
    state = replace(state, alloc_counts=state.alloc_counts.put(receiver, AllocCount.ONE))
    mock = _MockSolver(SolveStatus.UNKNOWN)
    encoder = MultiHopFeasibilityEncoder(mock, intern)
    good = CallChainHop(ScopeId(0), _call(), scope, receiver, ((_jump("truth"), True),))
    assert encoder.is_chain_feasible((good,), state)
    assert len(mock.formulas[-1].eq_literals) == 3
    assert not encoder.is_chain_feasible((replace(good, receiver_atom=None),), state)
    fallback = replace(good, callee_scope=replace(scope, param_sig=None), receiver_atom=None)
    mock.status = SolveStatus.UNSAT
    assert not encoder.is_chain_feasible((fallback,), state)


def test_finite_set_type_identity_and_value_guards_prune_dead_branches() -> None:
    intern = SessionInternTable()
    obj_cls = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "builtins.object"))
    int_cls = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "builtins.int"))
    str_cls = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "builtins.str"))
    bool_cls = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "builtins.bool"))
    cls_a = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "pkg.Alpha"))
    cls_b = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "pkg.Beta"))
    sub_a = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "pkg.SubAlpha"))
    inst_a = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "a", StmtId(10), class_qualname="pkg.Alpha")
    )
    inst_b = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "b", StmtId(11), class_qualname="pkg.Beta")
    )
    inst_sub = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "sa", StmtId(12), class_qualname="pkg.SubAlpha")
    )
    rep_a = intern.intern_atom(AtomDescriptor(AtomKind.CLASS_REP, "ra", class_qualname="pkg.Alpha"))
    i1 = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "1", const_val=1))
    i2 = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "2", const_val=2))
    i9 = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "9", const_val=9))
    s_empty = intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, "''", const_val=""))
    i_zero = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "0", const_val=0))

    poly_ab = _exact_set(inst_a, inst_b)
    poly_prim = _exact_set(i1, TRUE_ATOM_ID)
    poly_ints = _exact_set(i1, i2)
    poly_falsy = _exact_set(i_zero, s_empty, FALSE_ATOM_ID, NONE_ATOM_ID)
    poly_classes = _exact_set(cls_a, sub_a)
    port = intern.intern_port(OpenBoundaryPort(OpenPortKind.UNRESOLVED_PARAM, StmtId(99)))
    open_ab = ProductLatticeVal(poly_ab.v_exact, poly_ab.v_heur, bitset_from_ints((int(port),)))
    heur_ab = ProductLatticeVal(
        bitset_from_ints(()), bitset_from_ints((int(inst_a),)), bitset_from_ints(())
    )

    sc = ScopeId(1)
    env = immutable_map_from_pairs(
        (
            ((sc, "ab"), poly_ab),
            ((sc, "prim"), poly_prim),
            ((sc, "nums"), poly_ints),
            ((sc, "hi"), ProductLatticeVal.from_exact_atom(i9)),
            ((sc, "falsy"), poly_falsy),
            ((sc, "none_v"), ProductLatticeVal.from_exact_atom(NONE_ATOM_ID)),
            ((sc, "classes"), poly_classes),
            ((sc, "rep_a"), ProductLatticeVal.from_exact_atom(rep_a)),
            ((sc, "inst_sub"), ProductLatticeVal.from_exact_atom(inst_sub)),
            ((sc, "open_ab"), open_ab),
            ((sc, "heur_ab"), heur_ab),
            ((sc, "T_int"), ProductLatticeVal.from_exact_atom(int_cls)),
            ((sc, "T_str"), ProductLatticeVal.from_exact_atom(str_cls)),
            ((sc, "T_bool"), ProductLatticeVal.from_exact_atom(bool_cls)),
            ((sc, "T_a"), ProductLatticeVal.from_exact_atom(cls_a)),
            ((sc, "T_b"), ProductLatticeVal.from_exact_atom(cls_b)),
        )
    )
    ev = ImmutableSet.singleton(WriteEventId(1))
    obj_val = ProductLatticeVal.from_exact_atom(obj_cls)
    heap = immutable_map_from_pairs(
        (
            (FieldSlotKey(cls_a, "attr", "__bases__"), (obj_val, ev)),
            (FieldSlotKey(cls_b, "attr", "__bases__"), (obj_val, ev)),
            (
                FieldSlotKey(sub_a, "attr", "__bases__"),
                (ProductLatticeVal.from_exact_atom(cls_a), ev),
            ),
        )
    )
    counts = immutable_map_from_pairs(
        ((inst_a, AllocCount.OMEGA), (inst_b, AllocCount.OMEGA), (inst_sub, AllocCount.ONE))
    )
    live = immutable_map_from_pairs(((inst_sub, bitset_from_ints((int(sub_a),))),))
    state = replace(
        _state(), env_map=env, heap_ver_map=heap, alloc_counts=counts, live_class_map=live
    )
    enc = MultiHopFeasibilityEncoder(NativeQFUFIDLSolver(), intern)

    assert enc.is_branch_prunable(_jump("is", "ab", "none_v"), True, state)
    assert not enc.is_branch_prunable(_jump("is", "ab", "none_v"), False, state)
    assert enc.is_branch_prunable(_jump("is_not", "none_v", "ab"), False, state)
    assert enc.is_branch_prunable(_jump("is_none", "nums"), True, state)
    assert enc.is_branch_prunable(_jump("is_not_none", "none_v"), True, state)

    assert enc.is_branch_prunable(_jump("isinstance", "prim", "T_str"), True, state)
    assert enc.is_branch_prunable(_jump("isinstance", "prim", "T_int"), False, state)
    assert not enc.is_branch_prunable(_jump("type_is", "prim", "T_int"), True, state)
    assert not enc.is_branch_prunable(_jump("type_is", "prim", "T_int"), False, state)
    assert enc.is_branch_prunable(_jump("type_is", "ab", "T_str"), True, state)
    assert enc.is_branch_prunable(_jump("type_is_not", "ab", "T_str"), False, state)
    assert enc.is_branch_prunable(_jump("isinstance", "ab", "T_str"), True, state)
    assert not enc.is_branch_prunable(_jump("isinstance", "ab", "T_a"), True, state)
    assert enc.is_branch_prunable(_jump("isinstance", "inst_sub", "T_a"), False, state)
    assert enc.is_branch_prunable(_jump("isinstance", "inst_sub", "T_b"), True, state)
    assert not enc.is_branch_prunable(_jump("type_is", "rep_a", "T_a"), False, state)
    assert not enc.is_branch_prunable(_jump("isinstance", "rep_a", "T_b"), True, state)
    assert enc.is_branch_prunable(_jump("isinstance", "rep_a", "T_bool"), True, state)

    assert enc.is_branch_prunable(_jump("issubclass", "classes", "T_a"), False, state)
    assert enc.is_branch_prunable(_jump("issubclass", "classes", "T_b"), True, state)

    assert enc.is_branch_prunable(_jump("eq", "nums", "hi"), True, state)
    assert enc.is_branch_prunable(_jump("ne", "nums", "hi"), False, state)
    assert enc.is_branch_prunable(_jump("gt", "nums", "hi"), True, state)
    assert enc.is_branch_prunable(_jump("lt", "nums", "hi"), False, state)
    assert enc.is_branch_prunable(_jump("truth", "falsy"), True, state)
    assert not enc.is_branch_prunable(_jump("truth", "falsy"), False, state)

    assert not enc.is_branch_prunable(_jump("is", "open_ab", "none_v"), True, state)
    assert not enc.is_branch_prunable(_jump("isinstance", "open_ab", "T_str"), True, state)
    assert not enc.is_branch_prunable(_jump("is", "heur_ab", "none_v"), True, state)
    assert not enc.is_branch_prunable(_jump("isinstance", "heur_ab", "T_str"), True, state)


def test_chain_feasibility_joint_constraints_and_solver_routing_fuse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    intern = SessionInternTable()
    cls_a = intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "pkg.Alpha"))
    r_a = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "ra", StmtId(1), class_qualname="pkg.Alpha")
    )
    r_b = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "rb", StmtId(2), class_qualname="pkg.Beta")
    )
    i1 = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "1", const_val=1))
    sig_self = ParamSigSpec((), ("self",), None, (), None, ())
    sig_kw = ParamSigSpec((), ("self",), None, ("req_kw",), None, ())
    load_self_m = IRLoadAttr(StmtId(10), SPAN, "m_fn", "self", "leaf")
    call_leaf = IRCallStmt(StmtId(11), SPAN, "res", "m_fn", (), ())
    mid_scope = IRScopeUnit(
        ScopeId(10),
        None,
        ScopeKind.FUNCTION,
        "pkg.Base.mid",
        "pkg",
        "f.py",
        sig_self,
        (load_self_m, call_leaf),
        frozenset({"self", "m_fn", "res"}),
        frozenset(),
        (),
        (),
    )
    leaf_b = replace(mid_scope, scope_id=ScopeId(11), qualname="pkg.Beta.leaf", stmts=())
    leaf_a = replace(mid_scope, scope_id=ScopeId(12), qualname="pkg.Alpha.leaf", stmts=())
    leaf_kw = replace(mid_scope, scope_id=ScopeId(13), qualname="pkg.Alpha.kw", param_sig=sig_kw)

    slot = FieldSlotKey(r_a, "attr", "ver")
    env = immutable_map_from_pairs(
        (((ScopeId(1), "flag"), ProductLatticeVal.from_exact_atom(TRUE_ATOM_ID)),)
    )
    heap = immutable_map_from_pairs(
        ((slot, (ProductLatticeVal.from_exact_atom(i1), ImmutableSet.singleton(WriteEventId(2)))),)
    )
    counts = immutable_map_from_pairs(((r_a, AllocCount.ONE), (r_b, AllocCount.ONE)))
    live = immutable_map_from_pairs(((r_a, bitset_from_ints((int(cls_a),))),))
    state = replace(
        _state(), env_map=env, heap_ver_map=heap, alloc_counts=counts, live_class_map=live
    )
    enc = MultiHopFeasibilityEncoder(NativeQFUFIDLSolver(), intern)

    hop0 = CallChainHop(ScopeId(1), _call(), mid_scope, r_a)
    bad_kw = CallChainHop(ScopeId(10), call_leaf, leaf_kw, r_a)
    assert not enc.is_chain_feasible((hop0, bad_kw), state)
    hop1_mismatch = CallChainHop(ScopeId(10), call_leaf, leaf_b, r_b)
    hop1_match = CallChainHop(ScopeId(10), call_leaf, leaf_a, r_a)
    assert not enc.is_chain_feasible((hop0, hop1_mismatch), state)
    assert enc.is_chain_feasible((hop0, hop1_match), state)
    bad_jmp = IRJumpCond(StmtId(5), SPAN, "flag", "truth", ("flag",), BlockId(1), BlockId(2))
    bad_guard = CallChainHop(ScopeId(1), _call(), leaf_a, r_a, ((bad_jmp, False),))
    assert not enc.is_chain_feasible((bad_guard,), state)
    stale_hop = CallChainHop(
        ScopeId(1), _call(), leaf_a, r_a, read_version=(slot, WriteEventId(1), 99)
    )
    assert not enc.is_chain_feasible((stale_hop,), state)
    omega_state = replace(state, alloc_counts=counts.put(r_a, AllocCount.OMEGA))
    assert enc.is_chain_feasible((stale_hop,), omega_state)

    z3_calls: list[int] = []
    native_calls: list[int] = []

    def fake_z3(self: Z3QFUFIDLSolver, f: QFUFIDLFormula, timeout_ms: int = 50) -> SolveStatus:
        z3_calls.append(timeout_ms)
        return SolveStatus.UNKNOWN

    orig_native = NativeQFUFIDLSolver.solve

    def spy_native(
        self: NativeQFUFIDLSolver, f: QFUFIDLFormula, timeout_ms: int = 50
    ) -> SolveStatus:
        native_calls.append(timeout_ms)
        return orig_native(self, f, timeout_ms)

    monkeypatch.setattr(Z3QFUFIDLSolver, "solve", fake_z3)
    monkeypatch.setattr(NativeQFUFIDLSolver, "solve", spy_native)
    z3_enc = MultiHopFeasibilityEncoder(Z3QFUFIDLSolver(), intern)
    simple = QFUFIDLFormula((DiffConstraint("u", "u", -1),), ())
    assert z3_enc._solve(simple, 80) is SolveStatus.UNSAT
    assert len(native_calls) == 1 and not z3_calls
    c_arm = (((), (EqLiteral("x", "a", True),)), ((), (EqLiteral("x", "b", True),)))
    compound = QFUFIDLFormula((), (), (DisjunctiveClause(c_arm), DisjunctiveClause(c_arm)))
    assert z3_enc._solve(compound, 120) is SolveStatus.UNKNOWN
    assert z3_calls == [30]
    z3_enc._elapsed_smt_ns = 5_000_000_001
    assert z3_enc._solve(compound, 120) is SolveStatus.SAT
    assert z3_calls == [30] and len(native_calls) == 2
