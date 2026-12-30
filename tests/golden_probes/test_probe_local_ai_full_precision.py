"""Exercise closed tuple transfers across real CFG construction and local slicing."""

import ast
import sys
from collections.abc import Generator
from dataclasses import replace
from pathlib import Path
from runpy import run_path
from types import FrameType

import pytest
from tests.unit.local_refine.test_transfer_engine import SID, SPAN, _query, _scope, _view

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder, build_three_channel_cfg
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.lattice.intern_table import (
    NONE_ATOM_ID,
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    SessionInternTable,
    SlotId,
    make_anchor_slot_desc,
    make_call_target_slot_desc,
    make_var_slot_desc,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine.backward_slicer import (
    ASTDirectGraphView,
    BackwardSlice,
    MethodSafeBackwardSlicer,
)
from pythonstan.tcb_core.local_refine.interproc_slice_runner import CheckCallChain
from pythonstan.tcb_core.local_refine.local_state import GenPhaseKind, LocalExecState, WriteEventId
from pythonstan.tcb_core.local_refine.transfer_engine import (
    FrontendModuleSources,
    LocalAbstractInterpreter,
    SliceRefinementSummary,
    _Flow,
    _registry_stores,
)
from pythonstan.tcb_core.options import (
    AbstractInterpOptions,
    ContainerDomainLevel,
    InterprocSliceMode,
    ScalarDomainLevel,
)
from pythonstan.tcb_core.orchestrator import (
    AnalysisSession,
    DemandDrivenOrchestrator,
    SessionOutput,
)
from pythonstan.tcb_core.smt_seal.multi_hop_encoder import MultiHopFeasibilityEncoder
from pythonstan.tcb_core.smt_seal.qf_ufidl_native import NativeQFUFIDLSolver
from pythonstan.tcb_core.telemetry import InMemoryTelemetryRecorder

_SITE = cfg.StmtId


_DIRECT_CALLEES = "def a(): return 11\ndef b(): return 'other'\n"
_SELECT_CALL = "    selected = a if True else b\n    probe = selected()\n    return probe\n"
_FLAG_CALL = _SELECT_CALL.replace("if True", "if flag")


@pytest.mark.parametrize("reassign", (False, True))
@pytest.mark.parametrize(
    ("predicate", "true_value", "false_value"),
    (("x", True, False), ("x is None", None, 1), ("x is not None", 1, None)),
)
def test_source_guard_polarity_drops_at_equal_support_rebind(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    reassign: bool,
    predicate: str,
    true_value: bool | int | None,
    false_value: bool | int | None,
) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(
        "def _choose(x, other):\n"
        "    outcome = ('outer-false',)\n"
        f"    if {predicate}:\n"
        + ("        x = other\n" if reassign else "")
        + f"        if {predicate}:\n"
        "            outcome = ('inner-true',)\n"
        "        else:\n"
        "            outcome = ('inner-false',)\n"
        "    return outcome[0]\n"
        f"left = _choose({true_value!r}, {false_value!r})\n"
        f"right = _choose({false_value!r}, {true_value!r})\n",
        encoding="utf-8",
    )
    native = run_path(str(path))
    assert native["left"] == ("inner-false" if reassign else "inner-true")
    assert native["right"] == "outer-false"
    options = AbstractInterpOptions(enable_branch_refinement=False)
    session = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, ai_opts=options
    )
    index, intern = session.sym_index, session.intern
    scope = next(
        unit
        for unit in map(index.get_scope_unit, index.scope_ids_in_project())
        if unit.qualname == "fixture._choose"
    )
    first, second = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRJumpCond))
    (query,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadSubscr))
    sid = scope.scope_id
    anchor = intern.intern_slot(make_anchor_slot_desc(query.stmt_id))
    graph = session.pt_solver
    cut = MethodSafeBackwardSlicer().extract_slice(
        sid, query.stmt_id, anchor, index, graph, intern, 8, 100
    )
    original = _Flow._normal_edge
    first_arms: set[bool] = set()
    second_inputs: list[tuple[cfg.StmtId | cfg.EdgeGuardSpec, ...]] = []

    def watch(
        flow: _Flow,
        state: LocalExecState,
        stmt: ir.IRStmt | None,
        edge: cfg.CFGEdge,
        *,
        safe_truth: bool,
        record: bool,
    ) -> LocalExecState | None:
        output = original(flow, state, stmt, edge, safe_truth=safe_truth, record=record)
        if record and output is not None and stmt is first:
            guard = output.path_guards[-1]
            assert isinstance(guard, cfg.EdgeGuardSpec) and guard is edge.guard_spec
            if predicate != "x":
                assert guard.rhs_var is not None
                assert state.env_map.get((sid, guard.rhs_var)) == ProductLatticeVal.from_exact_atom(
                    NONE_ATOM_ID
                )
            first_arms.add(guard.polarity)
        if record and output is not None and stmt is second:
            second_inputs.append(state.path_guards)
        return output

    monkeypatch.setattr(_Flow, "_normal_edge", watch)
    result = LocalAbstractInterpreter().interpret_slice(
        cut, anchor, index, graph, intern, ConstantQuotientNormalizer(intern), options=options
    )
    assert first_arms == {True, False} and second_inputs
    for path_history in second_inputs:
        history = [guard for guard in path_history if isinstance(guard, cfg.EdgeGuardSpec)]
        assert [guard.polarity for guard in history if guard.jump_stmt_id == first.stmt_id] == (
            [] if reassign else [True]
        )
    assert result.branch_summaries
    assert all(
        type(site) is int for branch in result.branch_summaries for site in branch.guard_stmts
    )


@pytest.mark.parametrize(
    ("name", "source", "native_value", "native_targets"),
    [
        (
            "closed",
            "def a(): return 11\ndef b(): return 23\n"
            "def _go():\n    selected = a if True else b\n    probe = selected()\n_go()\n",
            None,
            {"a"},
        ),
        (
            "ordinary_result",
            _DIRECT_CALLEES + "def _go():\n" + _SELECT_CALL + "answer = _go()\n",
            11,
            {"a"},
        ),
        (
            "reentrant",
            "def a(): return _go(False)\ndef b(): return 'other'\n"
            "def _go(flag):\n" + _FLAG_CALL + "answer = _go(True)\n",
            "other",
            {"a", "b"},
        ),
        (
            "escaped",
            _DIRECT_CALLEES
            + "def _go(flag):\n"
            + _FLAG_CALL
            + "def consumer(fn): return fn(False)\nfirst = _go(True)\nanswer = consumer(_go)\n",
            "other",
            {"a", "b"},
        ),
        (
            "multiple_inputs",
            _DIRECT_CALLEES
            + "def _go(flag):\n"
            + _FLAG_CALL
            + "first = _go(True)\nanswer = _go(False)\n",
            "other",
            {"a", "b"},
        ),
        (
            "earlier_rebind",
            _DIRECT_CALLEES + "def rebind():\n    global a\n    a = b\n"
            "def _go():\n    rebind()\n" + _SELECT_CALL + "answer = _go()\n",
            "other",
            {"b"},
        ),
        (
            "earlier_code_write",
            _DIRECT_CALLEES
            + "def _go():\n    a.__code__ = b.__code__\n"
            + _SELECT_CALL
            + "answer = _go()\n",
            "other",
            {"b"},
        ),
        (
            "repeat",
            _DIRECT_CALLEES
            + "def _go():\n    selected = a\n    again = True\n    while again:\n"
            + "        probe = selected()\n        again = selected is a\n"
            + "        selected = b\n    return probe\nanswer = _go()\n",
            "other",
            {"a", "b"},
        ),
    ],
)
def test_direct_call_overlay_observes_the_closed_preinvocation_boundary(
    tmp_path: Path, name: str, source: str, native_value: object, native_targets: set[str]
) -> None:
    path = tmp_path / "sample.py"
    path.write_text(source, encoding="utf-8")
    executed: set[str] = set()

    def profile(frame: FrameType, event: str, _value: object) -> None:
        caller = frame.f_back
        if event == "call" and caller is not None and caller.f_code.co_name == "_go":
            executed.add(frame.f_code.co_name)

    previous = sys.getprofile()
    sys.setprofile(profile)
    try:
        assert run_path(str(path)).get("answer") == native_value
    finally:
        sys.setprofile(previous)
    assert executed & {"a", "b"} == native_targets

    orchestrator = DemandDrivenOrchestrator()
    plain = orchestrator.run_project(str(tmp_path), enable_local_refine=False)
    refined = orchestrator.run_project(str(tmp_path), enable_backfill=False)
    assert not refined.syntax_residuals
    assert refined.pt_solver.call_edges() == plain.pt_solver.call_edges()
    symbols = refined.sym_index
    scope = next(
        scope
        for sid in symbols.scope_ids_in_project()
        if (scope := symbols.get_scope_unit(sid)).qualname == "sample._go"
    )
    (call,) = (
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt) and stmt.target == "probe"
    )
    local = refined.call_target_refinements.get(call.stmt_id)
    assert local is not None
    visible = {
        edge.callee_qualname
        for edge in CallGraphClient().extract_call_graph(refined)
        if edge.caller_scope == scope.qualname and edge.callsite_line == call.span.start_line
    }
    targets = {"sample:a"} if name in {"closed", "ordinary_result"} else {"sample:a", "sample:b"}
    assert visible == targets
    if name == "ordinary_result":
        result = refined.refined_queries.get(call.stmt_id)
        assert result is not None and result.is_closed_exact()
        assert {refined.intern.get_atom(AtomId(atom)).const_val for atom in result.v_exact} == {11}
    if targets == {"sample:a"}:
        assert local.is_closed_exact()
    else:
        assert local.omega_open


