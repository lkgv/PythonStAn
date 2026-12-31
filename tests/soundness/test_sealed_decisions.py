"""Offline regression tests for the sealed DeepSeek calibration."""

import csv
import hashlib
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from scripts.v31.fp_decisions import load, role_vote, sentinel_vote
from scripts.v31.fp_prepare import PUB, index


def message(obj):
    return dict(status="ok", finish_reason="stop", content=json.dumps(obj))


def test_complete_role_map_is_atomic():
    row = {"scopes": {"1": "a", "2": "b"}}
    item = {"1": "KEEP", "2": "DISPATCH_ROUTER"}
    assert role_vote(row, message(item))["votes"] == {"a": "KEEP", "b": "DISPATCH_ROUTER"}
    for follow in ({"1": "KEEP"}, {**item, "2": []}, {**item, "2": "unknown"}):
        assert not role_vote(row, message(follow))["votes"]
    assert not role_vote(row, {**message(item), "finish_reason": "length"})["votes"]


@pytest.mark.parametrize("bad", [{"index": True}, {"index": -2}, {"index": 16},
                                 {"formal": "x()"}, {"excluded": 1}, {"sentinel": None}])
def test_reject_sentinel_coercions(bad):
    obj = dict(index=-1, formal="default", sentinel="MISSING", excluded=True)
    assert sentinel_vote(message(obj)) == dict(reason="request", **obj)
    assert sentinel_vote(message({**obj, **bad})) == {"reason": "schema"}
    assert sentinel_vote(message({**obj, "excluded": False})) == {"reason": "abstain"}


def test_panel_financial_and_response_bijection():
    decisions = load()
    tasks = [r for project in index()["projects"].values() for r in project["rows"]]
    path = Path("artifacts/api_cost_ledger.csv")
    with path.open(newline="") as stream:
        entry = [r for r in csv.DictReader(stream) if r["request_sha256"] in decisions]
    assert len(decisions) == len(entry) == len(tasks) == 820
    assert {r["request_sha256"] for r in entry} == set(decisions) == {r["request"] for r in tasks}
    assert all(decisions[r["request_sha256"]]["status"] == r["status"] == "ok" for r in entry)
    assert {r["returned_model"] for r in entry} == {"deepseek-flash"}
    assert all(len(bytes.fromhex(v["sha256"])) == 32 for v in decisions.values())
    assert sum(Decimal(r["estimated_usd"]) for r in entry) == Decimal("0.210824364")
    assert [sum(int(r[k]) for r in entry) for k in ("input_tokens", "cache_hit_tokens",
                                                     "completion_tokens")] == [2531861, 1926144, 14627]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == json.loads(
        (PUB / "cache_audit.json").read_text())["ledger_sha256"]
    seeds = [decisions[r["request"]] for r in tasks if "site" in r]
    assert Counter(len(x["targets"]) for x in seeds) == {0: 150, 1: 458, 2: 8, 3: 14}
    assert sum(x["reason"] == "active abstention" for x in seeds) == 104
    assert not any("follow" in x for x in seeds)
