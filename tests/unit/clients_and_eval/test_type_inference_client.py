"""Check normalized lexical slots, refinement preference, and evaluation metrics."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

from pythonstan.clients_and_eval.type_inference_client import (
    NormalizedTypeRecord,
    TypeInferenceClient,
    canonical_runtime_type_name,
    compute_type_recall_and_coverage,
    format_atom_runtime_type,
)
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice.intern_table import (
    STR_TOP_ID,
    TRUE_ATOM_ID,
    AtomDescriptor,
    AtomKind,
    SlotDescriptor,
    SlotKind,
    make_var_slot_desc,
)
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, SessionOutput


def test_atom_types_include_scalar_callable_structural_and_runtime_aliases() -> None:
    """Normalize class, list and Optional evidence into comparable runtime names."""
    expected = {
        AtomKind.CONST_INT: "builtins.int",
        AtomKind.INT_TOP: "builtins.int",
        AtomKind.CONST_STR: "builtins.str",
        AtomKind.STR_TOP: "builtins.str",
        AtomKind.CONST_FLOAT: "builtins.float",
        AtomKind.CONST_BOOL: "builtins.bool",
        AtomKind.CONST_BYTES: "builtins.bytes",
        AtomKind.CONST_NONE: "NoneType",
        AtomKind.MODULE: "builtins.module",
        AtomKind.GENERATOR: "builtins.generator",
        AtomKind.FUNCTION: "typing.Callable",
        AtomKind.BOUND_METHOD: "typing.Callable",
        AtomKind.BUILTIN_FUNC: "typing.Callable",
        AtomKind.CLASS: "builtins.type[p.C]",
        AtomKind.CLASS_REP: "p.C",
        AtomKind.INSTANCE: "p.C",
    }
    for kind, name in expected.items():
        assert format_atom_runtime_type(AtomDescriptor(kind, "p:C")) == name
    collection = AtomDescriptor(AtomKind.INSTANCE, "a", class_qualname="list")
    assert format_atom_runtime_type(collection, ("builtins.int",)) == "builtins.list[builtins.int]"
    assert format_atom_runtime_type(collection, ("typing.Any",)) == "builtins.list"
    dictionary = replace(collection, class_qualname="builtins.dict")
    assert format_atom_runtime_type(dictionary, ("builtins.str", "builtins.int")) == (
        "builtins.dict[builtins.str, builtins.int]"
    )
    assert canonical_runtime_type_name("builtins.function") == "typing.Callable"
    assert canonical_runtime_type_name("int") == "builtins.int"


def test_extractor_prefers_refinement_and_keeps_whole_slot_flow(tmp_path: Path) -> None:
    """Do not drop unrefined write types or optional None return paths."""
    (tmp_path / "project.py").write_text(
        """\
def f(x, *rest, **more):
    out = 2
    ls = [1, 2]
    ds = {'key': 1}
    if x:
        return out

class C:
    def g(self):
        self.attr = 1
        return self.attr

