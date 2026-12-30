"""Check branch predicates and trusted call-chain witness adaptation."""

import subprocess
import sys
from dataclasses import replace
from itertools import pairwise
from pathlib import Path
from runpy import run_path
from unittest.mock import Mock

import pytest

from pythonstan.clients_and_eval.config import AblationPreset, build_preset_config
from pythonstan.graph.cfg_model import BlockId, EdgeGuardSpec, ScopeId, SourceSpan, StmtId
from pythonstan.tcb_core.ir_nodes import IRCallStmt, IRJumpCond, IRLoadSubscr, IRStoreSubscr
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    AtomKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.local_refine.interproc_slice_runner import ResolvedSliceCall
from pythonstan.tcb_core.local_refine.local_state import FieldSlotKey, LocalExecState, WriteEventId
from pythonstan.tcb_core.local_refine.transfer_engine import (
    DictReadArgumentOrigin,
    DictStoreCommit,
    ObservedHeapRead,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, SessionOutput
from pythonstan.tcb_core.protocols import (
    DiffConstraint,
    DisjunctiveClause,
    EqLiteral,
    QFUFIDLFormula,
    SolveStatus,
    UFApplication,
)
from pythonstan.tcb_core.smt_seal import multi_hop_encoder, qf_ufidl_native as native, qf_ufidl_z3
from pythonstan.tcb_core.smt_seal.multi_hop_encoder import (
    DeferredBranchState,
    MultiHopFeasibilityEncoder,
    encode_heap_version_causality,
    encode_pep570_binding,
)
from pythonstan.tcb_core.smt_seal.qf_ufidl_native import NativeQFUFIDLSolver
from pythonstan.tcb_core.smt_seal.qf_ufidl_z3 import (
    Z3QFUFIDLSolver,
    create_smt_backend,
    is_z3_available,
)
from pythonstan.tcb_core.telemetry import InMemoryTelemetryRecorder
from pythonstan.utils.immutable_map import ImmutableMap, immutable_map_from_pairs

pytestmark = pytest.mark.tier0


@pytest.mark.parametrize(
    ("expression", "timeout_ms", "feasible", "solver_calls"),
    [
        ("leaf(value)", 37, True, 1),
        ("leaf(value)", 0, True, 1),
        ("leaf(*(value,))", 37, True, 1),
        ("leaf(value=value)", 37, False, 0),
    ],
)
def test_timed_chain_uses_two_real_hops_and_keeps_open_unpacking(
    tmp_path: Path, expression: str, timeout_ms: int, feasible: bool, solver_calls: int
) -> None:
    source = (
        "def leaf(value, /): return value\n"
        f"def middle(value, /): return {expression}\n"
        "def entry(): return middle(17)\n"
        "result = entry()\n"
    )
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    if feasible:
        assert run_path(str(path))["result"] == 17
    else:
        with pytest.raises(TypeError, match="positional-only"):
            run_path(str(path))
    session = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    scopes = {
        scope.qualname: scope
        for sid in session.sym_index.scope_ids_in_project()
        if (scope := session.sym_index.get_scope_unit(sid)).param_sig is not None
    }
    entry, middle, leaf = (scopes[f"fixture.{name}"] for name in ("entry", "middle", "leaf"))
    call = next(stmt for stmt in entry.stmts if isinstance(stmt, IRCallStmt))
    inner = next(stmt for stmt in middle.stmts if isinstance(stmt, IRCallStmt))
    chain = (
        ResolvedSliceCall(entry.scope_id, call, middle),
        ResolvedSliceCall(middle.scope_id, inner, leaf),
    )
    state = LocalExecState(*(ImmutableMap.empty(),) * 6)
    backend = Mock(wraps=NativeQFUFIDLSolver())
    metrics = InMemoryTelemetryRecorder()
    check = MultiHopFeasibilityEncoder(backend, session.intern).chain_checker(metrics, timeout_ms)
    assert check((), state) and not metrics.events()
    assert check(chain, state) is feasible
    assert backend.solve.call_count == solver_calls
    if solver_calls:
        formula, actual_deadline = backend.solve.call_args.args
        assert actual_deadline == timeout_ms
        assert formula.diff_constraints == (
            DiffConstraint("enter:0", "enter:1", -1),
            DiffConstraint("enter:1", "enter:2", -1),
        )
    (event,) = metrics.events()
    assert (event.stage, event.event_name) == ("Stage2_SMT", "chain_check")
    assert event.duration_ms >= 0 and dict(event.counters) == {
        "smt_chains_checked": 1,
        "chain_hops": 2,
    }


@pytest.mark.parametrize("backend_cls", [NativeQFUFIDLSolver, Z3QFUFIDLSolver])
def test_timed_chain_encodes_an_observed_root_heap_version(
    tmp_path: Path,
    backend_cls: type[NativeQFUFIDLSolver | Z3QFUFIDLSolver],
) -> None:
    if backend_cls is Z3QFUFIDLSolver and not is_z3_available():
        pytest.skip("requires optional Z3")
    path = tmp_path / "fixture.py"
    path.write_text(
        """def leaf(value, /): return value
def middle(value, /): return leaf(value)
def entry():
    data = {}
    data["key"] = 11
    data["key"] = 29
    return middle(data["key"])
result = entry()
""",
        encoding="utf-8",
    )
    assert run_path(str(path))["result"] == 29
    session = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    index = session.sym_index
    scopes = {
        unit.qualname: unit for unit in map(index.get_scope_unit, index.scope_ids_in_project())
    }
    module, entry, middle, leaf = (
        scopes[name] for name in ("fixture", "fixture.entry", "fixture.middle", "fixture.leaf")
    )
    (activation,) = (stmt.stmt_id for stmt in module.stmts if isinstance(stmt, IRCallStmt))
    (call,) = (stmt for stmt in entry.stmts if isinstance(stmt, IRCallStmt))
    (inner,) = (stmt for stmt in middle.stmts if isinstance(stmt, IRCallStmt))
    (read,) = (stmt for stmt in entry.stmts if isinstance(stmt, IRLoadSubscr))
    old, selected = (
        WriteEventId(stmt.stmt_id) for stmt in entry.stmts if isinstance(stmt, IRStoreSubscr)
    )
    value_atom = session.intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "29", const_val=29))
    value = ProductLatticeVal.from_exact_atom(value_atom)
    state = LocalExecState(*(ImmutableMap.empty(),) * 6)
    bound = replace(state, env_map=state.env_map.put((middle.scope_id, "value"), value))
    field = FieldSlotKey(AtomId(0), "const_key", repr("key"))
    origin = DictReadArgumentOrigin(
        DictStoreCommit(entry.scope_id, activation, read.stmt_id, field, selected, value),
        call.stmt_id,
        0,
        read.target,
        middle.scope_id,
        "value",
    )
    witness = ObservedHeapRead(origin, (old, selected), call, bound)
    root = ResolvedSliceCall(entry.scope_id, call, middle, heap_read=witness)
    nested = ResolvedSliceCall(middle.scope_id, inner, leaf)
    solver = backend_cls()
    backend = Mock(wraps=solver)
    metrics = InMemoryTelemetryRecorder()
    check = MultiHopFeasibilityEncoder(backend, session.intern).chain_checker(metrics, 150)

    assert check((root, nested), state)
    formula, deadline = backend.solve.call_args.args
    assert deadline == 150
    enter_order = (
        DiffConstraint("enter:0", "enter:1", -1),
        DiffConstraint("enter:1", "enter:2", -1),
    )
    assert formula.diff_constraints == (
        *enter_order,
        DiffConstraint("enter:0", f"w{old}", -1),
        DiffConstraint(f"w{old}", f"w{selected}", -1),
        DiffConstraint(f"r{read.stmt_id}", "enter:1", -1),
        DiffConstraint(f"w{selected}", f"r{read.stmt_id}", -1),
    )
    assert formula.disjunctions == (
        DisjunctiveClause(
            (
                ((DiffConstraint(f"w{old}", f"w{selected}", -1),), ()),
                ((DiffConstraint(f"r{read.stmt_id}", f"w{old}", -1),), ()),
            )
        ),
    )
    assert solver.solve(formula, 150) is SolveStatus.SAT
    assert solver.solve(formula, 0) is SolveStatus.UNKNOWN

    for invalid in (
        None,
        replace(witness, committed_writes=(old, selected, selected)),
        replace(witness, committed_writes=(selected, old)),
        replace(witness, call=replace(call)),
        replace(witness, origin=replace(origin, parameter="other")),
    ):
        assert check((replace(root, heap_read=invalid), nested), state)
        assert backend.solve.call_args.args == (
            QFUFIDLFormula(enter_order, formula.eq_literals),
            150,
        )
    assert check((replace(root, heap_read=None), replace(nested, heap_read=witness)), state)
    assert backend.solve.call_args.args == (QFUFIDLFormula(enter_order, formula.eq_literals), 150)
    assert len(metrics.events()) == 7


