"""End-to-end safety controls for conditional, class-ordered property access."""

from __future__ import annotations
import ast
import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.options import (
    ContractKind as K,
    ContractQuery as Q,
    FixpointPlan,
    PointerAnalysisOptions,
)
from pythonstan.tcb_core.gates import witness_publication_v31 as publication
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

PLAIN = """class Box:
    def fetch(self):
        return 3
    def assign(self, value):
        pass
    item = property(fetch, assign)
"""

DEC = """class Box:
    @property
    def item(self):
        return 1
    @item.setter
    def item(self, value):
        pass
"""


def example(base, line="return x.item", extra=""):
    return base + "\n" + extra + "\ndef route(x):\n    " + line + "\n"


def request(src, member="app.Box", attribute="item", scope="app.route", position=None):
    if not position:
        nodes = [
            n
            for n in ast.walk(ast.parse(src))
            if isinstance(n, ast.Attribute)
            and n.attr == attribute
            and isinstance(n.value, ast.Name)
            and n.value.id == "x"
        ]
        n = nodes[-1]
        position = ".".join(map(str, (n.lineno, n.col_offset, n.end_lineno, n.end_col_offset)))
    return Q(scope, K.PROPERTY_EVENT, position, (member,))


def run(root, src, *queries, stage=True, conditional=True):
    (root / "app.py").write_text(src)
    plan = FixpointPlan(
        queries=queries,
        independent_stages=stage,
        stage_one=stage,
        positive_events=True,
        conditional_events=conditional,
    )
    opts = PointerAnalysisOptions(fixpoint=plan, separate_decorator_returns=True)
    out = DemandDrivenOrchestrator().run_project(
        str(root), pointer_opts=opts, enable_local_refine=False
    )
    assert out.pt_solver.settled_publication() and not out.pt_solver._budget_exhausted
    return out


def evidence(out):
    doc = publication.current(out.pt_solver)
    if not doc:
        return []
    return [
        (e, r)
        for (_, e), r in zip(doc.edges, doc.proof, strict=True)
        if r.operation in ("property_read", "property_write")
    ]


def stats(out):
    return dict(publication.current(out.pt_solver).metrics)


def edges(out, tag):
    return [
        {
            canonical_call_pair(e.caller_scope, e.callee_qualname)
            for e in items
            if e.provenance == tag
        }
        for items in (
            out.pt_solver.call_edges(),
            CallGraphClient().extract_call_graph(out, current=True),
        )
    ]


@pytest.mark.parametrize("builder", [PLAIN, DEC])
@pytest.mark.parametrize("shadow", ["", "    item = None\n", "    item: object = None\n"])
@pytest.mark.parametrize("read", [True, False])
def test_real_order_matches_live_definition(tmp_path, builder, shadow, read):
    src = example(
        builder.replace("class Box:\n", "class Box:\n" + shadow),
        "return x.item" if read else "x.item = 3",
    )
    original = run(tmp_path, src)
    out = run(tmp_path, src, request(src))
    target = "app.Box." + ("item" if builder == DEC else "fetch" if read else "assign")
    [(e, r)] = evidence(out)
    assert e.callee_qualname == target and e.provenance == "HeuristicSeed"
    assert r.operation == ("property_read" if read else "property_write")
    assert (r.proof.anchor, r.receiver.ident, r.exact) == (None, None, False)
    assert all(("app.route", target) in v for v in edges(out, "HeuristicSeed"))
    assert edges(out, "Exact") == edges(original, "Exact")
    assert repr(original.pt_solver._vals) == repr(out.pt_solver._vals)
    if builder == DEC:
        fn = out.pt_solver._scopes[r.target]
        assert len(fn.param_sig.pos_or_kw_params) == (1 if read else 2)
    assert stats(out)["ordered_attempts"] == stats(out)["ordered_accepted"] == 1


@pytest.mark.parametrize(
    "src",
    [
        PLAIN.replace("fetch(self)", "fetch(self,missing)"),
        PLAIN + "    item = None\n",
        PLAIN.replace("property(fetch, assign)", "property(unknown)"),
        PLAIN.replace("property(fetch, assign)", "property(lambda x: 1)"),
        PLAIN.replace("property(fetch, assign)", "closure(fetch)"),
        PLAIN.replace("    item =", "    item = 42\n    item ="),
        PLAIN.replace("    item =", "    fetch = assign\n    item ="),
        PLAIN.replace("    item =", "    if True:\n        item ="),
        PLAIN.replace("    def fetch", "    @classmethod\n    def fetch"),
        PLAIN.replace("    def fetch", "    async def fetch"),
        PLAIN.replace("return 3", "yield 3"),
        PLAIN.replace("    def fetch", "    property = object\n    def fetch"),
        "property = object\n" + PLAIN,
        "def property(*a): return a\n" + PLAIN,
        "from abc import ABC as property\n" + PLAIN,
        "if True: property = 1\n" + PLAIN,
        DEC.replace("@item.setter", "@other.setter"),
        DEC.replace("@property", "@custom_property"),
        DEC.replace("item(self)", "item(self, extra)"),
        DEC + "    item = property\n",
    ],
)
def test_decline_invalid_or_replaced_paths(tmp_path, src):
    src = example(src)
    out = run(tmp_path, src, request(src))
    assert not evidence(out)
    assert stats(out)["ordered_refused"] == 1


@pytest.mark.parametrize(
    "extra,allow",
    [
        ("class Child(Box): pass", True),
        ("class Child(Box): item = 4", False),
        ("class Child(Box):\n    def item(self): return 1", False),
        ("class Child: pass", False),
    ],
)
def test_receiver_mro(tmp_path, extra, allow):
    src = example(PLAIN, extra=extra)
    out = run(tmp_path, src, request(src, "app.Child"))
    assert bool(evidence(out)) == allow


def test_duplicate_or_disabled(tmp_path):
    src = example(PLAIN)
    q = request(src)
    assert not evidence(run(tmp_path, src))
    assert not evidence(run(tmp_path, src, q, conditional=False))
    assert not evidence(run(tmp_path, src, q, stage=False))
    result = run(tmp_path, src, q, q)
    assert len(evidence(result)) == 1
    assert stats(result)["ordered_veto_duplicate"] == 1


@pytest.mark.parametrize(
    "bad",
    [
        {"member": "app.Missing"},
        {"member": "app.Box.fetch"},
        {"scope": "app.missing"},
        {"position": "0.1.0.2"},
        {"position": "1.2.3.x"},
        {"member": "src.app.Box"},
        {"position": "1.2.3.9999999999"},
    ],
)
def test_reject_foreign_queries(tmp_path, bad):
    src = example(PLAIN)
    out = run(tmp_path, src, request(src, **bad))
    assert not evidence(out)
    assert stats(out)["ordered_refused"] == 1


def test_exact_conflicting_receiver_and_bad_parameters(tmp_path):
    src = example(PLAIN, "x = Other()\n    return x.item", "class Other: pass")
    out = run(tmp_path, src, request(src))
    assert not evidence(out)
    src = example(PLAIN.replace("assign(self, value)", "assign(self)"), "x.item = 1")
    out = run(tmp_path, src, request(src))
    assert not evidence(out)


def test_explicit_slot_with_no_setter(tmp_path):
    src = example(PLAIN.replace("property(fetch, assign)", "property(fetch)"), "x.item = 3")
    out = run(tmp_path, src, request(src))
    assert not evidence(out)
