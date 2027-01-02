"""Direct checks of requested Exact authority and revocation."""

from __future__ import annotations

import ast
from dataclasses import replace

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.gates import witness_publication_v31 as pub
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.options import (
    ContractKind,
    ContractQuery,
    FixpointPlan,
    PointerAnalysisOptions,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator


def example(key="run", expr="getattr(obj, name)(2)", call="route(Widget(), 'run')"):
    return f"""class Widget:
    def {key}(self, number):
        return number

def route(obj, name):
    return {expr}

{call}
"""


def run(tmp_path, text=None, *, target="demo.Widget.run", offer=True):
    source = text or example()
    (tmp_path / "demo.py").write_text(source)
    route = next(
        n
        for n in ast.walk(ast.parse(source))
        if isinstance(n, ast.FunctionDef) and n.name == "route"
    )
    node = route.body[-1].value
    query = ContractQuery(
        "demo.route", ContractKind.REFLECT_EVENT, ".".join(map(str, _span(node))), (target,)
    )
    plan = FixpointPlan(
        positive_events=True,
        independent_stages=True,
        demand_property_calls=True,
        queries=(query,) if offer else (),
    )
    opt = PointerAnalysisOptions(fixpoint=plan, separate_decorator_returns=True)
    return DemandDrivenOrchestrator().run_project(
        str(tmp_path), pointer_opts=opt, enable_local_refine=False
    )


def exact(edges):
    return {
        canonical_call_pair(e.caller_scope, e.callee_qualname)
        for e in edges
        if e.provenance == "Exact"
    }


def test_approved(tmp_path):
    control = run(tmp_path, offer=False)
    out = run(tmp_path)
    s = out.pt_solver
    ws = pub.current(s)
    assert len(ws.certificates) == 1, dict(ws.metrics)
    (certificate,) = ws.certificates
    assert certificate.event.proof.request == 0
    assert certificate.current(s) and certificate.frame_current(s)
    assert len(certificate.fingerprint.ast_hashes) == 1
    assert certificate.inputs and certificate.frames
    assert s._vals == control.pt_solver._vals
    assert s._call_evidence == control.pt_solver._call_evidence
    pair = ("demo.route", "demo.Widget.run")
    assert pair not in exact(control.pt_solver.call_edges())
    assert pair in exact(s.call_edges())
    assert pair in exact(CallGraphClient().extract_call_graph(out, current=True))
    ((owner, site, edge),) = s.contracts.supported_calls(s)
    assert owner is certificate and (site, edge) in s.call_edges_by_statement()


@pytest.mark.parametrize(
    "text,target",
    [
        (example(call=""), "demo.Widget.run"),
        (example(call="if False:\n    route(Widget(), 'run')"), "demo.Widget.run"),
        (example(call="def unused():\n    route(Widget(), 'run')"), "demo.Widget.run"),
        (example(call="route(Widget(), 'other')"), "demo.Widget.run"),
        (example(expr="getattr(obj, name)()"), "demo.Widget.run"),
        (example(expr="getattr(obj, name)(1,2)"), "demo.Widget.run"),
        (example() + "def getattr(a,b): return a\n", "demo.Widget.run"),
        (example() + "Widget.run = None\n", "demo.Widget.run"),
        (example(), "demo.Widget.fake"),
        (example(expr="getattr(obj, name)(foreign())"), "demo.Widget.run"),
    ],
)
def test_refused(tmp_path, text, target):
    s = run(tmp_path, text, target=target).pt_solver
    assert not tuple(s.contracts.supported_calls(s))


@pytest.mark.parametrize(
    "mutation", ["revision", "slot", "caller", "allocation", "external", "epoch", "budget"]
)
def test_revocation(tmp_path, mutation):
    s = run(tmp_path).pt_solver
    (receipt,) = pub.current(s).certificates
    event = receipt.event
    sid, _, site = receipt.frames[0]
    if mutation == "revision":
        s._publication = None
    elif mutation == "slot":
        s._vals.pop(event.proof.anchor)
    elif mutation == "caller":
        s._calls_by_stmt.pop(site)
    elif mutation == "allocation":
        s._calls_by_stmt.pop(event.proof.allocation)
    elif mutation == "external":
        s._frames.external = s._frames.external | {sid}
    elif mutation == "epoch":
        s.contracts.call_witnesses = replace(
            pub.current(s),
            certificates=(
                replace(receipt, fingerprint=replace(receipt.fingerprint, tamper_epoch=-1)),
            ),
        )
    elif mutation == "budget":
        s._budget_exhausted = True
    assert not tuple(s.contracts.supported_calls(s))
    assert ("demo.route", "demo.Widget.run") not in exact(s.call_edges())
