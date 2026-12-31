"""Positive proofs are local to a single invocation and its immutable source snapshot."""
from __future__ import annotations

from dataclasses import replace
from textwrap import dedent

import pytest

from pythonstan.clients_and_eval import invocation_graph_v31 as export
from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.clients_and_eval.type_inference_client import TypeInferenceClient
from pythonstan.tcb_core.errors import TCBInvariantViolationError
from pythonstan.tcb_core.gates import invocation_trace_v31 as trace
from pythonstan.tcb_core.gates.finite_domain_v31 import Unknown
from pythonstan.tcb_core.gates.invocation_v31 import invocation_storage
from pythonstan.tcb_core.global_base import invocation_storage_v31 as storage
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from tests.unit.tcb_core.test_extended_entry_v31 import CONFIG, data

NESTED = """def f(): return 1
def maker(): return f
def entry(): return maker()()
"""
PROPERTY = """class Box:
    def __init__(self): self.score = 3
    @property
    def score(self): return self._n
    @score.setter
    def score(self, v): self._n = v
def entry():
    return Box().score
"""


def solve(root, body=NESTED, *, refine=False):
    (root / "main.py").write_text(dedent(body))
    return DemandDrivenOrchestrator().run_project(
        str(root), pointer_opts=PointerAnalysisOptions(fixpoint=FixpointPlan()),
        enable_local_refine=refine
    )


def read(out, module="main", name="entry", **kw):
    return export.invocation_graph(out, module, name, **kw)


def check_refusal(result):
    assert not result.evidence and result.edges == result.ordinary
    assert not result.native.facts and result.native.reason
    assert result.native.certificate is None


@pytest.mark.parametrize("refine", [False, True])
def test_nested_calls_and_export_have_distinct_physical_sites(tmp_path, refine):
    out = solve(tmp_path, refine=refine)
    s = out.pt_solver
    before = s.settled_publication(), tuple(s.call_edges_by_statement()), dict(s._vals)
    initial = CallGraphClient().extract_call_graph(out, current=True)
    types = TypeInferenceClient().extract_project_types(out, current=True)
    result = read(out)
    assert result.ordinary == initial <= result.edges
    assert result.native == invocation_storage(out, "main", "entry")
    assert result.native.certificate and result.native.reason is None
    facts = result.native.call_edges_by_statement()
    assert len(facts) == len({sid for sid, _ in facts}) == 2
    nodes = {st.stmt_id: st for st in s._by_name["main.entry"].stmts}
    positions = {edge.callee_qualname: nodes[site].span.end_col for site, edge in facts}
    assert positions["main.maker"] + 2 == positions["main.f"]
    assert {edge.callsite_line for _, edge in facts} == {3}
    assert {e.provenance for e in result.evidence} == {"Exact"}
    assert {canonical_call_pair(e.caller_scope, e.callee_qualname) for e in result.evidence} == {
        (e.caller_scope, e.callee_qualname) for _, e in facts
    }
    assert initial == CallGraphClient().extract_call_graph(out, current=True)
    assert types == TypeInferenceClient().extract_project_types(out, current=True)
    assert before == (s.settled_publication(), s.call_edges_by_statement(), s._vals)


def test_aliased_accessor_names_need_definition_identity(tmp_path):
    out = solve(tmp_path, PROPERTY)
    result = read(out)
    sites = [k for k in result.native.facts if k.edge.callee_qualname == "main.Box.score"]
    defs = {node.child_scope_id: node.span.start_line
            for node in out.pt_solver._by_name["main.Box"].stmts if hasattr(node, "child_scope_id")}
    assert {x.operation: defs[x.target] for x in sites} == {"store": 6, "load": 4}
    assert {x.operation: x.edge.callsite_line for x in sites} == {"store": 2, "load": 8}


def test_membership_dispatch(tmp_path):
    out = solve(tmp_path, """
        class T:
            def __eq__(self, other): return True
        def entry():
            return T() in [T()]
    """)
    result = read(out)
    assert [(c.operation, c.edge.callee_qualname) for c in result.native.facts] == [
        ("membership", "main.T.__eq__")
    ]


