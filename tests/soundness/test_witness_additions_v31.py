"""Conditional supplements must preserve exact events, solver state and closure."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.gates import (
    witness_additions_v31 as extras,
    witness_publication_v31 as publication,
)
from pythonstan.tcb_core.options import (
    ContractKind as Kind,
    ContractQuery as Query,
    FixpointPlan,
    PointerAnalysisOptions,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

PROGRAM = """
class Base:
    def get(self, key):
        return self.enabled

class Settings(Base):
    def __getattr__(self, label):
        return True

class App:
    def __init__(self):
        self._conf = Settings()

    @property
    def config(self):
        return self._conf

    @config.setter
    def config(self, value):
        self._conf = value

def get_title(app):
    return app.config.title

def get_other(app):
    return app.config.get("field")

def ignore():
    return 17
"""


def run(root, enabled, source=PROGRAM):
    (root / "app.py").write_text(source)
    cfg = PointerAnalysisOptions(
        fixpoint=FixpointPlan(
            positive_events=True, conditional_events=enabled, independent_stages=True
        ),
        separate_decorator_returns=True,
    )
    return DemandDrivenOrchestrator().run_project(
        str(root), pointer_opts=cfg, enable_local_refine=False
    )


def tables(out):
    s = out.pt_solver
    graphs = (s.call_edges(), CallGraphClient().extract_call_graph(out, current=True))
    return tuple(
        {
            (*canonical_call_pair(e.caller_scope, e.callee_qualname), e.callsite_line, e.provenance)
            for e in g
        }
        for g in graphs
    )


def test_terminal(tmp_path):
    prior = run(tmp_path, False)
    session = []

    def save(s):
        session.append(s)
        return original(s)

    original = publication.supplement
    with patch.object(publication, "supplement", save):
        out = run(tmp_path, True)
    assert len(session) == 1
    s = out.pt_solver
    assert s.settled_publication()
    assert prior.pt_solver._vals == s._vals
    assert prior.pt_solver._intern.slot_count() == s._intern.slot_count()
    assert prior.pt_solver._intern.atom_count() == s._intern.atom_count()

    def exact(items):
        return {t for t in items if t[-1] == "Exact"}

    left, right = tables(prior), tables(out)
    assert tuple(map(exact, left)) == tuple(map(exact, right))
    for a, b in zip(left, right, strict=True):
        assert a <= b
        new = {(c, t) for c, t, n, tag in b - a if tag == "HeuristicSeed"}
        assert ("app.get_title", "app.App.config") in new
        assert ("app.get_title", "app.Settings.__getattr__") in new
        assert not any(c == "app.ignore" for c, t in new)
    ws = publication.current(s)
    assert ws and dict(ws.metrics)["terminal_added"] >= 2
    assert all(w.proof.anchor is None and w.receiver.ident is None for w in ws.proof if not w.exact)
    before = tables(out)
    publication.supplement(session[0])
    assert tables(out) == before
    with patch.object(type(s), "settled_publication", return_value=None):
        assert publication.current(s) is None


def test_cannot_duplicate_or_reuse_host():
    x = Query("app.A.fn", Kind.FAMILY_EVENT, "3.2.3.5", ("app.B",))
    bad = Query("app.A.fn", Kind.FAMILY_EVENT, "0.2.3.e", ("app.B",))
    key = ("app.A.fn", (3, 2, 3, 5))
    assert extras.choices(SimpleNamespace(queries=(x, bad))) == {key: ("app.B",)}
    assert extras.choices(SimpleNamespace(queries=(x, x))) == {}
    with pytest.raises(ValueError):
        FixpointPlan(conditional_events=True)
    with pytest.raises(ValueError):
        FixpointPlan(conditional_events=1, positive_events=True)


@pytest.mark.parametrize("change", ("ordinary", "unrelated", "unassigned", "shadow"))
def test_requires_getter_and_shape(tmp_path, change):
    src = PROGRAM
    if change == "ordinary":
        src = src.replace("@property", "").replace("@config.setter", "")
    if change == "unrelated":
        src = src.replace(".config.title", ".other.title")
    if change == "unassigned":
        src = src.replace("self._conf = Settings()", "pass")
    if change == "shadow":
        src = src.replace("def __init__(self):", "def __init__(self, Settings):")
    out = run(tmp_path, True, src)
    for r in tables(out):
        assert ("app.get_title", "app.Settings.__getattr__") not in {(a, b) for a, b, _, _ in r}
