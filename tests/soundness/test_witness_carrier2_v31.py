"""Synthetic-only witnesses for conditional, value-free packed call shapes."""

from __future__ import annotations

import ast
from dataclasses import replace
from unittest.mock import patch

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.gates import witness_carrier2_v31 as gate, witness_search_v31 as search
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

HOST = "sample.Example.forward"
TARGET = "sample.Leaf.handle"


def program(call="self.handle(*items)", receiver="items", params="a, b", before="", after=""):
    entries = [*([before] if before else []), "return " + call]
    body = "\n        ".join(entries)
    return f"""class Example:
    def forward(self, {receiver}):
        {body}

class Leaf(Example):
    def handle(self,{params}):
        return 1

{after}
"""


def graph(out, level):
    return tuple(
        {
            canonical_call_pair(e.caller_scope, e.callee_qualname)
            for e in edges
            if e.provenance == level
        }
        for edges in (
            out.pt_solver.call_edges(),
            CallGraphClient().extract_call_graph(out, current=True),
        )
    )


def run(folder, text=None, *, chosen=None, disable=False, tamper=None, permit=None):
    source = text or program()
    observations = {}
    prev = search.Search.run

    def inject(engine, questions, **kwargs):
        table = prev(engine, questions, **kwargs)
        if tamper == "closed":
            engine.ev = replace(engine.ev, closed=frozenset(engine.world.layout))
        if tamper == "stopped":
            table.stop = True
        prior = dict(table.events)
        old = {k: dict(v) for k, v in table.values.items()}
        before = (len(table.links), len(table.pending), len(table.watch), len(table.seen))
        metrics = {} if disable else gate.release(engine, chosen, allow=permit)
        if not disable:
            assert not gate.release(engine, chosen, allow=permit)["emitted"]
        added = [e for k, e in table.events.items() if k not in prior]
        assert all(
            not e.exact
            and e.proof.anchor is None
            and e.proof.allocation is None
            and e.receiver.ident is None
            and e.site not in engine.ev.closed
            for e in added
        )
        assert all((event.proof.request is not None) == (chosen is not None) for event in added)
        assert old == table.values and before == (
            len(table.links),
            len(table.pending),
            len(table.watch),
            len(table.seen),
        )
        assert all(table.events[k] is v for k, v in prior.items())
        observations.update(
            stats=metrics,
            pairs={
                (engine.world.units[e.host].qualname, engine.world.units[e.target].qualname)
                for e in added
            },
        )
        return table

    with patch.object(search.Search, "run", inject):
        (folder / "sample.py").write_text(source)
        opts = PointerAnalysisOptions(
            fixpoint=FixpointPlan(positive_events=True, independent_stages=True),
            separate_decorator_returns=True,
        )
        out = DemandDrivenOrchestrator().run_project(
            str(folder), pointer_opts=opts, enable_local_refine=False
        )
    return out, observations


def test_positive_arity_and_no_physical_lift(tmp_path):
    before, _ = run(tmp_path, disable=True)
    out, obs = run(tmp_path)
    assert obs["pairs"] == {(HOST, TARGET)}
    assert (
        obs["stats"]["source_binder_attempts"] >= 1 and obs["stats"]["target_binder_attempts"] >= 1
    )
    assert graph(out, "Exact") == graph(before, "Exact")
    assert (
        out.pt_solver._vals == before.pt_solver._vals
        and out.pt_solver._frames.stats() == before.pt_solver._frames.stats()
    )
    assert out.pt_solver._call_evidence == before.pt_solver._call_evidence
    assert all((HOST, TARGET) in v for v in graph(out, "HeuristicSeed"))
    s = out.pt_solver
    key = next(k for k, v in s._vals.items() if v.v_exact)
    s._rederive((key,))
    s.solve_to_fixpoint()
    assert all((HOST, TARGET) not in v for v in graph(out, "HeuristicSeed"))


@pytest.mark.parametrize(
    ("call", "source", "target"),
    [
        ("self.handle(*items)", "items", "a, b"),
        ("self.handle(*items)", "items", "a, /, b"),
        ("self.handle(*items)", "*, items", "a=2, b=3"),
        ("self.handle(*items, last=1)", "items", "a, *, last"),
        ("self.handle(**options)", "options", "left, right"),
        ("self.handle(**options)", "options", "*, required"),
        ("self.handle(*items, **options)", "items, options", "a, /, *, required"),
        ("self.handle(*(1,2))", "unused", "a,b"),
        ("self.handle(*[1,2])", "unused", "a,b"),
        ("self.handle(**{'a':1,'b':2})", "ignored", "a,b"),
        ("self.handle(**dict(a=1,b=2))", "unused", "a,b"),
    ],
)
def test_checked_dual_arity(tmp_path, call, source, target):
    _, r = run(tmp_path, program(call, source, target))
    assert r["pairs"] == {(HOST, TARGET)}, r["stats"]


