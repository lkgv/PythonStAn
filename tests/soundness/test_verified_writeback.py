"""VerifyGate writes the native graph and participates in ordinary DRed withdrawal."""
from __future__ import annotations

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.tcb_core.errors import TCBInvariantViolationError
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator


PRODUCERS = """class First:
    def act(self): return 13
class Second:
    def act(self): return 14
def build():
    return {'A': First(), 'B': Second()}
def split():
    return (First(), Second())
"""

CALLS = """one = build()['A'].act()
two = split()[1].act()
"""


def run(tmp_path, src, plan=FixpointPlan(), *, refine=False, seed=None):
    (tmp_path / "example.py").write_text(src)
    return DemandDrivenOrchestrator().run_project(
        str(tmp_path), enable_local_refine=refine, enable_backfill=refine,
        pointer_opts=PointerAnalysisOptions(fixpoint=plan),
        max_refinement_queries=12, enable_smt=False, seed_injector=seed,
    )


def read(s, name, q="example"):
    return s.get_slot_val(s._variable(s._by_name[q], name))


def observed(s, value):
    return {s._intern.get_atom(a).qualname for a in value.v_exact}


def native(s, scope="example"):
    return {
        (e.callsite_line, e.callee_qualname, e.provenance)
        for e in s.call_edges() if e.caller_scope == scope and e.callee_qualname.endswith(".act")
    }


def owned(s, family):
    return [owner for owner in s.contracts.owned.values() if owner.write.family == family]


@pytest.mark.parametrize("refine", [False, True])
def test_postcondition_writeback_is_visible_and_removable(tmp_path, refine):
    source = PRODUCERS + CALLS
    ctrl = run(tmp_path, source, FixpointPlan(stage_one=False)).pt_solver
    assert observed(ctrl, read(ctrl, "one")) == {"13", "14"}
    out = run(tmp_path, source, refine=refine)
    s = out.pt_solver
    counts = s.contracts.counters
    assert counts["houdini_kept"] >= 3
    assert counts["tuple_summaries"] == counts["map_summaries"] == 1
    assert counts["admitted_DictKeyMap"] == counts["admitted_TupleElements"] == 1
    assert counts["propagated_steps"] > 0
    assert native(s) == {(9, "example.First.act", "Exact"), (10, "example.Second.act", "Exact")}
    assert read(s, "one").is_closed_exact() and observed(s, read(s, "one")) == {"13"}
    assert read(s, "two").is_closed_exact() and observed(s, read(s, "two")) == {"14"}
    assert out.read_current(lambda o: o.pt_solver is s)
    assert len(out.backfill_records) >= 2
    (mapping,) = owned(s, "DictKeyMap")
    assert mapping.removed
    s.invalidate_certificate(mapping.ident)
    assert not owned(s, "DictKeyMap") and s.settled_publication()
    assert read(s, "one").omega_open
    assert observed(s, read(s, "one")) == {"13", "14"}
    assert (9, "example.Second.act", "Exact") in native(s)
    out.read_current(lambda o: o.pt_solver is s)
    assert not s.contracts.owned


def test_dependency_change_is_rechecked_before_settlement(tmp_path):
    out = run(tmp_path, PRODUCERS + CALLS)
    s = out.pt_solver
    (owner,) = owned(s, "DictKeyMap")
    slot, _ = next((i, v) for i, v in owner.write.inputs if not v.omega_open)
    port = s._open(ids.StmtId(30))
    s.add_base_fact(slot, port)
    assert not s.settled_publication()
    s.solve_to_fixpoint()
    assert s.settled_publication() and not owned(s, "DictKeyMap")
    assert read(s, "one").omega_open
    assert s.contracts.counters["revoked"] >= 1


def test_source_replacement_retracts_owned_narrowing(tmp_path):
    out = run(tmp_path, PRODUCERS + CALLS)
    assert out.pt_solver.contracts.owned
    (tmp_path / "example.py").write_text("pass\n")
    with pytest.raises(TCBInvariantViolationError, match="SOURCE_SNAPSHOT_CHANGED"):
        CallGraphClient().extract_call_graph(out, current=True)
    assert not out.pt_solver.contracts.owned
    assert not out.pt_solver.active_anchor_redirects()


@pytest.mark.parametrize("body", [
    "setattr(build, '__code__', split.__code__)\ny=build()['A'].act()",
    "setattr(First, '__new__', custom)\ny=build()['A'].act()",
    "build.__code__ = split.__code__\ny=build()['A'].act()",
    "r = build()\nr['A'] = Second()\ny=r['A'].act()",
    "r = build()\nexternal(r)\ny=r['A'].act()",
    "r = build()\ns = r\ny=s['A'].act()",
    "k=input()\ny=build()[k].act()",
    "def replacement(): return {}\nbuild=replacement\ny=build()['A'].act()",
    "def err(cls): return Second()\nFirst.__new__ = err\ny=build()['A'].act()",
])
def test_no_write_when_the_return_or_lookup_frame_is_open(tmp_path, body):
    out = run(tmp_path, PRODUCERS + body + "\n")
    assert not owned(out.pt_solver, "DictKeyMap")


def test_unknown_producer_does_not_launder_a_hint(tmp_path):
    source = PRODUCERS.replace("'A': First()", "'A': opaque()") + CALLS
    out = run(tmp_path, source)
    assert not owned(out.pt_solver, "DictKeyMap")
    assert read(out.pt_solver, "one").omega_open
