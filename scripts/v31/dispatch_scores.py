"""Score cached selective routing only after source-only policy and admission."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from decimal import Decimal

from scripts.v31.cost_audit import parse
from scripts.v31.line_contrasts import cohorts
from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, fingerprint, pooled, ratio
from scripts.v31.provider import D, cost, money
from scripts.v31.replay_receiver import DECISIONS
from scripts.v31.selective_dispatch import POLICIES, action


def scheduled():
    tickets = json.loads((PUB / "selector_receipts.json").read_text())
    rows = defaultdict(dict)
    filtered = [r for r in tickets if r["scheduled"]]
    for raw, line in zip(filtered, cohorts(), strict=True):
        assert raw["uid"] == line["uid"]
        assert raw["static"] == line["decisions"]["static"]
        assert raw["model"] == line["decisions"]["model"]
        assert raw["key"] not in rows[raw["uid"]]
        rows[raw["uid"]][raw["key"]] = (raw, line)
    assert sum(map(len, rows.values())) == 366
    return rows


def choose(row, policy):
    mode = action(policy, row["protected"], len(row["allowed"]))
    if mode == "ask":
        return row["model"], row["decisions"]["model"]["request"]
    return (row["static"] if mode == "choose" else None), None


def token_use(row):
    if row is None:
        return Counter(
            requests=0,
            input_tokens=0,
            output_tokens=0,
            cached_tokens=0,
            total_tokens=0,
            estimated_nano=0,
            peak_nano=0,
            cold_nano=0,
        )
    assert row["status"] == "ok" and row["experiment"].startswith("lens.")
    prefix = int(row["cache_hit_tokens"])
    inputs = int(row["input_tokens"])
    outputs = int(row["completion_tokens"])
    upper = cost(prefix, inputs - prefix, outputs)
    return Counter(
        requests=1,
        input_tokens=inputs,
        output_tokens=outputs,
        cached_tokens=prefix,
        total_tokens=inputs + outputs,
        estimated_nano=int(Decimal(row["estimated_usd"]) * D),
        peak_nano=upper,
        cold_nano=cost(0, inputs, outputs),
    )


def counts(row, line, proposal):
    name = None if row["protected"] else proposal
    ordinary = None if row["protected"] else row["model"]
    resolved = name in line["truth"]
    supported = name in line["supported"]
    return Counter(
        scheduled=1,
        shield=int(row["protected"]),
        single_open=int(not row["protected"] and len(row["allowed"]) == 1),
        selected=int(name is not None),
        matches=int(resolved),
        lines=int(supported),
        other=int(name is not None and not resolved),
        without_line=int(name is not None and not supported),
        changed=int(name != ordinary),
        new_lines=int(supported and ordinary not in line["supported"]),
        lost_lines=int(not supported and ordinary in line["supported"]),
        suppressed_matches=int(bool(row["protected"] and row["model_hit"])),
        suppressed_lines=int(row["protected"] and row["model"] in line["supported"]),
    )


def source_alignment(uid, project, rows):
    ordered = []
    for proposal in project["offers"]:
        raw, line = rows[proposal["key"]]
        assert all(raw[k] == v for k, v in proposal.items()) and raw["uid"] == uid
        ordered.append((raw, line))
    assert len(ordered) == len(rows)
    return ordered


def arm(policy, tickets, prices, proof):
    total = Counter()
    messages = []
    replies = []
    for row, line in tickets:
        proposal, rid = choose(row, policy)
        total.update(counts(row, line, proposal))
        total.update(token_use(prices[rid] if rid else None))
        if rid:
            messages.append(rid)
        if proposal:
            replies.append((row["key"], proposal, row["protected"]))
    active = [(k, v) for k, v, barrier in replies if not barrier]
    assert sorted(messages) == proof["messages"] and len(set(messages)) == total["requests"]
    assert fingerprint(replies) == proof["responses"] and proof["converted"] == len(replies)
    assert fingerprint(active) == proof["active"] and len(active) == total["selected"]
    assert proof["shielded"] == len(replies) - len(active)
    total["unique_lookups"] = proof["bindings"]["coarse"]["offers"]
    total["bound_requests"] = proof["bindings"]["coarse"]["requests"]
    return total


def rates(x):
    return dict(
        estimated_usd=money(x["estimated_nano"]),
        peak_usd=money(x["peak_nano"]),
        cold_usd=money(x["cold_nano"]),
        line_share=ratio(x["lines"], x["selected"], 100),
        cache_pct=ratio(x["cached_tokens"], x["input_tokens"], 100),
    )


def summary(data):
    prices = {r["request_sha256"]: r for r in parse()}
    projects = json.loads(DECISIONS.read_text())
    by_uid = scheduled()
    stats = []
    for uid in DEV:
        tickets = source_alignment(uid, projects[str(uid)], by_uid[uid])
        for policy in POLICIES:
            measures = arm(policy, tickets, prices, data[str(uid)][policy])
            stats.append(dict(project=NAMES[uid], policy=policy, **measures))
    return pooled(stats, ("policy",), rates)
