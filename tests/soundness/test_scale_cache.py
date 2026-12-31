"""Freshness, publication boundaries and incremental reads in the Scale-3 preflight."""
from __future__ import annotations

import ast
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pythonstan.clients_and_eval.scope_projections import ScopeProjections
from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder
from pythonstan.frontend.pytest_protocol_discovery import discover_pytest_bindings
from pythonstan.frontend.symbol_index import ProjectSymbolIndex
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.tcb_core.backfill.additive_round import AdditiveRound
from pythonstan.tcb_core.global_base.class_graph_cache import ClassGraphs
from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver
from pythonstan.tcb_core.global_base.solver_descriptors import _linearize
from pythonstan.tcb_core.lattice.intern_table import AtomKind
from pythonstan.tcb_core.lattice.intern_table import AtomId, SessionInternTable
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from tests.soundness.test_package_class import MAIN, MODULE, PACKAGE, pairs

A = Value.from_exact_atom(AtomId(1))
B = Value.from_exact_atom(AtomId(2))


def test_return_memo_tracks_absence_and_unrelated_lexical_slots():
    memo = ScopeProjections()
    calls = []

    def project(values):
        calls.append(1)
        return {"r": values.get(1, B) if values else Value.bottom()}

    assert memo.get(3, {}, project)["r"] == Value.bottom()
    assert memo.get(3, {5: A}, project)["r"] == B
    assert memo.get(3, {5: B, 4: B}, project)["r"] == B
    assert len(calls) == 2
    assert memo.get(3, {1: A, 4: B}, project)["r"] == A
    assert memo.get(3, {1: B, 4: A}, project)["r"] == B
    assert memo.get(3, {4: A}, project)["r"] == B
    assert len(calls) == 5


def test_scope_and_iteration_dependencies():
    memo = ScopeProjections()

    def project(values):
        return {str(key): value for key, value in values.items()}

    assert memo.get(1, {1: A}, project) == {"1": A}
    assert memo.get(1, {2: A}, project) == {"2": A}
    assert memo.get(1, {1: B, 2: A}, project) == {"1": B, "2": A}
    assert memo.get(2, {}, project) == {}


def bind(idx, intern, name):
    source = f"import pytest\n@pytest.fixture\ndef {name}(): return 1\ndef test_ok(sample): pass\n"
    units, cfgs = IRAndCFGBuilder().build_module(
        "test_one.py", "test_one", source, TACLoweringPass().lower_module(ast.parse(source))
    )
    idx.register_module_units(units, cfgs, intern)
    idx.finalize_reexports()


def test_module_revision_includes_equal_size_replacement():
    index, intern = ProjectSymbolIndex(), SessionInternTable()
    bind(index, intern, "sample")
    assert index.resolve_qualname("test_one:missing") is None
    assert index.resolve_qualname("test_one:sample") is not None
    first = discover_pytest_bindings(index)
    assert first[0] and first is discover_pytest_bindings(index)
    revision = index.source_revision
    bind(index, intern, "missing")
    assert index.source_revision > revision
    assert index.resolve_qualname("test_one.sample") is None
    assert index.resolve_qualname("test_one.missing") is not None
    assert not discover_pytest_bindings(index)[0]


@pytest.mark.parametrize("missing", (False, True))
def test_class_base_revision_rechecked(missing):
    hits, cell = [], {2: A}

    def compute(cls):
        hits.append(cls)
        return ({} if missing and len(hits) == 1 else {1: (len(hits),)}), (2,)

    idx = ProjectSymbolIndex()
    fake = SimpleNamespace(_sym_index=idx, _build_class_graph=compute, _slot=cell.get)
    cache = ClassGraphs()
    first = cache.read(fake, 1)[0]
    first.clear()
    assert bool(cache.read(fake, 1)[0]) != missing
    before = 1
    assert len(hits) == before
    cell[2] = B
    assert cache.read(fake, 1)[0] == {1: (before + 1,)}
    idx._invalidate_names()
    assert cache.read(fake, 1)[0] == {1: (before + 2,)}


@pytest.mark.parametrize("stale", ("revision", "tamper", "open", "bottom"))
def test_stage_rejects_invalid_input_without_publication(stale):
    batch, revision, epoch, writes = AdditiveRound(), object(), 2, []
    fake = SimpleNamespace(settled_publication=lambda: revision,
                           _tamper_indexer=SimpleNamespace(current_epoch=lambda: epoch),
                           add_base_fact=lambda *args: writes.append(args))
    batch.stage(fake, 4, A, 1)
    with pytest.raises(RuntimeError):
        if stale in ("bottom", "open"):
            value = (Value.bottom() if stale == "bottom" else
                     replace(B, omega_open=A.v_exact))
            batch.stage(fake, 4, value, 2)
        else:
            if stale == "revision":
                revision = object()
            else:
                epoch += 1
            batch.release(fake)
    assert not writes


def test_delayed_positive_values_published_together():
    batch, revision, published = AdditiveRound(), object(), []
    fake = SimpleNamespace(settled_publication=lambda: revision,
                           _tamper_indexer=SimpleNamespace(current_epoch=lambda: 2),
                           add_base_fact=lambda *args: published.append(args))
    batch.stage(fake, 4, A, 1)
    batch.stage(fake, 7, B, 2)
    assert not published
    batch.release(fake)
    batch.release(fake)
    assert published == [(4, A, 1), (7, B, 2)]
    assert (batch.rounds, batch.expansions) == (1, 2)


@pytest.mark.parametrize("source", [
    MAIN, MAIN + "b = dispatch()\n", MAIN + "record.radio=unresolved\n",
    MAIN.replace("dispatch()", "dispatch(record)"),
    MAIN + "def cast(p):\n    return p.tune()\nvalue=cast(record.radio())\n",
])
def test_plan_differential_projection_and_live_inputs(tmp_path, source):
    folder = tmp_path / "record"
    folder.mkdir()
    (tmp_path / "demo.py").write_text(source)
    (folder / "__init__.py").write_text(PACKAGE)
    (folder / "radio.py").write_text(MODULE)
    results = []
    for enabled in (False, True):
        cfg = PointerAnalysisOptions(fixpoint=FixpointPlan(package_classes=True),
                                     batch_additive_backfills=enabled)
        out = DemandDrivenOrchestrator().run_project(
            str(tmp_path), enable_local_refine=True, enable_smt=True, enable_backfill=True,
            pointer_opts=cfg, max_refinement_queries=200,
        )
        solver = out.pt_solver
        assert solver.settled_publication()
        assert all(r.write.inputs_current(solver) for r in solver.contracts.owned.values())
        results.append(pairs(solver.call_edges()))
    assert results[0] == results[1]

def test_decorator_source_slot_is_a_dependency_even_on_rejection():
    cls = SimpleNamespace(kind=AtomKind.CLASS, qualname="m.C")
    decl = SimpleNamespace(decorator_vars=("d",), metaclass_var=None, keyword_vars=())
    solver = SimpleNamespace(_class_defs={"m.C": (decl,)}, _by_name={"m": object()},
                             _slot=lambda _: A, _variable=lambda *_: 13)
    sources = []
    assert IncrementalPointsToSolver._plain_class_definition(solver, cls, sources) is None
    assert sources == [13]


def test_linearization_key_preserves_base_order_and_cycles():
    shared = ((2, ()), (3, ()))
    for first, second in ((2, 3), (3, 2)):
        graph = ((1, (first, second)), *shared)
        assert _linearize(1, graph) == ((1, first, second), False)
    assert _linearize(1, ((1, (1,)),))[1]
    assert _linearize(1, ())[1]
