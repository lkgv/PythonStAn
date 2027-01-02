"""Synthetic IR-role and non-interference checks for conditional protocols."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import patch

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.gates import (
    witness_protocol_v31 as protocol,
    witness_search_v31 as search,
)
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

SOURCE = """class Probe:
    def __eq__(self, x):
        self.observed = x
        return True
    def __neg__(self):
        return 1
    def __add__(self, other):
        return self
    def __radd__(self, other):
        return self
    def __lt__(self, other):
        return True
    def __gt__(self, other):
        return True
    def __call__(self, value):
        return value
    def __len__(self):
        return 1
    def __repr__(self):
        return "Probe"
    def fn(self):
        return EXPR
"""
FRESH = (
    SOURCE.replace("EXPR", "None")
    + """
def run():
    item = Probe()
    return item==1

run()
"""
)


def _run(folder, src, *, disabled=False, toggle="", nominal=False, permitted=None):
    trace = {}
    old = search.Search.run

    def hook(engine, questions, **kwargs):
        t = old(engine, questions, **kwargs)
        if toggle == "stop":
            t.stop = True
        if toggle == "closed":
            engine.ev = replace(engine.ev, closed=frozenset(engine.world.layout))
        before = dict(t.events)
        values = tuple((k, tuple(v.items())) for k, v in t.values.items())
        marks = tuple((k, tuple(v.items())) for k, v in t.links.items())
        if not disabled:
            counts = protocol.release(engine, nominal=nominal, allow=permitted)
            assert counts["conditional"] == counts["emitted"] and not counts["exact"]
            assert counts["cpu_ns"] >= 0
            assert not protocol.release(engine, nominal=nominal, allow=permitted)["emitted"]
        assert values == tuple((k, tuple(v.items())) for k, v in t.values.items())
        assert marks == tuple((k, tuple(v.items())) for k, v in t.links.items())
        assert all(t.events[k] is v for k, v in before.items())
        extra = [v for k, v in t.events.items() if k not in before]
        assert all(not v.exact and v.site not in engine.ev.closed for v in extra)
        assert all(
            v.receiver.ident is None
            and v.proof.anchor is None
            and v.proof.request is None
            and v.proof.allocation is None
            for v in extra
        )
        trace.update(
            events=extra,
            pairs={
                (engine.world.units[v.host].qualname, engine.world.units[v.target].qualname)
                for v in extra
            },
            roles={
                (
                    v.operation.removeprefix("protocol_"),
                    engine.world.units[v.target].qualname.rpartition(".")[2],
                )
                for v in extra
            },
        )
        return t

    opts = PointerAnalysisOptions(
        fixpoint=FixpointPlan(independent_stages=True, positive_events=True),
        separate_decorator_returns=True,
    )
    with patch.object(search.Search, "run", hook):
        (folder / "sample.py").write_text(src)
        out = DemandDrivenOrchestrator().run_project(
            str(folder), pointer_opts=opts, enable_local_refine=False
        )
    assert out.pt_solver.settled_publication() and not out.pt_solver._budget_exhausted
    return out, trace


def _view(out, kind):
    native = out.pt_solver.call_edges()
    client = CallGraphClient().extract_call_graph(out, current=True)
    return tuple(
        {
            canonical_call_pair(e.caller_scope, e.callee_qualname)
            for e in source
            if e.provenance == kind
        }
        for source in (native, client)
    )


def test_no_exact_authority_and_dred(tmp_path):
    old, _ = _run(tmp_path, FRESH, disabled=True)
    out, trace = _run(tmp_path, FRESH)
    edge = ("sample.run", "sample.Probe.__eq__")
    assert trace["pairs"] == {edge}
    assert trace["roles"] == {("left", "__eq__")}
    assert _view(old, "Exact") == _view(out, "Exact")
    for prev, current in zip(_view(old, "HeuristicSeed"), _view(out, "HeuristicSeed"), strict=True):
        assert prev <= current and current - prev == {edge}
    s = out.pt_solver
    assert s._vals == old.pt_solver._vals and s._call_evidence == old.pt_solver._call_evidence
    assert s._frames.stats() == old.pt_solver._frames.stats()
    witness = s.contracts.call_witnesses
    # Dirty a native slot after materialization. All supplemental calls expire.
    key = next(k for k, slot in s._vals.items() if slot.v_exact)
    s._rederive((key,))
    assert not s._settled_property_calls()
    s.solve_to_fixpoint()
    assert s.settled_publication() and s.settled_publication() is not witness.revision
    assert all(edge not in v for v in _view(out, "HeuristicSeed"))


@pytest.mark.parametrize(
    "expr,role,target",
    [
        ("self==1", "left", "__eq__"),
        ("self<1", "left", "__lt__"),
        ("1<self", "reflected", "__gt__"),
        ("self+1", "left", "__add__"),
        ("1+self", "reflected", "__radd__"),
        ("self(2)", "callable", "__call__"),
        ("self(value=2)", "callable", "__call__"),
        ("repr(self)", "builtin", "__repr__"),
        ("-self", "unary", "__neg__"),
    ],
)
def test_operator_orientation_and_arity(tmp_path, expr, role, target):
    _, trace = _run(tmp_path, SOURCE.replace("EXPR", expr))
    assert trace["roles"] == {(role, target)}


@pytest.mark.parametrize(
    "expr",
    [
        "1 is self",
        "self is None",
        "self is not None",
        "self()",
        "self(1,2)",
        "self(2,value=3)",
        "self(key=2)",
        "self(*args)",
        "self(**opts)",
        "repr(self,1)",
        "self[1]",
    ],
)
def test_not_a_compatible_operation(tmp_path, expr):
    _, trace = _run(tmp_path, SOURCE.replace("EXPR", expr))
    assert not trace["events"]


@pytest.mark.parametrize("toggle", ["stop", "closed"])
def test_embargo(tmp_path, toggle):
    _, trace = _run(tmp_path, FRESH, toggle=toggle)
    assert not trace["events"]


@pytest.mark.parametrize("scope", ["sample.Probe", "sample.Probe.__eq__", "sample.run"])
def test_source_allowlist(tmp_path, scope):
    _, trace = _run(tmp_path, FRESH, permitted=lambda q: q != scope)
    assert not trace["events"]


def test_builtin_shadow(tmp_path):
    src = "def repr(x): return 1\n" + SOURCE.replace("EXPR", "repr(self)")
    _, trace = _run(tmp_path, src)
    assert not trace["events"]


def test_fallback_order(tmp_path):
    src = SOURCE.replace("EXPR", "not self").replace(
        "    def __len__", "    def __bool__(self): return True\n    def __len__"
    )
    _, trace = _run(tmp_path, src)
    assert trace["roles"] == {("unary", "__bool__")}


def test_inherited_host(tmp_path):
    src = (
        SOURCE.replace("EXPR", "self<1")
        + "\nclass C(Probe):\n    def __lt__(self,x): return False\n"
    )
    _, trace = _run(tmp_path, src)
    assert trace["pairs"] == {
        ("sample.Probe.fn", "sample.Probe.__lt__"),
        ("sample.Probe.fn", "sample.C.__lt__"),
    }


def test_overridden_host_not_enabled(tmp_path):
    src = (
        SOURCE.replace("EXPR", "self<1")
        + "\nclass C(Probe):\n    def __lt__(self,x): return False\n    def fn(self):return 1\n"
    )
    _, trace = _run(tmp_path, src)
    assert trace["pairs"] == {("sample.Probe.fn", "sample.Probe.__lt__")}


def test_nominal_arm(tmp_path):
    src = SOURCE.replace("EXPR", "None") + "\ndef run(probe):\n    return probe==1\n"
    _, no = _run(tmp_path, src)
    _, yes = _run(tmp_path, src, nominal=True)
    assert not no["events"]
    assert yes["pairs"] == {("sample.run", "sample.Probe.__eq__")}