_PLAIN_CLASSES = "class A:\n    def run(self): return 11\nclass B:\n    def run(self): return 23\n"


@pytest.mark.parametrize("mismatch", ["none", "owner", "coordinate", "named_key", "late_key"])
def test_isolated_registry_checks_the_actual_lowered_write_owner(
    tmp_path: Path, mismatch: str
) -> None:
    source = (
        "d = {'plugin': 'unregistered'}\ntest = True\n"
        "while test:\n    d['plugin'] = 11\n    test = False\nresult = d['plugin']\n"
    )
    if mismatch == "named_key":
        source = source.replace("while test:", "key = 'plugin'\nwhile test:")
        source = source.replace("result = d['plugin']", "result = d[key]")
    if mismatch == "late_key":
        source = source.replace("    test = False", "    key = 'plugin'\n    test = False")
        source = source.replace("result = d['plugin']", "result = d[key]")
    path = tmp_path / "registry.py"
    path.write_text(source, encoding="utf-8")
    assert run_path(str(path))["result"] == 11
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    (scope_id,) = output.sym_index.scope_ids_in_project()
    module = output.sym_index.get_scope_unit(scope_id)
    (store,) = (stmt for stmt in module.stmts if isinstance(stmt, ir.IRStoreSubscr))
    tree = ast.parse(source)
    if mismatch in {"none", "named_key"}:
        assert _registry_stores(module, tree) == frozenset({store.stmt_id})
        return
    if mismatch == "late_key":
        assert _registry_stores(module, tree) is None
        return
    revised = (
        replace(store, base_var="other")
        if mismatch == "owner"
        else replace(store, span=replace(store.span, start_col=0))
    )
    statements = tuple(revised if stmt is store else stmt for stmt in module.stmts)
    assert _registry_stores(replace(module, stmts=statements), tree) is None


@pytest.mark.parametrize(
    "source_map", ["original", "untagged", "missing", "replaced_module", "replaced_method"]
)
def test_class_observation_requires_the_complete_matching_frontend_snapshot(
    tmp_path: Path, source_map: str
) -> None:
    texts = {
        "guarded": _PLAIN_CLASSES + "def __getattr__(name): return None\n",
        "sealed": _PLAIN_CLASSES,
    }
    body = "x = A() if True else B()\nprobe = x.run()\n"
    for name, preamble in texts.items():
        path = tmp_path / f"{name}.py"
        path.write_text(preamble + body, encoding="utf-8")
        assert run_path(str(path))["probe"] == 11
    coarse = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols, graph, intern = coarse.sym_index, coarse.pt_solver, coarse.intern
    modules = {
        unit.module_qualname: unit
        for sid in symbols.scope_ids_in_project()
        if (unit := symbols.get_scope_unit(sid)).kind is ir.ScopeKind.MODULE
    }
    guarded = modules["guarded"]
    (site,) = (
        stmt for stmt in guarded.stmts if isinstance(stmt, ir.IRCallStmt) and stmt.target == "probe"
    )
    anchor = intern.intern_slot(make_call_target_slot_desc(site.stmt_id))
    cut = MethodSafeBackwardSlicer().extract_slice(
        guarded.scope_id, site.stmt_id, anchor, symbols, graph, intern
    )
    sources = {unit.scope_id: ast.parse(texts[name] + body) for name, unit in modules.items()}
    if source_map == "missing":
        sources.pop(modules["sealed"].scope_id)
    units = tuple(map(symbols.get_scope_unit, symbols.scope_ids_in_project()))
    replacement = {
        "replaced_module": "sealed",
        "replaced_method": "sealed.A.run",
    }.get(source_map)
    if replacement is not None:
        units = tuple(replace(unit) if unit.qualname == replacement else unit for unit in units)
    snapshot = sources if source_map == "untagged" else FrontendModuleSources(sources, units)
    result = LocalAbstractInterpreter().interpret_slice(
        cut, anchor, symbols, graph, intern, coarse.norm, module_trees=snapshot
    )
    if source_map == "original":
        assert result.target_slot_val.is_closed_exact()
        assert result.source_inventory == frozenset(modules)
        (atom,) = result.target_slot_val.v_exact
        assert intern.get_atom(AtomId(atom)).qualname == "guarded.A.run"
    else:
        assert result.target_slot_val.omega_open and not result.source_inventory


def _observed_member(
    output: SessionOutput, scope_name: str
) -> tuple[ir.IRCallStmt, ProductLatticeVal | None, set[str]]:
    symbols = output.sym_index
    scope = next(
        scope
        for sid in symbols.scope_ids_in_project()
        if (scope := symbols.get_scope_unit(sid)).qualname == scope_name
    )
    (call,) = (
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt) and stmt.target == "probe"
    )
    edges = {
        edge.callee_qualname
        for edge in CallGraphClient().extract_call_graph(output)
        if edge.caller_scope == scope.qualname and edge.callsite_line == call.span.start_line
    }
    return call, output.call_target_refinements.get(call.stmt_id), edges


@pytest.mark.parametrize("private", [False, True])
@pytest.mark.parametrize("choose_a", [False, True])
@pytest.mark.parametrize("hook", ["", "def __getattr__(name): return None\n"])
def test_bound_member_refinement_checks_constructor_and_receiver_at_source(
    tmp_path: Path, private: bool, choose_a: bool, hook: str
) -> None:
    body = f"x = A() if {choose_a} else B()\nprobe = x.run()\n"
    suffix = "def _go():\n    " + body.replace("\n", "\n    ") + "return probe\nprobe = _go()\n"
    path = tmp_path / "bound.py"
    path.write_text(_PLAIN_CLASSES + hook + (suffix if private else body), encoding="utf-8")
    assert run_path(str(path))["probe"] == (11 if choose_a else 23)

    orchestrator = DemandDrivenOrchestrator()
    coarse = orchestrator.run_project(str(tmp_path), enable_local_refine=False)
    output = orchestrator.run_project(str(tmp_path), enable_backfill=False)
    assert output.syntax_residuals == ()
    assert coarse.pt_solver.call_edges() == output.pt_solver.call_edges()
    scope = "bound._go" if private else "bound"
    call, local, edges = _observed_member(output, scope)
    raw = output.intern.intern_slot(make_call_target_slot_desc(call.stmt_id))
    assert len(output.pt_solver.get_slot_val(raw).v_exact) == 2
    assert local is not None and local.is_closed_exact()
    (member_id,) = local.v_exact
    member = output.intern.get_atom(AtomId(member_id))
    owner = f"bound.{'A' if choose_a else 'B'}"
    assert member.kind is AtomKind.BOUND_METHOD and member.qualname == f"{owner}.run"
    assert member.receiver_atom is not None
    receiver = output.intern.get_atom(member.receiver_atom)
    assert receiver.kind is AtomKind.INSTANCE and receiver.class_qualname == owner
    assert receiver.alloc_stmt_id is not None
    allocation = output.refined_queries.get(receiver.alloc_stmt_id)
    assert allocation is not None and allocation.is_closed_exact()
    assert tuple(allocation.v_exact) == (member.receiver_atom,)
    assert edges == {f"{owner.replace('.', ':', 1)}.run"}


@pytest.mark.parametrize("private", [False, True])
def test_class_observation_rejects_an_eagerly_mutating_module_hook(
    tmp_path: Path, private: bool
) -> None:
    source = _PLAIN_CLASSES + "def __getattr__(name=globals().__setitem__('A', B)): return None\n"
    body = "x = A() if True else B()\nprobe = x.run()\n"
    if private:
        body = "def _go():\n    " + body.replace("\n", "\n    ") + "return probe\nprobe = _go()\n"
    path = tmp_path / "bound.py"
    path.write_text(source + body, encoding="utf-8")
    assert run_path(str(path))["probe"] == 23
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_backfill=False)
    call, local, _ = _observed_member(output, "bound._go" if private else "bound")
    raw = output.intern.intern_slot(make_call_target_slot_desc(call.stmt_id))
    assert output.pt_solver.get_slot_val(raw).omega_open
    assert local is None or local.omega_open


