"""Decode receiver requests into a local bounded pointer set. Never reads trace data."""

from __future__ import annotations

import json
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from scripts.s3 import agile_family as phase

m = phase.meter
p = phase.p
ORDERS = ("primary", "native", "source", "original", "hash", "mirror", "agree", "all", "singleton")


def decisions(name):
    path = m.PUB / f"scale3_agile_{name}.json"
    stamp = p.sha(path.read_bytes())
    jobs = m.load_series(name, stamp)
    plan = m.read(path)
    assert plan["producer"] == p.sha(Path(phase.__file__).read_bytes())
    assert plan["system"] == p.sha(phase.SYSTEM.encode())
    menus = m.read(m.HOME / (name + ".menus.json"))
    assert phase.stable(menus) == plan["menus"]
    rows = {r["group"]: r for r in menus}
    with closing(sqlite3.connect(m.DB.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        replies = {
            h: (status, text)
            for h, status, text in db.execute(
                "SELECT req,status,envelope FROM attempts WHERE plan=?", (stamp,)
            )
        }
    assert len(replies) == len(jobs)
    picked = defaultdict(dict)
    for info, job in zip(plan["requests"], jobs, strict=True):
        key = info["request"]
        state, text = replies[key]
        assert state != "pending"
        group = info["group"]
        row = rows[group]
        order = phase.ranked(row, "hash")
        if info["reverse"]:
            order.reverse()
        assert info["commitment"] == phase.stable([phase.proposal(x) for x in order])
        payload = json.loads(job["messages"][1]["content"])
        assert [(x["receiver"], x["method"]) for x in payload["candidates"]] == [
            phase.proposal(x) for x in order
        ]
        by = {k["id"]: v["cls"] for k, v in zip(payload["candidates"], order, strict=True)}
        choice = []
        if state == "ok":
            env = json.loads(text)
            assert env["request_sha256"] == key and env["from_real_api"] and env["status"] == state
            if env["finish_reason"] == "stop":
                choice = [by[z] for z in phase.parse(env["content"], len(by)) or ()]
        label = "mirror" if info["reverse"] else "primary"
        assert label not in picked[group]
        picked[group][label] = choice
    outputs = defaultdict(dict)
    for group, row in rows.items():
        v = picked[group]
        assert set(v) == {"primary", "mirror"}
        width = len(v["primary"])
        v["agree"] = [c for c in v["primary"] if c in v["mirror"]]
        for k in ("native", "source", "original", "hash"):
            v[k] = [x["cls"] for x in phase.ranked(row, k)[:width]]
        v["all"] = [x["cls"] for x in phase.ranked(row, "native")]
        v["singleton"] = []
        outputs[row["uid"]][row["scope"], tuple(row["span"])] = v
    return stamp, outputs


def schedule(raw, prior, choices):
    packets = {k: [] for k in ORDERS}
    counts = Counter()
    covered = set()
    for r in raw:
        key = r["scope"], tuple(r["span"])
        available = {
            b["cls"]
            for b in r["choices"]
            if (phase.canonical(key[0]), phase.canonical(b["target"])) not in prior
        }
        if not available:
            counts["present"] += 1
            continue
        if len(available) == 1:
            counts["single"] += 1
            targets = {k: list(available) for k in ORDERS}
        else:
            if key not in choices:
                counts["screened"] += 1
                continue
            assert key not in covered
            covered.add(key)
            targets = choices[key]
            assert set(targets) == set(ORDERS) and set(targets["all"]) == available
            assert all(
                len(targets[k]) == len(targets["primary"])
                for k in ("native", "source", "original", "hash")
            )
            counts["multiple"] += 1
        for k, v in targets.items():
            if not v:
                continue
            assert len(v) == len(set(v)) and set(v) <= available
            packets[k].append([key[0], list(key[1]), v])
    assert covered == set(choices)
    for orders in packets.values():
        assert len({(a, tuple(b)) for a, b, _ in orders}) == len(orders)
    return packets, dict(counts)


def prepare(stage, menus, out):
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    for wave, panel in phase.PANEL.items():
        stamp, per_uid = decisions(wave)
        plan = m.read(m.PUB / f"scale3_agile_{wave}.json")
        for uid in panel:
            raw, prior, meta = phase.audit(stage, menus, uid)
            (ref,) = [r for r in plan["sources"] if r["uid"] == uid]
            assert all(ref[k] == value for k, value in meta.items())
            requests, counts = schedule(raw, prior, per_uid[uid])
            record = dict(uid=uid, choices=requests, access=counts, manifest=stamp)
            phase.base.immutable(out / f"family_{uid}.json", (p.canonical(record) + "\n").encode())
            print(
                uid,
                counts,
                "primary",
                sum(len(v) for _, _, v in requests["primary"]),
                "all",
                sum(len(v) for _, _, v in requests["all"]),
                phase.stable(record),
                flush=True,
            )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 4:
        raise SystemExit("Use STAGING MENUS PRIVATE_OUTPUT")
    prepare(*map(Path, sys.argv[1:]))
