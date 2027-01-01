"""Regression checks for denominators, joint hits and nested-cap reporting."""
from __future__ import annotations

import pytest

from scripts.s3 import query_costs, scheduling
from scripts.v31.fp_domain import digest


def sample():
    # Descriptor 0 is evaluated twice. Descriptor 2 is visited as a consumer.
    costs = [[30, True, 9, False], [90, True, 10, True], [40, False, 5, False]]
    plan = dict(plan=[0, 1, 2, 3], visits=[2, 1, 0], interpreted=[0, 1, 0])
    measured = dict(scheduled=4, visited=3, deadline=1, interpreted=3, local_cpu_ns=160,
                    truncated=2, watchdog=1)
    return dict(label="L", uid=6, mode="full", k=16, measures=measured,
                execution=dict(costs=digest(costs), schedule=plan)), costs


def test_recheck_not_another_descriptor_and_both_flags_do_not_double_count():
    r, costs = sample()
    by = query_costs.ordered(r, costs)
    all_desc = query_costs.from_pool(r, set(range(10)), "all", by)
    assert all_desc["scheduled"] == 4 and all_desc["outside"] == 6
    assert all_desc["deadline"] == all_desc["visited_no_direct_evaluation"] == 1
    assert all_desc["unique_evaluated"] == 2 and all_desc["repeated_evaluations"] == 1
    assert all_desc["both_flags"] == all_desc["neither_flag"] == 1
    assert all_desc["ever_clear"] == all_desc["always_flagged"] == 1
    assert all_desc["cpu_ns"] == 160 and all_desc["p50_ns"] == 40 and all_desc["p95_ns"] == 90


def test_query_cost_hash_prevents_silent_charge_reallocation():
    r, costs = sample()
    with pytest.raises(AssertionError):
        query_costs.ordered(r, list(reversed(costs)))


def test_interpreter_must_use_visit_and_consistent_denominators():
    r, costs = sample()
    r["execution"]["schedule"]["interpreted"][-1] = 3
    with pytest.raises(AssertionError):
        query_costs.ordered(r, costs)
    r, costs = sample()
    r["measures"]["truncated"] = 1
    with pytest.raises(AssertionError):
        query_costs.ordered(r, costs)


def test_roles_are_exclusive_and_exhaustive_over_both_definitions():
    spec = dict(scopes=[1, 2, 2, 4], profiles={"L": {"critical": [0, 1]}, "-A": {"critical": [1, 2]}})
    roles = query_costs.roles(spec)
    assert roles == {"joint": {1}, "model_only": {0}, "static_only": {2}, "other": {3}}
    assert query_costs.outcomes([])["p95_ns"] == ""


def test_dominance_does_not_treat_a_faster_but_less_precise_arm_as_winning():
    a = dict(labels=20, exported=100, exported_hits=12, solver_cpu=20)
    b = dict(a, solver_cpu=10, exported=120)
    c = dict(a, solver_cpu=21)
    bundle = {("a", 16): a, ("b", 16): b, ("a", 32): c}
    front = list(scheduling.frontier(bundle))
    assert [r["frontier"] for r in front] == [1, 1, 0]
    assert [r["same_cap_frontier"] for r in front] == [1, 1, 1]


def counts():
    return dict(inputs="inputs", label_order="labels", coordinate_order="types",
                views={"Production": dict(sites=dict(layout="layout", mono=[2, 3]),
                                          hits=dict(exported=[0, 1], joint=[0], linked=[0]), closed=[5])})


def test_disjoint_gain_and_loss_survive_a_tie():
    old = counts()
    new = counts()
    new["views"]["Production"]["hits"].update(exported=[0, 3], joint=[3])
    result = dict(scheduling.differences(old, new, "Production"))
    assert result["joint_gained"] == result["joint_lost"] == 1
    assert result["exported_gained"] == result["exported_lost"] == 1
    assert not result["type_lost"]
    new["label_order"] = "unrelated"
    with pytest.raises(AssertionError):
        dict(scheduling.differences(old, new, "Production"))


def test_curve_adapter_rehydrates_evaluations_with_revisits(monkeypatch):
    from scripts.s3 import reconcile
    monkeypatch.setattr(reconcile.s3_tables, "one_view", lambda *_: dict(visited=3))
    row, _ = sample()
    assert reconcile.curve_view(row, "Production", {}) == dict(visited=3, interpreted=3)
    row["measures"]["interpreted"] -= 1
    with pytest.raises(AssertionError):
        reconcile.curve_view(row, "All", {})
