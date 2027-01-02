from __future__ import annotations

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.gates import witness_publication_v31 as pub
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

PROGRAM = """class Example:
    def fetch(self):
        return 1

    def store(self, value):
        pass

    number = property(fetch, store)

    @property
    def first(self):
        return 42

    @property
    def _private(self):
        return 13

    def mirror(self):
        result = {}
        for key, value in self.__class__.__dict__.items():
            if key[:1] != '_' and isinstance(value, property):
                result[key] = getattr(self,key)
        return result

    def update(self):
        self.number = 3
        return self.number
"""


def solve(tmp, source, enabled=True):
    (tmp / "unit.py").write_text(source)
    plan = FixpointPlan(
        positive_events=True,
        conditional_events=True,
        independent_stages=True,
        demand_property_calls=enabled,
    )
    out = DemandDrivenOrchestrator().run_project(
        str(tmp),
        pointer_opts=PointerAnalysisOptions(fixpoint=plan, separate_decorator_returns=True),
        enable_local_refine=False,
    )
    s = out.pt_solver
    current = pub.current(s)
    calls = set()
    for o, (_, e) in zip(current.proof, current.edges, strict=True):
        if not o.operation.startswith(("reflected_property", "property_alias_")):
            continue
        assert o.proof.anchor is None and o.receiver.ident is None and not o.exact
        assert e.provenance == "HeuristicSeed"
        calls.add(canonical_call_pair(e.caller_scope, e.callee_qualname))
    for edges in (s.call_edges(), CallGraphClient().extract_call_graph(out, current=True)):
        assert calls <= {
            canonical_call_pair(e.caller_scope, e.callee_qualname)
            for e in edges
            if e.provenance == "HeuristicSeed"
        }
    return s, calls


@pytest.mark.parametrize(
    "iteration", ["self.__class__.__dict__", "type(self).__dict__", "vars(type(self))"]
)
def test_reflected(tmp_path, iteration):
    text = PROGRAM.replace("self.__class__.__dict__", iteration)
    control, _ = solve(tmp_path, text, False)
    s, calls = solve(tmp_path, text)
    assert ("unit.Example.mirror", "unit.Example.first") in calls, calls
    assert ("unit.Example.mirror", "unit.Example._private") not in calls
    assert ("unit.Example.update", "unit.Example.fetch") in calls
    assert ("unit.Example.update", "unit.Example.store") in calls
    assert s._call_evidence == control._call_evidence
    assert s.call_effects_by_statement()
    for site, effect in s.call_effects_by_statement():
        assert {x.callee_qualname for x in s._calls_by_stmt[site]} == {"builtins.getattr"}
        assert effect.provenance == "HeuristicSeed"
        assert (site, effect) in s.call_edges_by_statement()
    assert s._vals == control._vals
    assert s._frames.stats() == control._frames.stats()


@pytest.mark.parametrize(
    "left,right",
    [
        ("self.__class__.__dict__", "self.__dict__"),
        ("getattr(self,key)", "getattr(value,key)"),
        ("getattr(self,key)", "getattr(self,value)"),
        ("isinstance(value, property)", "isinstance(value, str)"),
        ("self.__class__.__dict__", "other.__class__.__dict__"),
        ("class Example:", "def getattr(v,k): return 1\nclass Example:"),
        ("class Example:", "property = foreign\nclass Example:"),
        ("def first(self):", "def first(self, bad):"),
    ],
)
def test_reflected_refusal(tmp_path, left, right):
    _, calls = solve(tmp_path, PROGRAM.replace(left, right))
    assert not any(h.endswith(".mirror") for h, t in calls)


@pytest.mark.parametrize(
    "left,right",
    [
        ("class Example:", "property = foreign\nclass Example:"),
        ("def fetch(self):", "def fetch(self,more):"),
        ("property(fetch, store)", "foreign(fetch,store)"),
        ("property(fetch, store)", "property(foreign,store)"),
        ("return self.number", "return other.number"),
    ],
)
def test_alias_refusal(tmp_path, left, right):
    _, calls = solve(tmp_path, PROGRAM.replace(left, right))
    assert not any(t.endswith(".fetch") for h, t in calls)
