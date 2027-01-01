"""Decode a complete frontier batch into immutable local nominations without scoring."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from scripts.s3 import agile_frontier as f, agile_routing as controls, agile_votes, live_ledger
from scripts.v31.fp_prepare import use
from scripts.v31.s3_tables import emit, read

m = f.meter
p = f.p
SPEC = m.PUB / f"scale3_agile_{f.NAME}.json"


def verify_input(info, row, job):
    assert info["uid"] == row["uid"] and info["group"] == row["group"]
    assert job["messages"][0] == dict(role="system", content=f.SYSTEM)
    data = json.loads(job["messages"][1]["content"])
    order = f.ordered(row, "hash")
    assert info["size"] == len(order)
    assert info["budget"] == data["budget"] == min(len(order), 2)
    assert info["commitment"] == f.stable(order)
    assert data["host"] == row["scope"] and data["operation"] == row["kind"] == info["shape"]
    assert [
        (a["id"], a["receiver_class"], a["dispatch"], a["operation"]) for a in data["candidates"]
    ] == [(f"C{i + 1}", c["cls"], c["target"], c["operation"]) for i, c in enumerate(order)]
    assert f.package(row, job["messages"][1]["content"]) == (job, info)
    return len(order)


def fetch():
    lock = p.sha(SPEC.read_bytes())
    plan = read(SPEC)
    jobs = m.load_series(f.NAME, lock)
    assert plan["producers"] == f.producers()
    assert plan["controls"] == p.sha(Path(controls.__file__).read_bytes())
    assert plan["system"] == p.sha(f.SYSTEM.encode())
    rows = read(m.HOME / (f.NAME + ".menus.json"))
    assert f.stable(rows) == plan["menus"]
    bank = {r["group"]: r for r in rows}
    payments = agile_votes.read_payments(lock)
    assert len(rows) == len(bank) == len(jobs) == len(payments)
    assert all(r["status"] != "pending" for r in payments.values())
    costs = []
    votes = {}
    for job, info in zip(jobs, plan["requests"], strict=True):
        key = info["request"]
        entry = payments[key]
        group = info["group"]
        n = verify_input(info, bank[group], job)
        e = live_ledger.audit_envelope(entry, key)
        assert entry["reserved"] == info["hold"] and entry["label"] == job["label"]
        if e:
            assert (
                entry["peak"]
                == p.cost(entry["hit"], entry["input"] - entry["hit"], entry["output"])
                <= info["hold"]
            )
            assert 0 <= entry["estimated"] <= entry["peak"]
        cost = live_ledger.line(entry, info, e)
        answer = (
            f.parse(e["content"], n)
            if e and e["status"] == "ok" and e["finish_reason"] == "stop"
            else None
        )
        assert group not in votes
        votes[group] = answer
        costs.append(
            dict(
                **cost,
                group=group,
                valid=int(answer is not None),
                choices=n,
                picked=len(answer or []),
                shape=info["shape"],
            )
        )
    assert len(votes) == len(bank)
    return lock, plan, bank, votes, sorted(costs, key=lambda r: int(r["attempt"]))


def export(root):
    lock, _, rows, votes, costs = fetch()
    assignment = controls.schedule(rows, votes)
    emit("agile_frontier_cost", costs, True)
    for arm in controls.ARMS:
        all_dirs = controls.directions(rows, assignment, arm)
        for uid in m.bank.UIDS:
            use(
                root / f"{arm}.{uid}.json",
                dict(plan=lock, uid=uid, arm=arm, directions=all_dirs.get(uid, [])),
            )
    print(
        len(costs),
        Counter(r["status"] for r in costs),
        Counter(r["finish"] for r in costs),
        sum(r["valid"] for r in costs),
        sum(r["picked"] for r in costs),
        p.money(sum(int(r["peak"]) for r in costs)),
    )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 3 or sys.argv[1] != "--directions":
        raise SystemExit("Use --directions PRIVATE_FOLDER")
    export(Path(sys.argv[2]))