@pytest.mark.parametrize(
    ("arguments", "extras", "mapping_keys", "rejection"),
    [
        ("1, required=2, **{'required': 3}", False, ("required",), "DUPLICATE_ARGUMENT"),
        ("1, 2, other=3", False, None, "DUPLICATE_ARGUMENT"),
        ("1, 2, 3", False, None, "TOO_MANY_POSITIONAL_ARGUMENTS"),
        ("1, **{'unknown': 3}", False, ("unknown",), "UNEXPECTED_KEYWORD"),
        ("1, value=2, other=3, **{'extra': 9}", True, ("extra",), None),
    ],
)
def test_closed_keyword_binding_agrees_with_cpython(
    tmp_path: Path,
    arguments: str,
    extras: bool,
    mapping_keys: tuple[str, ...] | None,
    rejection: str | None,
) -> None:
    variadic = ", **extra" if extras else ""
    source = (
        f"def leaf(value, /, other=5, *, required=7{variadic}):\n"
        "    return value, other, required\n"
        f"result = leaf({arguments})\n"
    )
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    if rejection is None:
        assert run_path(str(path))["result"] == (1, 3, 7)
    else:
        with pytest.raises(TypeError):
            run_path(str(path))

    frontend = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, enable_global_base=False
    )
    index = frontend.sym_index
    module, leaf = sorted(
        map(index.get_scope_unit, index.scope_ids_in_project()), key=lambda unit: unit.qualname
    )
    (call,) = (stmt for stmt in module.stmts if isinstance(stmt, IRCallStmt))
    assert leaf.param_sig is not None
    keys = None if mapping_keys is None else frozenset(mapping_keys)
    assert encode_pep570_binding(call, leaf.param_sig, False, None, keys) == (
        rejection is None,
        rejection,
    )