@pytest.mark.parametrize(
    ("definitions", "prefix", "native"),
    [
        ("class Base:\n    def run(self): return 31\nclass A(Base): pass\n", "", 31),
        (
            "class A:\n    def __getattribute__(self, name):\n"
            "        return object.__getattribute__(self, 'other')\n"
            "    def run(self): return 11\n    def other(self): return 37\n",
            "",
            37,
        ),
        (
            "class A:\n    def __init__(self): self.run = B().run\n    def run(self): return 11\n",
            "",
            23,
        ),
        ("class A:\n    def run(self): return 11\n", "setattr(A, 'run', B.run)\n", 23),
        ("class A:\n    def run(self): return 11\n", "A = B\n", 23),
        (
            "class A:\n    def replacement(self): return 44\n    def run(self): return 11\n"
            "    def later(self: run.__setattr__('__code__', replacement.__code__)): return 0\n",
            "",
            44 if sys.version_info < (3, 14) else 11,
        ),
    ],
)
def test_bound_member_refinement_abstains_on_unproved_class_protocols(
    tmp_path: Path, definitions: str, prefix: str, native: int
) -> None:
    source = definitions + "class B:\n    def run(self): return 23\n" + prefix
    source += "x = A() if True else B()\nprobe = x.run()\n"
    path = tmp_path / "bound.py"
    path.write_text(source, encoding="utf-8")
    assert run_path(str(path))["probe"] == native
    orchestrator = DemandDrivenOrchestrator()
    coarse = orchestrator.run_project(str(tmp_path), enable_local_refine=False)
    refined = orchestrator.run_project(str(tmp_path), enable_backfill=False)
    _, local, edges = _observed_member(refined, "bound")
    _, _, original = _observed_member(coarse, "bound")
    assert local is None or not local.is_closed_exact()
    assert original <= edges


def test_bound_member_refinement_keeps_a_failed_argument_binding_open(tmp_path: Path) -> None:
    path = tmp_path / "bound.py"
    source = _PLAIN_CLASSES.replace("def run(self): return 11", "def run(self, extra): return 11")
    path.write_text(source + "x = A() if True else B()\nprobe = x.run()\n", encoding="utf-8")
    with pytest.raises(TypeError, match="extra"):
        run_path(str(path))
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_backfill=False)
    _, local, edges = _observed_member(output, "bound")
    assert local is not None and local.omega_open
    assert "bound:B.run" in edges


def test_private_class_observation_respects_root_scope_only(tmp_path: Path) -> None:
    path = tmp_path / "bound.py"
    source = (
        _PLAIN_CLASSES + "def _go():\n    x = A() if True else B()\n"
        "    probe = x.run()\n    return probe\nanswer = _go()\n"
    )
    path.write_text(source, encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_backfill=False,
        ai_opts=AbstractInterpOptions(
            interprocedural_slice_mode=InterprocSliceMode.ROOT_SCOPE_ONLY
        ),
    )
    _, local, edges = _observed_member(output, "bound._go")
    assert local is not None and local.omega_open
    assert edges == {"bound:A.run", "bound:B.run"}


def test_private_class_observation_preserves_reentry_through_the_selected_method(
    tmp_path: Path,
) -> None:
    source = (
        "class A:\n    def run(self):\n        global A\n        A = B\n        return _go()\n"
        "class B:\n    def run(self): return 23\n"
        "def _go():\n    x = A() if True else B()\n"
        "    probe = x.run()\n    return probe\nanswer = _go()\n"
    )
    path = tmp_path / "bound.py"
    path.write_text(source, encoding="utf-8")
    assert run_path(str(path))["answer"] == 23
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_backfill=False)
    _, local, edges = _observed_member(output, "bound._go")
    assert local is None or not local.is_closed_exact()
    assert edges == {"bound:A.run", "bound:B.run"}


class _ContextFacts:
    """Represent the two M20 boundary facts needed by the local integration test."""

    def __init__(self, slots: dict[SlotId, ProductLatticeVal]) -> None:
        self.slots = slots

    def get_slot_val(self, slot: SlotId) -> ProductLatticeVal:
        return self.slots.get(slot, ProductLatticeVal.bottom())

    def incoming_producers(self, slot: SlotId) -> tuple[SlotId, ...]:
        return ()

    def callers_of_scope(self, scope_id: cfg.ScopeId) -> tuple[tuple[cfg.ScopeId, cfg.StmtId], ...]:
        return ()

    def is_all_callers_closed(self, scope_id: cfg.ScopeId) -> bool:
        return False


_CONTEXT_SOURCE = (
    "from contextlib import contextmanager as managed\n"
    "@managed\ndef mark(box):\n"
    "    box['key'] = 'entered'\n"
    "    yield box\n"
    "    box['key'] = 'exited'\n"
    "def route():\n    box = {'key': 'old'}\n"
    "    with mark(box) as alias:\n        first = alias['key']\n"
    "    return first, box['key']\n"
    "observed = route()\n"
)


def _context_boundary(
    source: str,
) -> tuple[AnalysisSession, ir.IRScopeUnit, ir.IRScopeUnit, _ContextFacts]:
    tree = ast.parse(source)
    tac = TACLoweringPass().lower_module(tree)
    units, graphs = IRAndCFGBuilder(typed_context_protocol=True).build_module(
        "fixture.py", "fixture", source, tac
    )
    module, body, root = units
    session = AnalysisSession(units, graphs, module_trees={module.scope_id: tree})
    decorator = next(
        stmt for stmt in module.stmts if isinstance(stmt, ir.IRCallStmt) and stmt.target == "mark"
    )
    (call,) = (stmt for stmt in root.stmts if isinstance(stmt, ir.IRCallStmt))
    intern, norm = session.intern, session.norm
    decorator_atom = intern.intern_atom(
        AtomDescriptor(AtomKind.BUILTIN_FUNC, "contextlib.contextmanager")
    )
    manager = intern.intern_atom(
        AtomDescriptor(
            AtomKind.INSTANCE, body.qualname, call.stmt_id, "contextlib._GeneratorContextManager"
        )
    )
    port = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, call.stmt_id))
    wrapper = ProductLatticeVal.from_exact_atom(manager).join(
        ProductLatticeVal.from_open_port(port), norm
    )
    view = _ContextFacts(
        {
            intern.intern_slot(
                make_call_target_slot_desc(decorator.stmt_id)
            ): ProductLatticeVal.from_exact_atom(decorator_atom),
            intern.intern_slot(make_anchor_slot_desc(call.stmt_id)): wrapper,
        }
    )
    return session, root, body, view


@pytest.mark.parametrize("mode", tuple(InterprocSliceMode))
def test_context_wrapper_drives_both_stages_and_commits_generator_writes(
    tmp_path: Path, mode: InterprocSliceMode
) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(_CONTEXT_SOURCE, encoding="utf-8")
    native = run_path(str(path))["observed"]
    assert native == ("entered", "exited")
    session, root, body, view = _context_boundary(_CONTEXT_SOURCE)
    intern = session.intern
    sites = tuple(stmt for stmt in root.stmts if isinstance(stmt, ir.IRLoadSubscr))
    writes = {
        WriteEventId(stmt.stmt_id) for stmt in body.stmts if isinstance(stmt, ir.IRStoreSubscr)
    }
    for expected, query in zip(native, sites, strict=True):
        cut = BackwardSlice(
            query.stmt_id,
            root.scope_id,
            (root.scope_id, body.scope_id),
            (root.scope_id,),
            False,
            (),
            len(root.stmts) + len(body.stmts),
        )
        slot = intern.intern_slot(make_anchor_slot_desc(query.stmt_id))
        result = LocalAbstractInterpreter().interpret_slice(
            cut,
            slot,
            session.sym_index,
            view,
            intern,
            session.norm,
            options=AbstractInterpOptions(interprocedural_slice_mode=mode),
            module_trees=session.module_trees,
        )
        value = result.target_slot_val
        if mode is InterprocSliceMode.ROOT_SCOPE_ONLY:
            assert value.omega_open and not result.visible_write_events
            continue
        assert value.is_closed_exact()
        assert {intern.get_atom(AtomId(a)).const_val for a in value.v_exact} == {expected}
        assert result.visible_write_events == writes
        assert {
            intern.get_atom(AtomId(a)).const_val
            for _, write in result.write_event_sources.items()
            for a in write.v_exact
        } == set(native)
        (normal,) = result.branch_summaries
        ((generator, phases),) = normal.out_state.gen_phase_map.items()
        assert intern.get_atom(generator).qualname == body.qualname
        assert {phase.phase for phase in phases.to_tuple()} == {GenPhaseKind.EXHAUSTED}


@pytest.mark.parametrize("reuse_source", [False, True])
def test_unknown_cleanup_does_not_reuse_the_bounded_wrapper_proof(reuse_source: bool) -> None:
    source = _CONTEXT_SOURCE
    if reuse_source:
        source = source.replace("    box['key'] = 'exited'\n", "    yield box\n")
        with pytest.raises(RuntimeError, match="generator didn't stop"):
            exec(source, {})
    session, root, body, view = _context_boundary(source)
    query = next(stmt for stmt in root.stmts if isinstance(stmt, ir.IRLoadSubscr))
    intern = session.intern
    slot = intern.intern_slot(make_anchor_slot_desc(query.stmt_id))
    cut = BackwardSlice(
        query.stmt_id,
        root.scope_id,
        (root.scope_id, body.scope_id),
        (root.scope_id,),
        False,
        (),
        len(root.stmts) + len(body.stmts),
    )
    result = LocalAbstractInterpreter().interpret_slice(
        cut,
        slot,
        session.sym_index,
        view,
        intern,
        session.norm,
        module_trees=session.module_trees if reuse_source else None,
    )
    assert result.target_slot_val.omega_open and not result.visible_write_events


