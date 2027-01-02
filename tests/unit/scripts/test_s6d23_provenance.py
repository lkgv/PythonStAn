"""The optional evidence transition table must reconcile with the unchanged scores."""

from __future__ import annotations

from itertools import product

import pytest
from scripts.s3.s6d23_review import common as c, provenance as p


def synthetic():
    labels = [
        ("x", s) for s in ("__init__", "__new__", "__call__", "ordinary", "more", "none", "zzz")
    ]
    gold = set(labels[:5]) | {labels[-1]}
    states = list(p.STATES)
    bags = {}
    for rank, arm in enumerate(c.ARMS):
        profile = states[rank % 7 :] + states[: rank % 7]
        # Last state has no witnesses in L. Ensure none are counted as implied.
        bags[arm] = {
            k: {t for t, s in zip(labels, profile, strict=True) if k in p.STATES[s]}
            for k in p.METRICS
        }
    return gold, bags


def matrix():
    tables = {"counts": {}, "pairs": {}}
    gold, bags = synthetic()
    rows = []
    for m, u in product(c.MODES, c.UIDS):
        rows.extend(p.generate(m, u, gold, bags))
        for k, bag in bags.items():
            totals = tables["counts"][m, u, k] = dict(labels=len(gold))
            for metric, values in bag.items():
                totals[metric] = len(values)
                totals[metric + "_hits"] = len(values & gold)
                if k != "L":
                    lm = bags["L"][metric]
                    tables["pairs"][m, u, "L", k, metric] = dict(
                        gain=len((lm - values) & gold),
                        loss=len((values - lm) & gold),
                        more=len(lm - values),
                        less=len(values - lm),
                        common=len(values & lm & gold),
                    )
    return tables, rows


def test_all_evidence_states_are_mutually_exclusive():
    gold, bags = synthetic()
    assert len(gold) == 6
    rows = list(p.generate("full", 15, gold, bags))
    assert {r["before"] for r in rows} == {r["after"] for r in rows} == set(p.STATES)
    assert {r["kind"] for r in rows} == set(p.KINDS)
    assert p.target("module:__new__") == "__new__"
    assert p.target("module.C.__init__") == "__init__"
    assert p.target("module.C.__init__helper") == "ordinary"
    assert p.target("module:__iter__") == "other_dunder"


def test_exposure_origin_labels_do_not_change_marginals():
    tables, rows = matrix()
    assert len(p.verify(tables, rows)) == 198
    with pytest.raises(AssertionError):
        p.verify(tables, [*rows, rows[0]])
    with pytest.raises(AssertionError):
        p.verify(tables, [dict(rows[0], pairs=2), *rows[1:]])
    with pytest.raises(AssertionError):
        p.verify(tables, [dict(rows[0], observed=1 - rows[0]["observed"]), *rows[1:]])
    tables["pairs"]["full", 6, "L", "B", "joint"]["loss"] += 1
    with pytest.raises(AssertionError):
        p.verify(tables, rows)


def test_one_control_cannot_change_the_target_kind_in_L():
    tables, rows = matrix()
    for row in rows:
        if row["kind"] == "__new__" and row["control"] == "-V":
            row["kind"] = "ordinary"
    with pytest.raises(AssertionError):
        p.verify(tables, rows)
