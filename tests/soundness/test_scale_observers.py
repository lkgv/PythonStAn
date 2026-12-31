"""A timed out hook must not silently truncate a dual-observer oracle."""
from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from pythonstan.clients_and_eval import runtime_identity
from scripts.v31 import runtime_types
from scripts.v31.s3_truth import case_join, valid_tests


@pytest.fixture
def plugin(monkeypatch):
    with patch.object(sys, "path", list(sys.path)), patch.dict(
        sys.modules, {"runtime_types": runtime_types, "runtime_identity": runtime_identity}
    ):
        from scripts.v31 import s3_probe as probe
    current = SimpleNamespace(hook=None, mask=0)
    fake = SimpleNamespace(getprofile=lambda: current.hook,
                           setprofile=lambda value: setattr(current, "hook", value),
                           monitoring=SimpleNamespace(get_events=lambda key: current.mask))
    monkeypatch.setattr(probe, "sys", fake)
    monkeypatch.setattr(runtime_types, "modules", lambda: {})
    obs = probe.Observer()
    obs.kind = "profile"
    return probe, obs, current


def test_restore_clean_boundary(plugin):
    probe, obs, current = plugin
    obs.boundary("next", "setup")
    assert current.hook == obs.profile and obs.restored == 1
    assert probe.token("next") in obs.lost and not obs.excluded
    obs.boundary("next", "enter")
    obs.boundary("next", "exit")
    assert obs.restored == 1 and not obs.excluded


@pytest.mark.parametrize("when", ["enter", "exit"])
def test_dropped_during_call_is_excluded(plugin, when):
    probe, obs, current = plugin
    obs.boundary("damage", when)
    assert obs.restored == 1 and current.hook == obs.profile
    assert probe.token("damage") in obs.excluded
    obs.boundary("next", "enter")
    assert probe.token("next") not in obs.excluded


def test_foreign_hook_not_overwritten(plugin):
    probe, obs, current = plugin
    current.hook = other = object()
    obs.boundary("foreign", "setup")
    assert obs.restored == 0 and current.hook is other
    assert probe.token("foreign") in obs.excluded


def test_missing_monitor_events(plugin):
    probe, obs, current = plugin
    obs.kind = "monitor"
    obs.events = {1: "start", 4: "exit"}
    current.mask = 5
    obs.boundary("intact", "enter")
    assert not obs.excluded
    current.mask = 4
    obs.boundary("lost", "exit")
    assert obs.excluded == {probe.token("lost")} and obs.restored == 0


def test_exclude_failed_teardown_and_incomplete_subtest():
    run = {"links": {"first": (), "second": (), "third": ()}, "excluded": ["first"],
           "extras": [("teardown", "failed", "second")]}
    assert valid_tests(run) == {"third"}


def test_join_rejects_agreement_between_different_cases():
    edges = {"passed": [["a", "b"], ["p", "q"]]}
    one = {"edges": edges, "links": {"1": ([], [0, 1]), "2": ([], [])}}
    two = {"edges": edges, "links": {"1": ([], [0]), "2": ([], [1])}}
    exact, possible, stats = case_join([one, two], "edges", {"1", "2"})
    assert exact == [("a", "b")] and possible == [("a", "b"), ("p", "q")]
    assert stats["crossed_only"] == 1 and stats["matched"] == 1
