"""A local in one file must not suppress an unrelated negative in another file."""
from __future__ import annotations

import pytest

from pythonstan.clients_and_eval.function_reads_v31 import hazards
from pythonstan.clients_and_eval.library_reachability_v31 import library_views
from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from scripts.v31.s3_negative import run, validate

DEF = "def _helper(value): return value\ndef public(value): return value\n"


def analyze(folder, client, source=DEF, broad=False):
    (folder / "mod.py").write_text(source)
    (folder / "other.py").write_text(client)
    options = PointerAnalysisOptions(
        fixpoint=FixpointPlan(independent_stages=True), external_library_callers=True,
        include_private_library_callers=broad,
    )
    out = DemandDrivenOrchestrator().run_project(str(folder), pointer_opts=options, enable_local_refine=False)
    s = out.pt_solver
    before = s.settled_publication()
    graph = CallGraphClient().extract_call_graph(out, current=True)
    tables, roots = library_views(out, graph)
    assert before and s.settled_publication() is before
    reads = hazards(tuple(s._scopes.values()))[0]
    return tables, roots, reads


def test_nested_decoys_and_protocol(tmp_path):
    validate(run())


@pytest.mark.parametrize("broad", [False, True])
def test_module_qualified_read_does_not_taint_others(tmp_path, broad):
    client = "def call(_helper): return _helper\nx = call(3)\n"
    view, roots, reads = analyze(tmp_path, client, broad=broad)
    assert "mod._helper" not in reads
    assert "mod._helper" not in roots["public"] and "mod._helper" in roots["named"]
    assert view["convention"]["mod._helper"].name == "CERTIFIED_UNREACHABLE"
    assert view["inclusive"]["mod._helper"].name == "OPEN_GUARDED_UNKNOWN"
    assert view["closed"]["mod._helper"] == view["inclusive" if broad else "convention"]["mod._helper"]


@pytest.mark.parametrize("client", [
    "from mod import _helper as exported\n",
    "import mod as m\nexported = m._helper\n",
    "import mod as m\nother=m\ndef give(): return other._helper\n",
    "import mod\ndef public(): return mod._helper(2)\n",
])
def test_imports_and_module_copies_retain_hazards(tmp_path, client):
    view, _, reads = analyze(tmp_path, client)
    assert "mod._helper" in reads
    for policy in ("convention", "inclusive"):
        assert view[policy]["mod._helper"].name != "CERTIFIED_UNREACHABLE"


def test_intra_module_callback_is_not_a_decoy(tmp_path):
    view, _, reads = analyze(tmp_path, "", DEF + "def factory(): return _helper\n")
    assert "mod._helper" in reads
    assert all(t["mod._helper"].name != "CERTIFIED_UNREACHABLE" for t in view.values())


def test_unrelated_enclosing_scopes_do_not_share_nested_reads(tmp_path):
    src = """def active():
    def same(): return 1
    return same

def other():
    def same(): return 3
    return 2
"""
    view, _, reads = analyze(tmp_path, "", src)
    assert "mod.other.<locals>.same" not in reads
    assert "mod.active.<locals>.same" in reads
    for table in view.values():
        assert table["mod.other.<locals>.same"].name == "CERTIFIED_UNREACHABLE"
        assert table["mod.active.<locals>.same"].name != "CERTIFIED_UNREACHABLE"
