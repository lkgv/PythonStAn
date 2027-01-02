"""Descriptive allocation deletion checks on invented, line-identified examples."""

from __future__ import annotations

from copy import deepcopy

import pytest
from scripts.s3.s6d23_review import exposure as ex


def test_different_line_can_protect_but_a_different_pair_cannot():
    all_lines = {("u", "v", 1), ("u", "v", 2), ("u", "w", 1), ("u", "x", 3)}
    selected = {("u", "v", 1), ("u", "w", 1), ("u", "t", 4)}
    both = {("u", "v"), ("u", "w")}
    counts, masks = ex.remove(all_lines, selected, both, both)
    assert counts["touched_lines"] == counts["observed"] == 2
    assert masks == {"line": {("u", "v")}, "pair": set()}
    assert counts["line_hits"] == 1 and counts["pair_remaining"] == 0


def _facts():
    path = [
        dict(operation=name, site=site, symbol=label)
        for name, site, label in (
            ("driver_allocation", 1, "root.Example"),
            ("activation", 2, "read"),
            ("module_allocation", 4, "lib.Source"),
            ("capture", 5, "lib.Source.transform"),
        )
    ]

    def record(site, line, tag, uid, path, request):
        event = dict(host=20, target=uid, proof=dict(path=path, request=request))
        return site, "lib.input", "lib.Source.transform", line, tag, event

    auth = [
        dict(
            site=12,
            host=20,
            target=99,
            family="bound_module_alias",
            driver=30,
            creation=[1, 1, 4, 4],
        )
    ]
    rows = [
        record(12, 71, "Exact", 99, path, 1),
        record(13, 72, "HeuristicSeed", 99, [], None),
        record(15, 72, "Exact", 99, [], None),
    ]
    sites = [
        dict(
            stmt=1,
            scope="caller",
            span=[1, 2, 3, 4],
            exact=["root.Example", "root.Parent.__init__"],
        ),
        dict(stmt=4, scope="lib", span=[2, 3, 4, 5], exact=["lib.Source", "lib.Source.__init__"]),
    ]
    raw = dict(
        mode="full",
        uid=15,
        label="L",
        projection=dict(sites=sites),
        support_audit=dict(authority=auth),
        witness_events=rows,
    )
    same = {("lib.input", "lib.Source.transform", line) for line in (71, 72)}
    edge = [("lib.input", "lib.Source.transform")]
    score = dict(sets={"joint": edge}, observed=edge)
    return raw, score, same


def test_prior_allocation_counts_then_line_and_pair_removal():
    ex.plan()
    raw, score, same = _facts()
    rows, masks, details = ex.analyze(raw, score, same)
    assert len(details) == 1 and [s["statement"] for s in details[0]["prior"]] == [1, 4]
    d = {x["scenario"]: x for x in rows}
    assert d["all_events"]["events"] == 2
    v = d["prior_allocation"]
    assert v["events"] == 1 and v["prior_steps"] == v["unique_init_at_prior"] == 2
    assert v["line_hits"] == 1 and v["pair_hits"] == 0
    fake = {
        prefix + "_" + name: 1
        for prefix in ("all", "driver")
        for name in ("records", "both_lines", "production", "observed")
    }
    opts = (fake, dict(joint=1, joint_hits=1), dict(receipt=1, exact=1))
    ex.check_cell(d, *opts)
    broken = deepcopy(d)
    broken["all_events"]["line_hits"] = 2
    with pytest.raises(AssertionError):
        ex.check_cell(broken, *opts)
    control = deepcopy(masks)
    control["prior_allocation"]["line"] = set()
    comparison = list(ex.paired("full", 15, {"L": masks, "-V": control}, set(score["observed"])))
    assert sum(r["gain"] for r in comparison) == 1 and len(comparison) == 14


def test_missing_projection_and_unrecorded_input_do_not_become_successes():
    raw, score, same = _facts()
    raw["support_audit"]["authority"][0]["creation"] = [1]
    raw["projection"]["sites"].pop()
    rows, _, _ = ex.analyze(raw, score, same)
    v = rows[3]
    assert v["prior_steps"] == 2
    assert v["recorded_prior"] == v["located_prior"] == v["init_at_prior"] == 1


def test_target_initializer_is_entry_only():
    st = dict(family="class_application", driver=None)
    assert ex.subject(st) is None and ex.roles(st, [], {}) == []
    st.update(driver=52, creation=[21, 21, 23])
    path = [
        dict(site=21, operation="driver_allocation", symbol="A"),
        dict(site=23, operation="bind_initializer", symbol="B.__init__"),
    ]
    assert [v["statement"] for v in ex.roles(st, path, {})] == [21]
    assert ex.subject(dict(family="ClosedSelfCall", driver=None)) == "self_call"
    with pytest.raises(AssertionError):
        ex.roles(st, path + path, {})
