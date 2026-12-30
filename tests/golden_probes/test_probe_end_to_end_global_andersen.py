"""Compare global-only call evidence with native project fixtures."""

from __future__ import annotations

import ast
import subprocess
import sys
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import patch

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.graph.cfg_model import ScopeId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.global_base.call_bind_processor import BindingErrorKind, CallBindingError
from pythonstan.tcb_core.global_base.constraint_builder import ConservativeConstraintBuilder
from pythonstan.tcb_core.global_base.incremental_solver import (
    CallSiteEvidence,
    DependencyFingerprint,
    IncrementalPointsToSolver,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.local_refine.backward_slicer import MethodSafeBackwardSlicer
from pythonstan.tcb_core.options import EntryPointDiscoveryMode, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import (
    AnalysisSession,
    DemandDrivenOrchestrator,
    SessionOutput,
)

_SOURCE_CALLS = PointerAnalysisOptions(
    entry_point_discovery=EntryPointDiscoveryMode.MODULE_TOP_ONLY
)


@pytest.mark.parametrize("mixed", [False, True])
def test_unittest_hint_keeps_bound_dispatch_heuristic(tmp_path: Path, mixed: bool) -> None:
    source = """\
import unittest

class Sample(unittest.TestCase):
    def helper(self):
        print('loader')

    def test_call(self):
        self.helper()
"""
    if mixed:
        source += """\

class Independent:
    def helper(self):
        print('direct')

Sample.test_call(Independent())
"""
    (tmp_path / "probe.py").write_text(source, encoding="utf-8")
    native = _native_output(
        tmp_path,
        "import io, unittest, probe; "
        "runner = unittest.TextTestRunner(stream=io.StringIO()); "
        "tests = unittest.defaultTestLoader.loadTestsFromTestCase(probe.Sample); "
        "assert runner.run(tests).wasSuccessful()",
    )
    assert native.splitlines() == (["direct", "loader"] if mixed else ["loader"])
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, enable_backfill=False, enable_smt=False
    )
    solver, index, intern = output.pt_solver, output.sym_index, output.intern
    units = map(index.get_scope_unit, index.scope_ids_in_project())
    scopes = {unit.qualname: unit for unit in units}
    caller = scopes["probe.Sample.test_call"]
    (site,) = (stmt for stmt in caller.stmts if isinstance(stmt, ir.IRCallStmt))
    value = solver.get_slot_val(intern.intern_slot(ids.make_call_target_slot_desc(site.stmt_id)))
    assert value.omega_open and solver.call_site_evidence(caller.scope_id, site.stmt_id) == (
        CallSiteEvidence(False, True)
    )
    exact = {intern.get_atom(ids.AtomId(i)).qualname for i in value.v_exact}
    heuristic = {intern.get_atom(ids.AtomId(i)).qualname for i in value.v_heur}
    assert exact == ({"probe.Independent.helper"} if mixed else set())
    assert heuristic == {"probe.Sample.helper"}
    helper = scopes["probe.Sample.helper"]
    param = intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.PARAM, helper.scope_id, "self"))
    assert not solver.get_slot_val(param).v_exact and solver.get_slot_val(param).v_heur
    graph = CallGraphClient()
    assert graph.caller_open_boundaries(output)[caller.qualname]
    exported = {
        (edge.callee_qualname, edge.provenance)
        for edge in graph.extract_call_graph(output)
        if edge.caller_scope == caller.qualname
    }
    expected = {("probe:Sample.helper", "HeuristicSeed")}
    if mixed:
        expected.add(("probe:Independent.helper", "Exact"))
    assert exported == expected


def _native_output(root: Path, source: str) -> str:
    native = subprocess.run(
        [sys.executable, "-c", source], cwd=root, check=True, capture_output=True, text=True
    )
    return native.stdout.strip()


def _module(analysis: AnalysisSession | SessionOutput) -> ir.IRScopeUnit:
    return next(
        unit
        for unit in map(
            analysis.sym_index.get_scope_unit, analysis.sym_index.scope_ids_in_project()
        )
        if unit.qualname == "probe"
    )


def _classes(analysis: AnalysisSession | SessionOutput, name: str) -> set[str | None]:
    root = _module(analysis)
    slot = analysis.intern.intern_slot(ids.make_var_slot_desc(root.scope_id, name))
    value = analysis.pt_solver.get_slot_val(slot)
    return {analysis.intern.get_atom(ids.AtomId(atom)).class_qualname for atom in value.v_exact}


def _iteration_source(
    tmp_path: Path, source: str, expected: str
) -> tuple[SessionOutput, ir.IRScopeUnit, ids.SlotId]:
    path = tmp_path / "probe.py"
    path.write_text(source, encoding="utf-8")
    assert _native_output(tmp_path, "from probe import observed; print(observed)") == expected
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_smt=False, enable_backfill=False, pointer_opts=_SOURCE_CALLS
    )
    index = output.sym_index
    scopes = {
        unit.qualname: unit for unit in map(index.get_scope_unit, index.scope_ids_in_project())
    }
    body = scopes["probe.produce"]
    yielded = output.intern.intern_slot(
        ids.SlotDescriptor(ids.SlotKind.RET, body.scope_id, "yield")
    )
    return output, scopes["probe.entry"], yielded