@pytest.mark.parametrize("backend_cls", [NativeQFUFIDLSolver, Z3QFUFIDLSolver])
@pytest.mark.parametrize(
    ("order", "must_kill", "status"),
    [
        (("w2", "w1", "r3"), True, SolveStatus.SAT),
        (("w1", "w2", "r3"), True, SolveStatus.UNSAT),
        (("w1", "r3", "w2"), True, SolveStatus.SAT),
        (("w1", "w2", "r3"), False, SolveStatus.SAT),
    ],
)
def test_only_a_proven_intervening_write_kills_the_read_candidate(
    backend_cls: type[NativeQFUFIDLSolver | Z3QFUFIDLSolver],
    order: tuple[str, ...],
    must_kill: bool,
    status: SolveStatus,
) -> None:
    if backend_cls is Z3QFUFIDLSolver and not is_z3_available():
        pytest.skip("requires optional Z3")
    old, new = WriteEventId(1), WriteEventId(2)
    precedence = tuple(DiffConstraint(left, right, -1) for left, right in pairwise(order))
    formula = encode_heap_version_causality(old, 3, ((old, True), (new, must_kill)), precedence)
    assert len(formula.disjunctions) == int(must_kill)
    solver = backend_cls()
    assert solver.solve(formula, timeout_ms=150) is status
    assert solver.solve(formula, timeout_ms=0) is SolveStatus.UNKNOWN


@pytest.mark.parametrize("backend_cls", [NativeQFUFIDLSolver, Z3QFUFIDLSolver])
def test_shared_integer_receiver_identity_constrains_heap_field_terms(
    backend_cls: type[NativeQFUFIDLSolver | Z3QFUFIDLSolver],
) -> None:
    if backend_cls is Z3QFUFIDLSolver and not is_z3_available():
        pytest.skip("requires optional Z3")
    apps = (
        UFApplication("old_field", "field", ("old_receiver", "member")),
        UFApplication("new_field", "field", ("new_receiver", "member")),
        UFApplication("new_field", "field", ("alias_receiver", "member")),
    )
    field_facts = (EqLiteral("old_field", "new_field", False, apps),)
    distinct = (DiffConstraint("old_receiver", "new_receiver", -1),)
    equal = (
        DiffConstraint("old_receiver", "new_receiver", 0),
        DiffConstraint("new_receiver", "old_receiver", 0),
    )
    solver = backend_cls()
    assert solver.solve(QFUFIDLFormula(distinct, field_facts), 150) is SolveStatus.SAT
    assert solver.solve(QFUFIDLFormula(equal, field_facts), 150) is SolveStatus.UNSAT


def test_requested_z3_falls_back_when_the_optional_module_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(qf_ufidl_z3, "find_spec", lambda name: None)
    monkeypatch.setattr(qf_ufidl_z3, "_LIBZ3_PATH", "/nonexistent/libz3.so.4")
    formula = QFUFIDLFormula((DiffConstraint("value", "value", -1),), ())
    created = create_smt_backend(prefer_z3=True)
    assert isinstance(created, NativeQFUFIDLSolver)
    assert created.solve(formula) is SolveStatus.UNSAT
    assert Z3QFUFIDLSolver().solve(formula) is SolveStatus.UNSAT


