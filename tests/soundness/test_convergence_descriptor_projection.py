"""Projected getters retain their edge when only one physical candidate conflicts."""

from dataclasses import replace
from unittest.mock import patch

import pytest

from pythonstan.clients_and_eval import call_protocols_proj as projection
from pythonstan.clients_and_eval.call_graph_client import (
    CallGraphClient,
    _Calls,
    canonical_call_pair,
)
from pythonstan.tcb_core.gates import witness_publication_v31 as publication
from pythonstan.tcb_core.options import (
    EntryPointDiscoveryMode,
    FixpointPlan,
    PointerAnalysisOptions,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

SOURCE = """
class Descriptor:
    def __get__(self, actual, owner):
        return 3

class Holder:
    action = Descriptor()

def main():
    obj = Holder()
    EDIT
    return obj.action
main()
"""
WRITER = """
class Other:
    def change(self): self.action = ()
"""
GETTER = "core.Descriptor.__get__"


def solve(tmp_path, source, *, enabled=True, roots=True):
    (tmp_path / "core.py").write_text(source)
    extra = {"entry_point_discovery": EntryPointDiscoveryMode.MODULE_TOP_ONLY} if roots else {}
    plan = FixpointPlan(positive_events=enabled, independent_stages=True, decorated_seeds=True)
    opts = PointerAnalysisOptions(fixpoint=plan, separate_decorator_returns=True, **extra)
    return DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=False, enable_smt=False,
        enable_backfill=False, max_refinement_queries=0, pointer_opts=opts,
    )


def project(out):
    return CallGraphClient().extract_call_graph(out, current=True)


def positions(rows):
    return {replace(edge, provenance="Exact") for edge in rows}


def tags(rows):
    return {
        edge.provenance for edge in rows
        if canonical_call_pair(edge.caller_scope, edge.callee_qualname)[1] == GETTER
    }


def compare(out):
    s = out.pt_solver
    before = (s.settled_publication(), s._intern.atom_count(), s._intern.slot_count(),
              frozenset(s._vals.items()), frozenset(s.call_edges()))
    with patch.object(projection, "_descriptor_tag", lambda *args: args[-1]):
        previous = project(out)
    after = project(out)
    assert positions(previous) == positions(after)
    assert before == (s.settled_publication(), s._intern.atom_count(), s._intern.slot_count(),
                      frozenset(s._vals.items()), frozenset(s.call_edges()))
    return tags(previous), tags(after)


@pytest.mark.parametrize("mode,blocked", [
    ("clean", False), ("unbound", True), ("open", True),
    ("closed_disjoint", False), ("closed_diamond", True),
])
def test_physical_descriptor_projection(tmp_path, mode, blocked):
    src = (WRITER if mode != "clean" else "") + SOURCE
    edit = "pass"
    if mode == "unbound":
        edit = "Other.change(obj)"
    if mode.startswith("closed"):
        edit = "Other().change()"
    if mode == "closed_diamond":
        src += "\nclass Both(Holder, Other): pass\n"
    out = solve(tmp_path, src.replace("EDIT", edit), roots=mode != "open")
    prior, current = compare(out)
    expected = {"HeuristicSeed"} if blocked else {"Exact"}
    assert "Exact" in prior
    assert current == tags(out.pt_solver.call_edges()) == expected
    assert bool(publication.current(out.pt_solver).descriptor_conflicts) == blocked


def test_same_line_second_site_preserves_exact(tmp_path):
    src = (WRITER + SOURCE).replace("EDIT", "Other.change(obj)")
    src = src.replace("    action = Descriptor()", "    action = Descriptor()\n    other = Descriptor()")
    src = src.replace("return obj.action", "return obj.action, obj.other")
    out = solve(tmp_path, src)
    batch = publication.current(out.pt_solver)
    ((site, _, _, name),) = batch.descriptor_conflicts
    assert name == GETTER
    getters = [e for e in batch.proof if e.operation == "descriptor_read"]
    assert len(getters) == 2
    assert {e.site for e in getters if not e.exact} == {site}
    assert compare(out)[1] == {"Exact", "HeuristicSeed"}


@pytest.mark.parametrize("split", [False, True])
def test_independent_receiver_at_the_same_site(tmp_path, split):
    src = WRITER + SOURCE.split("def main():")[0] + """
class Second:
    action = Descriptor()

class Both(Holder, Other): pass

def use(obj):
    return obj.action

Other().change()
use(Holder())
use(Second())
"""
    if not split:
        # An ordinary body with a store gets a concrete incoming frame here.
        src = src.replace("def use(obj):", "def use(obj):\n    obj.active = 1")
    out = solve(tmp_path, src)
    batch = publication.current(out.pt_solver)
    before, after = compare(out)
    assert "Exact" in before and "Exact" in after
    if split:
        # No genuine receipt from a speculative frame may impose a restriction.
        assert not batch.descriptor_conflicts and before == after
    else:
        assert len(batch.descriptor_conflicts) == 1
        assert after == {"Exact", "HeuristicSeed"}


def test_receiver_descriptor_site_target_and_revision_are_distinct(tmp_path):
    out = solve(tmp_path, (WRITER + SOURCE).replace("EDIT", "Other.change(obj)"))
    s = out.pt_solver
    calls = _Calls(out)
    batch = publication.current(s)
    ((site, recv, obj, name),) = batch.descriptor_conflicts
    st = next(t for scope in calls.scopes for t in scope.stmts if t.stmt_id == site)
    left, right = out.intern.get_atom(recv), out.intern.get_atom(obj)

    def classify(stmt=st, receiver=left, descriptor=right, target=name, tag="Exact"):
        return projection._descriptor_tag(calls, stmt, receiver, descriptor, target, tag)

    assert classify() == "HeuristicSeed"
    assert classify(stmt=replace(st, stmt_id=site+1)) == "Exact"
    assert classify(receiver=right) == "Exact"
    assert classify(descriptor=left) == "Exact"
    assert classify(target="core.Another.__get__") == "Exact"
    assert classify(tag="HeuristicSeed") == "HeuristicSeed"
    with patch.object(s.contracts, "call_witnesses", replace(batch, revision=object())):
        assert classify() == "Exact"
    with patch.object(s.contracts, "call_witnesses", None):
        assert classify() == "Exact"


def test_data_descriptor_remains_independent(tmp_path):
    src = (WRITER + SOURCE).replace("EDIT", "Other.change(obj)")
    src = src.replace("class Descriptor:", "class Descriptor:\n    def __set__(self, obj, val): pass")
    out = solve(tmp_path, src)
    assert not publication.current(out.pt_solver).descriptor_conflicts
    previous, current = compare(out)
    assert previous == current


def test_no_publication_keeps_prior_projection(tmp_path):
    src = (WRITER + SOURCE).replace("EDIT", "Other.change(obj)")
    out = solve(tmp_path, src, enabled=False)
    assert publication.current(out.pt_solver) is None
    previous, current = compare(out)
    assert previous == current
