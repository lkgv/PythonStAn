"""Isolated tests for discovery. No production input, model or trace access."""

from __future__ import annotations

import ast
import json
from contextlib import closing

import pytest
from scripts.s3 import agile_budget as bank, agile_queries as q
from scripts.s3.agile_menu import Menu, stable

from pythonstan.frontend.semantic_index_v31 import Lens

TEXT = """
class Resource:
    @property
    def state(self):
        return self.storage

class Counter:
    @property
    def state(self):
        return self.status

class Namespace:
    def __getattr__(self, item):
        return self.missing[item]

class Wrapped:
    def use(self, item):
        "HIDE-DOC"
        self.value = item
        local = self.value
        if local is not None:
            return local.state
        return 'HIDE-TEXT'
"""


def prepare():
    d = Lens.from_trees([("app", ast.parse(TEXT), False)], {"app": "test"})
    menu = Menu(d)
    rows = list(menu.menus(alternatives=True))
    (row,) = [r for r in rows if r["token"] == "local"]
    return menu, row


def test_normal_and_missing_lookup_are_alternatives():
    _, row = prepare()
    assert q.shape(row) == "multiple_route"
    assert len(row["routes"]) == 2
    assert {b["owner"] for b in row["choices"]} == {"app.Resource", "app.Counter", "app.Namespace"}
    assert all(q.getter_uses(b) for b in q.candidates(row))


def test_mirror_renumbers_without_revealing_rank():
    menu, row = prepare()
    a, b = [json.loads(q.render(menu, row, x)) for x in (False, True)]
    left, right = a.pop("candidates"), b.pop("candidates")
    assert a == b and "HIDE" not in json.dumps(a)
    for data in (left, right):
        assert [b.pop("id") for b in data] == ["C1", "C2", "C3"]
        assert all("rank" not in b and "evidence" not in b for b in data)
    assert left == right[::-1]
    assert len({stable(r) for r in left}) == 3


@pytest.mark.parametrize(
    "s",
    [
        "no",
        "[]",
        "{}",
        None,
        "{}" * 500,
        '{"owner":"C0","route":"R1","strength":"flow"}',
        '{"owner":"C1","route":"R1","strength":"none"}',
        '{"owner":"-","route":"R1","strength":"none"}',
        '{"owner":"C1","route":[],"strength":"context"}',
        '{"owner":"C1","route":"-","strength":"flow","proof":true}',
        '{"owner":"C1","route":"R2","strength":"flow"}',
        '{"owner":"C1","owner":"C1","route":"R1","strength":"flow"}',
    ],
)
def test_malformed_and_invented_answers_fail_closed(s):
    assert q.parse(s, {"C1": "X"}, {"R1": "origin"}) is None


def test_only_menu_pointers_or_abstention():
    value = '{"owner":"C1","route":"R1","strength":"flow"}'
    assert q.parse(value, {"C1": "app.C"}, {"R1": 3}) == ("app.C", 3, "flow")
    assert q.parse('{"owner":"-","route":"-","strength":"none"}', {}, {}) == (None, None, "none")


def sample():
    menu, row = prepare()
    job, r = q.package(menu, 15, row, False)
    assert r["owners"] == 3 and r["hold"] == bank.price(job)
    return job


def test_order_and_model_limits():
    job = sample()
    assert job["thinking"] and job["max_tokens"] == 32768
    assert job["messages"][0]["content"] == q.SYSTEM
    assert "HIDE" not in str(job)
    for broken in [
        dict(job, max_tokens=1),
        dict(job, thinking=False),
        dict(job, messages=[]),
        dict(job, messages=[job["messages"][0], dict(role="user", content="tdyn.json")]),
    ]:
        with pytest.raises(ValueError):
            bank.price(broken)


def test_journal_and_stale_label(tmp_path, monkeypatch):
    monkeypatch.setattr(bank, "HOME", tmp_path)
    monkeypatch.setattr(bank, "DB", tmp_path / "isolated.db")
    bank.prepare()
    job = sample()
    with closing(bank.connect()) as con:
        ix, cost = bank.reserve(con, job, "test")
        assert ix == 1 and cost > 0
        assert bank.reserve(con, job, "test") == (None, cost)
        with pytest.raises(AssertionError):
            bank.reserve(
                con,
                dict(job, messages=[job["messages"][0], dict(role="user", content="other")]),
                "test",
            )
        con.rollback()
        assert con.execute("SELECT count(*),sum(reserved) FROM attempts").fetchone()[0] == 1
        con.execute("UPDATE attempts SET reserved=?", (2 * bank.p.REVIEW - bank.LAST - cost,))
        with pytest.raises(ValueError, match="Review due"):
            bank.reserve(con, dict(job, label="d_origin." + "5" * 36), "test")
    bank.DB.unlink()
    with pytest.raises(ValueError, match="missing"):
        bank.prepare()


def test_ledger_boundaries():
    assert bank.INHERITED == 37_355_391_090
    assert bank.bank.room(bank.LAST, 0, 1) == bank.bank.LIMIT - bank.INHERITED
    with pytest.raises(ValueError, match="Cumulative"):
        bank.bank.room(bank.LAST, bank.bank.LIMIT - bank.INHERITED + 1, 200)