@pytest.mark.parametrize(
    ("call", "source", "params", "prior"),
    [
        ("self.handle(*items)", "items", "a,*,b", ""),
        ("self.handle(**items)", "items", "a,/,b", ""),
        ("self.handle(1,a=2,**items)", "items", "a,b", ""),
        ("self.handle(*items,**items)", "items", "a,b", ""),
        ("self.handle(*items)", "items", "a,b", "items=()"),
        ("self.handle(*items)", "items", "a,b", "items.clear()"),
        ("self.handle(*items)", "items", "a,b", "other=items"),
        ("self.handle(*items)", "items", "a,b", "leaked=locals()"),
        ("self.handle(*items)", "items", "a,b", "def take(): return items"),
        ("self.handle(*items,*more)", "items,more", "a,b", ""),
        ("self.handle(**items,**more)", "items,more", "a,b", ""),
        ("self.handle(*())", "items", "a,b", ""),
        ("self.handle(*(1,2,3))", "items", "a,b", ""),
        ("self.handle(*[1,*items])", "items", "a,b", ""),
        ("self.handle(*self)", "unused", "a,b", ""),
        ("self.handle(*self.payload)", "items", "a,b", ""),
        ("self.handle(*generate())", "items", "a,b", ""),
        ("self.handle(**{'a':1})", "items", "a,b", ""),
        ("self.handle(**{'a':1,'b':2})", "items", "a", ""),
        ("self.handle(a=1,**{'a':2})", "items", "a", ""),
        ("self.handle(**{'self':1})", "items", "**rest", ""),
        ("self.handle(**{1:2})", "items", "**rest", ""),
        ("self.handle(**dict(a=1))", "dict", "a", ""),
        ("self.handle(*items)", "items", ",".join(f"v{k}" for k in range(17)), ""),
    ],
)
def test_refuse_unknown_rebound_or_incompatible(tmp_path, call, source, params, prior):
    _, r = run(tmp_path, program(call, source, params, prior))
    assert not r["pairs"]


@pytest.mark.parametrize("condition", ("closed", "stopped"))
def test_cannot_override_solver(tmp_path, condition):
    assert not run(tmp_path, tamper=condition)[1]["pairs"]


def selected(src):
    [call] = [
        n
        for n in ast.walk(ast.parse(src))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "handle"
    ]
    return HOST, (call.lineno, call.col_offset, call.end_lineno, call.end_col_offset)


def test_explicit_direction_is_local(tmp_path):
    src = program()
    key = selected(src)
    _, result = run(tmp_path, src, chosen={key: ("sample.Leaf",)})
    assert result["pairs"] == {(HOST, TARGET)}
    assert not run(tmp_path, src, chosen={key: ("sample.Wrong",)})[1]["pairs"]
    assert not run(tmp_path, src, chosen={})[1]["pairs"]
    assert not run(tmp_path, src, permit=lambda q: q != TARGET)[1]["pairs"]


def test_does_not_duplicate_existing_forwarding(tmp_path):
    src = program("self.handle(*items,**options)", "*items,**options", "a,b")
    _, r = run(tmp_path, src)
    assert not r["pairs"] and r["stats"]["existing"] == 1


def test_super_uses_checked_mro(tmp_path):
    src = """class Parent:
    def handle(self,*,left,right):pass

class Example(Parent):
    def forward(self, options):
        return super().handle(**options)
"""
    _, r = run(tmp_path, src)
    assert r["pairs"] == {(HOST, "sample.Parent.handle")}
    _, r = run(tmp_path, src.replace("self, options", "self, options, super"))
    assert not r["pairs"]


def test_keeps_existing_direct_native_receipt(tmp_path):
    src = program().replace("class Leaf(Example):", "")
    _, r = run(tmp_path, src)
    assert not r["pairs"] and r["stats"]["covered"] == 1


def branch(
    guard="items is not None",
    prefix="",
    trailer="",
    kwargs="items=items,**options",
    params="items=None,**payload",
):
    stmt = f"if {guard}: options.update(items.patch(self,**options))"
    pre = "\n        ".join(s for s in (prefix, stmt, trailer) if s)
    return program("self.handle(" + kwargs + ")", "items=None,**options", params, pre)


def test_explicit_optional_branch(tmp_path):
    _, r = run(tmp_path, branch())
    assert r["pairs"] == {(HOST, TARGET)}
    assert r["stats"]["empty_bypass"] == 1


def test_default_tuple(tmp_path):
    src = program(
        "self.handle(*items)", "items=None", "a,b", "items=() if items is None else items"
    )
    _, result = run(tmp_path, src)
    assert result["pairs"] == {(HOST, TARGET)}
    assert result["stats"]["normalized_empty"] == 1


@pytest.mark.parametrize(
    "options",
    (
        dict(guard="items is None"),
        dict(guard="items != None"),
        dict(guard="self is not None"),
        dict(guard="items is not None or True"),
        dict(guard="unknown is not None"),
        dict(prefix="items=source()"),
        dict(prefix="leak(options)"),
        dict(trailer="options.update(f())"),
        dict(trailer="else: options.clear()"),
        dict(trailer="options={}"),
        dict(kwargs="items=items.take(),**options"),
        dict(kwargs="items=items,**options", params="a,b,/"),
        dict(kwargs="**options", params="items"),
    ),
)
def test_optional_updates_fail_closed(tmp_path, options):
    assert not run(tmp_path, branch(**options))[1]["pairs"]


@pytest.mark.parametrize(
    "expr",
    (
        "() if items is not None else items",
        "() if items==None else items",
        "() if items is None else f(items)",
        "() if self is None else items",
        "[0] if items is None else items",
        "items or ()",
    ),
)
def test_unknown_normalization_refused(tmp_path, expr):
    src = program("self.handle(*items)", "items=None", "a,b", "items=" + expr)
    assert not run(tmp_path, src)[1]["pairs"]


def test_mixed_nomination_invalid(tmp_path):
    src = program()
    assert not run(tmp_path, src, chosen={selected(src): ("sample.Leaf", "sample.Unknown")})[1][
        "pairs"
    ]
