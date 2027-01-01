"""Verify the disjoint continuation and reconcile individual transport batches."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from scripts.s3 import agile_extension as x, agile_frontier_votes as v

m = x.m
p = x.p
f = x.f


def manifest():
    doc = m.read(x.DEST)
    assert doc["salt"] == x.SALT and doc["frontier"] == x.DIGEST == p.sha(x.PREVIOUS.read_bytes())
    assert doc["protocol_file"] == x.DOC and doc["protocol"] == p.sha((m.PUB / x.DOC).read_bytes())
    assert (
        doc["producer"] == p.sha(Path(x.__file__).read_bytes())
        and doc["producers"] == f.producers()
    )
    assert doc["controls"] == p.sha(Path(x.policy.__file__).read_bytes())
    assert doc["system"] == p.sha(f.SYSTEM.encode()) and doc["width"] == x.SLICE
    assert doc["kit"] == p.DIGEST and doc["limit"] == m.MAX_OUT and doc["model"] == p.MODEL
    assert doc["previous"] == m.C_BILL and doc["ceiling"] == m.bank.LIMIT
    assert doc["transport"] == p.sha(Path(m.__file__).read_bytes())
    first = m.read(x.PREVIOUS)
    assert doc["screened"] == sum(z["retained"] for z in first["sources"])
    assert len(first["requests"]) <= doc["excluded"]
    assert doc["sites"] + sum(doc["skipped"].values()) == doc["remaining"]
    assert doc["excluded"] + doc["remaining"] <= doc["screened"]
    assert list(doc["shards"]) == [x.name(i) for i in range(len(doc["shards"]))]
    groups = {j["group"] for j in first["requests"]}
    common = {
        k: doc[k]
        for k in (
            "frontier",
            "previous",
            "salt",
            "width",
            "doc",
            "excluded",
            "producer",
            "producers",
            "controls",
            "system",
            "limit",
            "ceiling",
            "model",
            "kit",
            "transport",
            "remaining",
            "skipped",
            "screened",
            "protocol",
            "protocol_file",
        )
    }
    all_rows = []
    for i, (name, detail) in enumerate(doc["shards"].items()):
        file = m.PUB / f"scale3_agile_{name}.json"
        assert detail["plan"] == p.sha(file.read_bytes())
        part = m.read(file)
        assert all(part[k] == v0 for k, v0 in common.items())
        assert part["series"] == name
        rows = part["requests"]
        assert len(rows) == detail["count"] == min(x.SLICE, doc["sites"] - i * x.SLICE)
        assert sum(r["size"] for r in rows) == detail["candidates"]
        for r in rows:
            assert r["group"] not in groups and r["uid"] in m.bank.UIDS
            assert r["shape"] in f.QUOTA and r["budget"] == min(2, r["size"])
            assert r["size"] > 0 and 0 < r["hold"] <= p.cost(0, m.MAX_PAYLOAD + 4096, m.MAX_OUT)
            groups.add(r["group"])
        all_rows.extend(rows)
    assert doc["sites"] == len(all_rows) == len({r["request"] for r in all_rows})
    assert doc["requests"] == f.stable(all_rows)
    assert doc["kinds"] == dict(Counter(r["shape"] for r in all_rows))
    assert doc["projects"] == dict(Counter(str(r["uid"]) for r in all_rows))
    assert doc["candidates"] == sum(r["size"] for r in all_rows)
    return doc, all_rows


def locked(doc, name):
    stamp = doc["shards"][name]["plan"]
    plan = m.read(m.PUB / f"scale3_agile_{name}.json")
    jobs = m.load_series(name, stamp)
    rows = m.read(m.HOME / (name + ".menus.json"))
    assert f.stable(rows) == plan["menus"] and len(rows) == len(jobs)
    for r, j, k in zip(rows, jobs, plan["requests"], strict=True):
        text = j["messages"][1]["content"]
        assert x.job_for(r, text, name) == (j, k)
        original, info = f.package(r, text)
        assert v.verify_input(info, r, original) == len(r["choices"])
    return stamp, plan, rows, jobs


def batch(doc, name):
    stamp, plan, rows, jobs = locked(doc, name)
    payments = v.agile_votes.read_payments(stamp)
    assert len(payments) == len(rows) and all(t["status"] != "pending" for t in payments.values())
    costs = []
    ballots = {}
    for r, j, info in zip(rows, jobs, plan["requests"], strict=True):
        key = info["request"]
        entry = payments[key]
        assert entry["reserved"] == info["hold"] and entry["label"] == j["label"]
        e = v.live_ledger.audit_envelope(entry, key)
        if e:
            assert (
                entry["peak"]
                == p.cost(entry["hit"], entry["input"] - entry["hit"], entry["output"])
                <= info["hold"]
            )
            assert 0 <= entry["estimated"] <= entry["peak"]
        parsed = (
            f.parse(e["content"], len(r["choices"]))
            if e and e["status"] == "ok" and e["finish_reason"] == "stop"
            else None
        )
        group = r["group"]
        costs.append(
            dict(
                **v.live_ledger.line(entry, info, e),
                group=group,
                valid=int(parsed is not None),
                choices=len(r["choices"]),
                picked=len(parsed or []),
                shape=r["kind"],
            )
        )
        ballots[group] = parsed
    return rows, ballots, sorted(costs, key=lambda s: int(s["attempt"]))


def reconcile(name, save):
    doc, _ = manifest()
    rows, _, cost = batch(doc, name)
    assert len(rows) == len(cost)
    v.emit("agile_" + name + "_cost", cost, save)
    print(
        name,
        len(cost),
        Counter(t["status"] for t in cost),
        Counter(t["finish"] for t in cost),
        "valid",
        sum(t["valid"] for t in cost),
        "peak",
        p.money(sum(int(t["peak"]) for t in cost)),
        flush=True,
    )


def audit_inputs():
    doc, _ = manifest()
    first = m.load_series(f.NAME, x.DIGEST)
    used = {x.message_key(j) for j in first}
    groups = set()

    def tag(r):
        return r["uid"], r["scope"], r["kind"], r["token"] or str(r["span"])

    initial = m.read(m.HOME / "frontier.menus.json")
    groups.update(tag(r) for r in initial)
    for name in sorted(doc["shards"]):
        _, _, rows, jobs = locked(doc, name)
        for r, j in zip(rows, jobs, strict=True):
            key = x.message_key(j)
            assert tag(r) not in groups and key not in used
            groups.add(tag(r))
            used.add(key)
        print(name, len(rows), flush=True)
    assert len(groups) == doc["sites"] + len(initial)
    print("verified", len(groups), len(used))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    if sys.argv[1:] == ["--audit"]:
        audit_inputs()
    elif len(sys.argv) == 3 and sys.argv[1] in ("--build", "--verify"):
        reconcile(sys.argv[2], sys.argv[1] == "--build")
    else:
        raise SystemExit("Use --audit or --build/--verify NAME")