f(True)
""",
        encoding="utf-8",
    )
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    selected = {
        output.sym_index.get_scope_unit(sid).qualname: sid
        for sid in output.sym_index.scope_ids_in_project()
    }
    scope = output.sym_index.get_scope_unit(selected["project.f"])
    assignment = next(
        stmt for stmt in scope.stmts if isinstance(stmt, ir.IRAssignConst) and stmt.target == "out"
    )
    refined = ProductLatticeVal.from_exact_atom(STR_TOP_ID)
    clazz = output.intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "c", class_qualname="project.C")
    )
    receiver = output.intern.intern_slot(make_var_slot_desc(selected["project.C.g"], "self"))
    field = output.intern.intern_slot(SlotDescriptor(SlotKind.FIELD_CONST, int(clazz), "attr"))
    output.pt_solver.add_base_fact(receiver, ProductLatticeVal.from_exact_atom(clazz))
    output.pt_solver.add_base_fact(field, ProductLatticeVal.from_exact_atom(TRUE_ATOM_ID))
    output.pt_solver.solve_to_fixpoint()

    client = TypeInferenceClient()
    original = client.extract_project_types(output)
    assert original == client.extract_project_types(output) == tuple(sorted(original))
    records = {(record.lexical_scope, record.var_location): record for record in original}
    assert records["f", "x"].inferred_types == ("builtins.bool",)
    assert records["f", "ls"].inferred_types == ("builtins.list[builtins.int]",)
    assert records["f", "ds"].inferred_types == ("builtins.dict[builtins.str, builtins.int]",)
    assert records["f", "<return>"].inferred_types == ("NoneType", "builtins.int")
    assert "builtins.bool" in records["C.g", "self.attr"].inferred_types
    assert ("f", "rest") in records and ("f", "more") in records
    updated = replace(
        output, refined_queries=output.refined_queries.put(assignment.stmt_id, refined)
    )
    new_records = {
        (record.lexical_scope, record.var_location): record
        for record in client.extract_project_types(updated)
    }
    assert new_records["f", "out"].inferred_types == ("builtins.str",)
    assert new_records["f", "<return>"].inferred_types == ("NoneType", "builtins.str")


def test_observed_metrics_use_nontrivial_queries_and_canonical_runtime_names() -> None:
    """Normalize container and None aliases while keeping trivial types out of coverage."""
    records = (
        NormalizedTypeRecord("p", "f", "x", ("builtins.list[builtins.int]", "NoneType"), False),
        NormalizedTypeRecord("p", "f", "y", ("typing.Any", "builtins.object"), True),
    )
    dyn = {
        ("p", "f", "x"): frozenset({"list", "builtins.NoneType"}),
        ("p", "f", "y"): frozenset({"builtins.int"}),
    }
    assert compute_type_recall_and_coverage(records, dyn) == (2 / 3, 0.5)
    assert compute_type_recall_and_coverage(records, {}) == (1.0, 1.0)
    assert compute_type_recall_and_coverage(records, {("p", "f", "y"): frozenset()}) == (1.0, 0.0)


def test_uncomputed_parameters_keep_unproven_callers_open(tmp_path: Path) -> None:
    """Separate absent input observations from a closed inference result."""
    source = (
        "def unseen(param): return param\n"
        "def seen(value): return value\n"
        "def _private_seen(value): return value\n"
        "seen(1)\n"
        "_private_seen(1)\n"
    )
    (tmp_path / "project.py").write_text(source, encoding="utf-8")
    orchestrator = DemandDrivenOrchestrator()
    client = TypeInferenceClient()
    solved = orchestrator.run_project(str(tmp_path), enable_local_refine=False)
    records = {(r.lexical_scope, r.var_location): r for r in client.extract_project_types(solved)}
    assert records["unseen", "param"].inferred_types == ()
    assert records["unseen", "param"].has_open_boundary
    assert records["seen", "value"].inferred_types == ("builtins.int",)
    assert records["seen", "value"].has_open_boundary
    assert records["_private_seen", "value"].inferred_types == ("builtins.int",)
    assert not records["_private_seen", "value"].has_open_boundary
    scopes = {scope.qualname: scope.scope_id for scope in _function_scopes(solved)}
    assert not solved.pt_solver.is_all_callers_closed(scopes["project.seen"])
    assert solved.pt_solver.is_all_callers_closed(scopes["project._private_seen"])
    assert any(
        event.stage == "Stage1_Global" and event.event_name == "solve"
        for event in solved.telemetry_events
    )
    assert not solved.refined_queries

    standalone = orchestrator.run_project(
        str(tmp_path), enable_global_base=False, enable_local_refine=False
    )
    direct = {
        (r.lexical_scope, r.var_location): r for r in client.extract_project_types(standalone)
    }
    assert direct["seen", "value"].inferred_types == ()
    assert direct["seen", "value"].has_open_boundary


def _function_scopes(output: SessionOutput) -> Iterator[ir.IRScopeUnit]:
    for scope_id in output.sym_index.scope_ids_in_project():
        scope = output.sym_index.get_scope_unit(scope_id)
        if scope.kind is ir.ScopeKind.FUNCTION:
            yield scope


def test_projects_free_variables_from_lexically_distinct_solver_cells(tmp_path: Path) -> None:
    (tmp_path / "project.py").write_text(
        "def _first():\n"
        "    captured = 1\n"
        "    def reader(): return captured\n"
        "    return reader()\n"
        "def _second():\n"
        "    captured = 'string'\n"
        "    def reader(): return captured\n"
        "    return reader()\n"
        "_first()\n"
        "_second()\n",
        encoding="utf-8",
    )
    solved = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    readers = [scope for scope in _function_scopes(solved) if scope.qualname.endswith(".reader")]
    assert len(readers) == 2
    cells = {cell for scope in readers for name, cell in scope.free_bindings if name == "captured"}
    assert len(cells) == 2
    slot_count = solved.intern.slot_count()
    records = {
        (record.lexical_scope, record.var_location): record
        for record in TypeInferenceClient().extract_project_types(solved)
        if record.var_location == "captured"
    }
    assert solved.intern.slot_count() == slot_count
    for outer, expected in (("_first", "builtins.int"), ("_second", "builtins.str")):
        lexical_scope = f"{outer}.<locals>.reader"
        assert records[lexical_scope, "captured"] == NormalizedTypeRecord(
            "project", lexical_scope, "captured", (expected,), False
        )


def test_materialized_return_keeps_another_uncomputed_path_open(tmp_path: Path) -> None:
    """A known exception return leaves a pending subscript return open."""
    (tmp_path / "project.py").write_text(
        "def read(container):\n"
        "    try:\n"
        "        return container[0]\n"
        "    except KeyError:\n"
        "        return False\n",
        encoding="utf-8",
    )
    orchestrator = DemandDrivenOrchestrator()
    for global_base in (True, False):
        output = orchestrator.run_project(
            str(tmp_path), enable_global_base=global_base, enable_local_refine=False
        )
        row = next(
            record
            for record in TypeInferenceClient().extract_project_types(output)
            if record.var_location == "<return>"
        )
        assert row.has_open_boundary
        if global_base:
            assert "builtins.bool" in row.inferred_types
