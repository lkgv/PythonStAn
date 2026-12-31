"""Native producer limits are distinct from CPU cutoffs and prefix selection."""
from __future__ import annotations

import pytest

from pythonstan.tcb_core import orchestrator
from scripts.s3 import cluster_accounting as ca
from scripts.v31.deadlines import counters
from scripts.v31.s3_schedule import Schedule, universe
from tests.soundness.test_scale_budget import SOURCE, evaluate


def inputs(n=512, issued=250, seen=249):
    selected = list(range(n))
    planned = dict(plan=selected, visits=selected[:seen], deadline=n-seen)
    native = dict(scheduled=issued, visited=seen, deferred=issued-seen,
                  deferred_stmt=list(range(seen, issued)), cpu_limit_ms=10, cpu_used_ms=11)
    fields = [(k, v) for k, v in native.items() if k != "deferred_stmt"]
    fields.extend(("deferred_stmt", v) for v in native["deferred_stmt"])
    row = dict(local_budget=native, projection={"telemetry": [("refinement_budget", fields)]})
    return planned, row, [[v] for v in range(issued)], [[0, i] for i in selected]


def test_count_both_sources_without_overwriting_native_evidence():
    plan, row, work, units = inputs()
    original = inputs()[1]
    result = ca.account(plan, row, work, units)
    d = result["cluster_accounting"]
    assert d["native"] == original["local_budget"] and row["projection"] == original["projection"]
    assert d["timed"] == [249] and d["withheld"] == list(range(250, 512))
    assert row["local_budget"]["scheduled"] == 512
    assert row["local_budget"]["deferred_stmt"] == list(range(249, 512))
    assert row["local_budget"]["deferred"] == result["deadline"] == 263


def test_no_evidence_change_when_every_descriptor_is_issued():
    args = inputs(200, 200, 189)
    original = inputs(200, 200, 189)
    ca.account(*args)
    assert args == original


@pytest.mark.parametrize("fault", ("disappear", "duplicate", "wrong_visit", "wrong_event", "false_reason"))
def test_account_requires_full_mapping_and_original_native_event(fault):
    plan, row, work, units = inputs()
    if fault == "disappear":
        work.pop()
    elif fault == "duplicate":
        work[0].append(3)
    elif fault == "wrong_visit":
        plan["visits"].reverse()
    elif fault == "wrong_event":
        row["projection"]["telemetry"][0][1].pop()
    else:
        work[0].extend(work.pop())
    with pytest.raises(AssertionError):
        ca.account(plan, row, work, units)


def measured(folder, roster, kind):
    schedule = kind(roster, 512)
    with schedule.bind():
        out = evaluate(folder, True, 128, 512)
    telemetry = [(r.event_name, list(r.counters)) for r in out.telemetry_events]
    row = dict(events={}, local_budget=counters(out), projection={"telemetry": telemetry})
    return out, schedule.receipt(row), row


def test_native_ordering_and_results_are_unchanged(tmp_path):
    assert ca.ceiling() == 250 and ca.router is orchestrator.worklist
    (tmp_path / "sample.py").write_text(SOURCE)
    roster = universe(evaluate(tmp_path, False, 128).pt_solver)
    a, x, _ = measured(tmp_path, roster, Schedule)
    b, y, row = measured(tmp_path, roster, ca.Measured)
    assert x["plan"] == y["plan"] and x["visits"] == y["visits"]
    assert a.pt_solver.call_edges() == b.pt_solver.call_edges()
    assert a.refined_queries == b.refined_queries
    assert "cluster_accounting" not in y and len(x["visits"]) == row["local_budget"]["visited"]


def test_real_cap_on_many_separate_producers(tmp_path):
    text = "\n".join(f"def f{k}(arg):\n    return arg.m{k}()\n" for k in range(530))
    (tmp_path / "example.py").write_text(text)
    roster = universe(evaluate(tmp_path, False, 128).pt_solver)
    out, measured_plan, row = measured(tmp_path, roster, ca.Measured)
    assert out.pt_solver.settled_publication()
    assert len(measured_plan["plan"]) == 512
    split = measured_plan["cluster_accounting"]
    assert len(split["clusters"]) == 250 and split["withheld"]
    assert row["local_budget"]["deferred"] == len(split["timed"]) + len(split["withheld"])