@pytest.mark.parametrize(
    ("operator", "left", "right", "truth"),
    [
        ("lt", -2, 3, True),
        ("lt", 3, 3, False),
        ("le", 3, 3, True),
        ("le", 3, -2, False),
        ("lte", 3, 3, True),
        ("lte", 3, -2, False),
        ("gt", 3, -2, True),
        ("gt", 3, 3, False),
        ("ge", 3, 3, True),
        ("ge", -2, 3, False),
        ("gte", 3, 3, True),
        ("gte", -2, 3, False),
        ("unsupported", -2, 3, None),
    ],
)
def test_integer_predicate_prunes_only_the_inconsistent_arm(
    operator: str, left: int, right: int, truth: bool | None
) -> None:
    intern = SessionInternTable()
    values = []
    for name, literal in (("left", left), ("right", right)):
        atom = intern.intern_atom(
            AtomDescriptor(AtomKind.CONST_INT, repr(literal), const_val=literal)
        )
        values.append(((ScopeId(1), name), ProductLatticeVal.from_exact_atom(atom)))
    state = LocalExecState(immutable_map_from_pairs(values), *(ImmutableMap.empty(),) * 5)
    jump = IRJumpCond(
        StmtId(1),
        SourceSpan("fixture.py", 1, 0),
        "left",
        operator,
        ("left", "right"),
        BlockId(2),
        BlockId(3),
    )
    encoder = MultiHopFeasibilityEncoder(NativeQFUFIDLSolver(), intern)
    for polarity in (False, True):
        assert encoder.is_branch_prunable(jump, polarity, state, frozenset(), frozenset()) is (
            truth is not None and polarity != truth
        )


def test_native_solver_reuses_both_decision_kernels_in_the_mixed_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    close = Mock(wraps=native.congruence_closure_consistent)
    cycles = Mock(wraps=native.bellman_ford_has_negative_cycle)
    monkeypatch.setattr(native, "congruence_closure_consistent", close)
    monkeypatch.setattr(native, "bellman_ford_has_negative_cycle", cycles)

    formula = QFUFIDLFormula((DiffConstraint("x", "y", -1),), (EqLiteral("x", "y", True),))
    assert NativeQFUFIDLSolver().solve(formula) is SolveStatus.UNSAT
    assert close.call_count == 1 and cycles.call_count == 2
    deadline = close.call_args.kwargs["deadline_ns"]
    assert isinstance(deadline, int)
    assert all(call.kwargs["deadline_ns"] == deadline for call in cycles.call_args_list)


def test_registered_hooks_apply_to_the_corresponding_predicate_operands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    intern = SessionInternTable()
    classes = {
        "__len__": frozenset({"spec.Child"}),
        "__instancecheck__": frozenset({"spec.Target"}),
    }

    values = {
        "item": AtomDescriptor(AtomKind.INSTANCE, "item", class_qualname="spec.Child"),
        "target": AtomDescriptor(AtomKind.CLASS, "spec.Target"),
        "literal": AtomDescriptor(AtomKind.CONST_BOOL, "True", const_val=True),
    }
    env = immutable_map_from_pairs(
        ((ScopeId(1), name), ProductLatticeVal.from_exact_atom(intern.intern_atom(atom)))
        for name, atom in values.items()
    )
    state = LocalExecState(env, *(ImmutableMap.empty(),) * 5)
    solver = Mock(wraps=NativeQFUFIDLSolver())
    gate = Mock(wraps=multi_hop_encoder.check_predicate_safety_exemption)
    monkeypatch.setattr(multi_hop_encoder, "check_predicate_safety_exemption", gate)
    encoder = MultiHopFeasibilityEncoder(solver, intern, classes)
    for kind, operands, expected in (
        ("truth", ("item",), (frozenset(), {"__len__"})),
        ("isinstance", ("item", "target"), ({"__instancecheck__"}, frozenset())),
    ):
        guard = IRJumpCond(
            StmtId(1),
            SourceSpan("spec.py", 4, 0),
            operands[0],
            kind,
            operands,
            BlockId(2),
            BlockId(3),
        )
        assert not encoder.is_branch_prunable(guard, False, state)
        assert gate.call_args.args[2:4] == expected
    assert solver.solve.call_count == 0
    literal = IRJumpCond(
        StmtId(3),
        SourceSpan("spec.py", 6, 0),
        "literal",
        "truth",
        (),
        BlockId(4),
        BlockId(5),
    )
    assert encoder.is_branch_prunable(literal, False, state)
    assert solver.solve.call_count == 1