@pytest.mark.parametrize(
    ("extra_yield", "last_call", "expected"),
    [
        ("    yield 'later'\n", "next(iterator)", "later"),
        ("", "next(iterator, 'exhausted')", "exhausted"),
    ],
)
def test_explicit_builtin_iteration_reaches_the_real_generator_producer(
    tmp_path: Path, extra_yield: str, last_call: str, expected: str
) -> None:
    source = (
        f"def produce(n):\n    yield n\n{extra_yield}"
        "def entry():\n    iterator = iter(produce(71))\n    next(iterator)\n"
        f"    return ({last_call},)[0]\nobserved = entry()\n"
    )
    output, entry, yielded = _iteration_source(tmp_path, source, expected)
    view, index, intern = output.pt_solver, output.sym_index, output.intern
    (create,) = (
        stmt for stmt in entry.stmts if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "iter"
    )
    (advance,) = (
        stmt
        for stmt in entry.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "next" and stmt.target is not None
    )
    initialized = intern.intern_slot(ids.make_anchor_slot_desc(create.stmt_id))
    advanced = intern.intern_slot(ids.make_anchor_slot_desc(advance.stmt_id))
    assert yielded not in view.incoming_producers(initialized)
    assert yielded in view.incoming_producers(advanced)
    assert view.get_slot_val(advanced).omega_open
    assert any(
        intern.get_atom(ids.AtomId(atom)).kind is ids.AtomKind.GENERATOR
        for atom in view.get_slot_val(initialized).v_exact
    )
    (load,) = (stmt for stmt in entry.stmts if isinstance(stmt, ir.IRLoadSubscr))
    target = intern.intern_slot(ids.make_anchor_slot_desc(load.stmt_id))
    cut = MethodSafeBackwardSlicer().extract_slice(
        entry.scope_id, load.stmt_id, target, index, view, intern
    )
    generator_scope = ScopeId(intern.get_slot(yielded).owner_id)
    assert not cut.is_truncated and generator_scope in cut.included_scopes
    result = output.refined_queries.get(load.stmt_id)
    assert result is not None and result.is_closed_exact()
    assert {intern.get_atom(ids.AtomId(atom)).const_val for atom in result.v_exact} == {expected}


@pytest.mark.parametrize(
    ("preamble", "value", "expected"),
    [
        ("def next(iterator): return 'shadowed'\n", "next(iterator)", "shadowed"),
        ("", "next(*(iterator,))", "generator"),
        ("def give(): return 'sentinel-iterator'\n", "next(iter(give, None))", "sentinel-iterator"),
    ],
)
def test_unproved_builtin_dispatch_adds_no_generator_yield_dependency(
    tmp_path: Path, preamble: str, value: str, expected: str
) -> None:
    source = (
        f"{preamble}def produce():\n    yield 'generator'\n"
        f"def entry():\n    iterator = produce()\n    return {value}\nobserved = entry()\n"
    )
    output, entry, yielded = _iteration_source(tmp_path, source, expected)
    (call,) = (
        stmt for stmt in entry.stmts if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "next"
    )
    result = output.intern.intern_slot(ids.make_anchor_slot_desc(call.stmt_id))
    assert yielded not in output.pt_solver.incoming_producers(result)


def test_reentrant_generator_advance_keeps_global_iteration_open(tmp_path: Path) -> None:
    source = (
        "def produce():\n    next(iterator)\n    yield 'not delivered'\n"
        "def entry():\n    global iterator\n    iterator = produce()\n"
        "    try:\n        return next(iterator)\n"
        "    except ValueError:\n        return 'reentrant error'\n"
        "observed = entry()\n"
    )
    output, entry, _ = _iteration_source(tmp_path, source, "reentrant error")
    (call,) = (
        stmt for stmt in entry.stmts if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "next"
    )
    result = output.intern.intern_slot(ids.make_anchor_slot_desc(call.stmt_id))
    assert output.pt_solver.get_slot_val(result).omega_open


@pytest.mark.parametrize("typed", (False, True))
def test_contextmanager_enters_on_the_yield_channel(tmp_path: Path, typed: bool) -> None:
    source = (
        "from contextlib import contextmanager as manager\n"
        "class Conn:\n    def query(self): return 'observed query'\n"
        "@manager\ndef db(connection):\n    yield connection\n    return 'return channel'\n"
        "active = db(Conn())\n"
        "with active as connection:\n    observed = connection.query()\n"
    )
    path = tmp_path / "probe.py"
    path.write_text(source, encoding="utf-8")
    assert (
        _native_output(tmp_path, "from probe import observed; print(observed)") == "observed query"
    )
    analysis: AnalysisSession | SessionOutput
    if typed:
        tree = ast.parse(source)
        tac = TACLoweringPass(str(path)).lower_module(tree)
        scopes, cfgs = IRAndCFGBuilder(typed_context_protocol=True).build_module(
            str(path), "probe", source, tac
        )
        assert any(isinstance(stmt, ops.IRWithEnter) for stmt in scopes[0].stmts)
        analysis = AnalysisSession(scopes, cfgs, module_trees={scopes[0].scope_id: tree})
        solver = analysis.pt_solver
        solver.load_constraints(
            ConservativeConstraintBuilder().build_project_constraints(
                scopes, analysis.sym_index, analysis.intern, analysis.norm
            )
        )
        solver.solve_to_fixpoint()
    else:
        builder = partial(IRAndCFGBuilder, typed_context_protocol=False)
        with patch("pythonstan.frontend.ir_cfg_builder.IRAndCFGBuilder", builder):
            analysis = DemandDrivenOrchestrator().run_project(
                str(tmp_path), enable_local_refine=False
            )
        client = CallGraphClient()
        assert any(
            edge.callee_qualname == "probe:Conn.query"
            for edge in client.extract_call_graph(analysis)
        )
        assert client.caller_open_boundaries(analysis)["probe"]
    assert "contextlib._GeneratorContextManager" in _classes(analysis, "active")
    assert _classes(analysis, "connection") == {"probe.Conn"}
    edges = analysis.pt_solver.call_edges()
    assert any(edge.callee_qualname == "probe.Conn.query" for edge in edges)
    assert any(
        edge.callee_qualname == "contextlib._GeneratorContextManager.__enter__" for edge in edges
    )


