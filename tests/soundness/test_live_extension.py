"""The C supplement is offline by default. Never call a transport in this suite."""
from __future__ import annotations

import ast
from dataclasses import asdict
import json

import pytest

from scripts.s3 import live_budget as bank, live_plan as plan, live_votes as votes
from scripts.v31.fp_obligations import Task

TASK = Task("PropertyInvocation", "pkg.Unit.main", "1.3.2.8", (), "masked")
MENU = ["pkg.Class.show", "pkg.Derived.show"]
RAW = dict(members=MENU, via=["property", "alias"])


def envelope(data=RAW, **more):
    return dict(dict(status="ok", finish_reason="stop", content=json.dumps(data),
                     request_sha256="hash", from_real_api=1), **more)


def test_inclusive_costs_and_review_steps():
    assert bank.room(0, 0, 0) == 167672394134
    assert bank.room(0, 167672394134, 60) == 0
    with pytest.raises(ValueError, match="Cumulative"):
        bank.room(0, 167672394135, 60)
    with pytest.raises(ValueError, match="Review"):
        bank.room(bank.p.REVIEW-1, 1, 0)
    for x in (-1, 0.0, True):
        with pytest.raises(ValueError):
            bank.room(0, x, 0)


def test_reservation_before_call_and_exact_replay(tmp_path, monkeypatch):
    monkeypatch.setattr(bank, "HOME", tmp_path)
    monkeypatch.setattr(bank, "DB", tmp_path / "attempts.db")
    bank.prepare()
    db = bank.connect()
    try:
        token, hold = bank.reserve(db, bank.SMOKE)
        assert token == 1 and hold == bank.price(bank.SMOKE)
        assert bank.reserve(db, bank.SMOKE) == (None, "pending")
        assert db.execute("SELECT count(*) FROM attempts").fetchone()[0] == 1
        db.execute("UPDATE attempts SET reserved=?", (bank.p.REVIEW,))
        with pytest.raises(ValueError, match="Review"):
            bank.reserve(db, dict(bank.SMOKE, max_tokens=2048))
        db.rollback()
    finally:
        db.close()
    bank.DB.unlink()
    with pytest.raises(ValueError, match="Missing"):
        bank.prepare()


@pytest.mark.parametrize("patch", [dict(max_tokens=True), dict(max_tokens=9000), dict(tool="run"),
                                   dict(label="arbitrary"), dict(thinking=False)])
def test_payload_bounds(patch):
    with pytest.raises(ValueError):
        bank.price(dict(bank.SMOKE, **patch))


@pytest.mark.parametrize("text", ["x"*50000, "Bearer " + "x"*30, "https://user:pass@invalid.invalid"])
def test_content_filter(text):
    msgs = [*bank.SMOKE["messages"][:1], dict(role="user", content=text)]
    with pytest.raises(ValueError):
        bank.price(dict(bank.SMOKE, messages=msgs))


def test_clean_ast():
    fn = ast.parse('def run(self, x="kept"):\n "Documentation"\n return self.go(x, b"a", "http://example.org")').body[0]
    assert plan.render(fn.args, 100) == "self, x='kept'"
    source = plan.render(fn, 1000)
    assert "Documentation" not in source and source.count("<literal>") == 2
    assert "example" not in source and "self.go" in source


def test_bounded_original_schema():
    assert votes.interpret(TASK, envelope(), MENU) == dict(reason="request", **RAW)
    assert votes.interpret(TASK, envelope(dict(members=[], via=[])), MENU)["reason"] == "abstain"
    assert votes.interpret(TASK, envelope(finish_reason="length"), MENU)["reason"] == "schema"
    duplicate = '{"members":[],"via":[],"members":[]}'
    assert votes.interpret(TASK, envelope(content=duplicate), MENU)["reason"] == "schema"
    with pytest.raises(ValueError):
        votes.interpret(TASK, envelope(), [])


@pytest.mark.parametrize("patch", [dict(via=[1]), dict(via=["unknown"]), dict(extra=True),
                                   dict(members=MENU+MENU), dict(members=[None]), dict(members=""),
                                   dict(members=["Class.show"]), dict(via=["alias"]*2),
                                   dict(via=plan.KINDS[:5]), dict(members=[[]])])
def test_unsupported_votes_abstain(patch):
    result = votes.interpret(TASK, envelope(dict(RAW, **patch)), MENU)
    assert not result["members"] and not result["via"] and result["reason"] != "request"


def test_mismatched_envelope_cannot_fill_a_question():
    old = [dict(task=asdict(TASK), request="s3")]
    new = [dict(info=dict(original="s3", request="hash"), menu=MENU)]
    assert votes.decisions(old, new, {})["s3"]["reason"] == "transport"
    assert votes.decisions(old, new, {"hash": envelope()})["s3"]["members"] == MENU
    with pytest.raises(AssertionError):
        votes.decisions(old, new, {"hash": envelope(request_sha256="elsewhere")})
    with pytest.raises(ValueError):
        votes.decisions(old, [], {})
