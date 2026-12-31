"""Check implicit data-model calls and comparable dynamic edge identities."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from pythonstan.clients_and_eval.call_graph_client import (
    CallGraphClient,
    canonical_call_pair,
    compute_cg_observed_recall,
    expand_implicit_dunder_edges,
)
from pythonstan.clients_and_eval.config import AblationPreset, build_preset_config
from pythonstan.graph.cfg_model import SourceSpan, StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomKind,
    make_var_slot_desc,
)
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator


def test_protocol_edges_cover_each_implicit_call_shape() -> None:
    """Both model evidence labels survive direct implicit-protocol expansion."""
    sid, at = StmtId(4), SourceSpan("pkg.py", 7, 0)
    cls = AtomDescriptor(AtomKind.CLASS, "pkg.C")
    recv = AtomDescriptor(AtomKind.INSTANCE, "obj", class_qualname="pkg.C")
    reps = AtomDescriptor(AtomKind.CLASS_REP, "pkg.C", class_qualname="pkg.C")
    cases = (
        (ir.IRCallStmt(sid, at, None, "C", (), ()), cls, ("__new__", "__init__")),
        (ir.IRCallStmt(sid, at, None, "c", (), ()), recv, ("__call__",)),
        (ir.IRCallStmt(sid, at, "v", "$__enter__", (), ()), recv, ("__enter__",)),
        (ir.IRCallStmt(sid, at, "v", "next", (("c", False),), ()), reps, ("__next__",)),
        (ir.IRLoadAttr(sid, at, "out", "base", "attr"), recv, ("__get__", "__getattr__")),
        (ir.IRStoreAttr(sid, at, "base", "attr", "v"), recv, ("__set__", "__setattr__")),
        (ir.IRLoadSubscr(sid, at, "out", "base", "idx"), recv, ("__getitem__",)),
        (ir.IRStoreSubscr(sid, at, "base", "idx", "v"), recv, ("__setitem__",)),
        (ir.IRReturnStmt(sid, at, "v"), recv, ()),
    )
    unknown = AtomDescriptor(AtomKind.INSTANCE, "opaque")
    for stmt, atom, expected in cases:
        edges = expand_implicit_dunder_edges(
            stmt,
            "pkg",
            "pkg.f",
            ((unknown, "Exact"), (atom, "HeuristicSeed")),
            lambda klass, method: f"{klass}.{method}",
        )
        assert {edge.callee_qualname for edge in edges} == {f"pkg.C.{name}" for name in expected}
        assert all(edge.provenance == "HeuristicSeed" and edge.callsite_line == 7 for edge in edges)
    assert (
        expand_implicit_dunder_edges(
            cases[0][0], "pkg", "pkg.f", ((cls, "Exact"),), lambda *_: None
        )
        == ()
    )


def test_extractor_emits_observable_constructor_descriptor_and_protocol_edges(
    tmp_path: Path,
) -> None:
    """Use the real frontend and solver on declarations and Python data-model calls."""
    file = tmp_path / "project.py"
    file.write_text(
        """\
class Descriptor:
    def __get__(self, obj, cls): return 1
    def __set__(self, obj, value): pass

class Base:
    managed = Descriptor()
    @property
    def prop(self): return 1
    def __new__(cls): return object.__new__(cls)
    def __init__(self): pass
    def __call__(self): return 3
    def __iter__(self): return self
    def __next__(self): return 2
    def __enter__(self): return self
    def __exit__(self, *args): return None
    def __getitem__(self, key): return 3
    def __setitem__(self, key, value): pass

class Child(Base):
    pass

def entry():
    c = Child()
    c()
    value = c.prop
    old = c.managed
    c.managed = value
    c[0] = old
    current = c[0]
    iter(c)
    next(c)
    with c:
        return current