def test_typed_with_bypasses_instance_shadow_but_explicit_lookup_uses_it(tmp_path: Path) -> None:
    (tmp_path / "probe.py").write_text(
        "def spoof(): return 22\n"
        "class Resource:\n"
        "    def __enter__(self): return 11\n"
        "    def __exit__(self, typ, exc, tb): return False\n"
        "def implicit(resource):\n"
        "    with resource as result: return result\n"
        "def explicit(resource): return resource.__enter__()\n"
        "resource = Resource()\nresource.__enter__ = spoof\n"
        "observed = (implicit(resource), explicit(resource))\n",
        encoding="utf-8",
    )
    assert _native_output(tmp_path, "from probe import observed; print(observed)") == "(11, 22)"
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    edges = {(edge.caller_scope, edge.callee_qualname) for edge in output.pt_solver.call_edges()}
    assert {
        ("probe.implicit", "probe.Resource.__enter__"),
        ("probe.implicit", "probe.Resource.__exit__"),
        ("probe.explicit", "probe.spoof"),
    } <= edges
    assert ("probe.implicit", "probe.spoof") not in edges


def test_constructor_admits_builtin_property_and_keeps_shadowed_decorator_open(
    tmp_path: Path,
) -> None:
    probe = tmp_path / "probe.py"
    source = (
        "class Resource:\n"
        "    def __init__(self): pass\n"
        "    @property\n    def label(self): return 'native resource'\n"
        "observed = Resource()\n"
    )
    probe.write_text(source, encoding="utf-8")
    assert _native_output(tmp_path, "from probe import observed; print(observed.label)") == (
        "native resource"
    )
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    assert _classes(output, "observed") == {"probe.Resource"}
    assert any(
        edge.callee_qualname == "probe.Resource.__init__" for edge in output.pt_solver.call_edges()
    )

    for shadow in (
        "def property(getter): return getter\n",
        "def passthrough(getter): return getter\nexec('property = passthrough')\n",
    ):
        probe.write_text(shadow + source, encoding="utf-8")
        assert _native_output(tmp_path, "from probe import observed; print(observed.label())") == (
            "native resource"
        )
        output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
        assert not _classes(output, "observed")
        module = _module(output)
        constructor = next(
            stmt
            for stmt in module.stmts
            if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "Resource"
        )
        evidence = output.pt_solver.call_site_evidence(module.scope_id, constructor.stmt_id)
        assert evidence.opaque_effect


def test_project_shadow_of_contextlib_does_not_allocate_a_stdlib_wrapper(tmp_path: Path) -> None:
    (tmp_path / "contextlib.py").write_text(
        "def contextmanager(fn): return lambda: 42\n", encoding="utf-8"
    )
    (tmp_path / "probe.py").write_text(
        "from contextlib import contextmanager\n"
        "@contextmanager\ndef db(): yield 'ignored'\n"
        "observed = db()\n",
        encoding="utf-8",
    )
    native = subprocess.run(
        [sys.executable, "-S", "-c", "from probe import observed; print(observed)"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    assert native.stdout.strip() == "42"
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    assert "contextlib._GeneratorContextManager" not in _classes(output, "observed")


def test_typed_for_resolves_the_method_of_an_actual_yielded_instance(tmp_path: Path) -> None:
    (tmp_path / "probe.py").write_text(
        "class Item:\n    def query(self): return 'yielded item'\n"
        "def items():\n    yield Item()\n    return 'generator result'\n"
        "def observe():\n"
        "    for item in items():\n        return item.query()\n"
        "observed = observe()\n",
        encoding="utf-8",
    )
    assert _native_output(tmp_path, "from probe import observed; print(observed)") == "yielded item"
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    caller = "probe.observe"
    edges = {
        edge.callee_qualname
        for edge in output.pt_solver.call_edges()
        if edge.caller_scope == caller
    }
    assert {
        "builtins.generator.__iter__",
        "builtins.generator.__next__",
        "probe.Item.query",
    } <= edges
    client = CallGraphClient()
    assert any(
        edge.caller_scope == caller and edge.callee_qualname == "probe:Item.query"
        for edge in client.extract_call_graph(output)
    )
    assert client.caller_open_boundaries(output)[caller]


def test_contextmanager_unknown_exit_keeps_the_exception_path_open(tmp_path: Path) -> None:
    (tmp_path / "probe.py").write_text(
        "from contextlib import contextmanager\n"
        "@contextmanager\ndef db():\n    yield 1\n    yield 2\n"
        "with db() as observed: pass\n",
        encoding="utf-8",
    )
    native = _native_output(
        tmp_path, "try:\n import probe\nexcept RuntimeError as exc:\n print(str(exc))"
    )
    assert native == "generator didn't stop"
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    assert _classes(output, "observed") == set()
    assert CallGraphClient().caller_open_boundaries(output)["probe"]


def test_asynchronous_context_wrapper_stays_open_in_the_sync_bridge(tmp_path: Path) -> None:
    (tmp_path / "probe.py").write_text(
        "from contextlib import asynccontextmanager\n"
        "@asynccontextmanager\nasync def db(): yield 1\n"
        "active = db()\n",
        encoding="utf-8",
    )
    native = _native_output(tmp_path, "from probe import active; print(type(active).__name__)")
    assert native == "_AsyncGeneratorContextManager"
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    assert "contextlib._GeneratorContextManager" not in _classes(output, "active")
    assert CallGraphClient().caller_open_boundaries(output)["probe"]


def test_global_only_cross_package_reexport_retains_closed_internal_calls(tmp_path: Path) -> None:
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("from .core import run\n", encoding="utf-8")
    (package / "core.py").write_text(
        "def handler(): return 'native result'\ndef run(): return handler()\n", encoding="utf-8"
    )
    (tmp_path / "entry.py").write_text("from pkg import run\nobserved = run()\n", encoding="utf-8")
    assert (
        _native_output(tmp_path, "from entry import observed; print(observed)") == "native result"
    )
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, pointer_opts=_SOURCE_CALLS
    )
    solver = output.pt_solver
    assert isinstance(solver, IncrementalPointsToSolver)
    assert {(edge.caller_scope, edge.callee_qualname) for edge in solver.call_edges()} == {
        ("entry", "pkg.core.run"),
        ("pkg.core.run", "pkg.core.handler"),
    }
    units = tuple(map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project()))
    targets = [unit for unit in units if unit.qualname in {"pkg.core.run", "pkg.core.handler"}]
    assert len(targets) == 2 and all(
        solver.is_all_callers_closed(unit.scope_id) for unit in targets
    )


