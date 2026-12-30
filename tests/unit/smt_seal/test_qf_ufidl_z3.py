"""Tests for optional Z3 with faithful native fallback."""

from __future__ import annotations

import builtins
import sys
from importlib.machinery import ModuleSpec
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from pythonstan.tcb_core.protocols import (
    DiffConstraint,
    DisjunctiveClause,
    EqLiteral,
    QFUFIDLFormula,
    SolveStatus,
    UFApplication,
)
from pythonstan.tcb_core.smt_seal import qf_ufidl_z3 as adapter
from pythonstan.tcb_core.smt_seal.qf_ufidl_native import NativeQFUFIDLSolver
from pythonstan.tcb_core.smt_seal.qf_ufidl_z3 import Z3QFUFIDLSolver, create_smt_backend

if TYPE_CHECKING:
    from types import ModuleType

pytestmark = pytest.mark.tier0


def test_no_plugin_falls_back_without_import(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(adapter, "find_spec", lambda name: None)
    monkeypatch.setattr(adapter, "_LIBZ3_PATH", "/nonexistent/libz3.so.4")
    empty = QFUFIDLFormula((), ())
    assert isinstance(create_smt_backend(), NativeQFUFIDLSolver)
    assert isinstance(create_smt_backend(prefer_z3=True), NativeQFUFIDLSolver)
    assert Z3QFUFIDLSolver().solve(empty) is SolveStatus.SAT
    assert Z3QFUFIDLSolver().solve(empty, timeout_ms=0) is SolveStatus.UNKNOWN


def test_broken_optional_import_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def simulated(name: str, *args: object, **kwargs: object) -> ModuleType:
        if name == "z3":
            raise ImportError("optional native library is unavailable")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(adapter, "is_z3_available", lambda: True)
    monkeypatch.setattr(builtins, "__import__", simulated)
    impossible = QFUFIDLFormula((DiffConstraint("x", "x", -1),), ())
    assert create_smt_backend(prefer_z3=True).solve(impossible) is SolveStatus.UNSAT


@pytest.mark.skipif(not adapter.is_z3_available(), reason="Z3 plugin is optional")
def test_plugin_matches_native_across_disjunctions_and_untrusted_names() -> None:
    bridge = create_smt_backend(prefer_z3=True)
    assert isinstance(bridge, Z3QFUFIDLSolver)
    weird = "x)(assert false)"
    functions = (
        UFApplication("R", "call)", (weird,)),
        UFApplication("S", "call)", ("y",)),
        UFApplication("T", "zero", ()),
    )
    distinct_results = (EqLiteral("R", "S", False, functions),)
    for options in (
        ((DiffConstraint("y", weird, 0),), ()),
        ((DiffConstraint("y", weird, 4),), ()),
    ):
        formula = QFUFIDLFormula(
            (DiffConstraint(weird, "y", 0),),
            distinct_results,
            (DisjunctiveClause((options,)),),
        )
        assert bridge.solve(formula) is NativeQFUFIDLSolver().solve(formula)
    assert bridge.solve(QFUFIDLFormula((), ())) is SolveStatus.SAT
    assert bridge.solve(QFUFIDLFormula((), (), (DisjunctiveClause(()),))) is SolveStatus.UNSAT


@pytest.mark.skipif(not adapter.is_z3_available(), reason="Z3 plugin is optional")
def test_unknown_results_and_backend_errors_are_conservative(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import z3

    solver = Z3QFUFIDLSolver()
    formula = QFUFIDLFormula((), ())

    class Unknown:
        def set(self, _name: str, _timeout: int) -> None:
            return None

        def from_string(self, _formula: str) -> None:
            return None

        def check(self) -> object:
            return z3.unknown

    monkeypatch.setattr(z3, "SolverFor", lambda _name, **_kw: Unknown())
    assert solver.solve(formula) is SolveStatus.UNKNOWN

    def unavailable(_name: str, **_kw: object) -> None:
        raise z3.Z3Exception("fake backend error")

    monkeypatch.setattr(z3, "SolverFor", unavailable)
    assert solver.solve(formula) is SolveStatus.UNKNOWN


def test_adapter_can_exercise_translation_with_a_replayed_optional_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class BackendError(Exception):
        pass

    class FakeSolver:
        def __init__(self, result: str) -> None:
            self.result = result

        def set(self, key: str, value: int) -> None:
            assert (key, value) == ("timeout", 50)

        def from_string(self, formula: str) -> None:
            assert "unsafe user term" not in formula
            assert "(declare-const v0 Int)" in formula
            assert "(declare-fun f1 () Int)" in formula
            assert "(- 1)" in formula
            assert "(or " in formula and "false" in formula

        def check(self) -> str:
            return self.result

    outcomes = iter(("sat", "unsat", "unknown"))

    def solve(_logic: str, **_kwargs: object) -> FakeSolver:
        result = next(outcomes, None)
        if result is None:
            raise BackendError
        return FakeSolver(result)

    replay = SimpleNamespace(
        Context=lambda: None,
        SolverFor=solve,
        Z3Exception=BackendError,
        sat="sat",
        unsat="unsat",
    )
    monkeypatch.setitem(sys.modules, "z3", replay)
    monkeypatch.setattr(adapter, "find_spec", lambda name: ModuleSpec(name, loader=None))
    q = EqLiteral(
        "x",
        "y",
        False,
        (UFApplication("x", "f", ("unsafe user term",)), UFApplication("y", "const", ())),
    )
    chooser = DisjunctiveClause((((), ()), ((), (EqLiteral("x", "x", True),))))
    formula = QFUFIDLFormula(
        (DiffConstraint("x", "y", -1), DiffConstraint("y", "z", 0)),
        (q, EqLiteral("y", "v", True)),
        (chooser, DisjunctiveClause(())),
    )
    bridge = create_smt_backend(True)
    assert [bridge.solve(formula) for _ in range(4)] == [
        SolveStatus.SAT,
        SolveStatus.UNSAT,
        SolveStatus.UNKNOWN,
        SolveStatus.UNKNOWN,
    ]
