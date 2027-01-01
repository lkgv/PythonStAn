"""Separate nomination-level changes from repeated solver checks."""

import pytest

from scripts.s3 import study_cases, study_transitions as moves


def refusal():
    return dict(uid="39", mode="full", request="request", physical="1", observed="1", matched="1",
                previous="unvisited", result="refused", visits="2", verified="0", matched_live="0",
                changed="1", first="dormant", last="clean_only", states='["dormant","clean_only"]',
                reasons='[["refused","order@32",2]]')


def test_repeated_checks_give_only_one_success_for_a_request():
    a = refusal()
    b = dict(a, result="verified", visits="3", verified="3", matched_live="1",
             reasons='[["verified","mro@39",3]]')
    change = moves.changes(a, b)
    assert change["layer_changed"] == change["verified_delta"] == change["live_delta"] == 1
    assert change["visited_delta"] == 0
    [record] = list(moves.grouped([change], ("uid", "mode")))
    assert record["requests"] == record["verified_b"] == record["live_b"] == 1
    assert record["visits_a"] == 2 and record["visits_b"] == 3


def test_an_unvisited_request_is_kept_and_its_identity_must_match():
    a = refusal()
    b = dict(a, visits="0", reasons="[]", result="unvisited")
    change = moves.changes(a, b)
    assert change["visited_delta"] == -1 and change["b_reasons"] == ""
    for key, value in (("request", "other"), ("mode", "library"), ("observed", "0"), ("matched", "0"),
                       ("physical", "3"), ("previous", "refused"), ("visits", "9"), ("first", "mixed")):
        with pytest.raises(AssertionError):
            moves.changes(a, dict(b, **{key: value}))
    with pytest.raises(AssertionError):
        moves.tally(dict(a, matched="0", matched_live="1"))


def test_original_scope_line_events_do_not_multiply_pair_counts():
    fields = ("uid mode example category family request reason arm observed requested selected physical "
              "eligible scheduled active mono visited interpreted ordinary_matches joint_matches verdicts exact "
              "speculative exported joint").split()
    a = dict.fromkeys(fields, 0)
    a["receipt"] = "old"
    prior = dict(scope_exports=[("f", "target", 1), ("f", "target", 4)], scope_joint=[])
    current = dict(scope_exports=[("f", "other", 2)], scope_joint=[("f", "other", 2)])
    diff = study_cases.contrast(a, dict(a, receipt="new"), prior, current)
    assert diff["scope_exports_removed"] == diff["scope_exports_added"] == diff["scope_joint_added"] == 1
    with pytest.raises(AssertionError):
        study_cases.contrast(a, dict(a, receipt="new", selected="changed"), prior, current)
