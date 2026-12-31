"""The external receiver view may propose a property but never supply an entry."""

from collections import Counter
from types import SimpleNamespace as NS

import pytest
from scripts.v31.property_candidates import choose, collect, exposed, ordinary, propose
from scripts.v31.property_trial import design

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, _Calls
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

SOURCE = """class Menu:
    @property
    def name(self):
        return "initial"

    def use(self):
        return self.name

    def _preview(self):
        return self.name

    def _rebound(self):
        self = None
        return self.name

    @staticmethod
    def _static(self):
        return self.name

    def _other(self, other):
        return other.name

    def _nested(self):
        def render():
            return self.name
        return render()
"""


def session(tmp):
    (tmp / "surface.py").write_text(SOURCE)
    return DemandDrivenOrchestrator().run_project(str(tmp), enable_local_refine=False)


def test_the_projection_does_not_inject_a_call_into_the_solver(tmp_path):
    out = session(tmp_path)
    client = CallGraphClient()
    pub = out.pt_solver.settled_publication()
    before = client.extract_call_graph(out, current=True)
    rows = propose(out)
    assert out.pt_solver.settled_publication() is pub
    assert client.extract_call_graph(out, current=True) == before
    assert all(x.provenance == "HeuristicSeed" for x in rows)
    assert {r.caller for r in rows} <= {"surface.Menu.use", "surface.Menu._preview"}


def test_recognized_load_and_closed_receiver_guard(tmp_path, monkeypatch):
    out = session(tmp_path)
    facts = _Calls(out, allow_lexical_heuristics=False)
    assert ("surface.Menu", "name") in facts.properties
    fn = facts.names["surface.Menu.use"]
    owner = facts.names["surface.Menu"]
    labels = Counter(s.qualname for s in facts.scopes)
    monkeypatch.setattr(facts, "is_open", lambda *args: False)
    assert ordinary(facts, fn, labels) is None
    monkeypatch.setattr(facts, "is_open", lambda *args: True)
    assert ordinary(facts, fn, labels) is owner
    (row,) = collect(facts, fn, owner, labels)
    assert row.callee == "surface.Menu.name" and row.public
    labels[fn.qualname] += 1
    assert ordinary(facts, fn, labels) is None


def test_unsettled_publication_rejected():
    with pytest.raises(ValueError):
        propose(NS(pt_solver=NS(settled_publication=lambda: None)))


def fake():
    return NS(
        lineage=lambda key: ("Derived", "Base"),
        properties={("Base", "x"): "Base.x"},
        names={k: NS(stmts=[]) for k in ("Derived", "Base")},
    )


def test_no_random_owner_on_incomplete_or_conflicting_lineages():
    labels = Counter(["Derived", "Base"])
    q = fake()
    assert choose(q, "Derived", "x", labels) == ("Base", "Base.x")
    assert choose(q, "Derived", "y", labels) is None
    labels["Derived"] += 1
    assert choose(q, "Derived", "x", labels) is None
    labels["Derived"] = 1
    q.properties["Derived", "x"] = "Derived.x"
    assert choose(q, "Derived", "x", labels) is None


@pytest.mark.parametrize(
    "name,visible", [("reader", True), ("_internal", False), ("__get__", True), ("__secret", False)]
)
def test_access_is_conventional_only(name, visible):
    assert exposed(name) is visible


def test_three_global_backgrounds_remain_in_scope():
    assert [r[0] for r in design(dict(uid=28), {})] == ["H", "O2", "S2"]