@pytest.mark.parametrize(
    "ticks", [(0, 100, 1_000_000), (0, 100, 200, 1_000_000)], ids=["congruence", "difference"]
)
def test_native_solver_expires_inside_a_shared_decision_kernel(
    ticks: tuple[int, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    times = iter(ticks)
    monkeypatch.setattr(native.time, "perf_counter_ns", lambda: next(times))
    formula = QFUFIDLFormula((DiffConstraint("x", "y", -1),), ())
    assert NativeQFUFIDLSolver().solve(formula, timeout_ms=1) is SolveStatus.UNKNOWN


def test_z3_keeps_an_unserializable_integer_feasible() -> None:
    limit = sys.get_int_max_str_digits()
    if not is_z3_available() or not limit:
        pytest.skip("requires Z3 and Python's bounded decimal formatter")
    formula = QFUFIDLFormula((DiffConstraint("x", "y", 10**limit),), ())
    assert NativeQFUFIDLSolver().solve(formula) is SolveStatus.SAT
    assert Z3QFUFIDLSolver().solve(formula) is SolveStatus.UNKNOWN


_HISTORY_SOURCE = """def pick(value, /):
    return value

def _choose():
    flag = 0
    if flag < 3:
        x = {first}
    else:
        x = {second}
    if {earlier}:
        if {current}:
            outcome = ("inner-true",)
        else:
            outcome = ("inner-false",)
    else:
        outcome = ("outer-false",)
    return pick(outcome[0])

observed = _choose()
"""


def _history_source(numeric: bool) -> str:
    if numeric:
        return _HISTORY_SOURCE.format(first=0, second=10, earlier="x < 3", current="x > 7")
    return _HISTORY_SOURCE.format(first=True, second=False, earlier="x", current="x")


def _branch_formulas(
    tmp_path: Path,
    source: str,
    monkeypatch: pytest.MonkeyPatch,
    prefer_z3: bool,
    timeout_ms: int = 37,
) -> tuple[SessionOutput, list[tuple[QFUFIDLFormula, int, SolveStatus]]]:
    (tmp_path / "fixture.py").write_text(source, encoding="utf-8")
    backend = Z3QFUFIDLSolver if prefer_z3 else NativeQFUFIDLSolver
    original = backend.solve
    solved = []

    def observe(self, formula, timeout_ms=50):
        result = original(self, formula, timeout_ms)
        solved.append((formula, timeout_ms, result))
        return result

    monkeypatch.setattr(backend, "solve", observe)
    config = build_preset_config(AblationPreset.TARGET_1B_DETERMINISTIC_FULL)
    session = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_backfill=False,
        prefer_z3=prefer_z3,
        smt_branch_timeout_ms=timeout_ms,
        pointer_opts=config.pointer,
        ai_opts=replace(config.ai, enable_branch_refinement=False),
    )
    return session, solved


def _has_binding_fact(formula: QFUFIDLFormula) -> bool:
    return any(":binding:" in eq.lhs_term for eq in formula.eq_literals) or any(
        ":binding:" in (diff.u_var + diff.v_var) for diff in formula.diff_constraints
    )


@pytest.mark.parametrize("prefer_z3", [False, True], ids=["native", "z3"])
@pytest.mark.parametrize("timeout_ms", [37, 0], ids=["timed", "unknown"])
@pytest.mark.parametrize("numeric", [False, True], ids=["boolean", "integer"])
def test_production_solver_consumes_real_historical_edges(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    prefer_z3: bool,
    timeout_ms: int,
    numeric: bool,
) -> None:
    if prefer_z3 and not is_z3_available():
        pytest.skip("Z3 is optional")
    session, solved = _branch_formulas(
        tmp_path, _history_source(numeric), monkeypatch, prefer_z3, timeout_ms
    )
    native_result = "inner-false" if numeric else "inner-true"
    assert run_path(str(tmp_path / "fixture.py"))["observed"] == native_result
    typed = [
        (formula, deadline, status)
        for formula, deadline, status in solved
        if _has_binding_fact(formula)
    ]
    assert typed and all(deadline == timeout_ms for _, deadline, _ in typed)
    statuses = {status for _, _, status in typed}
    checks = [
        dict(event.counters)["smt_branches_pruned"]
        for event in session.telemetry_events
        if event.event_name == "branch_check"
    ]
    if timeout_ms:
        assert statuses == {SolveStatus.SAT, SolveStatus.UNSAT}
        assert sum(checks) >= 1
    else:
        assert statuses == {SolveStatus.UNKNOWN}
        assert sum(checks) == 0
    if numeric:
        assert any(
            {diff.max_diff for diff in formula.diff_constraints} == {2, -8}
            for formula, _, _ in typed
        )
    else:
        assert any(
            {fact.rhs_term for fact in formula.eq_literals if ":binding:" in fact.lhs_term}
            == {"True", "False"}
            for formula, _, _ in typed
        )


_REBOUND = (
    _history_source(False)
    .replace("        x = True", "        x = True\n        other = False")
    .replace("        x = False", "        x = False\n        other = True")
    .replace("    if x:\n        if x:", "    if x:\n        x = other\n        if x:")
)
_JOIN = _history_source(False).replace(
    "    if x:\n        if x:",
    '    if x:\n        prefix = "true"\n    else:\n        prefix = "false"\n'
    "    if x:\n        if prefix:",
)
_EXCEPTION = _history_source(False).replace(
    "    if x:\n        if x:",
    "    if x:\n        try:\n            ignored = 1 // 0\n        except ZeroDivisionError:\n"
    "            x = False\n        if x:",
)
_FRAME = """def pick(value, /):
    return value

def inner(x):
    if x:
        return "inner-true"
    return "inner-false"

def _choose():
    x = True
    if x:
        return pick((inner(False),)[0])
    return "outer-false"

observed = _choose()
"""
_EFFECTFUL = """class Choice:
    def __lt__(self, bound):
        return True

    def __gt__(self, bound):
        return True

def pick(value, /):
    return value

def _choose():
    x = Choice()
    if x < 3:
        if x > 7:
            outcome = ("inner-true",)
        else:
            outcome = ("inner-false",)
    else:
        outcome = ("outer-false",)
    return pick(outcome[0])

observed = _choose()
"""
_FINALIZER = """events = []

class Previous:
    def __del__(self):
        events.append("previous value released")

def pick(value, /):
    return value

def _choose():
    y = Previous()
    x = True
    if x:
        y = x is None
        if x:
            outcome = ("inner-true",)
        else:
            outcome = ("inner-false",)
    else:
        outcome = ("outer-false",)
    return pick(outcome[0])

observed = _choose()
assert events == ["previous value released"]
"""
_OPAQUE_PRELUDE = """import sys
seen = []

class Toggle:
    def __bool__(self):
        seen.append("actual bool callback")
        return False

def edit():
    caller = sys._getframe(1)
    branch = caller.f_code.co_firstlineno + 3
    def trace(frame, event, arg):
        if frame is caller and event == "line" and frame.f_lineno == branch:
            frame.f_locals["x"] = Toggle()
            frame.f_trace = None
            sys.settrace(None)
        return trace
    caller.f_trace = trace
    sys.settrace(trace)

def pick(value, /):
    return value

def _choose(fn):
    x = True
    fn()
    if x:
        outcome = ("inner-true",)
    else:
        outcome = ("inner-false",)
    return pick(outcome[0])

observed = _choose(edit)
assert seen == ["actual bool callback"]
"""


@pytest.mark.parametrize("prefer_z3", [False, True], ids=["native", "z3"])
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (_REBOUND, "inner-false"),
        (_JOIN, "inner-true"),
        (_EXCEPTION, "inner-false"),
        (_FRAME, "inner-false"),
        (_EFFECTFUL, "inner-true"),
        (_FINALIZER, "inner-true"),
        (_OPAQUE_PRELUDE, "inner-false"),
    ],
    ids=[
        "same-support-rebind",
        "join",
        "exception",
        "different-frame",
        "effectful-comparison",
        "native-identity-replacing-object",
        "opaque-prelude",
    ],
)
def test_unauthenticated_history_cannot_prune_native_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    source: str,
    expected: str,
    prefer_z3: bool,
) -> None:
    if prefer_z3 and not is_z3_available():
        pytest.skip("Z3 is optional")
    session, solved = _branch_formulas(tmp_path, source, monkeypatch, prefer_z3)
    if source == _OPAQUE_PRELUDE:
        result = subprocess.run(
            [sys.executable, "-c", "import fixture; print(fixture.observed)"],
            cwd=tmp_path,
            check=True,
            text=True,
            capture_output=True,
        )
        assert result.stdout.strip() == expected
        assert (
            sum(
                dict(event.counters)["smt_branches_pruned"]
                for event in session.telemetry_events
                if event.event_name == "branch_check"
            )
            == 0
        )
    else:
        assert run_path(str(tmp_path / "fixture.py"))["observed"] == expected
    if source == _FRAME:
        assert any(event.event_name == "chain_check" for event in session.telemetry_events)
    (result_site,) = (
        stmt.stmt_id
        for sid in session.sym_index.scope_ids_in_project()
        for stmt in session.sym_index.get_scope_unit(sid).stmts
        if isinstance(stmt, IRCallStmt) and stmt.func_var == "_choose"
    )
    value = session.refined_queries.get(result_site)
    assert value is not None
    assert expected in {session.intern.get_atom(AtomId(atom)).const_val for atom in value.v_exact}
    assert all(
        status is not SolveStatus.UNSAT or not _has_binding_fact(formula)
        for formula, _, status in solved
    )


