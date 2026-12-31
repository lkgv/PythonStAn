"""Negative controls on the conditional tuple experiment records."""

from __future__ import annotations

import json

import pytest
from scripts.v31.native_report import PUB
from scripts.v31.replay_tuple import prepare
from scripts.v31.tuple_inventory import check
from scripts.v31.tuple_metrics import novel, specific, verify_shapes
from scripts.v31.tuple_panel import settings
from scripts.v31.tuple_validation import compare, validate


def load(tag):
    return json.loads((PUB / f"tuple_{tag}.json").read_text())


def test_four_cubes_per_pair_without_duplicating_parameter_order():
    calls = list(settings(("b", "a", "c")))
    assert len(calls) == 19 == len(set(calls))
    assert all(tuple(sorted(v)) == v for v in calls)


def test_a_transfer_limitation_is_distinct_from_a_joint_dependency():
    table = {
        (): dict(refusal="varies"),
        (("a", True),): dict(refusal="unknown"),
        (("b", True),): dict(refusal="unsupported"),
        (("a", False), ("b", True)): dict(refusal="", width=2),
        (("a", True), ("b", False)): dict(refusal="", width=3),
        (("a", True), ("b", True)): dict(refusal="", width=2),
    }
    key = (("a", True), ("b", True))
    assert novel(table, key) and not specific(table, key)
    table[(("a", False), ("b", True))]["width"] = 3
    assert specific(table, key)


@pytest.mark.parametrize("bad", ["shadow", "duplicate", "model", "thinking", "count", "source"])
def test_bad_plan(bad):
    plan = load("schedule")
    rows = [x for x in plan["inventory"] if x["request"]]
    if bad == "shadow":
        rows[0]["production"] = False
    elif bad == "duplicate":
        rows[0]["request"] = rows[1]["request"]
    elif bad == "model":
        plan["model"] = "other"
    elif bad == "count":
        rows[0]["payload"] = 0
    elif bad == "source":
        rows[0]["body"]["source"] = "other"
    else:
        plan["thinking"] = True
    with pytest.raises(AssertionError):
        check(plan)


def test_missing_query_rejected():
    plan = load("schedule")
    proofs = load("proofs")
    next(iter(proofs["results"].values()))["probes"].pop()
    with pytest.raises(AssertionError):
        list(prepare(plan, proofs))


def test_only_joint_exclusions_count():
    rows = [
        {"exit": str(i), "items": [["x", a], ["y", b]]}
        for i, (a, b) in enumerate(((True, False), (False, True)))
    ]
    probes = {"refusal": "", "rows": [0, 1], "width": 2, "excludes": [[0, 1]]}
    verify_shapes(probes, rows)
    for x in rows:
        x["items"][0][1] = True
    with pytest.raises(AssertionError):
        verify_shapes(probes, rows)


@pytest.mark.parametrize("attr", ["line", "width", "none", "kind", "type"])
def test_cleanup_line_is_not_the_return_line(attr):
    event = dict(
        line=17,
        lines=[17, 18, 19, 17],
        width=2,
        none=[True, False],
        kind="tuple",
        types=["NoneType", "int"],
    )
    cases = [dict(exit="19.0.19.14", items=[["x", True], ["y", False]])]
    probe = dict(refusal="", width=2, rows=[0])
    assert compare(event, probe, cases) == 19
    if attr == "line":
        event["lines"] = [17]
    elif attr == "width":
        event["width"] = 3
    elif attr == "none":
        event.update(none=[False, False], types=["int", "int"])
    elif attr == "kind":
        event["kind"] = "list"
    else:
        event["types"] = ["str", "int"]
    with pytest.raises((ValueError, AssertionError)):
        compare(event, probe, cases)


def test_repeated_runtime_coverage():
    rows = validate(load("observations"), list(prepare(load("schedule"), load("proofs"))))
    assert len(rows) == 80
    assert sum(x["verified"] for x in rows) == 56
    assert sum(x["normal"] for x in rows) == 72
    assert sum(x["moved"] for x in rows) == 18
