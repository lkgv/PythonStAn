"""Strict replay of accepted, incorrect, abstaining and malformed repair inputs."""

from __future__ import annotations

import pytest
from scripts.v31.cost_audit import parse
from scripts.v31.repeated_inputs import COUNT, groups, inference, summarize, tables
from scripts.v31.replay_micro import read
from scripts.v31.sentinel_model import classify, evaluate, origins, results

from pythonstan.tcb_core.gates.tuple_results_v31 import definitions


def envelope():
    return tuple(read("sentinel_" + k) for k in ("schedule", "proofs", "rules", "model"))


def test_three_distinct_requests_and_four_abstentions():
    out = list(results(*envelope(), parse()))
    assert len(out) == 4 and len({r["message_digest"] for r in out}) == 3
    assert sum(r["direct"] for r in out) == sum(r["exhaustive"] for r in out) == 2
    assert all(not r["admitted"] and r["outcome"] == "abstained" for r in out)


@pytest.mark.parametrize(
    ("status", "content", "state"),
    [
        ("truncated", "", "unavailable"),
        ("ok", "invalid", "invalid"),
        ("ok", '{"formal":null,"width":null,"width":null}', "invalid"),
        ("ok", '{"formal":null,"width":null}', "abstained"),
        ("ok", '{"formal":"x","width":2}', "proposal"),
        ("ok", '{"formal":"x","width":2.0}', "invalid"),
        ("ok", '{"formal":"y","width":2}', "invalid"),
    ],
)
def test_states(status, content, state):
    assert classify(status, content, ("x",))[0] == state


def test_synthetic_claim_needs_independent_source():
    src = "def read(x):\n    if missing: return x\n    return (a,b)\n"
    body = next(definitions("m", src))[0]
    cell = dict(parameters=["x"], when=[])
    raw = dict(status="ok", content='{"formal":"x","width":2}')
    assert evaluate(raw, cell, body, src)["evidence"]
    assert evaluate(raw, cell, body, src + "\n")["evidence"] is None
    raw["content"] = '{"formal":"x","width":1}'
    assert evaluate(raw, cell, body, src)["evidence"] is None


def test_what_the_checked_alternative_would_support():
    plan, panel, _rules, _ = envelope()
    answers = []
    for entry in plan["requests"].values():
        c = entry["cell"]
        record = panel["records"][c["subject"]]
        assert origins(record, c, ["default", 1]) == (None, 0)
        proof, n = origins(record, c, ["default", 2])
        if proof:
            answers.append(n)
    assert sorted(answers) == [2, 2]


@pytest.mark.parametrize("edit", ["digest", "missing", "claim", "evidence", "status"])
def test_forged_abstention_cannot_gain_credit(edit):
    plan, panel, control, model = envelope()
    req = next(iter(model["results"]))
    x = model["results"][req]
    if edit == "missing":
        model["results"].pop(req)
    elif edit == "claim":
        x["choice"] = ["default", 2]
    elif edit == "digest":
        x["message_digest"] = "a0"
    elif edit == "status":
        x["status"] = "invalid_json"
    else:
        x["evidence"] = "b" * 64
    with pytest.raises(AssertionError):
        list(results(plan, panel, control, model, parse()))


def test_transport_excludes_experiment_label_but_keeps_settings():
    job = dict(label="a", messages=[dict(role="user", content="x")], max_tokens=25)
    assert inference(job) == inference(dict(job, label="b", thinking=True))
    assert inference(job) != inference(dict(job, max_tokens=26))
    assert inference(job) != inference(dict(job, thinking=False))
    assert inference(job) != inference(dict(job, messages=[]))


def test_repetition_counts():
    ledger = parse()[:COUNT]
    records = read("repeated_inputs")
    examples, totals = tables(records, ledger)
    assert len(examples) == 26
    assert sum(r["later"] for r in examples) == 44
    assert totals[-1]["distinct_inputs"] == 1456
    assert totals[-1]["target_groups"] == 20 and totals[-1]["varying_targets"] == 0
    assert totals[-1]["varying_status"] == 3


@pytest.mark.parametrize("edit", ["short", "invalid", "ledger"])
def test_invalid_repetition_records(edit):
    data = read("repeated_inputs")
    if edit == "short":
        del data["rows"][0]
    elif edit == "invalid":
        data["rows"][0][0] = "00"
    else:
        data["ledger"] = "x"
    with pytest.raises((AssertionError, ValueError)):
        groups(data, parse()[:COUNT])


def test_duplicate_payload_does_not_mean_same_interpreted_output():
    rows = [
        dict(
            experiment="e.x",
            attempt="1",
            request_sha256="a",
            estimated_usd="0.3",
            cache_hit_tokens="2",
            input_tokens="5",
            status="ok",
        ),
        dict(
            experiment="e.y",
            attempt="2",
            request_sha256="b",
            estimated_usd="0.1",
            cache_hit_tokens="3",
            input_tokens="6",
            status="ok",
        ),
    ]
    group = list(zip(rows, ["x", "x"], strict=True))
    summary = summarize("h", group, dict(a="f", b="g"))
    assert summary["different_targets"] == 1 and summary["distinct_outputs"] == 1
    assert summary["later_estimated_usd"] == "0.100000000"