def test_config_witness_must_follow_consumed_bytes_only(tmp_path):
    data(tmp_path)
    out = solve(tmp_path, CONFIG)
    first = read(out)
    assert {e.callee_qualname for e in first.evidence} == {"drivers:Blue.send"}
    (tmp_path / "other.json").write_text('{"use":"drivers:Gold"}')
    assert read(out) == first
    path = tmp_path / "pick.json"
    path.write_text('{"use":"drivers:Gold"}')
    assert not trace.current(out, first.native.certificate)
    other = read(out)
    assert other.native.revision is first.native.revision
    assert {e.callee_qualname for e in other.evidence} == {"drivers:Gold.send"}
    assert first.native.certificate.digest != other.native.certificate.digest
    path.unlink()
    check_refusal(read(out))
    path.symlink_to(tmp_path / "other.json")
    check_refusal(read(out))


def test_data_changed_after_trusted_read_drops_supplement(tmp_path, monkeypatch):
    data(tmp_path)
    out = solve(tmp_path, CONFIG)
    original = export._normalized

    def alter(*args):
        (tmp_path / "pick.json").write_text('{"use":"drivers:Gold"}')
        return original(*args)

    monkeypatch.setattr(export, "_normalized", alter)
    result = read(out)
    assert result.native.reason == "input changed"
    check_refusal(result)


@pytest.mark.parametrize("kind", ["extra", "missing", "foreign"])
def test_missing_or_ambiguous_ir_never_guesses_a_site(tmp_path, kind, monkeypatch):
    out = solve(tmp_path)
    original = storage._indices

    def altered(solver):
        defs, sites = original(solver)
        record = next(iter(sites.values()))
        if kind == "extra":
            record.extend(list(record))
        if kind == "missing":
            record.clear()
        if kind == "foreign":
            record[:] = [999999]
        return defs, sites

    monkeypatch.setattr(storage, "_indices", altered)
    check_refusal(read(out))


@pytest.mark.parametrize("body", [
    "def entry(): return missing()",
    "def entry(x): return x",
    "async def entry(): return 1",
    "def entry(): yield 3",
    "def entry(): return entry()",
    "import os\ndef entry(): return os.getenv('C')",
    "def done(): return 1\ndef entry(): return done() + missing()",
    "def entry():\n    while True: pass\n",
    "def entry(): raise ValueError()",
    "def entry():\n    def inner(): return 1\n    return inner()",
    "def entry(): return eval('1')",
    "def entry(): return object.__subclasses__()",
    "def entry(): return open('unknown')",
    "object=3\ndef entry(): return 1",
])
def test_refusals_are_additive_identity(tmp_path, body):
    check_refusal(read(solve(tmp_path, body)))


@pytest.mark.parametrize("opts", [
    dict(fuel=True), dict(fuel=0), dict(fuel=1), dict(fuel=20000),
    dict(module="no"), dict(module=".."), dict(name="other"),
    dict(name="entry()"), dict(module="main.entry"), dict(name=None),
])
def test_budget_and_identity(tmp_path, opts):
    check_refusal(read(solve(tmp_path), **opts))


def test_source_change_uses_current_read_protocol(tmp_path):
    out = solve(tmp_path)
    old = read(out)
    assert old.native.facts
    (tmp_path / "main.py").write_text(NESTED.replace("1", "2"))
    assert not trace.current(out, old.native.certificate)
    with pytest.raises(TCBInvariantViolationError):
        read(out)


def test_no_foreign_source_or_standard_module_collision(tmp_path):
    (tmp_path / "json.py").write_text("def collide(): return True")
    out = solve(tmp_path)
    check_refusal(read(out))
    (tmp_path / "other").mkdir()
    check_refusal(read(replace(out, project_root=str(tmp_path / "other"))))


def test_retraction_and_older_output(tmp_path):
    out = solve(tmp_path)
    solver = out.pt_solver
    current = read(out).native
    assert current.facts
    scope = solver._by_name["main"]
    val = solver.get_slot_val(solver._variable(scope, "f"))
    key = solver._intern.alloc_cert_id()
    solver.add_base_fact(solver._variable(scope, "unused"), ProductLatticeVal(v_heur=val.v_exact), key)
    with pytest.raises((TCBInvariantViolationError, Unknown)):
        read(out)
    solver.solve_to_fixpoint()
    assert current.revision is not solver.settled_publication()
    check_refusal(read(out))
    solver.invalidate_certificate(key)
    check_refusal(read(out))


def test_never_execute_a_project_to_test_a_hypothesis(tmp_path):
    out = solve(tmp_path, """from pathlib import Path
def entry():
    Path(__file__).with_name("side.effect").write_text("bad")
""")
    check_refusal(read(out))
    assert not (tmp_path / "side.effect").exists()
