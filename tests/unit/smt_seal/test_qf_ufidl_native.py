"""Tests for native QF_UFIDL feasibility and conservative timeout behavior."""

from __future__ import annotations

import pytest

from pythonstan.tcb_core.protocols import (
    DiffConstraint as Diff,
    DisjunctiveClause,
    EqLiteral,
    QFUFIDLFormula,
    SolveStatus,
    UFApplication,
)
from pythonstan.tcb_core.smt_seal import qf_ufidl_native as native
from pythonstan.tcb_core.smt_seal.qf_ufidl_native import (
    NativeQFUFIDLSolver,
    bellman_ford_has_negative_cycle,
    congruence_closure_consistent,
)

pytestmark = pytest.mark.tier0


def test_difference_negative_cycles_and_requeued_vertices() -> None:
    assert not bellman_ford_has_negative_cycle(0, ())
    assert not bellman_ford_has_negative_cycle(3, ((2, 0, -3), (0, 1, -2), (2, 1, 10)))
    assert bellman_ford_has_negative_cycle(1, ((0, 0, -1),))
    assert bellman_ford_has_negative_cycle(3, ((1, 0, -1), (0, 1, 0)))


def test_congruence_closure_processes_nested_apps_to_fixed_point() -> None:
    # f(a) = r0, f(b) = r1. g(r0) and g(r1) must then agree.
    applications = ((4, 0, (2,)), (5, 0, (3,)), (2, 1, (0,)), (3, 1, (1,)))
    assert congruence_closure_consistent(6, ((0, 1),), ((0, 4),), applications)
    assert not congruence_closure_consistent(6, ((0, 1),), ((4, 5),), applications)
    assert congruence_closure_consistent(6, (), ((4, 5),), applications)
    assert congruence_closure_consistent(6, ((0, 1), (2, 3), (4, 0), (2, 4)), (), ())
    assert congruence_closure_consistent(6, ((0, 1), (2, 0)), (), ())


def test_write_order_infeasible_for_every_disjunct() -> None:
    formula = QFUFIDLFormula(
        (Diff("w1", "w2", -1), Diff("w2", "read", -1)),
        (),
        (
            DisjunctiveClause(
                (
                    ((Diff("w2", "w1", -1),), ()),
                    ((Diff("read", "w2", -1),), ()),
                )
            ),
        ),
    )
    assert NativeQFUFIDLSolver().solve(formula) is SolveStatus.UNSAT
    assert (
        NativeQFUFIDLSolver().solve(QFUFIDLFormula(formula.diff_constraints, ())) is SolveStatus.SAT
    )


def test_uninterpreted_type_conflict() -> None:
    types = (UFApplication("type_x", "typeof", ("x",)), UFApplication("type_y", "typeof", ("y",)))
    facts = (EqLiteral("type_x", "ClsA", True, types), EqLiteral("x", "y", True))
    assert NativeQFUFIDLSolver().solve(QFUFIDLFormula((), facts)) is SolveStatus.SAT
    formula = QFUFIDLFormula((), (*facts, EqLiteral("type_y", "ClsA", False)))
    assert NativeQFUFIDLSolver().solve(formula) is SolveStatus.UNSAT


def test_shared_integer_symbols_enforce_func_congruence() -> None:
    applications = (
        UFApplication("rx", "f", ("x",)),
        UFApplication("ry", "f", ("y",)),
    )
    facts = (EqLiteral("rx", "ry", False, applications),)
    equal_arguments = (Diff("x", "y", 0), Diff("y", "x", 0))
    unequal_arguments = (Diff("x", "y", -1),)
    assert NativeQFUFIDLSolver().solve(QFUFIDLFormula(equal_arguments, facts)) is SolveStatus.UNSAT
    assert NativeQFUFIDLSolver().solve(QFUFIDLFormula(unequal_arguments, facts)) is SolveStatus.SAT


def test_mixed_equality_can_create_a_difference_cycle() -> None:
    formula = QFUFIDLFormula((Diff("x", "y", -1),), (EqLiteral("x", "y", True),))
    assert NativeQFUFIDLSolver().solve(formula) is SolveStatus.UNSAT
    apps = (
        UFApplication("rx", "f", ("x",)),
        UFApplication("rx", "f", ("y",)),
        UFApplication("ry", "f", ("x",)),
    )
    same_argument = QFUFIDLFormula((Diff("rx", "ry", -1),), (EqLiteral("x", "y", True, apps),))
    assert NativeQFUFIDLSolver().solve(same_argument) is SolveStatus.UNSAT


def test_sat_search_can_skip_an_infeasible_first_choice() -> None:
    choice = DisjunctiveClause((((), (EqLiteral("x", "x", False),)), ((), ())))
    formula = QFUFIDLFormula((), (), (choice,))
    assert NativeQFUFIDLSolver().solve(formula) is SolveStatus.SAT
    assert (
        NativeQFUFIDLSolver().solve(QFUFIDLFormula((), (), (DisjunctiveClause(()),)))
        is SolveStatus.UNSAT
    )


def test_budget_expiration_returns_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    empty = QFUFIDLFormula((), ())
    assert NativeQFUFIDLSolver().solve(empty, timeout_ms=0) is SolveStatus.UNKNOWN
    times = iter((0, 1_000_001))
    monkeypatch.setattr(native.time, "perf_counter_ns", lambda: next(times))
    assert NativeQFUFIDLSolver().solve(empty, timeout_ms=1) is SolveStatus.UNKNOWN