def _guarded_public_query(
    path: Path, enabled: bool, *, enable_global_base: bool = True
) -> tuple[SessionOutput, ir.IRScopeUnit, ir.IRLoadSubscr, ProductLatticeVal]:
    output = DemandDrivenOrchestrator().run_project(
        str(path),
        enable_global_base=enable_global_base,
        enable_smt=False,
        enable_backfill=False,
        ai_opts=AbstractInterpOptions(enable_branch_refinement=enabled),
    )
    index = output.sym_index
    root = next(
        scope
        for sid in index.scope_ids_in_project()
        if (scope := index.get_scope_unit(sid)).qualname == "fixture.route"
    )
    (query,) = (stmt for stmt in root.stmts if isinstance(stmt, ir.IRLoadSubscr))
    value = output.refined_queries.get(query.stmt_id)
    assert value is not None
    return output, root, query, value


@pytest.mark.parametrize(
    ("literal", "condition", "selected"),
    [
        ("2", "x < 3", "below"),
        ("None", "x is None", "nil"),
        ("True", "x", "truth"),
    ],
)
def test_raw_public_cfg_guard_changes_local_precision(
    tmp_path: Path, literal: str, condition: str, selected: str
) -> None:
    project = tmp_path / "fixture.py"
    project.write_text(
        f"def route():\n    x = {literal}\n    if {condition}:\n"
        f"        item = {selected!r}\n    else:\n        item = 99\n"
        "    return (item,)[0]\nobserved = route()\n",
        encoding="utf-8",
    )
    native = run_path(str(project))["observed"]
    assert native == selected
    for enabled in (False, True):
        out, root, query, value = _guarded_public_query(tmp_path, enabled)
        assert value.is_closed_exact()
        got = {out.intern.get_atom(AtomId(atom)).const_val for atom in value.v_exact}
        assert got == ({selected} if enabled else {selected, 99})
        intern, index, graph = out.intern, out.sym_index, out.pt_solver
        anchor = intern.intern_slot(make_anchor_slot_desc(query.stmt_id))
        cut = MethodSafeBackwardSlicer().extract_slice(
            root.scope_id, query.stmt_id, anchor, index, graph, intern
        )
        result = LocalAbstractInterpreter().interpret_slice(
            cut,
            anchor,
            index,
            graph,
            intern,
            out.norm,
            options=AbstractInterpOptions(enable_branch_refinement=enabled),
        )
        assert result.target_slot_val == value
        assert (result.branch_refinements_applied > 0) is enabled


def test_pruned_assignment_cannot_initialize_live_guard_input(tmp_path: Path) -> None:
    project = tmp_path / "fixture.py"
    project.write_text(
        "def route():\n    flag = False\n    if flag:\n        x = None\n"
        "    if x is None:\n        item = 'wrong'\n    else:\n        item = 99\n"
        "    return (item,)[0]\n"
        "try:\n    observed = route()\nexcept UnboundLocalError:\n    observed = 'caught'\n",
        encoding="utf-8",
    )
    assert run_path(str(project))["observed"] == "caught"
    for enabled in (False, True):
        _, _, _, result = _guarded_public_query(tmp_path, enabled)
        assert result.omega_open


def test_guarded_reassignment_kills_the_previous_scalar_fact(tmp_path: Path) -> None:
    project = tmp_path / "fixture.py"
    project.write_text(
        "def route():\n    x = 2\n    if x < 3:\n        x = 4\n"
        "    if x < 3:\n        item = 'stale'\n    else:\n        item = 99\n"
        "    return (item,)[0]\nobserved = route()\n",
        encoding="utf-8",
    )
    assert run_path(str(project))["observed"] == 99
    out, _, _, result = _guarded_public_query(tmp_path, True)
    assert result.is_closed_exact()
    assert {out.intern.get_atom(AtomId(atom)).const_val for atom in result.v_exact} == {99}


def test_signed_loop_refinement_reaches_the_native_exit_fixed_point(tmp_path: Path) -> None:
    project = tmp_path / "fixture.py"
    project.write_text(
        "def route():\n    x = 0\n    while x < 3:\n        x = x + 1\n"
        "    if x == 3:\n        item = 'done'\n    else:\n        item = 99\n"
        "    return (item,)[0]\nobserved = route()\n",
        encoding="utf-8",
    )
    assert run_path(str(project))["observed"] == "done"
    for enabled in (False, True):
        out, _, _, value = _guarded_public_query(tmp_path, enabled)
        assert value.is_closed_exact()
        observed = {out.intern.get_atom(AtomId(atom)).const_val for atom in value.v_exact}
        assert observed == ({"done"} if enabled else {"done", 99})


def test_native_truth_protocol_errors_keep_cfg_handler_and_skip_smt(tmp_path: Path) -> None:
    project = tmp_path / "fixture.py"
    project.write_text(
        "class Trap:\n    def __bool__(self):\n        raise ArithmeticError('effect')\n"
        "def route(x):\n"
        "    try:\n        if x:\n            item = 'wrong'\n"
        "        else:\n            item = 99\n"
        "    except ArithmeticError:\n        item = 'caught'\n"
        "    return (item,)[0]\n"
        "observed = route(Trap())\n",
        encoding="utf-8",
    )
    assert run_path(str(project))["observed"] == "caught"
    out, root, query, public = _guarded_public_query(tmp_path, True)
    assert public.omega_open
    index, graph, intern = out.sym_index, out.pt_solver, out.intern
    anchor = intern.intern_slot(make_anchor_slot_desc(query.stmt_id))
    cut = MethodSafeBackwardSlicer().extract_slice(
        root.scope_id, query.stmt_id, anchor, index, graph, intern
    )
    attempted = []

    def pruner(jump: ir.IRJumpCond, side: bool, _: LocalExecState) -> bool:
        attempted.append((jump.stmt_id, side))
        return True

    result = LocalAbstractInterpreter().interpret_slice(
        cut,
        anchor,
        index,
        graph,
        intern,
        out.norm,
        branch_pruner=pruner,
    )
    assert not attempted and result.branch_refinements_applied == 0
    assert result.target_slot_val.omega_open
    assert any(branch.exit_channel == "Exc" for branch in result.branch_summaries)
    assert any(
        intern.get_atom(AtomId(atom)).const_val == "caught"
        for branch in result.branch_summaries
        if branch.exit_channel == "Norm"
        for atom in branch.return_val.v_exact
    )


@pytest.mark.parametrize("assign_after_guard", [False, True])
def test_opaque_truth_preserves_uniform_fresh_literal(
    tmp_path: Path, assign_after_guard: bool
) -> None:
    project = tmp_path / "fixture.py"
    bind = "    item = 'stable'\n"
    branch = "    if flag:\n        ignored = 0\n"
    body = branch + bind if assign_after_guard else bind + branch
    project.write_text(
        "def route(flag):\n" + body + "    return (item,)[0]\n",
        encoding="utf-8",
    )
    effects: list[bool] = []

    class Flag:
        def __init__(self, value: bool) -> None:
            self.value = value

        def __bool__(self) -> bool:
            effects.append(self.value)
            return self.value

    native = run_path(str(project))["route"]
    assert [native(Flag(value)) for value in (False, True)] == ["stable", "stable"]
    assert effects == [False, True]
    out, _, _, result = _guarded_public_query(tmp_path, True, enable_global_base=False)
    if assign_after_guard:
        assert result.is_closed_exact()
        observed = {out.intern.get_atom(AtomId(atom)).const_val for atom in result.v_exact}
        assert observed == {"stable"}
    else:
        assert result.omega_open


def _inputs() -> tuple[ir.IRStmt, ...]:
    return (
        ir.IRAssignConst(_SITE(1), SPAN, "wanted", ir.LiteralKind.STR, "want"),
        ir.IRAssignConst(_SITE(2), SPAN, "other", ir.LiteralKind.STR, "other"),
        ir.IRAllocObj(_SITE(3), SPAN, "pair", "tuple", ("wanted", "other")),
    )


@pytest.mark.parametrize("index", [0, -2])
def test_nonempty_tuple_load_closes_exactly_one_element(index: int) -> None:
    load = ir.IRLoadSubscr(_SITE(5), SPAN, "selected", "pair", "index")
    scope = _scope(
        *_inputs(), ir.IRAssignConst(_SITE(4), SPAN, "index", ir.LiteralKind.INT, index), load
    )
    view = replace(_view(scope, ()), cfg=build_three_channel_cfg(scope, {}))
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    slot = intern.intern_slot(make_var_slot_desc(SID, "selected"))
    result = LocalAbstractInterpreter().interpret_slice(
        _query(5, 5), slot, view, view, intern, norm
    )
    concrete = ("want", "other")[index]
    assert result.target_slot_val.omega_open.is_empty()
    assert not result.target_slot_val.relies_on_heuristic()
    assert {intern.get_atom(AtomId(a)).const_val for a in result.target_slot_val.v_exact} == {
        concrete
    }
    assert {branch.exit_channel for branch in result.branch_summaries} == {"Norm"}