def test_open_return_effect_does_not_erase_exact_callee_identity(tmp_path: Path) -> None:
    (tmp_path / "entry.py").write_text(
        "def fails():\n    raise\ntry:\n    observed = fails()\nexcept RuntimeError:\n    pass\n",
        encoding="utf-8",
    )
    assert _native_output(tmp_path, "import entry; print(hasattr(entry, 'observed'))") == "False"
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, pointer_opts=_SOURCE_CALLS
    )
    solver = output.pt_solver
    assert isinstance(solver, IncrementalPointsToSolver)
    units = tuple(map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project()))
    root = next(unit for unit in units if unit.kind is ir.ScopeKind.MODULE)
    function = next(unit for unit in units if unit.qualname == "entry.fails")
    call = next(stmt for stmt in root.stmts if isinstance(stmt, ir.IRCallStmt))
    result = output.intern.intern_slot(ids.make_anchor_slot_desc(call.stmt_id))
    assert solver.get_slot_val(result).omega_open
    assert solver.call_site_evidence(root.scope_id, call.stmt_id) == CallSiteEvidence(True, False)
    assert solver.is_all_callers_closed(function.scope_id)


_CALLER_CENSUS_SOURCE = """\
def identity(value):
    return value

def dormant():
    return 99

class Unused:
    pass

left = identity(17)
right = identity(23)
"""


@pytest.mark.parametrize(
    ("mode", "tail", "expected"),
    [
        (EntryPointDiscoveryMode.MODULE_TOP_ONLY, "", 1),
        (EntryPointDiscoveryMode.FRAMEWORK_AWARE_ROOTS, "", 0),
        (EntryPointDiscoveryMode.MODULE_TOP_ONLY, "print('opaque call effect')\n", 0),
    ],
)
def test_closed_function_census_matches_solved_caller_evidence(
    tmp_path: Path, mode: EntryPointDiscoveryMode, tail: str, expected: int
) -> None:
    (tmp_path / "probe.py").write_text(_CALLER_CENSUS_SOURCE + tail, encoding="utf-8")
    native = _native_output(tmp_path, "from probe import left, right; print(left, right)")
    assert native.splitlines()[-1] == "17 23"
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_local_refine=False,
        pointer_opts=replace(_SOURCE_CALLS, entry_point_discovery=mode),
    )
    units = {
        output.sym_index.get_scope_unit(sid).qualname: sid
        for sid in output.sym_index.scope_ids_in_project()
    }
    solver = output.pt_solver
    assert len(solver.callers_of_scope(units["probe.identity"])) == 2
    assert solver.is_all_callers_closed(units["probe"])
    assert not solver.is_all_callers_closed(units["probe.dormant"])
    assert not solver.is_all_callers_closed(units["probe.Unused"])
    assert solver.is_all_callers_closed(units["probe.identity"]) == bool(expected)
    assert solver.closed_function_count() == expected
    solver.solve_to_fixpoint()
    assert solver.closed_function_count() == expected


def test_closed_function_census_does_not_reuse_stale_evidence_after_cutoff(tmp_path: Path) -> None:
    limit = 1_000
    (tmp_path / "probe.py").write_text(_CALLER_CENSUS_SOURCE, encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_local_refine=False,
        pointer_opts=replace(_SOURCE_CALLS, max_solver_steps=limit),
    )
    module = _module(output).scope_id
    solver = output.pt_solver
    assert solver.closed_function_count() == 1

    value = ProductLatticeVal.from_exact_atom(ids.NONE_ATOM_ID)
    for index in range(limit + 1):
        slot = output.intern.intern_slot(ids.make_var_slot_desc(module, f"unsettled{index}"))
        solver.add_base_fact(slot, value)
    assert solver.closed_function_count() == 0
    assert solver.solve_to_fixpoint() == limit
    assert not solver.is_all_callers_closed(module)
    assert solver.closed_function_count() == 0


