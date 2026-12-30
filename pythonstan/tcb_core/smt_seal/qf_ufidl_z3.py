"""Optional Z3 backend with the same ground formula semantics as the native solver."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from importlib.util import find_spec
from types import MappingProxyType

from pythonstan.tcb_core.protocols import (
    DiffConstraint,
    DisjunctiveClause,
    EqLiteral,
    QFUFIDLFormula,
    QFUFIDLSolverBackend,
    SolveStatus,
    UFApplication,
)
from pythonstan.tcb_core.smt_seal.qf_ufidl_native import NativeQFUFIDLSolver


def _connective(operator: str, expressions: list[str], empty: str) -> str:
    if not expressions:
        return empty
    if len(expressions) == 1:
        return expressions[0]
    return f"({operator} {' '.join(expressions)})"


class _SMTLIB:
    def __init__(self) -> None:
        self._terms: dict[str, str] = {}
        self._functions: dict[tuple[str, int], str] = {}

    def term(self, name: str) -> str:
        return self._terms.setdefault(name, f"v{len(self._terms)}")

    def function(self, name: str, arity: int) -> str:
        return self._functions.setdefault((name, arity), f"f{len(self._functions)}")

    def declarations(self) -> list[str]:
        terms = [f"(declare-const {term} Int)" for term in self._terms.values()]
        functions = [
            f"(declare-fun {identifier} ({' '.join(['Int'] * arity)}) Int)"
            for (_, arity), identifier in self._functions.items()
        ]
        return [*terms, *functions]

    def conditions(
        self, diffs: tuple[DiffConstraint, ...], equalities: tuple[EqLiteral, ...]
    ) -> str:
        facts = []
        for diff in diffs:
            left, right = self.term(diff.u_var), self.term(diff.v_var)
            limit = str(diff.max_diff) if diff.max_diff >= 0 else f"(- {-diff.max_diff})"
            facts.append(f"(<= (- {left} {right}) {limit})")
        for literal in equalities:
            equality = f"(= {self.term(literal.lhs_term)} {self.term(literal.rhs_term)})"
            facts.append(equality if literal.is_equal else f"(not {equality})")
            for app in literal.uf_apps:
                function = self.function(app.func_name, len(app.arg_terms))
                arguments = " ".join(map(self.term, app.arg_terms))
                term = f"({function} {arguments})" if arguments else function
                facts.append(f"(= {self.term(app.result_term)} {term})")
        return _connective("and", facts, "true")

    def serialize(self, formula: QFUFIDLFormula) -> str:
        top = self.conditions(formula.diff_constraints, formula.eq_literals)
        clauses = [
            _connective("or", [self.conditions(diff, eq) for diff, eq in clause.branches], "false")
            for clause in formula.disjunctions
        ]
        assertion = _connective("and", [top, *clauses], "true")
        return "\n".join([*self.declarations(), f"(assert {assertion})"])


class Z3QFUFIDLSolver(QFUFIDLSolverBackend):
    """Use an isolated Z3 context when the optional plugin can be imported."""

    def solve(self, formula: QFUFIDLFormula, timeout_ms: int = 50) -> SolveStatus:
        """Check the formula with the caller's resource budget."""
        if timeout_ms <= 0:
            return SolveStatus.UNKNOWN
        if not is_z3_available():
            return NativeQFUFIDLSolver().solve(formula, timeout_ms)
        try:
            import z3
        except ImportError:
            global _SHARED_CTYPES_Z3
            try:
                if _SHARED_CTYPES_Z3 is None:
                    _SHARED_CTYPES_Z3 = _CtypesLibZ3Session()
                return _SHARED_CTYPES_Z3.check_smtlib(_SMTLIB().serialize(formula), timeout_ms)
            except OSError:
                return NativeQFUFIDLSolver().solve(formula, timeout_ms)

        ctx = z3.Context()
        try:
            solver = z3.SolverFor("QF_UFIDL", ctx=ctx)
            solver.set("timeout", timeout_ms)
            solver.from_string(_SMTLIB().serialize(formula))
            result = solver.check()
        except (ValueError, z3.Z3Exception):
            # Python caps decimal formatting of integers before Z3 sees them.
            return SolveStatus.UNKNOWN
        if result == z3.unsat:
            return SolveStatus.UNSAT
        if result == z3.sat:
            return SolveStatus.SAT
        return SolveStatus.UNKNOWN


_LIBZ3_PATH = "/usr/lib/x86_64-linux-gnu/libz3.so.4"


