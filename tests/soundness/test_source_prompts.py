"""Guard the source-only query space and the negative protocol."""

from __future__ import annotations

import json

import pytest
from scripts.v31 import provider
from scripts.v31.fp_directory import Directory, valid_lookup

from pythonstan.frontend.semantic_index_v31 import token_id
from pythonstan.untrusted_llm.fixpoint_prompts import ABSTAIN, PROTOCOL, Book, decode


@pytest.fixture
def table(tmp_path):
    (tmp_path / "box.py").write_text("""
class Base:
    def put(self, value): self.value = value

class Impl(Base):
    def put(self, value): self.value = [value]

def use(receiver):
    'DOC_SENTINEL'
    return receiver.put(1)

def more(receiver):
    return receiver.lookup(2)
""")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "case.py").write_text("""
class Proxy:
    def put(self, value):
        self.value = 'TEST_IMPLEMENTATION'
    def lookup(self, value='FIXTURE_DEFAULT'): return value
""")
    return Directory(tmp_path, [])


def envelope(value):
    return dict(status="ok", finish_reason="stop", content=json.dumps(value))


def test_filter_reachability_and_fixture_defaults(table):
    assert len(table.open) == 2
    for t in table.open.values():
        text = json.dumps(table.seed_job(t))
        assert all(
            s not in text for s in ("DOC_SENTINEL", "TEST_IMPLEMENTATION", "FIXTURE_DEFAULT")
        )
        assert "tests.case.Proxy" in text
        assert t.site.host.name.startswith("box.")
    seen = table.page(["find_attr_writers", "value"])
    assert len(seen) == 2 and all(q.startswith("box.") for q, *_ in seen)


def test_cross_family_prefix_and_roles(table):
    batch, roles = next(table.batches())
    assert batch and all(q.startswith("box.") for q in batch.values())
    t = next(iter(table.open.values()))
    for j in (roles, table.seed_job(t), table.follow_up(t, ["find_subclasses", "box.Base"])):
        assert j["messages"][0] == {"role": "system", "content": PROTOCOL}
        assert j["messages"][1]["content"].startswith(table.book.prefix)
        assert not j["thinking"] and 64 <= j["max_tokens"] <= 256
        assert "TEST_IMPLEMENTATION" not in str(j)


def test_ordered_tie_and_real_off_menu_admission(table):
    t = next(t for t in table.open.values() if t.site.host.short == "use")
    q = "tests.case.Proxy.put"
    assert q in t.extras and q not in t.choices
    assert table.decision(t, envelope({"target": [token_id(q)]}))[0] == (q,)
    assert table.decision(t, envelope({"target": ["box.Base.put", "box.Impl.put"]}))[0]
    assert not table.decision(t, envelope({"target": ["box.Base.put", q]}))[0]
    assert table.decision(t, envelope({"target": ABSTAIN})) == ((), "active abstention")
    assert not table.decision(t, envelope({"target": [q], "extra": 1}))[0]


@pytest.mark.parametrize(
    "value",
    [
        ["find_subclasses", "box.Base", True],
        ["find_attr_writers", "name", -1],
        ["find_attr_writers", "x", "y"],
        ["lookup_mro_prefix", "box.Base", 42],
        ["find_subclasses", "box\n.Base"],
        ["os.path", "/tmp"],
        [[1, 2]],
        {},
    ],
)
def test_closed_tool_vocabulary(value):
    assert not valid_lookup(value)


def test_fail_closed_on_errors():
    for s in ('{"x":1, "x":2}', '{"y":1}', '{"x":1,"z":2}', "[]", "x"):
        assert decode(dict(status="ok", finish_reason="stop", content=s), ["x"]) is None
    assert decode(dict(status="ok", finish_reason="length", content='{"x":1}'), ["x"]) is None
    assert decode(envelope({"x": None}), ["x"]) == {"x": None}
    for text in ("ground_truth.json", "expected_return", "target_dynamic_edges", "x" * 11001):
        with pytest.raises(ValueError):
            Book.build({}).job("roles", text)


def test_reservation_cannot_cross_either_cap(monkeypatch, tmp_path):
    monkeypatch.setattr(provider, "PRIVATE", tmp_path)
    monkeypatch.setattr(provider, "LEDGER", tmp_path / "test.csv")
    monkeypatch.setenv("PYXIS_MAX_API_BUDGET_USD", "50")
    job = Book.build({}).job("roles", ["r"])
    con = provider.connect()
    try:
        assert provider.reserve(con, job, "a") == 1
        with pytest.raises(RuntimeError, match="Duplicate"):
            provider.reserve(con, job, "a")
        con.rollback()
        con.execute("INSERT INTO reviews VALUES(11,'test accounting')")
        for prior, total in ((30, 20), (0, 30)):
            monkeypatch.setattr(provider, "OLD_RESERVE", prior * provider.D)
            con.execute("UPDATE attempts SET peak=?", (total * provider.D - 1,))
            con.commit()
            with pytest.raises(RuntimeError, match="Hard budget"):
                provider.reserve(con, job, "b")
            con.rollback()
        assert con.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 1
    finally:
        con.close()