def test_tuple_index_exception_does_not_perform_the_assignment() -> None:
    load = ir.IRLoadSubscr(_SITE(6), SPAN, "selected", "pair", "index")
    scope = _scope(
        *_inputs(),
        ir.IRAssignConst(_SITE(4), SPAN, "index", ir.LiteralKind.INT, -3),
        ir.IRAssignConst(_SITE(5), SPAN, "selected", ir.LiteralKind.STR, "old"),
        load,
        ir.IRReturnStmt(_SITE(7), SPAN, "selected"),
        ir.IRCatchExc(_SITE(8), SPAN, "error", ()),
        ir.IRReturnStmt(_SITE(9), SPAN, "selected"),
    )
    graph = build_three_channel_cfg(scope, {load.stmt_id: ((cfg.BlockId(8), ()),)})
    view = replace(_view(scope, ()), cfg=graph)
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    slot = intern.intern_slot(make_var_slot_desc(SID, "selected"))
    result = LocalAbstractInterpreter().interpret_slice(
        _query(9, 9), slot, view, view, intern, norm
    )
    (handled,) = result.branch_summaries
    error = handled.out_state.env_map.get((SID, "error"))
    assert error is not None and error.is_closed_exact()
    assert {intern.get_atom(AtomId(a)).class_qualname for a in error.v_exact} == {
        "builtins.IndexError"
    }
    assert handled.return_val.is_closed_exact()
    assert {intern.get_atom(AtomId(a)).const_val for a in handled.return_val.v_exact} == {"old"}


def test_tuple_unpack_keeps_star_list_type_and_trailing_value() -> None:
    unpack = ops.IRUnpackSeq(_SITE(4), SPAN, ("head",), "middle", ("tail",), "pair")
    scope = _scope(*_inputs(), unpack)
    view = replace(_view(scope, ()), cfg=build_three_channel_cfg(scope, {}))
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    slot = intern.intern_slot(make_var_slot_desc(SID, "tail"))
    result = LocalAbstractInterpreter().interpret_slice(
        _query(4, 4), slot, view, view, intern, norm
    )
    assert result.target_slot_val.is_closed_exact()
    assert {intern.get_atom(AtomId(a)).const_val for a in result.target_slot_val.v_exact} == {
        "other"
    }
    (normal,) = result.branch_summaries
    star = normal.out_state.env_map.get((SID, "middle"))
    assert star is not None and star.is_closed_exact()
    (descriptor,) = tuple(intern.get_atom(AtomId(a)) for a in star.v_exact)
    assert descriptor.kind is AtomKind.INSTANCE and descriptor.class_qualname == "builtins.list"


def test_ordinary_source_to_tuple_lookup(tmp_path: Path) -> None:
    path = tmp_path / "sample.py"
    path.write_text(
        "def run():\n    values = ('want', 'other')\n    return values[-2]\n", encoding="utf-8"
    )
    session = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    assert session.syntax_residuals == ()
    index, intern = session.sym_index, session.intern
    scopes = map(index.get_scope_unit, index.scope_ids_in_project())
    function = next(scope for scope in scopes if scope.qualname == "sample.run")
    load = next(item for item in function.stmts if isinstance(item, ir.IRLoadSubscr))
    sid = function.scope_id
    summary = LocalAbstractInterpreter().interpret_slice(
        BackwardSlice(load.stmt_id, sid, (sid,), (sid,), False, (), len(function.stmts)),
        intern.intern_slot(make_var_slot_desc(sid, load.target)),
        index,
        ASTDirectGraphView(index, intern),
        intern,
        ConstantQuotientNormalizer(intern),
    )
    assert summary.target_slot_val.is_closed_exact()
    assert {intern.get_atom(AtomId(a)).const_val for a in summary.target_slot_val.v_exact} == {
        "want"
    }


@pytest.mark.parametrize("statement", ("joined = left + right", "left += right\n    joined = left"))
@pytest.mark.parametrize("level", tuple(ContainerDomainLevel))
def test_local_tuple_concat_keeps_element_order(
    tmp_path: Path, statement: str, level: ContainerDomainLevel
) -> None:
    source = (
        "def route():\n"
        "    left = ('front', 99)\n"
        "    right = ('chosen',)\n"
        f"    {statement}\n"
        "    return joined[2]\n"
        "observed = route()\n"
    )
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    assert run_path(str(path))["observed"] == "chosen"
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_global_base=False,
        enable_smt=False,
        enable_backfill=False,
        ai_opts=AbstractInterpOptions(container_domain_level=level),
    )
    scopes = (output.sym_index.get_scope_unit(s) for s in output.sym_index.scope_ids_in_project())
    root = next(scope for scope in scopes if scope.qualname == "fixture.route")
    (query,) = (stmt for stmt in root.stmts if isinstance(stmt, ir.IRLoadSubscr))
    value = output.refined_queries.get(query.stmt_id)
    assert value is not None
    if level is ContainerDomainLevel.HEAP_SLOTS_ONLY:
        assert value.omega_open and not value.v_exact
    else:
        assert value.is_closed_exact()
        assert {output.intern.get_atom(AtomId(atom)).const_val for atom in value.v_exact} == {
            "chosen"
        }


@pytest.mark.parametrize(
    ("declaration", "left", "right", "native"),
    (
        ("", "()", "('right',)", "right"),
        (
            "class Special(tuple):\n    def __radd__(self, other): return ('reflected',)\n",
            "('left',)",
            "Special(('right',))",
            "reflected",
        ),
    ),
    ids=("empty-alias", "subclass-reflected"),
)
def test_local_tuple_concat_keeps_unproved_alias_and_protocol_open(
    tmp_path: Path, declaration: str, left: str, right: str, native: str
) -> None:
    source = declaration + (
        f"def route():\n    left = {left}\n    right = {right}\n"
        "    joined = left + right\n    return joined[0]\n"
        "observed = route()\n"
    )
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    assert run_path(str(path))["observed"] == native
    _, _, _, value = _guarded_public_query(tmp_path, True, enable_global_base=False)
    assert value.omega_open and not value.v_exact


def test_nonempty_dict_preserves_only_the_matching_callback() -> None:
    lookup = ir.IRLoadSubscr(_SITE(4), SPAN, "chosen", "mapping", "a")
    scope = replace(
        _scope(
            ir.IRAssignConst(_SITE(1), SPAN, "a", ir.LiteralKind.STR, "a"),
            ir.IRAssignConst(_SITE(2), SPAN, "b", ir.LiteralKind.STR, "b"),
            ir.IRAllocObj(_SITE(3), SPAN, "mapping", "dict", ("left", "right"), ("a", "b")),
            lookup,
        ),
        local_vars=frozenset({"left", "right"}),
    )
    view = replace(_view(scope, ()), cfg=build_three_channel_cfg(scope, {}))
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    left, right = (
        intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, name)) for name in ("FnA", "FnB")
    )
    for label, atom in (("left", left), ("right", right)):
        view.values[intern.intern_slot(make_var_slot_desc(SID, label))] = (
            ProductLatticeVal.from_exact_atom(atom)
        )
    slot = intern.intern_slot(make_var_slot_desc(SID, "chosen"))
    result = LocalAbstractInterpreter().interpret_slice(
        _query(4, 4), slot, view, view, intern, norm
    )
    assert result.target_slot_val == ProductLatticeVal.from_exact_atom(left)
    assert result.target_slot_val.omega_open.is_empty()


@pytest.mark.parametrize("opaque", [False, True])
def test_dict_overwrite_and_external_interference(opaque: bool) -> None:
    prefix: tuple[ir.IRStmt, ...] = (
        ir.IRAssignConst(_SITE(1), SPAN, "integer", ir.LiteralKind.INT, 1),
        ir.IRAssignConst(_SITE(2), SPAN, "boolean", ir.LiteralKind.BOOL, True),
        ir.IRAssignConst(_SITE(3), SPAN, "old", ir.LiteralKind.STR, "old"),
        ir.IRAssignConst(_SITE(4), SPAN, "new", ir.LiteralKind.STR, "new"),
        ir.IRAllocObj(_SITE(5), SPAN, "mapping", "dict", ("old",), ("integer",)),
        ir.IRStoreSubscr(_SITE(6), SPAN, "mapping", "boolean", "new"),
    )
    external = ir.IRCallStmt(_SITE(7), SPAN, None, "unknown", (("mapping", False),), ())
    load = ir.IRLoadSubscr(_SITE(8), SPAN, "chosen", "mapping", "integer")
    scope = _scope(*prefix, *((external,) if opaque else ()), load)
    view = replace(_view(scope, ()), cfg=build_three_channel_cfg(scope, {}))
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    slot = intern.intern_slot(make_var_slot_desc(SID, "chosen"))
    result = LocalAbstractInterpreter().interpret_slice(
        _query(8, len(scope.stmts)), slot, view, view, intern, norm
    )
    if opaque:
        assert not result.target_slot_val.omega_open.is_empty()
    else:
        assert result.target_slot_val.is_closed_exact()
        assert {intern.get_atom(AtomId(a)).const_val for a in result.target_slot_val.v_exact} == {
            "new"
        }