def test_global_mro_uses_native_c3_order_from_solved_ordered_bases(tmp_path: Path) -> None:
    (tmp_path / "entry.py").write_text(
        "class Root: pass\nclass Left(Root): pass\nclass Right(Root): pass\n"
        "class Diamond(Left, Right): pass\n",
        encoding="utf-8",
    )
    native = _native_output(
        tmp_path,
        "from entry import Diamond; print(','.join(cls.__name__ for cls in Diamond.__mro__))",
    )
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    solver = output.pt_solver
    assert isinstance(solver, IncrementalPointsToSolver)
    diamond = output.sym_index.resolve_qualname("entry.Diamond")
    assert diamond is not None
    solved = ",".join(
        output.intern.get_atom(atom).qualname.rpartition(".")[2]
        for atom in solver.resolve_class_mro(diamond)
    )
    assert solved == native == "Diamond,Left,Right,Root,object"


def test_public_default_handler_edge_matches_native_execution(tmp_path: Path) -> None:
    (tmp_path / "probe.py").write_text(
        "class DefaultHandler:\n    def go(self): return 'native result'\n"
        "def run(h=DefaultHandler()):\n    return h.go()\n"
        "observed = run()\n",
        encoding="utf-8",
    )
    assert (
        _native_output(tmp_path, "from probe import observed; print(observed)") == "native result"
    )
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    edges = {
        (edge.caller_scope, edge.callee_qualname)
        for edge in CallGraphClient().extract_call_graph(output)
    }
    assert ("probe.run", "probe:DefaultHandler.go") in edges


def test_public_constructor_runs_m59_binding_and_passes_fields_to_method(tmp_path: Path) -> None:
    (tmp_path / "probe.py").write_text(
        "def handle(): return 'constructor callback'\n"
        "class DefaultHandler:\n"
        "    def __init__(self, callback=handle): self.callback = callback\n"
        "    def go(self): return self.callback()\n"
        "def run(h=DefaultHandler()): return h.go()\n"
        "observed = run()\n",
        encoding="utf-8",
    )
    native = _native_output(tmp_path, "from probe import observed; print(observed)")
    assert native == "constructor callback"
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, pointer_opts=_SOURCE_CALLS
    )
    solver = output.pt_solver
    assert isinstance(solver, IncrementalPointsToSolver)
    scopes = {
        unit.qualname: unit
        for unit in map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project())
    }
    ctor, root = scopes["probe.DefaultHandler.__init__"], scopes["probe"]
    ((caller, site),) = solver.callers_of_scope(ctor.scope_id)
    assert caller == root.scope_id
    native_site = next(stmt for stmt in root.stmts if stmt.stmt_id == site)
    assert isinstance(native_site, ir.IRCallStmt) and native_site.span.start_line == 5
    self_slot = output.intern.intern_slot(
        ids.SlotDescriptor(ids.SlotKind.PARAM, ctor.scope_id, "self")
    )
    (instance,) = map(ids.AtomId, solver.get_slot_val(self_slot).v_exact)
    assert output.intern.get_atom(instance) == ids.AtomDescriptor(
        ids.AtomKind.INSTANCE, "probe.DefaultHandler", site, "probe.DefaultHandler"
    )
    field = output.intern.intern_slot(
        ids.SlotDescriptor(ids.SlotKind.FIELD_CONST, instance, "callback")
    )
    handle = output.sym_index.resolve_qualname("probe.handle")
    assert handle is not None and solver.get_slot_val(field) == ProductLatticeVal.from_exact_atom(
        handle
    )
    assert {(edge.caller_scope, edge.callee_qualname) for edge in solver.call_edges()} >= {
        ("probe", "probe.DefaultHandler.__init__"),
        ("probe.DefaultHandler.go", "probe.handle"),
    }
    assert {
        (edge.caller_scope, edge.callee_qualname)
        for edge in CallGraphClient().extract_call_graph(output)
    } >= {("probe.DefaultHandler.go", "probe:handle")}


def test_constructor_inherits_init_along_c3_mro(tmp_path: Path) -> None:
    (tmp_path / "probe.py").write_text(
        "class Root:\n    def __init__(self): self.marker = 'root'\n"
        "class Left(Root): pass\n"
        "class Right(Root):\n    def __init__(self): self.marker = 'right'\n"
        "class Diamond(Left, Right): pass\n"
        "observed = Diamond().marker\n",
        encoding="utf-8",
    )
    assert _native_output(tmp_path, "from probe import observed; print(observed)") == "right"
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    solver = output.pt_solver
    assert isinstance(solver, IncrementalPointsToSolver)
    assert {edge.callee_qualname for edge in solver.call_edges()} == {
        "probe.Diamond",
        "probe.Right.__init__",
    }


def test_custom_new_returns_existing_foreign_instance_without_init(tmp_path: Path) -> None:
    (tmp_path / "probe.py").write_text(
        "class Other: pass\n"
        "class Factory:\n"
        "    def __new__(cls, *, value): return value\n"
        "    def __init__(self, *, value): raise AssertionError\n"
        "existing = Other()\n"
        "observed = Factory(value=existing)\n",
        encoding="utf-8",
    )
    native = _native_output(tmp_path, "import probe; print(probe.observed is probe.existing)")
    assert native == "True"
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    solver = output.pt_solver
    assert isinstance(solver, IncrementalPointsToSolver)
    scopes = {
        unit.qualname: unit
        for unit in map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project())
    }
    root, new, init = (
        scopes[name] for name in ("probe", "probe.Factory.__new__", "probe.Factory.__init__")
    )
    value_slots = (
        output.intern.intern_slot(ids.make_var_slot_desc(root.scope_id, name))
        for name in ("observed", "existing")
    )
    observed, existing = map(solver.get_slot_val, value_slots)
    assert observed.v_exact and observed.v_exact == existing.v_exact
    assert observed.omega_open
    cls = output.sym_index.resolve_qualname("probe.Factory")
    cls_slot = output.intern.intern_slot(
        ids.SlotDescriptor(ids.SlotKind.PARAM, new.scope_id, "cls")
    )
    assert cls is not None and solver.get_slot_val(cls_slot) == ProductLatticeVal.from_exact_atom(
        cls
    )
    assert solver.callers_of_scope(new.scope_id) and solver.callers_of_scope(init.scope_id) == ()


