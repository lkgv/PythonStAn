"""Run in an isolated interpreter with the checked pilot package first on sys.path."""

from __future__ import annotations

import ast
from types import SimpleNamespace

import pytest
from tests.soundness.test_verified_dispatch import solve

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step, roots
from pythonstan.tcb_core.gates.witness_publication_v31 import current, questions
from pythonstan.tcb_core.gates.witness_table_v31 import Table
from pythonstan.tcb_core.lattice.intern_table import AtomKind, SlotKind
from pythonstan.tcb_core.options import ContractKind as K, ContractQuery as Q, FixpointPlan

SOURCE = """class Box:
    def push(self,x):return 1
    def peek(self):return 2
def send(box):
    box.push(2)
    box.peek()
send(outside)
"""
DESC = """class Descriptor:
    def __get__(self,obj,typ):
        return 7
    def __set__(self,obj,value):
        pass
class Client:
    attr=Descriptor()
    def use(self):
        self.attr=8
        return self.attr
c=Client()
print(c.use())
"""
PROP = """class Page:
    @property
    def title(self):
        return self._title
    @title.setter
    def title(self, value):
        self._title=value
    def read(self):
        return self.title
    def set(self,name):
        self.title=name
p=Page()
p.set('xyz')
print(p.read())
"""


def query(target="Box.push", expr="box.push(2)", scope="send", source=SOURCE):
    (node,) = [
        v for v in ast.walk(ast.parse(source)) if isinstance(v, ast.expr) and ast.unparse(v) == expr
    ]
    return Q(
        "example." + scope, K.METHOD_EVENT, ".".join(map(str, _span(node))), ("example." + target,)
    )


def plan(*qs):
    return FixpointPlan(positive_events=True, queries=qs)


def exported(out):
    return {
        (e.caller_scope, e.callee_qualname.replace(":", "."), e.provenance)
        for e in CallGraphClient().extract_call_graph(out, current=True)
    }


@pytest.mark.parametrize("local", [False, True])
def test_direction_reaches_client_and_dies_with_publication(tmp_path, local):
    before = solve(tmp_path, SOURCE, FixpointPlan(), local)
    assert current(before.pt_solver) is None
    after = solve(tmp_path, SOURCE, plan(query()), local)
    s = after.pt_solver
    snap = current(s)
    assert snap and len(snap.edges) == 2 and set(snap.edges) <= set(s.call_edges_by_statement())
    assert all(not x.exact and x.proof.request == 0 and x.proof.anchor is None for x in snap.proof)
    assert exported(before) <= exported(after)
    assert exported(after) - exported(before) == {
        ("example.send", "example.Box." + n, "HeuristicSeed") for n in ("push", "peek")
    }
    assert s._call_evidence == before.pt_solver._call_evidence
    assert s._vals == before.pt_solver._vals
    epoch = s._publication[0]
    s._publication = (epoch, object())
    assert current(s) is None
    assert not set(snap.edges) & set(s.call_edges_by_statement())
    assert exported(before) == exported(after)


@pytest.mark.parametrize(
    "q", [query("Box.peek"), query("Box.missing"), query(scope="wrong"), query("Unknown.push")]
)
def test_alignment_and_member_identity(tmp_path, q):
    out = solve(tmp_path, SOURCE, plan(q), False)
    assert not current(out.pt_solver).edges


def test_arity_and_known_value(tmp_path):
    bad = SOURCE.replace("box.push(2)", "box.push()")
    out = solve(tmp_path, bad, plan(query(expr="box.push()", source=bad)), False)
    assert not current(out.pt_solver).edges
    own = SOURCE.replace(
        "send(outside)", "class Fixed:\n    def push(self,x):return x\nsend(Fixed())"
    )
    # The formal is versioned and the published call stays open despite the single
    # visible caller. A conflicting proposal can add explicit hypotheses only.
    before = solve(tmp_path, own, FixpointPlan(), False)
    out = solve(tmp_path, own, plan(query()), False)
    s = out.pt_solver
    snap = current(s)
    assert s._call_evidence == before.pt_solver._call_evidence
    assert all(not x.exact for x in snap.proof if x.proof.request is not None)
    assert all(status == "HeuristicSeed" for _, _, status in exported(out) - exported(before))
    assert not set(site for site, _ in snap.edges).intersection(
        site for (_, site), v in s._call_evidence.items() if v.callee_closed
    )
    fixed = "def send():\n    box=1\n    box.push(2)\nsend()\n"
    src = SOURCE.split("def send")[0] + fixed
    out = solve(tmp_path, src, plan(query(source=src)), False)
    assert not current(out.pt_solver).edges