class _CtypesLibZ3Session:
    """Persistent push/pop Z3 QF_UFIDL solver backed by native libz3.so.4."""

    def __init__(self) -> None:
        import ctypes
        lib = ctypes.CDLL(_LIBZ3_PATH)
        lib.Z3_mk_config.restype = ctypes.c_void_p
        lib.Z3_del_config.argtypes = [ctypes.c_void_p]
        lib.Z3_mk_context.argtypes = [ctypes.c_void_p]
        lib.Z3_mk_context.restype = ctypes.c_void_p
        lib.Z3_update_param_value.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
        lib.Z3_mk_string_symbol.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.Z3_mk_string_symbol.restype = ctypes.c_void_p
        lib.Z3_mk_solver_for_logic.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.Z3_mk_solver_for_logic.restype = ctypes.c_void_p
        lib.Z3_solver_inc_ref.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.Z3_solver_push.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.Z3_solver_pop.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        lib.Z3_solver_from_string.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p]
        lib.Z3_solver_check.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.Z3_solver_check.restype = ctypes.c_int
        self._lib = lib
        cfg_p = lib.Z3_mk_config()
        self._ctx = lib.Z3_mk_context(cfg_p)
        lib.Z3_del_config(cfg_p)
        sym = lib.Z3_mk_string_symbol(self._ctx, b"QF_UFIDL")
        self._slv = lib.Z3_mk_solver_for_logic(self._ctx, sym)
        lib.Z3_solver_inc_ref(self._ctx, self._slv)

    def check_smtlib(self, smt_str: str, timeout_ms: int) -> SolveStatus:
        lib = self._lib
        lib.Z3_update_param_value(self._ctx, b"timeout", str(timeout_ms).encode("ascii"))
        lib.Z3_solver_push(self._ctx, self._slv)
        try:
            lib.Z3_solver_from_string(self._ctx, self._slv, smt_str.encode("utf-8"))
            rc = lib.Z3_solver_check(self._ctx, self._slv)
        finally:
            lib.Z3_solver_pop(self._ctx, self._slv, 1)
        if rc == -1:
            return SolveStatus.UNSAT
        if rc == 1:
            return SolveStatus.SAT
        return SolveStatus.UNKNOWN


_SHARED_CTYPES_Z3: _CtypesLibZ3Session | None = None


def is_z3_available() -> bool:
    """Return whether python-z3 or native libz3.so.4 can be loaded."""
    from pathlib import Path
    return find_spec("z3") is not None or Path(_LIBZ3_PATH).is_file()


_AnswerKey = tuple[int, QFUFIDLFormula]


def _plain_difference(diff: DiffConstraint) -> bool:
    return (
        type(diff) is DiffConstraint
        and type(diff.u_var) is str
        and type(diff.v_var) is str
        and type(diff.max_diff) is int
    )


def _plain_application(app: UFApplication) -> bool:
    return (
        type(app) is UFApplication
        and type(app.result_term) is str
        and type(app.func_name) is str
        and type(app.arg_terms) is tuple
        and all(type(term) is str for term in app.arg_terms)
    )


def _plain_literal(literal: EqLiteral) -> bool:
    return (
        type(literal) is EqLiteral
        and type(literal.lhs_term) is str
        and type(literal.rhs_term) is str
        and type(literal.is_equal) is bool
        and type(literal.uf_apps) is tuple
        and all(map(_plain_application, literal.uf_apps))
    )


def _plain_conjunction(diffs: tuple[DiffConstraint, ...], literals: tuple[EqLiteral, ...]) -> bool:
    return (
        type(diffs) is tuple
        and type(literals) is tuple
        and all(map(_plain_difference, diffs))
        and all(map(_plain_literal, literals))
    )


def _plain_clause(clause: DisjunctiveClause) -> bool:
    return (
        type(clause) is DisjunctiveClause
        and type(clause.branches) is tuple
        and all(
            type(branch) is tuple and len(branch) == 2 and _plain_conjunction(*branch)
            for branch in clause.branches
        )
    )


def _plain_formula(formula: QFUFIDLFormula) -> bool:
    # Keys must have the built-in equality and hash of the complete formula DTO.
    return (
        type(formula) is QFUFIDLFormula
        and _plain_conjunction(formula.diff_constraints, formula.eq_literals)
        and type(formula.disjunctions) is tuple
        and all(map(_plain_clause, formula.disjunctions))
    )


class _RecordingBackend(QFUFIDLSolverBackend):
    def __init__(self, solver: QFUFIDLSolverBackend, epoch: Callable[[], int]) -> None:
        self._solver = solver
        self._epoch = epoch
        self._answers: dict[_AnswerKey, SolveStatus] = {}

    def solve(self, formula: QFUFIDLFormula, timeout_ms: int = 50) -> SolveStatus:
        epoch = self._epoch()
        key = (epoch, formula)
        record = timeout_ms > 0 and _plain_formula(formula)
        status = self._solver.solve(formula, timeout_ms)
        if record and status is not SolveStatus.UNKNOWN and self._epoch() == epoch:
            previous = self._answers.get(key, status)
            self._answers[key] = status if status is previous else SolveStatus.UNKNOWN
        return status

    def _snapshot(self) -> _ReplayBackend:
        return _ReplayBackend(MappingProxyType(self._answers.copy()), self._epoch)


class _ReplayBackend(QFUFIDLSolverBackend):
    def __init__(self, answers: Mapping[_AnswerKey, SolveStatus], epoch: Callable[[], int]) -> None:
        self._answers = answers
        self._epoch = epoch

    def solve(self, formula: QFUFIDLFormula, timeout_ms: int = 50) -> SolveStatus:
        if timeout_ms <= 0 or not _plain_formula(formula):
            return SolveStatus.UNKNOWN
        return self._answers.get((self._epoch(), formula), SolveStatus.UNKNOWN)


def create_smt_backend(
    prefer_z3: bool = False,
    *,
    receipt_epoch: Callable[[], int] | None = None,
    replay_from: QFUFIDLSolverBackend | None = None,
) -> QFUFIDLSolverBackend:
    """Select a backend, optionally recording answers for exact, solver-free replay."""
    if replay_from is not None:
        if receipt_epoch is not None or prefer_z3:
            raise ValueError("Replay uses the original backend's tamper context")
        if type(replay_from) is not _RecordingBackend:
            raise ValueError("Replay requires a recording backend from this factory")
        return replay_from._snapshot()
    solver = Z3QFUFIDLSolver() if prefer_z3 and is_z3_available() else NativeQFUFIDLSolver()
    return solver if receipt_epoch is None else _RecordingBackend(solver, receipt_epoch)
