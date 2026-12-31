"""Physical budgets, current-solver rebinding and fixed candidate order."""
from unittest.mock import patch

import pytest

from pythonstan.tcb_core import orchestrator as core
from pythonstan.tcb_core.options import PointerAnalysisOptions
from scripts.v31.fp_domain import digest
from scripts.v31.s3_schedule import CAPS, Schedule, select, universe

SOURCE = """class A:
    def bounce(self):
        return self

class B:
    def bounce(self):
        return A()

def choose(flag):
    if flag:
        x = A()
    else:
        x = B()
    y = x.bounce()
    z = y.bounce()
    return z.bounce()

obj = choose(True)
"""


def evaluate(folder, local, stmts, limit=200):
    return core.DemandDrivenOrchestrator().run_project(
        str(folder), enable_local_refine=local, enable_backfill=local, enable_smt=local,
        max_refinement_queries=limit if local else 0,
        pointer_opts=PointerAnalysisOptions(enforce_slice_bounds=True, batch_additive_backfills=True),
        max_slice_funcs=2, max_slice_stmts=stmts, refinement_cpu_ms=5000 if local else None)


def test_rejected_slices_cannot_write_or_enter_interpreter(tmp_path):
    (tmp_path / "example.py").write_text(SOURCE)
    plain = evaluate(tmp_path, False, 1)
    original = core._RefinementPass._eval_slice

    def checked(work, query, cut, *rest):
        assert cut.root_scope_id in cut.included_scopes
        return original(work, query, cut, *rest)

    with patch.object(core._RefinementPass, "_eval_slice", checked):
        bounded = evaluate(tmp_path, True, 1)
    omitted = [dict(e.counters)["site"] for e in bounded.telemetry_events if e.event_name == "oversize_root"]
    assert omitted and set(omitted).isdisjoint(bounded.refined_queries.keys())
    assert set(omitted).isdisjoint(bounded.call_target_refinements.keys())
    assert not bounded.backfill_records
    assert bounded.pt_solver.settled_publication()
    assert bounded.pt_solver.call_edges() == plain.pt_solver.call_edges()


@pytest.mark.parametrize("cap", [16, 200, 512])
def test_stable_rebinding_runs_real_query(tmp_path, cap):
    (tmp_path / "example.py").write_text(SOURCE)
    roster = universe(evaluate(tmp_path, False, 128).pt_solver)
    assert roster["available"]
    new = Schedule(roster, cap)
    with new.bind():
        result = evaluate(tmp_path, True, 128, cap)
    assert result.pt_solver.settled_publication() and new.interpreted
    assert set(new.planned) == set(new.visits)
    assert universe(evaluate(tmp_path, False, 128).pt_solver) == roster


@pytest.mark.parametrize("roles", [{}, {"m.x": "sink", "m.y": "builder", "m.z": "router"}])
def test_fixed_cap_prefix_and_role_order(roles):
    rows = [[n, n, ("m.x", "m.y", "m.z")[n % 3]] for n in range(max(CAPS) + 100)]
    panel = dict(items=rows, ordered=digest(rows))
    previous = []
    for k in CAPS:
        chosen = select(panel, k, roles)
        assert len(chosen) == len(set(chosen)) == k and chosen[:len(previous)] == previous
        assert chosen[0] == (1 if roles else 0)
        previous = chosen
    rows[0][0] = 9
    with pytest.raises(AssertionError):
        select(panel, 16, roles)