@pytest.mark.parametrize(
    "src,kinds", [(DESC, {"descriptor_read", "descriptor_write"}), (PROP, {"setter"})]
)
@pytest.mark.parametrize("local", [False, True])
def test_support_and_no_exclusivity(tmp_path, src, kinds, local):
    before = solve(tmp_path, src, FixpointPlan(), local)
    after = solve(tmp_path, src, plan(), local)
    s = after.pt_solver
    snap = current(s)
    assert {e.operation for e in snap.proof} == kinds
    for (site, edge), proof in zip(snap.edges, snap.proof, strict=True):
        assert site == proof.site and edge.provenance == "Exact" and proof.exact
        assert proof.proof.anchor is not None and proof.proof.request is None
        assert (site, edge) in s.call_edges_by_statement()
    assert s._vals == before.pt_solver._vals and s._call_evidence == before.pt_solver._call_evidence
    assert exported(before) <= exported(after)


@pytest.mark.parametrize(
    "span", ["1.2.3", "1.2.3.4.5", "1.-2.3.4", "1.2.3.1234567890", "1.2.a.0", "1.2.3.\uff14"]
)
def test_span_limits(span):
    req = SimpleNamespace(
        kind=K.METHOD_EVENT, subject=span, scope="mod.f", members=("mod.Box.peek",)
    )
    assert not list(questions(SimpleNamespace(queries=(req,))))


def evidence():
    slots = [
        (1, (SlotKind.VAR, 11, "ok", ()), (8,), False, False),
        (2, (SlotKind.VAR, 12, "mixed", ()), (8,), True, False),
        (3, (SlotKind.VAR, 13, "blocked", ()), (8,), False, False),
        (4, (SlotKind.VAR, 14, "fork", (1,)), (8,), False, False),
        (5, (SlotKind.VAR, 15, "unknown", ()), (9,), False, False),
    ]
    return roots(
        {}, {13}, slots, lambda tok: (AtomKind.INSTANCE, "A", tok), {(8, "A")}, set(), set()
    )


def test_heap_requires_current_positive():
    ev = evidence()
    assert ev.anchors == {("v", 11, "ok"): [(1, 8, "A", 8)]}
    assert ev.blocked == {("v", 13, "blocked")}
    assert ev.allocations == {(8, "A"): 8}


@pytest.mark.parametrize("left", [True, False])
def test_join_quarantines_both_directions(left):
    t = Table(SimpleNamespace(classes={"A"}), evidence())
    grounded = Origin(1, 8, None, (Step(8, "allocation", "A"),))
    hyp = Origin(None, None, 9, (Step(12, "request", "A"),))
    dst = ("v", 88, "target")
    proof = grounded.join(hyp) if left else hyp.join(grounded)
    t.add(dst, Receiver("A", 8), proof)
    assert set(t.values[dst]) == {Receiver("A", None)}
    assert proof.anchor is None and proof.request == 9


def test_table_limits_and_isolation():
    t = Table(SimpleNamespace(classes={"A"}), evidence())
    grounded = Origin(1, 8, None, (Step(8, "allocation", "A"),))
    val = Receiver("A", 8)
    t.add(("v", 13, "blocked"), val, grounded)
    t.add(("v", 11, "ok"), Receiver("A", 12), grounded)
    assert t.count["unusable_version"] == t.count["incompatible_closed_value"] == 1
    t.limit = 1
    t.add(("v", 11, "ok"), val, grounded)
    t.add(("v", 20, "new"), val, grounded)
    t.drain(None)
    assert t.stop and t.count["exhausted"] == 1 and t.count["updates"] == 1
