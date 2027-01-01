"""Adversarial tests for the grammar and separate first and second turn ledgers."""
from __future__ import annotations

import ast
from datetime import UTC, datetime
import inspect
import json

import pytest

from scripts.s3 import feedback_budget as cost, feedback_grammar as grammar
from scripts.s3 import live_budget as bank, live_ledger as meter
from tests.soundness.test_live_extension import envelope, MENU, TASK


def nodes(sig, actual):
    source = f"def f({sig}): pass\nx.f({actual})"
    decl, stmt = ast.parse(source).body
    return decl, stmt.value


@pytest.mark.parametrize(("sig", "actual", "result"), [
    ("self, n", "1", "compatible"),
    ("self, n=5, /", "", "compatible"),
    ("self, a, *more, flag", "1, 2", "reject:missing_required"),
    ("self, a, *more, flag", "1, 2, flag=0", "compatible"),
    ("self, x, /", "x=1", "reject:unexpected_keyword"),
    ("self, x, /, **kw", "1, x=1", "compatible"),
    ("self, x, /, **kw", "x=1", "reject:missing_required"),
    ("self, *, n", "1", "reject:excess_positional"),
    ("self, x", "1, x=2", "reject:multiple_values"),
    ("self, x", "x=1, x=2", "reject:duplicate_keyword"),
    ("a, *args, **kw", "a=1", "reject:multiple_values"),
    ("", "", "reject:excess_positional"),
    ("self, a", "*more", "unknown:unpacking"),
    ("self", "**kwargs", "unknown:unpacking"),
])
def test_application_diagnostic(sig, actual, result):
    fn, call = nodes(sig, actual)
    assert grammar.ordinary(call, fn) == result
    fn.decorator_list = [ast.Name(id="wrap")]
    assert grammar.ordinary(call, fn) == "unknown:descriptor"


def test_cpython_signature_differential():
    count = 0
    # Only fixed, local declarations for this differential test. No source inputs.
    signatures = (lambda self: 0, lambda self, f, /: 0, lambda self, n=0, *, flag: 0,
                  lambda self, /, n, *args, flag=True, **kw: 0, lambda *args, **kw: 0,
                  lambda self, /, label=None, **kw: 0)
    for fn in signatures:
        sig = inspect.signature(fn)
        for n in range(5):
            for names in ((), ("flag",), ("n","self"), ("x",), ("label",), ("f","flag")):
                decl, call = nodes(str(sig)[1:-1], ",".join(["1"]*n + [f"{k}=2" for k in names]))
                try:
                    sig.bind(*([object()]*(n+1)), **{k:2 for k in names})
                except TypeError:
                    expected = False
                else:
                    expected = True
                assert (grammar.ordinary(call, decl) == "compatible") == expected
                count += 1
    assert count == 180


@pytest.mark.parametrize("routes", [
    None, "text", [[-1,"field","factory"]], [[0,"field",[]]], [[False,"field","argument"]],
    [[2,"field","argument"]], [[0,"unknown","factory"]], [[0,"field","argument"]]*2,
    [dict(index=1)], [[0,"field"]], [[1,"property","alias"]]*5,
])
def test_closed_vocabulary(routes):
    vote, allowed, denied = grammar.parse(TASK, envelope(dict(routes=routes)), MENU, ["compatible"]*2)
    assert not allowed and not denied and not vote["members"]


def test_contradiction_vs_unknown():
    raw = [[0,"field","argument"], [1,"property","factory"]]
    vote, ok, blocked = grammar.parse(TASK, envelope(dict(routes=raw)), MENU,
                                      ["reject:missing_required", "unknown:descriptor"])
    assert vote["members"] == MENU[1:] and ok == raw[1:] and blocked == raw[:1]
    assert grammar.parse(TASK, envelope(dict(routes=raw)), MENU, ["reject:missing_required"]*2)[0]["reason"] == "refuted"


def test_normalized_history_has_no_free_text():
    prior = dict(reason="never forward this", members=MENU, via=["field"])
    job = grammar.dialogue(bank.SMOKE, "example", prior, dict(problem={"syntax":[]}))
    assert cost.price(job) > bank.p.cost(0, 0, 32768)
    assert "never forward" not in json.dumps(job)
    job["messages"][2]["content"] = json.dumps(dict(secret=123))
    with pytest.raises(ValueError):
        cost.price(job)
    job["messages"].pop()
    with pytest.raises(ValueError):
        cost.price(job)


