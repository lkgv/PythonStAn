"""Independent rejection checks for D. No inference, solver or benchmark inputs."""

from copy import deepcopy

import pytest
from scripts.s3 import (
    claim_evidence,
    demand_observer,
    demand_plan,
    trial_binding,
    trial_cost,
    trial_interruptions,
    trial_preflight,
    trial_trace,
    trial_trigger,
)
from scripts.v31.fp_domain import digest
from scripts.v31.s3_tables import read


def test_preflight_partition_is_a_disjoint_census():
    states, missing = trial_preflight.validate(read(trial_preflight.FILE))
    record = trial_trigger.validate()
    assert sum(states.values()) == record["reached"] == record["refused"] == 160
    assert states["neither"] + states["existing"] == 78
    assert states["existing"] + states["both"] == 58
    assert [missing[k] for k in ("Observed", "Available", "S3", "Dialogue")] == [121, 104, 91, 100]
    assert digest(record) == demand_plan.QUORUM


def test_quorum_cannot_treat_unreached_as_accepted():
    group = [dict(reached=100, refused_only=51, matched=184, published=0)]
    assert trial_trigger.decision(group)["veto_condition_failed"]
    group[0]["refused_only"] -= 1
    assert not trial_trigger.decision(group)["veto_condition_failed"]
    group[0]["reached"] = group[0]["refused_only"] = 0
    assert trial_trigger.decision(group)["veto_condition_failed"]


def test_quarantined_starts_remain_distinct():
    rows = read(trial_interruptions.FILE)
    assert sum(trial_interruptions.validate(rows).values()) >= 33
    with pytest.raises(AssertionError):
        trial_interruptions.validate([*rows, rows[0]])


def test_storage_and_reader_belong_to_the_same_design():
    new, tests = demand_plan.changed()
    assert len(new) == 19 and len(tests) == 18
    assert len(demand_plan.CHANGED) == 5
    assert demand_plan.PHASE in demand_plan.CHANGED
    assert demand_plan.STORE in demand_plan.CHANGED


@pytest.mark.parametrize(
    "bad",
    [
        {"verified": 1},
        {"link_ready": 1},
        {"found_field": 1},
        {"try_super": 1},
        {"binding_confirmed": 1},
        {"resubmitted": 1},
        {"initializer_checked": 1},
        {"predecessor_attempt": 1},
        {"descriptor_checked": 1},
        {"undocumented": 1},
        {"retracted": True},
        {"with_receiver": -1},
    ],
)
def test_conservation_detects_orphans(bad):
    with pytest.raises(AssertionError):
        trial_cost.flow(bad)


def test_offered_member_and_bound_member_are_different_events():
    key = "request"
    source = "src.example.net"
    targets = ["example.Z.run", "src.example.A.run"]
    span = (7, 0, 7, 22)
    raw = dict(
        source_sha256="same",
        projection=dict(sites=[dict(stmt=17, scope="example.net", span=list(span))]),
        queries=[[source, claim_evidence.KIND, "7.0.7.22", targets]],
    )
    records = {key: dict(span=digest(("example.net", *span)), sites=[17], children=[])}
    offered = trial_binding.local_map(raw, {"source": "same", "children": {}}, records)
    position = demand_observer.positions(targets, ["example.A.run"])
    assert position == (2, (0,), 1)
    assert position == demand_observer.positions(list(reversed(targets)), ["src.example.A.run"])
    assert demand_observer.positions(targets, ["example.Other.run"]) == (2, (), 1)
    search = {"detail": {"approvals": [["guided", 17, 2, [0], 1, 3]], "outcomes": []}}
    actual = trial_binding.resolve(search, {17: {0}}, offered, {17: key})
    assert actual[key] == claim_evidence.opaque(key, ["example.A.run"])
    assert not set(actual[key]).intersection(claim_evidence.opaque(key, [targets[0]]))
    with pytest.raises(AssertionError):
        trial_binding.resolve(search, {17: {1}}, offered, {17: key})
    records[key]["sites"] = [19]
    with pytest.raises(AssertionError):
        trial_binding.local_map(raw, dict(source="same", children={}), records)


def record():
    return dict(
        approvals=[
            ["guided", 12, 2, [1], 1, 2],
            ["predecessor", 13, 1, [0], 1, 1],
            ["scan", 14, 0, [], 1, 1],
        ]
    )


def test_repeated_checks_and_predecessors_do_not_inflate_requests():
    totals, choices = trial_trace.approvals(record())
    assert sum(totals.values()) == 4
    assert dict(choices) == {12: {1}}


@pytest.mark.parametrize(
    "bad",
    [
        ["guided", 12, 2, [2], 1, 2],
        ["guided", 12, 2, [1, 1], 2, 2],
        ["guided", 12, 2, [], 1, 1],
        ["guided", 12, 2, [1], 2, 2],
        ["scan", 14, 1, [0], 1, 1],
        ["guided", 12, 2, [1], 1, 0],
    ],
)
def test_false_approval_records_fail(bad):
    data = deepcopy(record())
    data["approvals"][0] = bad
    with pytest.raises(AssertionError):
        trial_trace.approvals(data)