def test_missing_dict_key_routes_a_concrete_key_error() -> None:
    load = ir.IRLoadSubscr(_SITE(3), SPAN, "chosen", "mapping", "key")
    scope = _scope(
        ir.IRAllocObj(_SITE(1), SPAN, "mapping", "dict"),
        ir.IRAssignConst(_SITE(2), SPAN, "key", ir.LiteralKind.STR, "absent"),
        load,
        ir.IRReturnStmt(_SITE(4), SPAN, "chosen"),
        ir.IRCatchExc(_SITE(5), SPAN, "error", ()),
        ir.IRReturnStmt(_SITE(6), SPAN, "error"),
    )
    graph = build_three_channel_cfg(scope, {load.stmt_id: ((cfg.BlockId(5), ()),)})
    view = replace(_view(scope, ()), cfg=graph)
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    slot = intern.intern_slot(make_var_slot_desc(SID, "error"))
    result = LocalAbstractInterpreter().interpret_slice(
        _query(6, 6), slot, view, view, intern, norm
    )
    (handled,) = result.branch_summaries
    assert handled.out_state.env_map.get((SID, "chosen")) is None
    assert handled.return_val.is_closed_exact()
    assert {intern.get_atom(AtomId(a)).class_qualname for a in handled.return_val.v_exact} == {
        "builtins.KeyError"
    }


@pytest.mark.parametrize("elements", [(), ("wanted", "other")])
def test_delegated_tuple_produces_yields_and_its_return_on_distinct_channels(
    elements: tuple[str, ...],
) -> None:
    def concrete() -> Generator[str, None, None]:
        return (yield from tuple({"wanted": "want", "other": "other"}[v] for v in elements))

    generator = concrete()
    yielded = []
    for _ in elements:
        yielded.append(next(generator))
    with pytest.raises(StopIteration) as ended:
        next(generator)
    assert ended.value.value is None
    load = ops.IRYieldFromStmt(_SITE(4), SPAN, "returned", "pair")
    scope = _scope(
        *_inputs()[:2],
        ir.IRAllocObj(_SITE(3), SPAN, "pair", "tuple", elements),
        load,
        ir.IRReturnStmt(_SITE(5), SPAN, "returned"),
    )
    view = replace(_view(scope, ()), cfg=build_three_channel_cfg(scope, {}))
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    slot = intern.intern_slot(make_var_slot_desc(SID, "returned"))
    result = LocalAbstractInterpreter().interpret_slice(
        _query(5, 5), slot, view, view, intern, norm
    )
    assert result.target_slot_val.is_closed_exact()
    assert {intern.get_atom(AtomId(a)).const_val for a in result.target_slot_val.v_exact} == {None}
    actual = [
        intern.get_atom(AtomId(a)).const_val
        for branch in result.branch_summaries
        if branch.exit_channel == "Yield"
        for a in branch.return_val.v_exact
    ]
    assert set(actual) == set(yielded)
    assert all(
        branch.out_state.env_map.get((SID, "returned")) is None
        for branch in result.branch_summaries
        if branch.exit_channel == "Yield"
    )
    assert all(branch.exit_channel != "Exc" for branch in result.branch_summaries)


@pytest.mark.parametrize(
    ("expression", "open_boundary"), [("unknown", False), ("unknown()", True), ("missing", True)]
)
def test_local_query_distinguishes_bound_input_from_open_effect(
    tmp_path: Path, expression: str, open_boundary: bool
) -> None:
    (tmp_path / "example.py").write_text(
        f"def target(unknown):\n    observe = {expression}\n"
        '    return ("first", "second")[1 + 0]\n',
        encoding="utf-8",
    )
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_global_base=False, enable_smt=False
    )
    (load,) = (
        stmt
        for scope_id in output.sym_index.scope_ids_in_project()
        for stmt in output.sym_index.get_scope_unit(scope_id).stmts
        if isinstance(stmt, ir.IRLoadSubscr)
    )
    value = output.refined_queries.get(load.stmt_id)
    assert value is not None
    assert {output.intern.get_atom(AtomId(atom)).const_val for atom in value.v_exact} == {"second"}
    assert bool(value.omega_open) is open_boundary


def test_unseeded_formal_remains_open_without_poisoning_a_local_query(tmp_path: Path) -> None:
    (tmp_path / "example.py").write_text(
        'def target(unknown):\n    observe = unknown\n    return ("first", "second")[1]\n',
        encoding="utf-8",
    )
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols, view, intern = output.sym_index, output.pt_solver, output.intern
    scope = next(
        symbols.get_scope_unit(sid)
        for sid in symbols.scope_ids_in_project()
        if symbols.get_scope_unit(sid).kind is ir.ScopeKind.FUNCTION
    )
    (load,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadSubscr))
    param = intern.intern_slot(make_var_slot_desc(scope.scope_id, "unknown"))
    assert view.get_slot_val(param) == ProductLatticeVal.bottom()
    cut = BackwardSlice(
        load.stmt_id,
        scope.scope_id,
        (scope.scope_id,),
        (scope.scope_id,),
        False,
        (),
        len(scope.stmts),
    )
    local = LocalAbstractInterpreter()
    observed = local.interpret_slice(cut, param, symbols, view, intern, output.norm)
    assert observed.target_slot_val.omega_open
    target = intern.intern_slot(make_var_slot_desc(scope.scope_id, load.target))
    result = local.interpret_slice(cut, target, symbols, view, intern, output.norm)
    assert result.target_slot_val.is_closed_exact()
    assert {intern.get_atom(AtomId(atom)).const_val for atom in result.target_slot_val.v_exact} == {
        "second"
    }


def _entry_call(
    project: Path,
    mode: InterprocSliceMode = InterprocSliceMode.BOUNDED_INLINE_PLUS_SUMMARIES,
    *,
    retain_source: bool = True,
    chain_metrics: InMemoryTelemetryRecorder | None = None,
) -> tuple[SessionOutput, SliceRefinementSummary]:
    session = DemandDrivenOrchestrator().run_project(str(project), enable_local_refine=False)
    symbols, view, intern = session.sym_index, session.pt_solver, session.intern
    root = next(
        scope
        for sid in symbols.scope_ids_in_project()
        if (scope := symbols.get_scope_unit(sid)).qualname == "example.entry"
    )
    (call,) = (stmt for stmt in root.stmts if isinstance(stmt, ir.IRCallStmt))
    slot = intern.intern_slot(make_anchor_slot_desc(call.stmt_id))
    cut = MethodSafeBackwardSlicer().extract_slice(
        root.scope_id, call.stmt_id, slot, symbols, view, intern
    )
    assert not cut.is_truncated and len(cut.included_scopes) >= 3
    options = AbstractInterpOptions(interprocedural_slice_mode=mode, max_inline_depth=1)
    source = (project / "example.py").read_text(encoding="utf-8")
    assert root.parent_scope_id is not None
    trees = {root.parent_scope_id: ast.parse(source)} if retain_source else None
    check: CheckCallChain | None = None
    if chain_metrics is not None:
        encoder = MultiHopFeasibilityEncoder(NativeQFUFIDLSolver(), intern)
        check = encoder.chain_checker(chain_metrics, 80)
    return session, LocalAbstractInterpreter().interpret_slice(
        cut,
        slot,
        symbols,
        view,
        intern,
        session.norm,
        options=options,
        module_trees=trees,
        check_chain=check,
    )


def _public_iteration_query(
    tmp_path: Path, source: str, mode: InterprocSliceMode, expected: object
) -> tuple[set[object], bool]:
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    assert run_path(str(path))["observed"] == expected
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_smt=False,
        enable_backfill=False,
        ai_opts=AbstractInterpOptions(interprocedural_slice_mode=mode),
    )
    assert output.syntax_residuals == ()
    index = output.sym_index
    (root,) = (
        scope
        for sid in index.scope_ids_in_project()
        if (scope := index.get_scope_unit(sid)).qualname == "fixture.entry"
    )
    (load,) = (stmt for stmt in root.stmts if isinstance(stmt, ir.IRLoadSubscr))
    value = output.refined_queries.get(load.stmt_id)
    assert value is not None
    observed: set[object] = {
        output.intern.get_atom(AtomId(atom)).const_val for atom in value.v_exact
    }
    return observed, not value.is_closed_exact()


