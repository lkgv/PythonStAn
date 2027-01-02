"""Synthetic IR-role and non-interference checks for conditional constructors."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import patch

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.gates import (
    witness_ctor_v31 as ctor,
    witness_search_v31 as search,
)
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

SOURCE = """class Product:
    def __init__(self, x): self.value=x
    def clone(self, x): return self.__class__(x)
    def like(self, x): return type(self)(x)
    def bad(self): return self.__class__()
    def packed(self,*args,**kw):return self.__class__(*args,**kw)
    @classmethod
    def build(cls, x): return cls(x)
    @classmethod
    def forward(cls, *args, **kw): return cls(*args,**kw)

class Cabinet:
    maker=Product
    def create(self,x): return self.maker(x)
    def named(self,x):return self.Product(x)
def produce(x, maker=Product):
    return maker(x)
def make(x):
    return Product(x)
def other(ns,x):
    return ns.Product(x)
"""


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
            counts = ctor.release(engine, nominal=nominal, allow=permitted)
            assert counts["conditional"] == counts["emitted"] and not counts["exact"]
            assert counts["cpu_ns"] >= 0
            assert not ctor.release(engine, nominal=nominal, allow=permitted)["emitted"]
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
                    v.operation.removeprefix("ctor_"),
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
    old, _ = _run(tmp_path, SOURCE, disabled=True)
    out, trace = _run(tmp_path, SOURCE)
    compatible = {
        "Product.clone",
        "Product.like",
        "Product.packed",
        "Product.build",
        "Product.forward",
        "Cabinet.create",
        "produce",
    }
    expected = {("sample." + source, "sample.Product.__init__") for source in compatible}
    assert trace["pairs"] == expected
    assert {v.operation for v in trace["events"]} == {
        "ctor_class",
        "ctor_cls",
        "ctor_type",
        "ctor_constant",
        "ctor_default",
    }
    assert _view(old, "Exact") == _view(out, "Exact")
    for prev, current in zip(_view(old, "HeuristicSeed"), _view(out, "HeuristicSeed"), strict=True):
        assert prev <= current and expected <= current
    s = out.pt_solver
    assert s._vals == old.pt_solver._vals and s._call_evidence == old.pt_solver._call_evidence
    assert s._frames.stats() == old.pt_solver._frames.stats()
    witness = s.contracts.call_witnesses
    key = next(k for k, slot in s._vals.items() if slot.v_exact)
    s._rederive((key,))
    assert not s._settled_property_calls()
    s.solve_to_fixpoint()
    assert s.settled_publication() and s.settled_publication() is not witness.revision
    assert all(not expected.intersection(v) for v in _view(out, "HeuristicSeed"))


def test_symbol_arm(tmp_path):
    _, plain = _run(tmp_path, SOURCE)
    _, broad = _run(tmp_path, SOURCE, nominal=True)
    assert broad["pairs"] - plain["pairs"] == {
        ("sample.Cabinet.named", "sample.Product.__init__"),
        ("sample.other", "sample.Product.__init__"),
    }


@pytest.mark.parametrize("toggle", ["closed", "stop"])
def test_no_override(tmp_path, toggle):
    _, record = _run(tmp_path, SOURCE, toggle=toggle, nominal=True)
    assert not record["events"]


@pytest.mark.parametrize("excluded", ["sample.Product", "sample.Product.__init__"])
def test_allowlist(tmp_path, excluded):
    _, record = _run(tmp_path, SOURCE, nominal=True, permitted=lambda q: q != excluded)
    assert not record["events"]


@pytest.mark.parametrize(
    "expr",
    [
        "self.__class__()",
        "self.__class__(x,1)",
        "self.__class__(x,x=1)",
        "self.__class__(y=x)",
        "self.__class__(**x)",
        "self.__class__(*x)",
        "type(self)()",
        "type(self)(x,1)",
        "type(1)(x)",
        "other.__class__(x)",
    ],
)
def test_incompatible_shape(tmp_path, expr):
    src = SOURCE.replace("return self.__class__(x)", "return " + expr)
    _, record = _run(tmp_path, src)
    assert ("sample.Product.clone", "sample.Product.__init__") not in record["pairs"]


@pytest.mark.parametrize("binding", ["def type(arg):return None\n", "from missing import type\n"])
def test_shadowed_type(tmp_path, binding):
    _, record = _run(tmp_path, binding + SOURCE)
    assert ("sample.Product.like", "sample.Product.__init__") not in record["pairs"]


def test_lowercase_unrelated_field(tmp_path):
    _, record = _run(tmp_path, SOURCE.replace("ns.Product(x)", "ns.product(x)"), nominal=True)
    assert ("sample.other", "sample.Product.__init__") not in record["pairs"]


def test_descendant_inherits_factory(tmp_path):
    src = (
        SOURCE
        + """
class Sub(Product):
    def __init__(self,x):self.other=x
class Over(Product):
    def __init__(self,x): self.other=x
    def clone(self,x):return None
"""
    )
    _, record = _run(tmp_path, src)
    assert ("sample.Product.clone", "sample.Sub.__init__") in record["pairs"]
    assert ("sample.Product.clone", "sample.Over.__init__") not in record["pairs"]


@pytest.mark.parametrize(
    "edit",
    [
        "kw.clear()",
        "kw['unknown']=None",
        "del kw['x']",
        "alias=kw",
        "kw[opaque]=1",
    ],
)
def test_forwarded_mapping_uncertain(tmp_path, edit):
    src = SOURCE.replace(
        "def packed(self,*args,**kw):return",
        f"def packed(self,*args,**kw):\n        {edit}\n        return",
    )
    _, record = _run(tmp_path, src)
    assert ("sample.Product.packed", "sample.Product.__init__") not in record["pairs"]
