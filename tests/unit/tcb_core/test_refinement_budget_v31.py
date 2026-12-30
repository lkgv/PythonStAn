"""The opt-in resource probe must keep baseline publication and telemetry semantics."""

from types import SimpleNamespace

import pytest
from scripts.v31.deadlines import counters

from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, _budget_event, _cpu_budget
from pythonstan.tcb_core.telemetry import InMemoryTelemetryRecorder


@pytest.mark.parametrize("value", [True, 0, -1, 0.1, "999"])
def test_invalid_local_cpu_limit(tmp_path, value):
    with pytest.raises(ValueError, match="refinement_cpu_ms"):
        DemandDrivenOrchestrator().run_project(str(tmp_path), refinement_cpu_ms=value)


def test_legacy_limits_and_deadline_suffix():
    assert _cpu_budget(None, False) == 60000
    assert _cpu_budget(None, True) == 300000
    work = tuple(SimpleNamespace(stmt_id=i) for i in [4, 3, 1, 1, 2])
    rec = InMemoryTelemetryRecorder()
    _budget_event(None, rec, work, 2, 0)
    assert not rec.events()
    _budget_event(2500, rec, work, 2, 0)
    stats = counters(SimpleNamespace(telemetry_events=rec.events()))
    assert stats["scheduled"] == 5 and stats["visited"] == 2 and stats["deferred"] == 3
    assert stats["deferred_stmt"] == [1, 1, 2]


def test_matched_baseline_graph_is_stable(tmp_path):
    (tmp_path / "m.py").write_text(
        "def consume(item):\n    return item.send()\nclass C:\n    def send(self): return 3\ndef start(): return consume(C())\n"
    )
    a = DemandDrivenOrchestrator().run_project(str(tmp_path))
    b = DemandDrivenOrchestrator().run_project(str(tmp_path), refinement_cpu_ms=60_000)
    assert counters(a) is None
    report = counters(b)
    assert report["deferred"] == 0 and report["cpu_limit_ms"] == 60_000
    assert a.activation_counters == b.activation_counters
    assert set(a.pt_solver.call_edges()) == set(b.pt_solver.call_edges())
