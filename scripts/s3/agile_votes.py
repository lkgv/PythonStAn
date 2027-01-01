"""Private-to-public audit for the two receiver menu presentations."""

from __future__ import annotations

import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path

from scripts.s3 import agile_budget as meter, agile_queries as q, live_ledger
from scripts.s3.agile_menu import stable
from scripts.v31.s3_tables import emit

p = meter.p
NAME = q.SERIES


def panel():
    checksum = (meter.HOME / (NAME + ".sha256")).read_text().strip()
    plan = meter.read(meter.PUB / f"scale3_agile_{NAME}.json")
    jobs = meter.load_series(NAME, checksum)
    data = meter.read(meter.HOME / (NAME + ".menus.json"))
    assert stable(data) == plan["menus"]
    assert plan["rules"] == p.sha(Path(q.__file__).with_name("agile_menu.py").read_bytes())
    assert plan["producer"] == p.sha(Path(q.__file__).read_bytes())
    rows = {r["group"]: r for r in data}
    assert len(rows) == 4 * q.PER and len(jobs) == 2 * len(rows)
    return checksum, plan["requests"], jobs, rows


def audit(row, info, job, evidence):
    env = live_ledger.audit_envelope(evidence, info["request"])
    assert evidence["reserved"] == info["hold"] and evidence["label"] == job["label"]
    if env:
        upper = p.cost(evidence["hit"], evidence["input"] - evidence["hit"], evidence["output"])
        assert 0 <= upper == evidence["peak"] <= evidence["reserved"]
        assert 0 <= evidence["estimated"] <= upper
    costing = live_ledger.line(evidence, info, env)
    payload = json.loads(job["messages"][1]["content"])
    names = {b["id"]: b["owner"] for b in payload["candidates"]}
    sources = {r["id"]: i for i, r in enumerate(payload["possible_origins"], 1)}
    ranked = [item["owner"] for item in q.candidates(row)]
    presented = [b["owner"] for b in q.sorted_choices(row, info["reverse"])]
    assert presented == list(names.values()) and stable(presented) == info["commitment"]
    assert len(sources) == info["routes"] and len(names) == info["owners"]
    answer = q.parse(env["content"], names, sources) if env and env["status"] == "ok" else None
    choice, route, strength = answer or (None, None, "invalid")
    return costing, dict(
        group=info["group"],
        uid=info["uid"],
        shape=info["shape"],
        reverse=int(info["reverse"]),
        request=info["request"],
        rank=ranked.index(choice) + 1 if choice else 0,
        route=route or 0,
        strength=strength,
        position=presented.index(choice) + 1 if choice else 0,
        owners=len(names),
        status=costing["status"],
    )


def read_payments(checksum):
    uri = meter.DB.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        items = list(db.execute("SELECT * FROM attempts WHERE plan=? ORDER BY id", (checksum,)))
    return {r["req"]: r for r in items}


def gather():
    checksum, requests, jobs, rows = panel()
    data = read_payments(checksum)
    assert set(data) == {r["request"] for r in requests} and len(data) == len(jobs)
    values = [
        audit(rows[info["group"]], info, job, data[info["request"]])
        for info, job in zip(requests, jobs, strict=True)
    ]
    return rows, [v[0] for v in values], [v[1] for v in values]


def compare(decisions):
    lookup = {(r["group"], r["reverse"]): r for r in decisions}
    assert len(lookup) == len(decisions) and sum(b for _, b in lookup) == len(decisions) // 2
    counts = Counter()
    for (group, right), a in lookup.items():
        if right:
            continue
        b = lookup[group, 1]
        assert a["owners"] == b["owners"]
        good = "invalid" not in (a["strength"], b["strength"])
        both = bool(a["rank"] and b["rank"])
        same = a["rank"] == b["rank"]
        if both and same:
            assert a["position"] + b["position"] == a["owners"] + 1
        counts.update(
            groups=1,
            paired_valid=good,
            same_overall=good and same,
            both_choose=both,
            same_choice=both and same,
            changed_choice=both and not same,
            both_abstain=good and not a["rank"] and not b["rank"],
            one_abstains=good and bool(a["rank"]) != bool(b["rank"]),
            primary_choose=bool(a["rank"]),
            primary_top=a["rank"] == 1,
            secondary_choose=bool(b["rank"]),
            primary_position1=a["position"] == 1,
            mirror_position1=b["position"] == 1,
            primary_route=bool(a["route"]),
            same_route=bool(a["route"]) and b["route"] == a["route"],
        )
    return dict(counts)


def cost(items):
    fields = ("input", "output", "hit", "reasoning", "held", "peak", "estimate")
    out = {k: sum(int(r[k]) for r in items) for k in fields}
    times = sorted(int(r["latency"]) for r in items)
    total = meter.INHERITED + out["peak"]
    assert total <= meter.bank.LIMIT
    out.update(
        n=len(items),
        status=dict(Counter(r["status"] for r in items)),
        models=dict(Counter(r["model"] for r in items)),
        p50_ms=times[(len(times) - 1) // 2],
        p95_ms=times[(len(times) * 95 - 1) // 100],
        inclusive_usd=p.money(total),
        peak_usd=p.money(out["peak"]),
        estimated_usd=p.money(out["estimate"]),
        left_usd=p.money(meter.bank.LIMIT - total),
    )
    return out


def publish(items, decisions):
    assert {r["request"] for r in decisions} == {r["request"] for r in items}
    emit("agile_origin_cost", sorted(items, key=lambda r: int(r["attempt"])), True)
    emit("agile_origin_decisions", decisions, True)
    stats = dict(
        comparison=compare(decisions),
        cost=cost(items),
        strength=dict(Counter(d["strength"] for d in decisions)),
        decisions=stable(decisions),
        usage=stable(items),
    )
    q.immutable(meter.PUB / "scale3_agile_origin_record.json", (p.canonical(stats) + "\n").encode())
    print(stats, flush=True)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] != ["--audit"]:
        raise SystemExit("Use --audit with a complete unmodified journal")
    _, items, decisions = gather()
    publish(items, decisions)
