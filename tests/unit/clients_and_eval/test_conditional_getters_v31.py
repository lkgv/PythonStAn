"""Read-only getter views require a consistent solver publication."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, replace
from types import SimpleNamespace

import pytest

from pythonstan.clients_and_eval import conditional_getters_v31 as view
from pythonstan.clients_and_eval.call_graph_client import (
    CallGraphClient,
    NormalizedCallEdge,
    _Calls,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

EXAMPLE = """class Widget:
    @property
    def title(self):
        return "ok"

    def name(self):
        return self.title, self.title

    def _alternate(self):
        return self.title

class Other(Widget):
    def label(self):
        return self.title

class Hidden(Widget):
    title = None
    def read(self):
        return self.title
"""


@pytest.fixture()
def settled(tmp_path):
    (tmp_path / "offers.py").write_text(EXAMPLE)
    return DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)


def possible(stmt=1, line=7):
    return view.Alternative(
        "app.Menu.use", "app.Menu.tag", "app.Menu", "app.Menu", line, stmt, "tag", True
    )


def test_no_solver_or_normal_projection_effect(settled):
    native = CallGraphClient()
    pub = settled.pt_solver.settled_publication()
    before = native.extract_call_graph(settled, current=True)
    ordinary = view.conditional_getters(settled)
    assert before == ordinary.original == native.extract_call_graph(settled, current=True)
    assert ordinary.edges == before | ordinary.added
    assert ordinary.added.isdisjoint(before)
    assert {r.provenance for r in ordinary.added} <= {"HeuristicSeed"}
    assert settled.pt_solver.settled_publication() is pub
    assert ordinary == view.conditional_getters(settled)
    with pytest.raises(FrozenInstanceError):
        ordinary.reads = ()


def test_explicit_open_receiver_filter_and_inheritance(settled, monkeypatch):
    # Control only the eligibility predicate. Registration and source locations are real.
    monkeypatch.setattr(_Calls, "is_open", lambda self, unit, name: True)
    visible = view.conditional_getters(settled, public_only=True)
    complete = view.conditional_getters(settled)
    assert visible.original == complete.original
    assert visible.reads == tuple(x for x in complete.reads if x.public)
    assert len(complete.reads) == 4 and len(visible.reads) == 3
    assert all(x.callee == "offers.Widget.title" for x in complete.reads)
    assert {x.owner for x in visible.reads} == {"offers.Widget", "offers.Other"}
    assert {x.declaring for x in visible.reads} == {"offers.Widget"}
    assert len({x.stmt for x in visible.reads}) == 3
    assert len({x.line for x in visible.reads}) == 2
    assert visible.edges <= complete.edges
    assert all(x.caller_scope != "offers.Widget._alternate" for x in visible.added)


def test_absence_of_open_self_blocked(settled, monkeypatch):
    monkeypatch.setattr(_Calls, "is_open", lambda *args: False)
    bare = view.conditional_getters(settled)
    assert not bare.reads and bare.edges == bare.original and not bare.added


@pytest.mark.parametrize("proof", ["Exact", "HeuristicSeed"])
def test_repeated_expression_preserves_existing_call_by_line(proof):
    first = possible()
    other = possible(2, 9)
    duplicate = possible(3, 9)
    known = NormalizedCallEdge("app", first.caller, first.line, first.callee, proof)
    initial = frozenset([known])
    output = view._assemble(initial, (first, other, duplicate), {first.caller: "app"})
    assert output.original is initial and known in output.edges
    assert len(output.reads) == 3
    (extra,) = output.added
    assert extra.provenance == "HeuristicSeed" and extra.callsite_line == 9


def test_cannot_upgrade_even_an_existing_line():
    forged = replace(possible(), provenance="Exact")
    with pytest.raises(ValueError, match="cannot certify"):
        view._assemble(frozenset(), (forged,), {})


def fake_publication(*values):
    responses = iter(values)
    solver = SimpleNamespace(settled_publication=lambda: next(responses))
    index = SimpleNamespace(scope_ids_in_project=lambda: ())
    result = SimpleNamespace(pt_solver=solver, sym_index=index)
    result.read_current = lambda fn: fn(result)
    return result


def test_no_publication():
    with pytest.raises(ValueError, match="settled solve"):
        view.conditional_getters(fake_publication(None))


def test_concurrent_revision_aborts_comparison(monkeypatch):
    monkeypatch.setattr(view.CallGraphClient, "extract_call_graph", lambda *_: frozenset())
    monkeypatch.setattr(view, "propose", lambda *_: ())
    with pytest.raises(ValueError, match="concurrent"):
        view.conditional_getters(fake_publication(object(), object()))