def test_backend_receipts_are_exact_read_only_and_epoch_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tick = Mock(return_value=3)
    solve = Mock(wraps=NativeQFUFIDLSolver().solve)
    monkeypatch.setattr(NativeQFUFIDLSolver, "solve", solve)
    recorded = create_smt_backend(receipt_epoch=tick)
    positive = QFUFIDLFormula((), (EqLiteral("item", "item", True),))
    impossible = QFUFIDLFormula(
        (),
        (),
        (DisjunctiveClause((((DiffConstraint("x", "x", -1),), ()),)),),
    )
    assert recorded.solve(positive, 100) is SolveStatus.SAT
    assert recorded.solve(impossible, 100) is SolveStatus.UNSAT
    assert recorded.solve(QFUFIDLFormula((), ()), 0) is SolveStatus.UNKNOWN
    replay = create_smt_backend(replay_from=recorded)
    assert replay.solve(replace(positive)) is SolveStatus.SAT
    assert replay.solve(replace(impossible)) is SolveStatus.UNSAT
    never_solved = replace(impossible, disjunctions=())
    assert replay.solve(never_solved) is SolveStatus.UNKNOWN
    assert replay.solve(impossible, 0) is SolveStatus.UNKNOWN
    tick.return_value = 4
    assert replay.solve(impossible) is SolveStatus.UNKNOWN
    assert solve.call_count == 3

    assert recorded.solve(impossible, 100) is SolveStatus.UNSAT
    assert replay.solve(impossible) is SolveStatus.UNKNOWN
    assert create_smt_backend(replay_from=recorded).solve(impossible) is SolveStatus.UNSAT
    assert solve.call_count == 4
    with pytest.raises(ValueError, match="recording backend"):
        create_smt_backend(replay_from=NativeQFUFIDLSolver())
    with pytest.raises(ValueError, match="original backend"):
        create_smt_backend(receipt_epoch=tick, replay_from=recorded)


