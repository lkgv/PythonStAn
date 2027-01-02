"""An externally nominated role carries no exact provenance."""

from __future__ import annotations

import ast
from dataclasses import replace

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.gates import witness_publication_v31 as pub
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, Request
from pythonstan.tcb_core.options import (
    ContractKind,
    ContractQuery,
    FixpointPlan,
    PointerAnalysisOptions,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator


def program(action="return arg.execute(4)", body="return self.secondary()", *, head="self, i"):
    return f"""class Example:
    def execute({head}):
        {body}

    def secondary(self):
        return 1


def call(arg):
    {action}
"""


def run(tmp_path, text, offers=()):
    (tmp_path / "demo.py").write_text(text)
    opt = PointerAnalysisOptions(
        fixpoint=FixpointPlan(
            positive_events=True,
            conditional_events=True,
            independent_stages=True,
            queries=tuple(offers),
        ),
        separate_decorator_returns=True,
    )
    return DemandDrivenOrchestrator().run_project(
        str(tmp_path), pointer_opts=opt, enable_local_refine=False
    )


def first(out, name):
    return next(u for u in out.pt_solver._scopes.values() if u.qualname == "demo." + name)


def span(sp):
    return ".".join(map(str, sp))


def offer(
    out,
    text,
    *,
    host="call",
    line=None,
    op="method",
    action=None,
    target="demo.Example.execute",
    cls="demo.Example",
    bridge="formal",
    producer=None,
    place=None,
):
    unit = first(out, host)
    node = next(
        n
        for n in ast.walk(ast.parse(text))
        if isinstance(n, ast.Call if op == "method" else ast.Attribute)
        and n.lineno == (line or text.count("\n"))
    )
    at = place or _span(unit.stmts[0])
    data = dict(
        op=op,
        act=action or op,
        **{"class": cls},
        target=target,
        bridge=bridge,
        producer=producer or unit.qualname,
        home=unit.qualname,
        at=span(at),
    )
    return ContractQuery(
        unit.qualname,
        ContractKind.ROLE_EVENT,
        span(_span(node)),
        tuple(f"{k}={v}" for k, v in data.items()),
    )


def observed(out):
    s = out.pt_solver
    entry = pub.current(s)
    assert entry is not None
    return {k.removeprefix("role_"): v for k, v in entry.metrics if k.startswith("role_")}


def test_bound_chain(tmp_path):
    text = program()
    b = run(tmp_path, text)
    q = offer(b, text)
    a = run(tmp_path, text, (q,))
    s = a.pt_solver
    result = observed(a)
    assert result["attempts"] == result["bound"] == 1, result
    assert b.pt_solver._vals == s._vals
    assert b.pt_solver._call_evidence == s._call_evidence
    assert b.pt_solver._frames.stats() == s._frames.stats()
    for edges in (s.call_edges(), CallGraphClient().extract_call_graph(a, current=True)):
        assert any(
            canonical_call_pair(e.caller_scope, e.callee_qualname)
            == ("demo.call", "demo.Example.execute")
            and e.provenance == "HeuristicSeed"
            for e in edges
        ), (result, edges)
        assert not any(
            canonical_call_pair(e.caller_scope, e.callee_qualname)
            == ("demo.call", "demo.Example.execute")
            and e.provenance == "Exact"
            for e in edges
        )
    weak = [e for e in pub.current(s).proof if e.proof.request is not None]
    assert weak and all(e.proof.anchor is e.receiver.ident is None and not e.exact for e in weak)
    s._publication = None
    assert pub.current(s) is None


@pytest.mark.parametrize(
    "bad",
    [
        dict(op="read"),
        dict(cls="demo.Absent"),
        dict(target="demo.Example.secondary"),
        dict(action="getter"),
        dict(bridge="free"),
        dict(producer="demo.Example.execute"),
        dict(place=(0, 0, 0, 0)),
        dict(bridge="field"),
    ],
)
def test_untrusted(tmp_path, bad):
    text = program()
    base = run(tmp_path, text)
    if bad.get("op") == "read":
        bad.pop("op")
        q = offer(base, text)
        q = replace(q, members=("op=read", *q.members[1:]))
    else:
        q = offer(base, text, **bad)
    result = observed(run(tmp_path, text, [q]))
    assert result.get("refused") == 1 and not result.get("bound"), result


def test_bind_refusal(tmp_path):
    text = program(head="self, i, j")
    base = run(tmp_path, text)
    result = observed(run(tmp_path, text, [offer(base, text)]))
    assert result.get("reason_binding") == 1, result


def test_identity_reconstruction(tmp_path):
    text = program()
    q = offer(run(tmp_path, text), text)
    for mutant in (
        replace(q, members=q.members[::-1]),
        replace(q, members=q.members[:-1]),
        replace(q, subject="\u0661.1.1.1"),
        replace(q, subject="0.0.5000000000000000.1"),
    ):
        with pytest.raises(Refused):
            Request.decode(mutant)