@pytest.mark.parametrize("dynamic", ("metaclass", "monkeypatch", "decorator"))
def test_constructor_dispatch_keeps_dynamic_class_paths_open(tmp_path: Path, dynamic: str) -> None:
    source = {
        "metaclass": (
            "class Meta(type):\n    def __call__(cls): return 'replaced'\n"
            "class C(metaclass=Meta):\n    def __init__(self): raise AssertionError\n"
        ),
        "monkeypatch": (
            "class C:\n    def __init__(self): raise AssertionError\n"
            "C.__new__ = staticmethod(lambda cls: 'replaced')\n"
        ),
        "decorator": (
            "def replace(cls): return lambda: 'replaced'\n"
            "@replace\nclass C:\n    def __init__(self): raise AssertionError\n"
        ),
    }
    (tmp_path / "probe.py").write_text(source[dynamic] + "observed = C()\n", encoding="utf-8")
    assert _native_output(tmp_path, "from probe import observed; print(observed)") == "replaced"
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    solver = output.pt_solver
    assert isinstance(solver, IncrementalPointsToSolver)
    scopes = {
        unit.qualname: unit
        for unit in map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project())
    }
    root = scopes["probe"]
    result = output.intern.intern_slot(ids.make_var_slot_desc(root.scope_id, "observed"))
    value = solver.get_slot_val(result)
    assert value.omega_open and not value.v_exact
    assert solver.callers_of_scope(scopes["probe.C.__init__"].scope_id) == ()
    call = next(
        stmt for stmt in root.stmts if isinstance(stmt, ir.IRCallStmt) and stmt.target == "observed"
    )
    assert solver.call_site_evidence(root.scope_id, call.stmt_id) == CallSiteEvidence(False, True)


@pytest.mark.parametrize("body", ("pass", "return 42"))
def test_invalid_initialization_never_publishes_a_normal_instance(
    tmp_path: Path, body: str
) -> None:
    source = f"class C:\n    def __init__(self, *, flag): {body}\n"
    (tmp_path / "probe.py").write_text(
        source + "observed = C()\n" if body == "pass" else source + "observed = C(flag=True)\n",
        encoding="utf-8",
    )
    native = _native_output(tmp_path, "try:\n import probe\nexcept TypeError:\n print('TypeError')")
    assert native == "TypeError"
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    solver = output.pt_solver
    assert isinstance(solver, IncrementalPointsToSolver)
    scopes = {
        unit.qualname: unit
        for unit in map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project())
    }
    root, init = scopes["probe"], scopes["probe.C.__init__"]
    call = next(stmt for stmt in root.stmts if isinstance(stmt, ir.IRCallStmt))
    result = output.intern.intern_slot(ids.make_var_slot_desc(root.scope_id, "observed"))
    if body == "pass":
        error = CallBindingError(BindingErrorKind.MISSING_ARGUMENT, "flag")
        assert solver.call_site_evidence(root.scope_id, call.stmt_id).binding_errors == {error}
        assert solver.get_slot_val(result) == ProductLatticeVal.bottom()
        assert solver.callers_of_scope(init.scope_id) == ()
    else:
        assert solver.get_slot_val(result).omega_open and not solver.get_slot_val(result).v_exact
        assert solver.callers_of_scope(init.scope_id) == ((root.scope_id, call.stmt_id),)


@pytest.mark.parametrize(
    ("invocation", "error"),
    (
        ("f('value')", CallBindingError(BindingErrorKind.MISSING_ARGUMENT, "flag")),
        (
            "f('value', value='again', flag=True)",
            CallBindingError(BindingErrorKind.DUPLICATE_ARGUMENT, "value"),
        ),
    ),
)
def test_native_binding_failure_has_no_normal_solver_flow(
    tmp_path: Path,
    invocation: str,
    error: CallBindingError,
) -> None:
    (tmp_path / "probe.py").write_text(
        "def f(value, *, flag): return value\nresult = " + invocation, encoding="utf-8"
    )
    native = _native_output(tmp_path, "try:\n import probe\nexcept TypeError:\n print('TypeError')")
    assert native == "TypeError"
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, pointer_opts=_SOURCE_CALLS
    )
    solver = output.pt_solver
    assert isinstance(solver, IncrementalPointsToSolver)
    units = tuple(map(output.sym_index.get_scope_unit, output.sym_index.scope_ids_in_project()))
    root = next(unit for unit in units if unit.qualname == "probe")
    function = next(unit for unit in units if unit.qualname == "probe.f")
    call = next(stmt for stmt in root.stmts if isinstance(stmt, ir.IRCallStmt))
    evidence = solver.call_site_evidence(root.scope_id, call.stmt_id)
    assert evidence == CallSiteEvidence(True, False, frozenset({error}))
    result = output.intern.intern_slot(ids.make_var_slot_desc(root.scope_id, "result"))
    parameter = output.intern.intern_slot(
        ids.SlotDescriptor(ids.SlotKind.PARAM, function.scope_id, "value")
    )
    assert (
        solver.get_slot_val(result) == solver.get_slot_val(parameter) == ProductLatticeVal.bottom()
    )
    assert solver.callers_of_scope(function.scope_id) == () and not solver.call_edges()


