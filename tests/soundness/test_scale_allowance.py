"""Check incremental accounting with a disposable offline journal."""
import os

import pytest

from scripts.v31 import provider as p


@pytest.fixture
def journal(monkeypatch, tmp_path):
    monkeypatch.setattr(p, "PRIVATE", tmp_path)
    monkeypatch.setattr(p, "LEDGER", tmp_path/"ledger.csv")
    monkeypatch.setattr(p, "START_ID", 2)
    monkeypatch.setattr(p, "START_KEYS", p.sha(b"ab"))
    monkeypatch.setenv("PYXIS_MAX_API_BUDGET_USD", p.money(p.LIMIT))
    monkeypatch.setenv("PYXIS_SCALE3_NEW_USD", "50")
    con = p.connect()
    con.executemany("INSERT INTO attempts(req,peak) values(?,?)", (("a", 1), ("b", p.START_UPPER-1)))
    yield con
    con.close()


def apply(con, amount):
    con.execute("BEGIN IMMEDIATE")
    try:
        p._enforce(con, amount)
    finally:
        con.rollback()


@pytest.mark.parametrize("bad", ["", "-1", "nan", "inf", "50.000000001", "0", "1.0000000001"])
def test_reject_bad_new_amounts(journal, bad, monkeypatch):
    monkeypatch.setenv("PYXIS_SCALE3_NEW_USD", bad)
    with pytest.raises(RuntimeError, match="budget"):
        apply(journal, 1)


@pytest.mark.parametrize("mutation", [
    "DELETE FROM attempts WHERE id=1", "UPDATE attempts SET req='x' WHERE id=1",
    "UPDATE attempts SET peak=1 WHERE id=2",
])
def test_missing_or_different_prefix_stops(journal, mutation):
    journal.execute(mutation)
    with pytest.raises(RuntimeError, match="journal"):
        apply(journal, 1)


def test_cap_reaches_exactly_fifty_above_history(journal, monkeypatch):
    assert p.LIMIT == 80665835066
    apply(journal, 50*p.D)
    with pytest.raises(RuntimeError, match="Hard budget"):
        apply(journal, 50*p.D+1)
    monkeypatch.setenv("PYXIS_MAX_API_BUDGET_USD", "50")
    with pytest.raises(RuntimeError, match="Hard budget"):
        apply(journal, 20*p.D)
    monkeypatch.setenv("PYXIS_MAX_API_BUDGET_USD", "0")
    with pytest.raises(RuntimeError, match="budget"):
        apply(journal, 1)


def test_pending_and_review_exclude_historical(journal):
    journal.execute("INSERT INTO reviews VALUES(91, 'older session')")
    journal.execute("INSERT INTO attempts(req,reserved) VALUES('c', ?)", (p.REVIEW-1,))
    apply(journal, 2)
    journal.execute("UPDATE attempts SET reserved=reserved+1 WHERE req='c'")
    with pytest.raises(RuntimeError, match="ROI review"):
        apply(journal, 1)
    journal.execute("CREATE TABLE scale_reviews (bracket INTEGER PRIMARY KEY,reason TEXT)")
    journal.execute("INSERT INTO scale_reviews VALUES(1, 'reviewed')")
    apply(journal, 1)
    journal.execute("UPDATE attempts SET reserved=? WHERE req='c'", (50*p.D,))
    with pytest.raises(RuntimeError, match="Hard budget"):
        apply(journal, 1)
    journal.execute("UPDATE attempts SET peak=1 WHERE req='c'")
    assert p._new_spend(journal) == 1


def test_reserved_exposure_is_included_before_send(journal):
    jobs = dict(label="demo", messages=[dict(role="user", content="hi")], max_tokens=60)
    assert p.reserve(journal, jobs, "new") == 3
    assert p._new_spend(journal) == p.cost(0, len(p.canonical(jobs["messages"]).encode())+4096, 60)
    assert os.getenv("PYXIS_SCALE3_NEW_USD") == "50"