@pytest.mark.parametrize(
    ("definition", "body", "expected"),
    [
        (
            "    yield 71\n    yield 'second'\n",
            "return (first, next(iter(iterator)))[1]",
            "second",
        ),
        (
            "    yield 71\n    yield 'second'\n    yield 'third'\n",
            "next(iterator)\n        return (first, next(iterator))[1]",
            "third",
        ),
        ("    yield 71\n", "return (first, next(iterator, 'default'))[1]", "default"),
        (
            "    yield 71\n",
            "try:\n            next(iterator)\n        except StopIteration:\n"
            "            return (first, 'caught')[1]",
            "caught",
        ),
    ],
)
def test_explicit_builtin_iteration_uses_the_real_generator_phase(
    tmp_path: Path, definition: str, body: str, expected: str
) -> None:
    source = (
        f"def produce():\n{definition}"
        "def entry():\n    iterator = produce()\n    for first in iterator:\n"
        f"        {body}\n"
        "    return 'unreachable'\nobserved = entry()\n"
    )
    mode = InterprocSliceMode.BOUNDED_INLINE_PLUS_SUMMARIES
    assert _public_iteration_query(tmp_path, source, mode, expected) == ({expected}, False)


@pytest.mark.parametrize("dynamic", [False, True])
def test_shadowed_next_does_not_advance_the_generator(tmp_path: Path, dynamic: bool) -> None:
    name = "replacement" if dynamic else "next"
    install = "    globals()['next'] = replacement\n" if dynamic else ""
    source = (
        f"def {name}(iterator): return 'shadowed'\n"
        "def produce():\n    yield 71\n    yield 'second'\n"
        f"def entry():\n{install}"
        "    iterator = produce()\n    for first in iterator:\n"
        "        return (first, next(iterator))[1]\n"
        "    return 'unreachable'\nobserved = entry()\n"
    )
    mode = InterprocSliceMode.BOUNDED_INLINE_PLUS_SUMMARIES
    observed, opened = _public_iteration_query(tmp_path, source, mode, "shadowed")
    if dynamic:
        assert opened
    else:
        assert observed == {"shadowed"} and not opened


@pytest.mark.parametrize("primed", [False, True])
@pytest.mark.parametrize("mode", tuple(InterprocSliceMode))
def test_public_for_resumes_the_current_generator_activation(
    tmp_path: Path, mode: InterprocSliceMode, primed: bool
) -> None:
    source = (
        "def produce(n):\n    yield n\n    yield 'later'\n"
        "def entry():\n    iterator = produce(71)\n"
    )
    if primed:
        source += "    for unused in iterator:\n        break\n"
    source += (
        "    for value in iterator:\n        return (value,)[0]\n"
        "    return 'empty'\nobserved = entry()\n"
    )
    expected = "later" if primed else 71
    observed, opened = _public_iteration_query(tmp_path, source, mode, expected)
    if mode is InterprocSliceMode.ROOT_SCOPE_ONLY:
        assert expected in observed and opened
    else:
        assert observed == {expected} and not opened


@pytest.mark.parametrize(
    ("root", "expected"),
    [
        ("    return seed['pick']\n", "before"),
        ("    for value in iterator:\n        return value['pick']\n", 71),
        (
            "    for value in iterator:\n        break\n"
            "    for value in iterator:\n        return 'unexpected'\n"
            "    else:\n        return seed['pick']\n",
            83,
        ),
    ],
)
def test_public_generator_writes_commit_only_on_actual_iteration(
    tmp_path: Path, root: str, expected: str | int
) -> None:
    source = (
        "def produce(box):\n    box['pick'] = 71\n    yield box\n    box['pick'] = 83\n"
        "def entry():\n    seed = {'pick': 'before'}\n    iterator = produce(seed)\n"
        f"{root}observed = entry()\n"
    )
    mode = InterprocSliceMode.BOUNDED_INLINE_PLUS_SUMMARIES
    assert _public_iteration_query(tmp_path, source, mode, expected) == ({expected}, False)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("    if n:\n        yield n\n    yield 'later'\n", "later"),
        ("    received = yield n\n    yield received\n", None),
    ],
)
def test_public_iteration_keeps_unmodeled_generator_activations_open(
    tmp_path: Path, body: str, expected: str | None
) -> None:
    source = (
        f"def produce(n):\n{body}"
        "def entry():\n    iterator = produce(71)\n"
        "    for unused in iterator:\n        break\n"
        "    for value in iterator:\n        return (value,)[0]\n"
        "    return 'empty'\nobserved = entry()\n"
    )
    mode = InterprocSliceMode.BOUNDED_INLINE_PLUS_SUMMARIES
    assert _public_iteration_query(tmp_path, source, mode, expected)[1]


@pytest.mark.parametrize("mode", tuple(InterprocSliceMode))
def test_sliced_production_chain_reaches_the_native_position_only_leaf(
    tmp_path: Path, mode: InterprocSliceMode
) -> None:
    path = tmp_path / "example.py"
    path.write_text(
        "def leaf(value, /): return value\n"
        "def relay(value, /): return leaf(value)\n"
        "def entry(): return relay(19)\n"
        "result = entry()\n",
        encoding="utf-8",
    )
    assert run_path(str(path))["result"] == 19
    metrics = InMemoryTelemetryRecorder()
    session, summary = _entry_call(tmp_path, mode, chain_metrics=metrics)
    if mode is InterprocSliceMode.ROOT_SCOPE_ONLY:
        assert summary.target_slot_val.omega_open and not metrics.events()
        return
    value = summary.target_slot_val
    assert value.is_closed_exact()
    assert {session.intern.get_atom(AtomId(atom)).const_val for atom in value.v_exact} == {19}
    assert {dict(event.counters)["chain_hops"] for event in metrics.events()} == {1, 2}


@pytest.mark.parametrize("mode", tuple(InterprocSliceMode))
def test_nested_calls_preserve_escaping_dictionaries_and_write_origins(
    tmp_path: Path, mode: InterprocSliceMode
) -> None:
    path = tmp_path / "example.py"
    path.write_text(
        "def driver(): return 7\n"
        "def choose(registry, item):\n"
        "    registry['chosen'] = item\n    return {'factory': item}\n"
        "def make(registry, item): return choose(registry, item)\n"
        "def entry():\n"
        "    registry = {}\n    exported = make(registry, driver)\n"
        "    return registry['chosen'], exported['factory']\n"
        "result = entry()\n",
        encoding="utf-8",
    )
    native = run_path(str(path))
    assert all(value is native["driver"] for value in native["result"])
    output, result = _entry_call(tmp_path, mode)
    if mode is InterprocSliceMode.ROOT_SCOPE_ONLY:
        assert result.target_slot_val.omega_open and not result.visible_write_events
        return
    _, without_source = _entry_call(tmp_path, mode, retain_source=False)
    assert without_source.target_slot_val.omega_open
    assert result.target_slot_val.is_closed_exact()
    (normal,) = result.branch_summaries
    assert normal.exit_channel == "Norm"
    (atom,) = normal.return_val.v_exact
    shape = normal.out_state.tuple_map.get(AtomId(atom))
    assert shape is not None
    (row,) = shape.exact_alts
    driver = output.sym_index.resolve_qualname("example.driver")
    assert driver is not None
    expected = ProductLatticeVal.from_exact_atom(driver)
    assert row.elems == (expected, expected) and len(normal.out_state.dict_map) == 2
    ((event, written),) = result.write_event_sources.items()
    assert result.visible_write_events == {event} and written == expected


def test_call_exception_commits_callee_write_before_entering_handler(tmp_path: Path) -> None:
    path = tmp_path / "example.py"
    path.write_text(
        "def risk(registry):\n    registry['key'] = 'committed'\n    return 1 // 0\n"
        "def entry():\n    registry = {}\n    try:\n        risk(registry)\n"
        "    except ZeroDivisionError:\n        return registry['key']\n"
        "    return 'unexpected'\nresult = entry()\n",
        encoding="utf-8",
    )
    assert run_path(str(path))["result"] == "committed"
    output, result = _entry_call(tmp_path)
    (caught,) = (branch for branch in result.branch_summaries if branch.exit_channel == "Norm")
    assert caught.return_val.is_closed_exact()
    assert {output.intern.get_atom(AtomId(a)).const_val for a in caught.return_val.v_exact} == {
        "committed"
    }
    assert len(result.visible_write_events) == 1


@pytest.mark.parametrize(
    "replacement",
    ["value.__code__ = replacement.__code__", 'omitted: exec("value = replacement")'],
)
def test_a_replaced_function_body_does_not_reuse_its_old_summary(
    tmp_path: Path, replacement: str
) -> None:
    path = tmp_path / "example.py"
    path.write_text(
        "def value(): return ('old',)\ndef replacement(): return ('new',)\n"
        f"{replacement}\ndef entry(): return value()[0]\nresult = entry()\n",
        encoding="utf-8",
    )
    assert run_path(str(path))["result"] == "new"
    _, result = _entry_call(tmp_path)
    assert result.target_slot_val.omega_open