def test_ledger_peak_and_offpeak():
    when = int(datetime(2027, 1, 1, 7, tzinfo=UTC).timestamp())
    args = {"q":dict(uid=40, hold=5000)}
    charge = bank.p.cost(4,3,1)
    row = dict(attempt="1", uid="40", request="q", status="ok", latency="2", held="5000",
               input="7", hit="4", output="1", reasoning="0", chars="1", model=bank.p.MODEL, content_hash="a"*64,
               peak=str(charge), estimate=str(charge), created=str(when), finish="stop")
    assert meter.crosscheck([row], args)["estimated"] == charge
    other = dict(row, created=str(when+86400), estimate=str(charge//2))
    assert meter.crosscheck([other], args)["estimated"] == charge//2
    for fault in (dict(estimate="0"), dict(peak="2"), dict(finish="length"), dict(status="bad status"),
                  dict(hit="10"), dict(input="9"), dict(attempt="2")):
        with pytest.raises(AssertionError):
            meter.crosscheck([dict(row, **fault)], args)
    with pytest.raises(AssertionError):
        meter.crosscheck([row, row], args)


def test_ledger_review():
    meter.reviewed([[0,"initial budget"]], bank.p.REVIEW-1)
    with pytest.raises(AssertionError):
        meter.reviewed([[0,"initial budget"]], bank.p.REVIEW)
    meter.reviewed([[0,"initial budget"],[1,"review"]], bank.p.REVIEW)


def test_recovery_changes_only_transport_limits():
    from scripts.s3.feedback_plan import retest
    old = dict(bank.SMOKE, label="c_live."+"e"*36)
    long = retest(old, "long")
    compact = retest(old, "compact")
    assert old["messages"] == long["messages"] == compact["messages"]
    assert long["thinking"] and long["max_tokens"] == 32768
    assert not compact["thinking"] and compact["max_tokens"] == 512
    assert cost.price(long) - cost.price(compact) == bank.p.cost(0, 0, 32768-512)
    for change in (dict(max_tokens=True), dict(max_tokens=512), dict(thinking=False), dict(label="c_review."+"e"*36)):
        with pytest.raises(ValueError):
            cost.price(dict(long, **change))


def test_budget_withheld_retries_do_not_run_on_replay(tmp_path, monkeypatch):
    from scripts.s3.feedback_plan import retest
    calls = []

    class Stub:
        def _call_urllib(self, **kw):
            calls.append((self.timeout, kw["extra_body"], kw["max_output_tokens"]))
            return dict(model=bank.p.MODEL, created=1798788000, id="demo",
                        usage=dict(prompt_tokens=21, completion_tokens=5,
                                   completion_tokens_details=dict(reasoning_tokens=0)),
                        choices=[dict(message=dict(content="{}"), finish_reason="stop")])

    monkeypatch.setattr(bank, "HOME", tmp_path)
    monkeypatch.setattr(bank, "DB", tmp_path/"attempts.db")
    monkeypatch.setattr(bank.p, "transport", Stub)
    bank.prepare()
    old = dict(bank.SMOKE, label="c_live."+"e"*36)
    requests = [retest(old, kind) for kind in ("long", "compact")]
    monkeypatch.setattr(cost, "jobs", lambda: requests)
    cost.panel(0,2,2)
    cost.panel(0,2,2)
    assert len(calls) == 2
    assert all(r[0] == 420 for r in calls)
    assert {q[2]:q[1]["thinking"]["type"] for q in calls} == {32768:"enabled",512:"disabled"}
    assert bank.price(bank.SMOKE) > 0


def test_truncated_replies_are_never_votes():
    raw = envelope(dict(routes=[[0,"property","argument"]]),finish_reason="length")
    vote, ok, rejected = grammar.parse(TASK, raw, MENU, ["compatible"]*2)
    assert not vote["members"] and not ok and not rejected


def test_unobserved_transport_keeps_full_reservation():
    row = dict(attempt="1", uid="40", request="q", status="TimeoutError", latency="2", held="5000",
               input="0", hit="0", output="0", reasoning="0", chars="0", model="", content_hash="",
               peak="5000", estimate="0", created="", finish="")
    r = meter.crosscheck([row], {"q":dict(uid=40, hold=5000)})
    assert r["peak"] == 5000 and r["estimated"] == 0