_FACTORY_FIELD = """\
class Substitute(object):
    def ping(self): return 23

class Resource(object):
    def __init__(self, code): self.code = code
    def ping(self): return self.code
{descriptor}

{factory}

class TestCarrier(object):
    handle = build(17)
    def test_read(self): return self.handle.ping()

{late}
"""
_DIRECT_FACTORY = '''\
def build(code):
    """A docstring survives as a constant statement."""
    return Resource(code)
'''
_MUTABLE_FACTORY = """\
def configure():
    current = Resource
    def build(code): return current(code)
    def retarget():
        nonlocal current
        current = lambda code: Substitute()
    return build, retarget

build, retarget = configure()
retarget()
"""


@pytest.mark.parametrize(
    ("descriptor", "factory", "late", "native", "admitted"),
    [
        ("", _DIRECT_FACTORY, "def inspect(obj, name): return getattr(obj, name)", "17", True),
        (
            "    def __get__(self, obj, owner): return Substitute()",
            _DIRECT_FACTORY,
            "",
            "23",
            False,
        ),
        (
            "",
            _DIRECT_FACTORY,
            "getter = getattr\nsetter = getter(type, '__' + 'setattr__')\n"
            "setter(TestCarrier, 'handle', Substitute())",
            "23",
            False,
        ),
        (
            "",
            _DIRECT_FACTORY,
            "def install(owner, name):\n"
            "    mutate = getattr(owner, name)\n"
            "    mutate(TestCarrier, 'handle', Substitute())\n"
            "install(type, '__set' + 'attr__')",
            "23",
            True,
        ),
        ("", _MUTABLE_FACTORY, "", "23", False),
    ],
    ids=[
        "ordinary",
        "descriptor",
        "reflective-alias",
        "direct-getattr-mutation",
        "mutable-factory-capture",
    ],
)
def test_entry_class_factory_field_uses_only_open_heuristic_evidence(
    tmp_path: Path, descriptor: str, factory: str, late: str, native: str, admitted: bool
) -> None:
    source = _FACTORY_FIELD.format(descriptor=descriptor, factory=factory, late=late)
    (tmp_path / "tests.py").write_text(source, encoding="utf-8")
    assert (
        _native_output(tmp_path, "from tests import TestCarrier; print(TestCarrier().test_read())")
        == native
    )
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, enable_backfill=False, enable_smt=False
    )
    solver, index, intern = output.pt_solver, output.sym_index, output.intern
    scopes = {
        unit.qualname: unit for unit in map(index.get_scope_unit, index.scope_ids_in_project())
    }
    caller = scopes["tests.TestCarrier.test_read"]
    (read,) = (
        stmt
        for stmt in caller.stmts
        if isinstance(stmt, ir.IRLoadAttr) and stmt.attr_name == "handle"
    )
    (call,) = (stmt for stmt in caller.stmts if isinstance(stmt, ir.IRCallStmt))
    read_slot = intern.intern_slot(ids.make_anchor_slot_desc(read.stmt_id))
    field_value = solver.get_slot_val(read_slot)
    callee = solver.get_slot_val(intern.intern_slot(ids.make_call_target_slot_desc(call.stmt_id)))
    native_edges = {
        (edge.callee_qualname, edge.provenance)
        for edge in CallGraphClient().extract_call_graph(output)
        if edge.caller_scope == caller.qualname and edge.callee_qualname.endswith(".ping")
    }
    assert not field_value.v_exact and field_value.omega_open
    assert not callee.v_exact and callee.omega_open
    assert solver.call_site_evidence(caller.scope_id, call.stmt_id) == CallSiteEvidence(False, True)
    assert not solver.is_all_callers_closed(caller.scope_id)
    assert ({"tests.Resource"} if admitted else set()) == {
        intern.get_atom(ids.AtomId(atom)).class_qualname for atom in field_value.v_heur
    }
    assert ({("tests:Resource.ping", "HeuristicSeed")} if admitted else set()) == native_edges
    owner = index.resolve_qualname("tests.TestCarrier")
    assert owner is not None
    published = intern.intern_slot(ids.make_field_slot_desc(owner, "handle"))
    assert not solver.get_slot_val(published).all_known_atoms()
    if admitted:
        (factory_call,) = (
            stmt for stmt in scopes["tests.TestCarrier"].stmts if isinstance(stmt, ir.IRCallStmt)
        )
        factory_target = intern.intern_slot(ids.make_call_target_slot_desc(factory_call.stmt_id))
        assert factory_target in solver.incoming_producers(read_slot)
        assert not solver.class_init_binding_count()
        substitute = index.resolve_qualname("tests.Substitute")
        assert substitute is not None
        cert = ids.CertId(97)
        assert solver.redirect_producer_anchor(
            factory_target,
            scopes["tests.TestCarrier"].scope_id,
            (),
            ProductLatticeVal.from_exact_atom(substitute),
            cert,
            DependencyFingerprint((), frozenset(), 0),
            True,
            True,
        )
        revoked = solver.get_slot_val(read_slot)
        assert revoked.omega_open and not revoked.all_known_atoms()
        solver.invalidate_certificate(cert)
        assert solver.get_slot_val(read_slot) == field_value