def test_backend_replay_rejects_counterfeit_formula_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    solve = Mock(wraps=NativeQFUFIDLSolver().solve)
    monkeypatch.setattr(NativeQFUFIDLSolver, "solve", solve)
    recorded = create_smt_backend(receipt_epoch=lambda: 3)
    impossible = QFUFIDLFormula((DiffConstraint("key", "key", -1),), ())
    assert recorded.solve(impossible, 100) is SolveStatus.UNSAT
    replay = create_smt_backend(replay_from=recorded)

    class ComparableTerm(str):
        def __eq__(self, other: object) -> bool:
            return other == "key"

        def __hash__(self) -> int:
            return hash("key")

    altered = QFUFIDLFormula((DiffConstraint(ComparableTerm("unknown"), "key", -1),), ())
    assert altered == impossible and hash(altered) == hash(impossible)
    assert replay.solve(altered) is SolveStatus.UNKNOWN
    assert replay.solve(impossible) is SolveStatus.UNSAT
    assert solve.call_count == 1


def test_answers_do_not_cross_a_tamper_change_during_original_solve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    solve = Mock(wraps=NativeQFUFIDLSolver().solve)
    monkeypatch.setattr(NativeQFUFIDLSolver, "solve", solve)
    tick = Mock(side_effect=(3, 4, 3, 4))
    recorded = create_smt_backend(receipt_epoch=tick)
    impossible = QFUFIDLFormula((DiffConstraint("key", "key", -1),), ())
    assert recorded.solve(impossible, 100) is SolveStatus.UNSAT
    replay = create_smt_backend(replay_from=recorded)
    assert replay.solve(impossible) is SolveStatus.UNKNOWN
    assert replay.solve(impossible) is SolveStatus.UNKNOWN
    assert solve.call_count == 1


