"""The supplemental trace must not reassign dynamic calls or mint new labels."""

from collections import Counter
from os import getpid
from types import SimpleNamespace

import pytest
from scripts.v31.pilot_events import scope, tracker
from scripts.v31.pilot_sites import diagnostics, observations


def duplicate():
    return 3


def test_structurally_equal_code_in_different_test_modules():
    # CPython compares structurally equal code objects without their file names.
    a = duplicate.__code__.replace(co_filename="/tmp/subject/test_a.py")
    b = a.replace(co_filename="/tmp/subject/test_b.py")
    assert scope(a) == "test_a.duplicate"
    assert scope(b) == "test_b.duplicate"
    assert scope(a.replace(co_filename="/tmp/subject-other/test_a.py")) == ""
    assert scope(a.replace(co_filename="/tmp/subject/pkg/__init__.py")) == "pkg.duplicate"


def test_event_requires_direct_project_caller_and_matching_process():
    leaf = duplicate.__code__.replace(co_filename="/tmp/subject/inner.py")
    caller = SimpleNamespace(
        f_code=leaf.replace(co_filename="/tmp/subject/outer.py"),
        f_lasti=0,
        f_lineno=leaf.co_firstlineno,
    )
    frame = SimpleNamespace(f_code=leaf, f_back=caller)
    events = Counter()
    tracker(-1, events)(frame, "call", None)
    observe = tracker(getpid(), events)
    observe(frame, "return", None)
    assert not events
    observe(frame, "call", None)
    caller.f_code = caller.f_code.replace(co_filename="/not-part-of-this-project.py")
    observe(frame, "call", None)
    assert sum(events.values()) == 1
    (ev,) = events
    assert (ev[0], ev[6]) == ("outer.duplicate", "inner.duplicate")


def test_two_calls_on_one_line_do_not_share_span_credit():
    raw = {
        "events": [
            ["src.a.f", 10, 10, 10, 3, 7, "src.a.one", 1],
            ["src.a.f", 10, 10, 10, 9, 13, "src.a.two", 2],
        ]
    }
    lines, spans, pairs = observations(raw)
    assert lines["a.f", 10] == {"a.one", "a.two"}
    assert spans["a.f", (10, 10, 9, 13)] == {"a.two"}
    assert spans["a.f", (10, 10, 3, 7)] == {"a.one"}
    assert len(pairs) == 2


def test_line_match_cannot_upgrade_a_prior_miss():
    row = dict(
        key="k",
        verified_menu=["real"],
        arms={"model": "possible"},
        static="real",
        candidates=["real", "possible"],
    )
    event = dict(line=["possible"], span=["possible"], witness=True, span_witness=True)
    with pytest.raises(AssertionError):
        diagnostics(row, {"events": {"k": event}}, "model")


def test_no_credit_for_matching_only_another_call_at_same_line():
    row = dict(
        key="k", verified_menu=["a", "b"], arms={"model": "b"}, static="a", candidates=["a", "b"]
    )
    event = dict(line=["a", "b"], span=["a"], witness=True, span_witness=True)
    scores = diagnostics(row, {"events": {"k": event}}, "model")
    assert scores["hits"] == scores["line_hits"] == scores["lost"] == 1
    assert scores["span_hits"] == scores["rescued"] == 0