_DELETE_FACTORY = """\
class Alternate:
    def __delitem__(self, index): print('alternate')

class Resource:
    def __delitem__(self, index): print('resource')
{member}

{subclass}
def build(): return {allocation}()
def key(): return 0

class TestCarrier:
    handle = build()
    def test_delete(self{param}):
        {body}

{mutation}
"""


@pytest.mark.parametrize(
    ("variant", "native", "expected"),
    [
        ("literal", "resource", True),
        ("index-call", "resource", False),
        ("unknown", "alternate", False),
        ("mixed", "alternate", False),
        ("subclass", "child", False),
        ("descriptor", "alternate", False),
        ("changed-hook", "alternate", False),
        ("reflective-hook", "alternate", False),
        ("reflective-field", "alternate", False),
    ],
)
def test_typed_deletion_uses_only_a_live_factory_receiver(
    tmp_path: Path, variant: str, native: str, expected: bool
) -> None:
    body = {
        "index-call": "del self.handle[key()]",
        "unknown": "actual = self.handle\n        del unknown[0]",
        "mixed": "receiver = self.handle if choose else Alternate()\n        del receiver[0]",
    }.get(variant, "del self.handle[0]")
    parameters = {"unknown": ", unknown", "mixed": ", choose"}.get(variant, "")
    arguments = {"unknown": "Alternate()", "mixed": "False"}.get(variant, "")
    mutations = {
        "changed-hook": "Resource.__delitem__ = Alternate.__delitem__",
        "reflective-hook": (
            "install(type, '__set' + 'attr__', Resource, '__delitem__', Alternate.__delitem__)"
        ),
        "reflective-field": "install(type, '__set' + 'attr__', TestCarrier, 'handle', Alternate())",
    }
    mutation = mutations.get(variant, "")
    if variant.startswith("reflective-"):
        mutation = (
            "def install(owner, method, target, name, value):\n"
            "    from_operator = getattr(owner, method)\n"
            "    from_operator(target, name, value)\n"
            f"{mutation}"
        )
    source = _DELETE_FACTORY.format(
        body=body,
        param=parameters,
        member="    def __get__(self, obj, owner): return Alternate()"
        if variant == "descriptor"
        else "",
        subclass="class Child(Resource):\n    def __delitem__(self, index): print('child')"
        if variant == "subclass"
        else "",
        allocation="Child" if variant == "subclass" else "Resource",
        mutation=mutation,
    )
    (tmp_path / "tests.py").write_text(source, encoding="utf-8")
    assert (
        _native_output(
            tmp_path,
            f"from tests import Alternate, TestCarrier; TestCarrier().test_delete({arguments})",
        )
        == native
    )
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, enable_backfill=False, enable_smt=False
    )
    solver, index, intern = output.pt_solver, output.sym_index, output.intern
    scopes = {s.qualname: s for s in map(index.get_scope_unit, index.scope_ids_in_project())}
    caller = scopes["tests.TestCarrier.test_delete"]
    (statement,) = (
        stmt for stmt in caller.stmts if isinstance(stmt, ir.IRCallStmt) and stmt.subscript_delete
    )
    assert solver.call_site_evidence(caller.scope_id, statement.stmt_id) == CallSiteEvidence(
        False, True
    )
    callee = solver.get_slot_val(
        intern.intern_slot(ids.make_call_target_slot_desc(statement.stmt_id))
    )
    assert all(
        intern.get_atom(ids.AtomId(atom)).qualname.startswith("$opaque_")
        for atom in callee.all_known_atoms()
    )
    graph = CallGraphClient()
    target = "tests:Resource.__delitem__"

    def has_advisory_edge() -> bool:
        evidence = {
            edge.provenance
            for edge in graph.extract_call_graph(output)
            if edge.caller_scope == caller.qualname and edge.callee_qualname == target
        }
        assert evidence <= {"HeuristicSeed"}
        assert graph.caller_open_boundaries(output)[caller.qualname]
        return bool(evidence)

    assert has_advisory_edge() is expected
    operands = statement.subscript_delete
    assert operands is not None
    receiver = intern.intern_slot(ids.make_var_slot_desc(caller.scope_id, operands.receiver_var))
    if variant == "unknown":
        (read,) = (stmt for stmt in caller.stmts if isinstance(stmt, ir.IRLoadAttr))
        field = solver.get_slot_val(intern.intern_slot(ids.make_anchor_slot_desc(read.stmt_id)))
        assert field.v_heur and not field.v_exact
        solver.add_base_fact(receiver, field)
        solver.solve_to_fixpoint()
        assert not has_advisory_edge()
    if expected:
        value = solver.get_slot_val(receiver)
        assert value.omega_open and not value.v_exact and value.v_heur
        owner = scopes["tests.TestCarrier"]
        (initial,) = (stmt for stmt in owner.stmts if isinstance(stmt, ir.IRCallStmt))
        anchor = intern.intern_slot(ids.make_call_target_slot_desc(initial.stmt_id))
        other = index.resolve_qualname("tests.Alternate")
        assert other is not None
        cert = ids.CertId(125)
        assert solver.redirect_producer_anchor(
            anchor,
            owner.scope_id,
            (),
            ProductLatticeVal.from_exact_atom(other),
            cert,
            DependencyFingerprint((), frozenset(), 0),
            True,
            True,
        )
        assert not has_advisory_edge()
        solver.invalidate_certificate(cert)
        assert has_advisory_edge()