def test_timed_deferred_branch_preserves_the_gate_solver_and_metric_order(tmp_path: Path) -> None:
    """A refused prefix does no state work, while admitted operands use their current value."""
    path = tmp_path / "fixture.py"
    path.write_text("def choose(flag):\n    if flag:\n        return 17\n    return 23\n")
    call = run_path(str(path))["choose"]
    assert (call(True), call(False)) == (17, 23)
    project = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols, intern = project.sym_index, project.intern
    scope = next(
        symbols.get_scope_unit(sid)
        for sid in symbols.scope_ids_in_project()
        if symbols.get_scope_unit(sid).qualname == "fixture.choose"
    )
    (jump,) = (stmt for stmt in scope.stmts if isinstance(stmt, IRJumpCond))
    backend = Mock(wraps=NativeQFUFIDLSolver())
    metrics = InMemoryTelemetryRecorder()
    encoder = MultiHopFeasibilityEncoder(backend, intern)
    pruner = encoder.branch_pruner(metrics, timeout_ms=73)
    trace: list[str] = []
    admitted, current = False, True

    def prefix(
        statement: IRJumpCond, side: bool, earlier: EdgeGuardSpec | None
    ) -> tuple[bool, EdgeGuardSpec | None]:
        assert statement is jump and not side and earlier is None
        trace.append("prefix")
        return admitted, None

    def current_state() -> LocalExecState:
        exact = intern.intern_atom(
            AtomDescriptor(AtomKind.CONST_BOOL, str(current), const_val=current)
        )
        cell = ProductLatticeVal.from_exact_atom(exact)
        env = immutable_map_from_pairs((((scope.scope_id, jump.cond_var), cell),))
        return LocalExecState(env, *(ImmutableMap.empty(),) * 5)

    def read_current() -> LocalExecState:
        assert trace[-1] == "prefix"
        trace.append("operand")
        return current_state()

    bound = pruner.bind_guard_scope(symbols.get_cfg(scope.scope_id), prefix)
    operand = DeferredBranchState(read_current)
    assert bound(jump, False, operand) is False
    assert trace == ["prefix"] and backend.solve.call_count == 0
    admitted = True
    assert bound(jump, False, operand) is True
    current = False
    assert bound(jump, False, operand) is False
    assert trace == ["prefix", "prefix", "operand", "prefix", "operand"]
    assert [call.args[1] for call in backend.solve.call_args_list] == [73, 73]
    assert [(event.stage, event.event_name, event.counters) for event in metrics.events()] == [
        ("Stage2_SMT", "branch_check", (("smt_branches_pruned", count),)) for count in (0, 1, 0)
    ]
    assert all(event.duration_ms >= 0 for event in metrics.events())
    assert bound(jump, False, current_state()) is False
    assert backend.solve.call_count == 3
    assert backend.solve.call_args_list[-1] == backend.solve.call_args_list[-2]


def test_deferred_branch_provider_failure_never_publishes_a_branch_metric(tmp_path: Path) -> None:
    """The caller keeps custody of active read tokens and can discard staged metrics."""
    path = tmp_path / "fixture.py"
    path.write_text("def choose():\n    if True:\n        return 17\n    return 23\n")
    project = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols = project.sym_index
    scope = next(
        symbols.get_scope_unit(sid)
        for sid in symbols.scope_ids_in_project()
        if symbols.get_scope_unit(sid).qualname == "fixture.choose"
    )
    (jump,) = (stmt for stmt in scope.stmts if isinstance(stmt, IRJumpCond))
    backend = Mock(wraps=NativeQFUFIDLSolver())
    published, staged = InMemoryTelemetryRecorder(), InMemoryTelemetryRecorder()
    encoder = MultiHopFeasibilityEncoder(backend, project.intern)
    expected = path.read_bytes()
    stale = RuntimeError("authored source/provider token changed")
    read_count = 0

    def guard(
        _: IRJumpCond, side: bool, earlier: EdgeGuardSpec | None
    ) -> tuple[bool, EdgeGuardSpec | None]:
        assert not side and earlier is None
        return path.read_bytes() == expected, None

    def read_protected() -> LocalExecState:
        nonlocal read_count
        read_count += 1
        raise stale

    caller = encoder.branch_pruner(staged, 50).bind_guard_scope(
        symbols.get_cfg(scope.scope_id), guard
    )
    with pytest.raises(RuntimeError) as raised:
        caller(jump, False, DeferredBranchState(read_protected))
    assert raised.value is stale and read_count == 1
    assert backend.solve.call_count == 0 and staged.events() == ()
    path.write_text(path.read_text().replace("return 17", "return 97"))
    assert not caller(jump, False, DeferredBranchState(read_protected))
    # The timed refusal is real, but the caller's source check rejects publication.
    assert len(staged.events()) == 1
    if path.read_bytes() == expected:
        for event in staged.events():
            published.record(event)
    assert published.events() == () and read_count == 1
    assert backend.solve.call_count == 0