entry()
""",
        encoding="utf-8",
    )
    runner = DemandDrivenOrchestrator()
    output = runner.run_project(str(tmp_path), enable_local_refine=False)
    client = CallGraphClient(allow_lexical_heuristics=True)
    edges = client.extract_call_graph(output)
    data_model = {edge.callee_qualname for edge in edges if edge.caller_scope == "project.entry"}
    expected = {
        f"project:Base.{method}"
        for method in (
            "__new__",
            "__init__",
            "__call__",
            "prop",
            "__enter__",
            "__exit__",
            "__iter__",
            "__next__",
            "__getitem__",
            "__setitem__",
        )
    }
    assert (
        expected | {"project:Child", "project:Descriptor.__get__", "project:Descriptor.__set__"}
        <= data_model
    )
    assert edges == client.extract_call_graph(output)
    open_callers = client.caller_open_boundaries(output)
    assert "project" in open_callers and open_callers["project.entry"]
    assert canonical_call_pair("project.<module>", "project:entry") == ("project", "project.entry")
    observed = frozenset({("project.<module>", "project.entry"), ("project.entry", "missing.call")})
    assert compute_cg_observed_recall(edges, observed) == 0.5
    assert compute_cg_observed_recall(edges, frozenset()) == 1.0


def test_module_call_requires_computed_outgoing_evidence(tmp_path: Path) -> None:
    """Module initialization closure alone cannot certify absent outgoing analysis."""
    (tmp_path / "library.py").write_text("def leaf(): return 42\n", encoding="utf-8")
    (tmp_path / "caller.py").write_text("import library\nlibrary.leaf()\n", encoding="utf-8")
    orchestrator = DemandDrivenOrchestrator()
    client = CallGraphClient()
    solved = orchestrator.run_project(str(tmp_path), enable_local_refine=False)
    standalone = orchestrator.run_project(str(tmp_path), enable_global_base=False)
    assert any(
        edge.caller_scope == "caller" and edge.callee_qualname == "library:leaf"
        for edge in client.extract_call_graph(solved)
    )
    assert client.caller_open_boundaries(solved)["caller"] is False
    assert client.caller_open_boundaries(standalone)["caller"] is True
    empty = type(solved.pt_solver)(
        solved.intern, solved.norm, solved.sym_index, solved.tamper_indexer
    )
    assert client.caller_open_boundaries(replace(solved, pt_solver=empty))["caller"] is True


def test_opaque_effects_are_open_evidence_without_exported_callees(tmp_path: Path) -> None:
    """Retain unresolved synthetic effects without reporting them as Python functions."""
    (tmp_path / "project.py").write_text("value = 1 + 2\n", encoding="utf-8")
    output = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    client = CallGraphClient()
    assert all(
        not edge.callee_qualname.startswith("$opaque_")
        for edge in client.extract_call_graph(output)
    )
    assert client.caller_open_boundaries(output)["project"] is True


def test_deterministic_presets_without_v_heur_emit_only_exact_edges(tmp_path: Path) -> None:
    """Suppress lexical constructor HeuristicSeed guesses when no v_heur seed exists."""
    (tmp_path / "project.py").write_text(
        """\
class Worker:
    def __init__(self) -> None:
        pass

    def run(self) -> int:
        return 7

    @property
    def label(self) -> str:
        return "ok"


class CustomAlloc:
    def __new__(cls):
        return object.__new__(cls)

    def ping(self) -> int:
        return 1


class OpaqueAlloc:
    def __new__(cls):
        return external(cls)

    def ping(self) -> int:
        return 2


def entry() -> int:
    w = Worker()
    _ = w.label
    c = CustomAlloc()
    c.ping()
    u = OpaqueAlloc()
    u.ping()
    return w.run()


entry()
""",
        encoding="utf-8",
    )
    runner = DemandDrivenOrchestrator()
    client = CallGraphClient()
    for preset in (
        AblationPreset.TARGET_0_GLOBAL_BASE,
        AblationPreset.TARGET_1A_STANDALONE_LOCAL_AI,
        AblationPreset.TARGET_1B_DETERMINISTIC_FULL,
    ):
        cfg = build_preset_config(preset)
        output = runner.run_project(
            str(tmp_path),
            enable_global_base=cfg.enable_global_base,
            enable_local_refine=cfg.enable_local_refine,
            enable_smt=cfg.enable_smt,
            enable_backfill=cfg.enable_backfill,
            max_refinement_queries=cfg.max_refinement_queries,
            pointer_opts=cfg.pointer,
            ai_opts=cfg.ai,
        )
        edges = client.extract_call_graph(output)
        assert all(edge.provenance == "Exact" for edge in edges)
        assert not any(edge.provenance == "HeuristicSeed" for edge in edges)
        if preset is not AblationPreset.TARGET_1A_STANDALONE_LOCAL_AI:
            callees = {
                edge.callee_qualname for edge in edges if edge.caller_scope == "project.entry"
            }
            assert {"project:Worker", "project:Worker.run", "project:Worker.label"} <= callees
            # Only the transparent hook has an authenticated allocation. Require
            # both the solver and the client to distinguish the two cases.
            assert "project:CustomAlloc.ping" in callees
            assert "project:OpaqueAlloc.ping" not in callees
            raw = {
                e.callee_qualname for e in output.pt_solver.call_edges()
                if e.caller_scope == "project.entry" and e.provenance == "Exact"
            }
            assert "project.CustomAlloc.ping" in raw
            assert "project.OpaqueAlloc.ping" not in raw

    # Injecting a v_heur seed into the solver re-enables HeuristicSeed export.
    seeded = runner.run_project(str(tmp_path), enable_local_refine=False)
    entry_scope = next(
        unit
        for sid in seeded.sym_index.scope_ids_in_project()
        if (unit := seeded.sym_index.get_scope_unit(sid)).qualname == "project.entry"
    )
    ping_atom = seeded.sym_index.resolve_qualname("project.OpaqueAlloc.ping")
    assert ping_atom is not None
    seed_slot = seeded.intern.intern_slot(make_var_slot_desc(entry_scope.scope_id, "$heur_probe"))
    heur_bits = ProductLatticeVal.from_exact_atom(ping_atom).v_exact
    seeded.pt_solver.add_base_fact(seed_slot, ProductLatticeVal(v_heur=heur_bits))
    seeded.pt_solver.solve_to_fixpoint()
    seeded_edges = client.extract_call_graph(seeded)
    assert any(
        edge.callee_qualname == "project:OpaqueAlloc.ping" and edge.provenance == "HeuristicSeed"
        for edge in seeded_edges
    )
