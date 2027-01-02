"""A successful class-call proof never mints an instance or closes the result."""

from __future__ import annotations

import ast
from dataclasses import replace

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.tcb_core.gates import witness_publication_v31 as pub
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.options import ContractKind, ContractQuery, EntryPointDiscoveryMode
from pythonstan.tcb_core.lattice.intern_table import AtomKind, SlotKind
from tests.soundness.test_convergence_demand_v31 import solve
from tests.soundness.test_verified_reflection_v31 import exact

CLASS = """class Failure(Exception):
    def __init__(self, detail):
        self.detail=detail
"""
BODY = """def check(x):
    if x:
        raise Failure(x)
"""
MAIN = "check(1)\n"
SRC = CLASS + BODY + MAIN


def run(root, src=SRC, files=None, *, offer=False, split=True, closed=True, enabled=True):
    queries = ()
    if offer:
        call = next(
            n
            for n in ast.walk(ast.parse(src))
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "Failure"
        )
        q = ContractQuery(
            "app.check",
            ContractKind.METHOD_EVENT,
            ".".join(map(str, _span(call))),
            ("app.Failure.__init__",),
        )
        queries = (q,)
    return solve(
        root,
        src,
        files,
        enabled=enabled,
        roots=EntryPointDiscoveryMode.MODULE_TOP_ONLY if closed else None,
        queries=queries,
        split_provenance=split,
        conditional_events=True,
    )


def receipts(output):
    return [
        r for r in pub.current(output.pt_solver).certificates if r.family == "class_application"
    ]


@pytest.mark.parametrize("offered", [False, True])
@pytest.mark.parametrize("split", [False, True])
def test_verified_use_without_heap_allocation(tmp_path, offered, split):
    base = run(tmp_path, enabled=False, split=split)
    out = run(tmp_path, offer=offered, split=split)
    s = out.pt_solver
    (receipt,) = receipts(out)
    event = receipt.event
    assert receipt.current(s) and receipt.frame_current(s)
    assert event.proof.request == (0 if offered else None)
    assert event.receiver.form == "class" and event.proof.allocation is None
    assert s._intern.get_atom(event.receiver.ident).kind is AtomKind.CLASS
    assert s._intern.get_slot(event.proof.anchor).kind is SlotKind.CALL_TARGET_ANCHOR
    assert not s._constructed_instances
    assert s._vals == base.pt_solver._vals and s._call_evidence == base.pt_solver._call_evidence
    assert not s._call_evidence[event.host, event.site].callee_closed
    pair = ("app.check", "app.Failure.__init__")
    assert pair not in exact(base.pt_solver.call_edges())
    assert pair in exact(s.call_edges())
    assert pair in exact(CallGraphClient().extract_call_graph(out, current=True))
    assert not s.contracts.counters.get("receiver_writes", 0)


@pytest.mark.parametrize(
    "base",
    (
        "Exception",
        "BaseException",
        "ValueError",
        "RuntimeError",
        "AssertionError",
        "TypeError",
        "KeyError",
    ),
)
def test_known_allocator_and_inherited_chain(tmp_path, base):
    src = (
        CLASS.replace("Exception", base).replace("Failure", "Parent")
        + "class Failure(Parent): pass\n"
        + BODY
        + MAIN
    )
    out = run(tmp_path, src)
    (rec,) = receipts(out)
    assert ("app.check", "app.Parent.__init__") in exact(out.pt_solver.call_edges())
    assert any(t.symbol == "builtins." + base for t in rec.event.proof.path)


def test_imported_class_and_real_call_chain(tmp_path):
    src = "from api import Failure\n" + BODY + "def relay():check(3)\nrelay()\n"
    out = run(tmp_path, src, {"api.py": CLASS})
    (rec,) = receipts(out)
    assert len(rec.frames) == 2 and len(rec.fingerprint.ast_hashes) == 2
    assert ("app.check", "api.Failure.__init__") in exact(out.pt_solver.call_edges())


@pytest.mark.parametrize(
    "bad",
    [
        SRC.replace("if x:", "if False:"),
        SRC.replace("check(1)", ""),
        SRC.replace("check(1)", "def unused(): check(1)"),
        SRC.replace("check(1)", "if False: check(1)"),
        SRC.replace("check(1)", "check()"),
        SRC.replace("check(1)", "check(1,2)"),
        SRC.replace("Failure(x)", "Failure()"),
        SRC.replace("Failure(x)", "Failure(x,x)"),
        SRC.replace("Failure(x)", "Failure(*x)"),
        SRC.replace("Failure(x)", "Failure(**x)"),
        SRC.replace("Failure(x)", "Failure(other=x)"),
        SRC.replace("Failure(x)", "Failure(self=x,detail=x)"),
        SRC.replace("Exception", "unknown"),
        SRC.replace("Exception", "OSError"),
        SRC.replace("Exception", "Exception, object"),
        SRC.replace("Exception", "Exception, metaclass=type"),
        SRC.replace("def __init__", "@staticmethod\n    def __init__"),
        SRC.replace("def __init__", "def __new__(cls, *args): return 1\n    def __init__"),
        "Exception = object\n" + SRC,
        "from somewhere import Exception\n" + SRC,
        "class Exception:pass\n" + SRC,
        "from somewhere import *\n" + SRC,
        SRC.replace("if x:", "Failure = x\n    if x:"),
        SRC.replace("if x:", "global Failure\n    Failure=x\n    if x:"),
        SRC + "Failure = object\n",
        SRC + "Failure.__init__=alt\n",
        SRC + "other.__init__=alt\n",
        SRC + 'setattr(Failure, "__new__", x)\n',
        SRC + "del Failure.__init__\n",
        SRC + "Failure.__bases__=(object,)\n",
        SRC + "builtins.Exception = x\n",
    ],
)
def test_refuse_incomplete_or_ambiguous_proof(tmp_path, bad):
    assert not receipts(run(tmp_path, bad))


def test_mixed_incoming_remains_conditional(tmp_path):
    out = run(tmp_path, closed=False)
    assert out.pt_solver._frames.clean & out.pt_solver._frames.active
    assert not receipts(out)


@pytest.mark.parametrize(
    "changed",
    ["revision", "host", "caller", "class", "callee", "watched", "epoch", "external", "limit"],
)
def test_expired_dependency_retires_edge(tmp_path, changed):
    out = run(tmp_path)
    s = out.pt_solver
    (receipt,) = receipts(out)
    event = receipt.event
    sid, _, call = receipt.frames[0]
    if changed == "revision":
        s._publication = None
    elif changed == "host":
        s._scopes[sid] = replace(s._scopes[sid])
    elif changed == "caller":
        s._calls_by_stmt.pop(call)
    elif changed == "class":
        s._calls_by_stmt.pop(event.site)
    elif changed == "callee":
        s._vals.pop(event.proof.anchor)
    elif changed == "watched":
        key = next(i for i, v in receipt.inputs if v.v_exact and i != event.proof.anchor)
        s._vals.pop(key)
    elif changed == "epoch":
        stale = replace(receipt, fingerprint=replace(receipt.fingerprint, tamper_epoch=-2))
        s.contracts.call_witnesses = replace(pub.current(s), certificates=(stale,))
    elif changed == "external":
        s._frames.external = s._frames.external | {sid}
    elif changed == "limit":
        s._budget_exhausted = True
    assert not tuple(s.contracts.supported_calls(s))
    assert ("app.check", "app.Failure.__init__") not in exact(s.call_edges())
