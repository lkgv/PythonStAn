"""The two receiver paths preserve the S6T positive and conditional boundaries."""

from collections import Counter
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.gates import witness_publication_v31 as publication
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

CORE = """
class Builder:
    def __init__(self, x):
        self.x = x

class Package:
    Builder = Builder

    def __init__(self, x):
        self.obj = self.Builder(x)

class Dispatch:
    def __init__(self):
        self.rows = ((1, self.first), (2, self.second))

    def choose(self, selector):
        for tag, callback in self.rows:
            matches = tag.__eq__(selector)
            if matches:
                return callback(selector)
        return selector

    def first(self, x):
        return x

    def second(self, x):
        return x + 1
"""
APP = """
from core import Package, Dispatch
unit = Package(7)
tree = Dispatch()
answer = tree.choose(1)
"""


def solve(tmp_path, **flags):
    (tmp_path / "core.py").write_text(CORE)
    (tmp_path / "app.py").write_text(APP)
    options = PointerAnalysisOptions(
        fixpoint=FixpointPlan(independent_stages=True, decorated_seeds=True, **flags),
        separate_decorator_returns=True,
    )
    return DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        pointer_opts=options,
        enable_local_refine=False,
        enable_smt=False,
        enable_backfill=False,
        max_refinement_queries=0,
    )


def joint(out):
    s = out.pt_solver
    primary = s.call_edges()
    graph = CallGraphClient().extract_call_graph(out, current=True)

    def records(items):
        return {
            (*canonical_call_pair(e.caller_scope, e.callee_qualname), e.callsite_line)
            for e in items
            if e.provenance == "Exact"
        }

    return records(primary) & records(graph)


@pytest.mark.parametrize("conditional", [False, True])
def test_joint_and_timing(tmp_path, conditional):
    out = solve(tmp_path, positive_events=True, conditional_events=conditional)
    s = out.pt_solver
    data = publication.current(s)
    assert data is not None
    counts = dict(data.metrics)
    costs = [counts[k + "_cpu_ns"] for k in ("registry", "tuple", "alias")]
    assert all(v >= 0 for v in costs)
    assert sum(costs) <= counts["registered_paths_cpu_ns"] <= counts["cpu_ns"]
    rows = [p for p in data.proof if p.operation in ("tuple_registry", "class_alias_init")]
    assert Counter(p.operation for p in rows) == {"tuple_registry": 2, "class_alias_init": 1}
    assert all(p.exact and p.proof.request is None for p in rows)
    assert all(p.receiver.ident in s._slot(p.proof.anchor).v_exact for p in rows)
    assert {
        ("core.Package.__init__", "core.Builder.__init__"),
        ("core.Dispatch.choose", "core.Dispatch.first"),
        ("core.Dispatch.choose", "core.Dispatch.second"),
    } <= {(c, t) for c, t, _ in joint(out)}


@pytest.mark.parametrize(
    "flags", [{"positive_events": False}, {"positive_events": True, "stage_one": False}]
)
def test_disabled(tmp_path, flags):
    with patch.object(publication.registry, "supplement", side_effect=AssertionError):
        out = solve(tmp_path, **flags)
    assert publication.current(out.pt_solver) is None


def test_exhausted():
    # A dormant publisher must not consult the table or build a proof index.
    ctx = SimpleNamespace(s=SimpleNamespace(_budget_exhausted=True))
    publication.registry.supplement(ctx, None)
