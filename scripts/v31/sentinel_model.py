"""Check the one-round disjunctive repairs against both source and static controls."""

from __future__ import annotations

import json
from dataclasses import asdict
from hashlib import sha256

from scripts.v31.native_report import fingerprint
from scripts.v31.provider import MODEL, canonical
from scripts.v31.runtime_checks import seal
from scripts.v31.sentinel_control import accepted, scores
from scripts.v31.sentinel_jobs import ATTEMPTS, check, schedule
from scripts.v31.tuple_inventory import identifier, inputs

from pythonstan.tcb_core.gates.fallback_v31 import Proposal, verify
from pythonstan.untrusted_llm.fallback_proposals_v31 import decode
from pythonstan.untrusted_llm.tuple_proposals_v31 import _unique


def classify(status, text, names):
    if status != "ok":
        return "unavailable", None
    vote = decode(text, names)
    if vote is not None:
        return "proposal", list(vote)
    try:
        parsed = json.loads(text, object_pairs_hook=_unique)
    except (TypeError, RecursionError, ValueError):
        return "invalid", None
    if parsed == {"formal": None, "width": None} and len(text) <= 2048:
        return "abstained", None
    return "invalid", None


def evaluate(raw, cell, body, source):
    status = raw["status"]
    outcome, choice = classify(status, raw["content"], tuple(cell["parameters"]))
    evidence = None
    if choice is not None:
        p = Proposal(body, tuple(map(tuple, cell["when"])), *choice)
        proof = verify(source, p)
        if proof is not None:
            evidence = fingerprint(asdict(proof))
    return dict(outcome=outcome, choice=choice, status=status, evidence=evidence)


def gather(plan, root):
    repeat, jobs = schedule(root / "masked")
    assert repeat == plan
    private = root / "private"
    assert jobs == seal(private / "sentinel.json")
    responses = seal(private / "sentinel.responses.json")
    original = {
        identifier(17, b): (b, src) for b, _, prod, src in inputs(root / "masked", 17) if prod
    }
    results = {}
    for job, r in zip(jobs, responses, strict=True):
        req = sha256((MODEL + canonical(job)).encode()).hexdigest()
        assert r["request_sha256"] == req and r["from_real_api"] == 1 and req not in results
        cell = plan["requests"][req]["cell"]
        results[req] = dict(
            message_digest=fingerprint(job["messages"]),
            **evaluate(r, cell, *original[cell["subject"]]),
        )
    return dict(schedule=fingerprint(plan), results=results)


def origins(record, cell, choice):
    if not accepted(record, choice, cell["when"]):
        return None, 0
    [refusal] = [z for z in record["refusals"] if z["when"] == cell["when"]]
    index = record["choices"].index(choice)
    [p] = [q for q in refusal["passed"] if q["choice"] == index]
    count = sum(item["origin"] is not None for u in p["uses"] for item in u["positions"])
    return p["proof"], count


def validate(cell, outcome, account):
    assert account["experiment"] == cell["label"] and account["status"] == outcome["status"]
    status = outcome["outcome"]
    assert status in {"invalid", "abstained", "unavailable", "proposal"}
    assert (status == "unavailable") == (account["status"] != "ok")
    x = outcome["choice"]
    assert (x is not None) == (status == "proposal")
    if x is not None:
        assert type(x) is list and len(x) == 2
        payload = canonical(dict(formal=x[0], width=x[1]))
        assert classify("ok", payload, tuple(cell["parameters"])) == (status, x)


def results(plan, inventory, rules, answers, ledger):
    check(plan)
    assert answers["schedule"] == fingerprint(plan)
    assert set(answers["results"]) == set(plan["requests"])
    accounts = ledger[ATTEMPTS : ATTEMPTS + len(plan["requests"])]
    by_request = {r["request_sha256"]: r for r in accounts}
    assert set(by_request) == set(plan["requests"])
    for baseline in scores(plan, rules, inventory):
        req = baseline["request"]
        cell = plan["requests"][req]["cell"]
        info = answers["results"][req]
        account = by_request[req]
        validate(cell, info, account)
        proposal = info["choice"]
        proof, n = origins(inventory["records"][cell["subject"]], cell, proposal)
        assert proof == info["evidence"]
        assert len(bytes.fromhex(info["message_digest"])) == 32
        yield dict(
            **baseline,
            message_digest=info["message_digest"],
            previous=cell["guess"],
            outcome=info["outcome"],
            formal=proposal[0] if proposal else None,
            width=proposal[1] if proposal else None,
            admitted=int(proof is not None),
            conditional_origins=n,
            extra_direct=int(proof is not None and not baseline["direct"]),
            input_tokens=int(account["input_tokens"]),
            cache_hit=int(account["cache_hit_tokens"]),
            output_tokens=int(account["completion_tokens"]),
            estimated_usd=account["estimated_usd"],
        )