@pytest.mark.parametrize("initial", ["[]", "[13, 31]"])
def test_source_native_list_accumulation_is_visible_through_the_prior_alias(
    tmp_path: Path, initial: str
) -> None:
    source = (
        "list = tuple = None\n"
        "def entry():\n"
        f"    acc = {initial}\n"
        "    alias = acc\n"
        "    acc += ()\n"
        "    acc += (17,)\n"
        "    acc += (29, 41)\n"
        "    alias[-2] = 47\n"
        "    return acc[-2]\n"
        "observed = entry()\n"
    )
    mode = InterprocSliceMode.BOUNDED_INLINE_PLUS_SUMMARIES
    assert _public_iteration_query(tmp_path, source, mode, 47) == ({47}, False)


def test_source_user_list_override_does_not_mutate_the_old_alias(tmp_path: Path) -> None:
    source = (
        "class list:\n"
        "    def __iadd__(self, rhs):\n"
        "        return [89]\n"
        "    def __getitem__(self, index):\n"
        "        return 13\n"
        "def entry():\n"
        "    acc = list()\n"
        "    alias = acc\n"
        "    acc += (17,)\n"
        "    return alias[0]\n"
        "observed = entry()\n"
    )
    mode = InterprocSliceMode.BOUNDED_INLINE_PLUS_SUMMARIES
    values, open_value = _public_iteration_query(tmp_path, source, mode, 13)
    assert 17 not in values and (open_value or values == {13})


def test_real_append_and_inplace_add_share_ordered_local_writes(tmp_path: Path) -> None:
    source = (
        "def entry():\n"
        "    acc = []\n"
        "    alias = acc\n"
        "    acc.append(13)\n"
        "    working = acc\n"
        "    working += (17,)\n"
        "    alias.append(23)\n"
        "    return acc[2]\n"
        "observed = entry()\n"
    )
    path = tmp_path / "fixture.py"
    path.write_text(source, encoding="utf-8")
    assert run_path(str(path))["observed"] == 23
    session = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    symbols, solver, intern = session.sym_index, session.pt_solver, session.intern
    (scope,) = (
        unit
        for sid in symbols.scope_ids_in_project()
        if (unit := symbols.get_scope_unit(sid)).qualname == "fixture.entry"
    )
    assert scope.parent_scope_id is not None
    (load,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadSubscr))
    anchor = intern.intern_slot(make_anchor_slot_desc(load.stmt_id))
    cut = MethodSafeBackwardSlicer().extract_slice(
        scope.scope_id, load.stmt_id, anchor, symbols, solver, intern
    )
    before = solver.call_edges()
    summary = LocalAbstractInterpreter().interpret_slice(
        cut,
        anchor,
        symbols,
        solver,
        intern,
        session.norm,
        module_trees={scope.parent_scope_id: ast.parse(source)},
    )
    assert not cut.is_truncated and solver.call_edges() == before
    assert summary.target_slot_val.is_closed_exact()
    (item,) = summary.target_slot_val.v_exact
    assert intern.get_atom(AtomId(item)).const_val == 23
    calls = [stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt | ops.IRAugAssign)]
    assert len(calls) == 3
    assert summary.visible_write_events == {WriteEventId(stmt.stmt_id) for stmt in calls}
    (branch,) = tuple(item for item in summary.branch_summaries if item.exit_channel == "Norm")
    writes = sorted(branch.out_state.heap_ver_map.items())
    assert [field.key_name for field, _ in writes] == ["0", "1", "2"]
    assert len({field.owner_atom for field, _ in writes}) == 1
    assert [events.to_tuple() for _, (_, events) in writes] == [
        (WriteEventId(stmt.stmt_id),) for stmt in calls
    ]


@pytest.mark.parametrize("level", list(ScalarDomainLevel))
@pytest.mark.parametrize("captured", [False, True])
def test_public_string_format_uses_the_actual_bound_receiver(
    tmp_path: Path, level: ScalarDomainLevel, captured: bool
) -> None:
    invocation = "    out = 'open_{}_end'.format(name)\n"
    if captured:
        invocation = (
            "    template = 'open_{}_end'\n"
            "    saved = template.format\n"
            "    alias = saved\n"
            "    template = 'new_{}_end'\n"
            "    saved = 'other_{}_end'.format\n"
            "    out = alias(name)\n"
        )
    path = tmp_path / "fixture.py"
    path.write_text(
        "def entry():\n    name = 'door'\n"
        + invocation
        + "    return (out,)[0]\nobserved = entry()\n",
        encoding="utf-8",
    )
    assert run_path(str(path))["observed"] == "open_door_end"
    options = AbstractInterpOptions(scalar_domain_level=level)
    orchestrator = DemandDrivenOrchestrator()
    cold = orchestrator.run_project(str(tmp_path), ai_opts=options, enable_local_refine=False)
    output = orchestrator.run_project(str(tmp_path), ai_opts=options)
    units = map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project())
    (scope,) = (scope for scope in units if scope.qualname == "fixture.entry")
    (call,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt))
    (result,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadSubscr))
    for stmt in (call, result):
        value = output.refined_queries.get(stmt.stmt_id)
        assert value is not None
        (atom,) = value.v_exact
        desc = output.intern.get_atom(AtomId(atom))
        assert value.is_closed_exact()
        if level is ScalarDomainLevel.ATOMS_ONLY:
            assert desc.kind is AtomKind.STR_TOP
        else:
            assert (desc.kind, desc.const_val) == (AtomKind.CONST_STR, "open_door_end")
    loads = [stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadAttr)]
    for load, expected in zip(
        loads, ("open_{}_end", "other_{}_end") if captured else ("open_{}_end",), strict=True
    ):
        value = output.refined_queries.get(load.stmt_id)
        assert value is not None
        (atom,) = value.v_exact
        desc = output.intern.get_atom(AtomId(atom))
        assert value.is_closed_exact() and desc.alloc_stmt_id == load.stmt_id
        assert desc.kind is AtomKind.BUILTIN_FUNC and desc.qualname == "builtins.str.format"
        assert desc.receiver_atom is not None
        assert output.intern.get_atom(desc.receiver_atom).const_val == expected

    anchor = output.intern.intern_slot(make_call_target_slot_desc(call.stmt_id))
    raw = output.pt_solver.get_slot_val(anchor)
    assert raw.omega_open and not raw.v_exact
    assert call.stmt_id not in output.call_target_refinements and not output.mode_a_overlays
    client = CallGraphClient()
    assert client.extract_call_graph(output) == client.extract_call_graph(cold)
    assert client.caller_open_boundaries(output)["fixture.entry"]


@pytest.mark.parametrize(
    ("expression", "native"),
    [
        ("'tag_{name}'.format(name='door')", "tag_door"),
        ("'tag_{}'.format(*('door',))", "tag_door"),
        ("'tag_{}'.format('door', 'unused')", "tag_door"),
        ("'tag_{:>6}'.format('door')", "tag_  door"),
        ("'tag_{{{}}}'.format('door')", "tag_{door}"),
    ],
)
def test_public_string_format_keeps_unmodeled_call_open(
    tmp_path: Path, expression: str, native: str
) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(
        f"def entry():\n    out = {expression}\n    return (out,)[0]\nobserved = entry()\n",
        encoding="utf-8",
    )
    assert run_path(str(path))["observed"] == native
    output = DemandDrivenOrchestrator().run_project(str(tmp_path))
    units = map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project())
    (scope,) = (scope for scope in units if scope.qualname == "fixture.entry")
    (call,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt))
    value = output.refined_queries.get(call.stmt_id)
    assert value is not None and value.omega_open and not value.v_exact
    assert CallGraphClient().caller_open_boundaries(output)["fixture.entry"]


def test_public_string_format_retains_unknown_parameter_format_protocol(tmp_path: Path) -> None:
    path = tmp_path / "fixture.py"
    path.write_text(
        "events = []\n"
        "class Hook:\n"
        "    def __format__(self, spec):\n"
        "        events.append(spec)\n"
        "        return 'own'\n"
        "def entry(name):\n"
        "    out = 'tag_{}'.format(name)\n"
        "    return (out,)[0]\n"
        "first = entry('door')\n"
        "observed = entry(Hook())\n",
        encoding="utf-8",
    )
    native = run_path(str(path))
    assert (native["first"], native["observed"], native["events"]) == ("tag_door", "tag_own", [""])
    output = DemandDrivenOrchestrator().run_project(str(tmp_path))
    units = map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project())
    (scope,) = (scope for scope in units if scope.qualname == "fixture.entry")
    (load,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRLoadAttr))
    (call,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRCallStmt))
    binding = output.refined_queries.get(load.stmt_id)
    assert binding is not None
    (method,) = (output.intern.get_atom(AtomId(atom)) for atom in binding.v_exact)
    assert (method.kind, method.qualname) == (AtomKind.BUILTIN_FUNC, "builtins.str.format")
    result = output.refined_queries.get(call.stmt_id)
    assert result is not None and result.omega_open and not result.v_exact
    assert CallGraphClient().caller_open_boundaries(output)["fixture.entry"]
