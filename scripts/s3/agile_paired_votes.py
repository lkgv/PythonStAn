"""Reconcile reversed questions against the private journal and seal unscored votes.

Read-only access to the payment journal. Paths for the public and private evidence
are fixed here. No calls, solver, runtime outcomes or traces.
"""

from __future__ import annotations

import csv
import re
import sys
from collections import Counter

from scripts.s3 import agile_paired as d, agile_votes, live_ledger
from scripts.v31.s3_tables import emit, read

p = d.p
m = d.m
card = d.card


def plan(name):
    if not re.fullmatch(r"duo[0-9]{2}", name):
        raise ValueError("Expected paired transport partition")
    root = read(d.FILE)
    seal = root["blocks"][name]
    path = m.PUB / f"scale3_agile_{name}.json"
    doc = read(path)
    assert d.sha(path) == seal["plan"] and doc["series"] == name
    assert all(root[k] == doc[k] == v for k, v in d.common().items())
    assert 0 < len(doc["requests"]) == seal["count"] <= 2 * d.CHUNK
    return seal["plan"], doc["requests"]


def cost(name):
    assert re.fullmatch(r"duo[0-9]{2}", name)
    return m.PUB / f"scale3_agile_{name}_cost.csv"


def decode(row, body):
    if not body or body["status"] != "ok" or body["finish_reason"] != "stop":
        return None
    return card.parse(body["content"], row["size"])


def one(head, job, t):
    req = head["request"]
    assert t["status"] != "pending"
    assert t["reserved"] == head["hold"] and job["label"] == t["label"]
    assert t["req"] == req == m.bank.signature(job)
    assert head["question"] == d.hash_of(job["messages"])
    e = live_ledger.audit_envelope(t, req)
    if e:
        assert t["peak"] == p.cost(t["hit"], t["input"] - t["hit"], t["output"]) <= head["hold"]
    vote = decode(head, e)
    line = live_ledger.line(t, head, e)
    return dict(**line, valid=str(int(vote is not None))), vote


def verify(name, headers, ballots):
    with cost(name).open(newline="") as stream:
        records = list(csv.DictReader(stream))
    charged = {r["request"]: r for r in records}
    assert len(charged) == len(records) == len(headers) == len(ballots)
    assert [int(r["attempt"]) for r in records] == sorted({int(r["attempt"]) for r in records})
    for head in headers:
        a = charged[head["request"]]
        raw = ballots[head["question"]]
        valid = raw is not None
        assert int(a["held"]) == head["hold"] and head["uid"] == int(a["uid"])
        assert int(a["valid"]) == int(valid) and a["status"] != "pending"
        if valid:
            assert a["status"] == "ok" and a["finish"] == "stop"
            assert type(raw) is list and len(raw) == 3
            x, y, basis = raw
            assert type(x) is int and (y is None or type(y) is int)
            # Check that every accepted public vote is in the locked answer domain.
            reconstructed = dict(
                first=f"C{x + 1}", second="-" if y is None else f"C{y + 1}", basis=basis
            )
            assert card.parse(p.canonical(reconstructed), head["size"]) == raw
        if a["model"]:
            assert a["model"].lower() in (p.MODEL, "deepseek-v4.1-flash-1214")
            assert int(a["peak"]) == p.cost(
                int(a["hit"]), int(a["input"]) - int(a["hit"]), int(a["output"])
            )
        else:
            assert a["status"] != "ok" and a["held"] == a["peak"]
        assert 0 <= int(a["estimate"]) <= int(a["peak"]) <= int(a["held"])
    return records


def settle(name, write):
    stamp, heads = plan(name)
    jobs = m.load_series(name, stamp)
    data = agile_votes.read_payments(stamp)
    assert len(jobs) == len(data) == len(heads)
    paid = []
    ballots = {}
    for j, h in zip(jobs, heads, strict=True):
        line, vote = one(h, j, data[h["request"]])
        paid.append(line)
        assert h["question"] not in ballots
        ballots[h["question"]] = vote
    paid.sort(key=lambda a: int(a["attempt"]))
    emit(f"agile_{name}_cost", paid, write and not cost(name).exists())
    output = d.LOCAL / (name + ".json")
    bundle = dict(seal=stamp, invoices=d.sha(cost(name)), ballots=ballots)
    if write:
        d.serial(output, bundle)
    assert read(output) == bundle
    assert verify(name, heads, ballots) == paid
    print(
        name,
        len(paid),
        dict(Counter((t["status"], t["finish"], t["valid"]) for t in paid)),
        p.money(sum(int(t["peak"]) for t in paid)),
        flush=True,
    )
    return bundle


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) < 3 or sys.argv[1] not in ("--settle", "--check"):
        raise SystemExit("Use --settle or --check, followed by transport partitions")
    for name in sys.argv[2:]:
        settle(name, sys.argv[1] == "--settle")
