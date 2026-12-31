"""Replay public micro evidence and show the limits of the reflection extension."""

from __future__ import annotations

import csv
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.untrusted_llm.planned_seed import PlannedSeed, Selection
from scripts.v31.fp_micro_plan import index, load
from scripts.v31.fp_policy import proposals


def test_panel_bijection():
    projects = index()["projects"]
    votes = load()
    requests = [r for spec in projects.values() for r in spec["rows"]]
    assert len(projects) == 160
    assert len(votes) == len(requests) == 333
    assert {r["request"] for r in requests} == votes.keys()
    assert sum(s["ordinary"] for s in projects.values()) == 49
    assert sum(s["reviewed"] for s in projects.values()) == 74
    assert Counter(v["reason"] for v in votes.values()) == {
        "roles": 160, "request": 64, "abstain": 35, "compatible only": 41,
        "reflective compatibility": 16, "invalid symbol": 14, "no override relationship": 2,
        "active abstention": 1,
    }
    with Path("artifacts/api_cost_ledger.csv").open(newline="") as stream:
        items = [r for r in csv.DictReader(stream) if r["request_sha256"] in votes]
    assert len(items) == len(votes) and all(i["status"] == "ok" for i in items)
    assert {i["request_sha256"] for i in items} == votes.keys()
    assert sum(Decimal(i["estimated_usd"]) for i in items) == Decimal("0.057055284")
    for k, n in (("input_tokens", 557487), ("cache_hit_tokens", 401664), ("completion_tokens", 6582)):
        assert sum(int(i[k]) for i in items) == n


def test_each_omission_changes_only_the_requested_lever():
    choices = load()
    for project in index()["projects"].values():
        rows = project["rows"]
        a, o, v = proposals("L", rows, choices)
        for ctrl in ("C0", "P0"):
            assert proposals(ctrl, rows, {}) == ({}, {}, ())
        assert proposals("CL", rows, choices) == (a, o, v)
        assert proposals("-V", rows, choices) == (a, o, ())
        assert proposals("-A", rows, choices) == ({}, o, v)
        assert proposals("-O", rows, choices) == (a, {}, v)
        assert set(o) == {r["site"] for r in rows if "site" in r}


SOURCE = """import operator
class Base:
    def test(self): return 1
class Child(Base):
    def test(self): return 2
def dispatch(receiver):
    return operator.methodcaller('test')(receiver)
"""


@pytest.mark.parametrize("closed,cues,names,accepted", [
    (False, None, ("mod.Base.test",), False),
    (True, (), ("mod.Base.test",), False),
    (False, (), ("mod.Base.test",), True),
    (False, (), ("mod.Base.test", "mod.Child.test"), False),
    (False, (), ("mod.Phantom.test",), False),
])
def test_reflection_preserves_closed_shield_and_multi_gate(tmp_path, closed, cues, names, accepted):
    (tmp_path / "mod.py").write_text(SOURCE)
    lens = Lens(tmp_path, non_test=False)
    site, = (c for c in lens.calls.values() if c.kind == "operator")
    agent = PlannedSeed(lens, [Selection(site, names, closed)], reflective_cues=cues)
    assert bool(sum(map(len, agent.plan.values()))) == accepted
    assert agent.stats["reviewed"] == 1
