"""Validate each attempt and the binding that the verifier actually accepted."""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from scripts.s3 import trial_cost


def batches(search):
    combined = Counter()
    for tier, site, verdict, reason, n in search["events"]:
        if tier == "stage1":
            continue
        field = "pass" if verdict == "verified" else reason
        combined[tier, site, field] += n
    return combined


def outcomes(data):
    ends, facts, phases = Counter(), Counter(), Counter()
    logged = set()
    for source, stmt, phase, operation, reason, n in data["outcomes"]:
        assert source in ("predecessor", "guided", "scan") and type(stmt) is int
        assert phase in ("original", "retry", "candidate")
        assert re.fullmatch(r"[a-z_]+", operation)
        assert reason == "pass" or re.fullmatch(r"[a-zA-Z0-9_]+\.[a-zA-Z0-9_<>]+@\d+", reason)
        assert type(n) is int and n > 0
        key = source, stmt, phase, operation, reason
        assert key not in logged
        logged.add(key)
        code = "enumerated" if source == "scan" else "directed"
        if operation == "extension":
            assert phase == "candidate"
            ends[code, stmt, reason] += n
        facts[phase, operation] += n
        phases[source, stmt, phase, operation, reason == "pass"] += n
    return ends, facts, phases


def approvals(data):
    passed, answers, seen = Counter(), defaultdict(set), set()
    for source, site, offered, positions, distinct, n in data["approvals"]:
        assert type(n) is int and n > 0 and type(site) is int
        assert type(offered) is int and type(distinct) is int and distinct >= 1
        key = source, site, offered, tuple(positions), distinct
        assert key not in seen
        seen.add(key)
        if source == "scan":
            assert not offered and not positions
        else:
            assert source in ("predecessor", "guided")
            assert positions == sorted(set(positions)) and len(positions) == distinct
            assert all(type(i) is int and 0 <= i < offered for i in positions)
            if source == "guided":
                answers[site].update(positions)
        passed[source, site] += n
    return passed, answers


def confirm(search, costs):
    detail = search["detail"]
    ns = detail["observer_cpu_ns"]
    assert type(ns) is int and 0 <= ns <= costs["extension_cpu_ns"]
    expected = batches(search)
    assert bool(expected) == bool(ns)
    ends, facts, phases = outcomes(detail)
    assert ends == expected
    passed, choices = approvals(detail)
    verified = Counter()
    for (source, site, _stage, op, ok), n in phases.items():
        if ok and op == "extension":
            verified[source, site] += n
    assert verified == passed
    assert sum(passed.values()) == costs["directed_verified"] + costs["enumerated_verified"]
    assert facts["candidate", "extension"] == costs["extension_attempts"]
    assert (
        facts["original", "original"] + costs["demand_predecessor_attempt"]
        == costs["extension_attempts"]
    )
    assert facts["retry", "retry"] >= costs["demand_site_attempt"]
    assert facts["retry", "bind"] == costs["demand_link_attempt"]
    assert facts["retry", "guard"] == costs["demand_link_selected"]
    assert (
        sum(n for (src, site), n in passed.items() if src == "predecessor")
        == costs["demand_predecessor_verified"]
    )
    for code in trial_cost.PRODUCERS:
        assert facts["retry", code] == costs["demand_try_" + code]
    return choices
