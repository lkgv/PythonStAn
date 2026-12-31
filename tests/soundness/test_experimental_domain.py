"""The isolated control must preserve exactly the same incoming gate boundary."""
import pytest

from scripts.v31.fp_domain import compare, digest, domain
from pythonstan.tcb_core import orchestrator
from pythonstan.tcb_core.options import PointerAnalysisOptions, FixpointPlan
from pythonstan.untrusted_llm.planned_seed import PlannedSeed, Selection
from tests.soundness.test_open_seed_sets import GROUP, ticket


def run_case(path, merged, local=False, targets=GROUP):
    inv, t = ticket(path)
    seed = PlannedSeed(inv.lens, [Selection(t.site, targets)], fallback=False)
    shared = dict(selection_sha256=digest(targets), roles_sha256=digest([]), queries_sha256=digest([]))
    with domain(merged) as run:
        out = orchestrator.DemandDrivenOrchestrator().run_project(
            str(path), seed_injector=seed,
            pointer_opts=PointerAnalysisOptions(fixpoint=FixpointPlan()),
            enable_local_refine=local, enable_backfill=local, enable_smt=False, max_refinement_queries=8,
        )
        assert out.pt_solver.settled_publication() is not None
        value = out.pt_solver.get_slot_val(seed.received[0][0]) if targets else None
        return dict(**shared, domain=run.receipt(out)), value


@pytest.mark.parametrize("local", [False, True])
def test_experimental_projection_has_no_heuristic_or_unresolved_slots(tmp_path, local):
    before = orchestrator._seed
    ctrl, safe = run_case(tmp_path, False, local)
    merged, combined = run_case(tmp_path, True, local)
    replay, second = run_case(tmp_path, False, local)
    compare(ctrl, merged)
    assert ctrl["domain"]["inserted"] == 3
    assert ctrl == replay and safe == second
    assert safe.omega_open and len(safe.v_heur) == 3 and not safe.v_exact
    assert combined.v_exact == safe.v_heur and combined.is_closed_exact()
    assert orchestrator._seed is before


def test_empty_oracle_still_rebuilds_under_collapsed_semantics(tmp_path):
    ctrl, _ = run_case(tmp_path, False, targets=())
    merged, _ = run_case(tmp_path, True, targets=())
    compare(ctrl, merged)
    assert ctrl["domain"]["final"]["unresolved"]
    assert not merged["domain"]["inserted"]


def test_gate_mismatch_is_a_pairing_failure(tmp_path):
    ctrl, _ = run_case(tmp_path, False)
    merged, _ = run_case(tmp_path, True, targets=GROUP[:1])
    with pytest.raises(AssertionError):
        compare(ctrl, merged)
