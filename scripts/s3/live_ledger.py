"""Private C-live adjudication and public metering. No transport, solver or labels."""
from __future__ import annotations

from collections import Counter
import csv
from datetime import datetime, UTC
import io
import json
from pathlib import Path
import re
import sqlite3
import sys

from scripts.s3 import live_budget as bank, live_plan as plan, live_votes
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_freeze import checksum

COST = PUB / "scale3_c_live_cost.csv"
CHOICES = PUB / "scale3_c_live_proposals.json"
SUMMARY = PUB / "scale3_c_live_accounting.json"
PRIVATE = bank.HOME / "decisions.json"
p = bank.p


def audit_envelope(item, key):
    assert item["status"] != "pending"
    if not item["envelope"]:
        assert not item["peak"] and item["status"] != "ok"
        return None
    e = json.loads(item["envelope"])
    assert e["status"] == item["status"] and e["request_sha256"] == key
    assert e["from_real_api"] and e["model"] == item["model"]
    assert e["model"].lower() in (p.MODEL, "deepseek-v4.1-flash-1214")
    assert e["latency_ms"] == item["latency_ms"]
    assert e["usage"]["prompt_tokens"] == item["input"]
    assert e["usage"].get("prompt_cache_hit_tokens", 0) == item["hit"]
    assert e["usage"]["completion_tokens"] == item["output"]
    return e


def line(item, info, e):
    data = dict(attempt=item["id"], uid=info["uid"], request=item["req"],
                status=item["status"], held=item["reserved"], latency=round(item["latency_ms"]),
                input=0, hit=0, output=0, reasoning=0, chars=0, model="", created="", finish="", content_hash="",
                peak=item["reserved"], estimate=0)
    if e:
        data.update(peak=item["peak"], estimate=item["estimated"], created=e["created"],
                    model=e["model"], finish=e["finish_reason"] or "", content_hash=digest(e["content"]),
                    input=item["input"], hit=item["hit"], output=item["output"],
                    chars=len(e["content"]), reasoning=e["usage"].get("completion_tokens_details",{}).get("reasoning_tokens",0))
    return {k: str(v) for k, v in data.items()}


def crosscheck(items, requests):
    assert len(items) == len(requests) and len({x["request"] for x in items}) == len(items)
    counts = Counter()
    for n, item in enumerate(items, 1):
        j = requests[item["request"]]
        assert int(item["attempt"]) == n and int(item["uid"]) == j["uid"]
        assert 0 < int(item["held"]) == j["hold"] and int(item["latency"]) >= 0
        assert re.fullmatch(r"[a-zA-Z0-9_]+", item["status"])
        inp, cached, out, peak, est = (int(item[k]) for k in ("input", "hit", "output", "peak", "estimate"))
        limit = j.get("limit", plan.LIMIT if j["uid"] else bank.SMOKE["max_tokens"])
        assert inp >= cached >= 0 and 0 <= out <= limit
        assert 0 <= int(item["reasoning"]) <= out and int(item["chars"]) >= 0
        if item["content_hash"]:
            assert re.fullmatch("[0-9a-f]{64}", item["content_hash"])
            assert item["model"].lower() in (p.MODEL, "deepseek-v4.1-flash-1214")
            assert peak == p.cost(cached, inp-cached, out) <= j["hold"]
            when = datetime.fromtimestamp(int(item["created"]), UTC)
            high = when.weekday() < 5 and (1 <= when.hour < 4 or 6 <= when.hour < 10)
            assert est == (peak if high else peak//2)
            if item["status"] == "ok":
                assert item["finish"] == "stop"
        else:
            assert item["status"] not in ("ok", "pending")
            assert not any((inp, cached, out, est)) and peak == j["hold"]
        counts.update(dict(input=inp, cached=cached, output=out, reasoning=int(item["reasoning"]), peak=peak, estimated=est))
        assert bank.PRIOR + counts["peak"] <= bank.LIMIT
    return dict(counts)


def private(base, offers):
    bank.baseline()
    assert checksum(plan.PLAN) == (bank.HOME/"lock").read_text().strip()
    conn = sqlite3.connect(bank.DB.resolve().as_uri()+"?mode=ro", uri=True)
    try:
        conn.row_factory = sqlite3.Row
        raw = list(conn.execute("SELECT * FROM attempts WHERE id<=1071 ORDER BY id"))
        final = sum(row["peak"] if row["peak"] is not None else row["reserved"] for row in raw)
        reviews = list(map(list, conn.execute("SELECT * FROM reviews WHERE threshold<=? ORDER BY threshold",
                                              (final // p.REVIEW,))))
    finally:
        conn.close()
    records, items = {}, []
    for r in raw:
        key = r["req"]
        env = audit_envelope(r, key)
        records[key] = env
        items.append(line(r, offers[key], env))
    crosscheck(items, offers)
    assert records[bank.signature(bank.SMOKE)]["status"] == "ok"
    groups, proposals = {}, []
    for uid in bank.UIDS:
        chapter = plan.read(bank.HOME / f"chapter-{uid}.json")
        rows = plan.read(base / f"plans/requests-{uid}.json")["rows"]
        votes = live_votes.decisions(rows, chapter, records)
        groups[str(uid)] = votes
        for r in chapter:
            meta, menu = r["info"], r["menu"]
            key = meta["request"]
            assert meta == offers[key] and digest(menu) == meta["menu"]
            assert bank.signature(r["job"]) == key and len(menu) == meta["candidates"]
            vote = votes[meta["original"]]
            ordinals = [menu.index(x) for x in vote["members"]]
            proposals.append(dict(request=key, reason=vote["reason"], ordinals=ordinals,
                                  via=vote["via"], vote=digest(vote)))
    obj = dict(groups=groups, plan=checksum(plan.PLAN), commitments=digest(proposals))
    use(PRIVATE, obj)
    use(CHOICES, dict(rows=proposals, sealed=digest(obj), reviews=reviews))
    f = io.StringIO()
    out = csv.DictWriter(f, list(items[0]), lineterminator="\n")
    out.writeheader()
    out.writerows(items)
    if COST.exists():
        assert COST.read_bytes() == f.getvalue().encode()
    else:
        COST.write_bytes(f.getvalue().encode())


def reviewed(notes, peak):
    assert [n for n, _ in notes] == list(range(len(notes)))
    assert notes[0] == [0, "initial budget"] and notes[-1][0] >= peak // p.REVIEW
    assert all(isinstance(note, str) and note.strip() for _, note in notes)


def summary(offers):
    with COST.open(newline="") as f:
        items = list(csv.DictReader(f))
    counts = crosscheck(items, offers)
    votes = plan.read(CHOICES)
    reviewed(votes["reviews"], counts["peak"])
    assert len(votes["rows"]) == 1070
    assert re.fullmatch("[0-9a-f]{64}", votes["sealed"])
    statuses = {q["request"]: q["status"] for q in items}
    assert statuses[bank.signature(bank.SMOKE)] == "ok"
    for row, ref in zip(votes["rows"], plan.read(plan.PLAN)["rows"], strict=True):
        key, cols = row["request"], row["ordinals"]
        assert ref == offers[key] and ref["request"] == key
        assert row["reason"] in ("request", "schema", "menu", "mechanism", "abstain", "transport")
        assert bool(cols) == (row["reason"] == "request")
        assert len(cols) == len(set(cols)) <= 4
        assert all(type(i) is int and 0 <= i < ref["candidates"] for i in cols)
        assert live_votes.valid(row["via"], plan.KINDS)
        assert cols or not row["via"]
        assert not cols or statuses[key] == "ok"
        assert re.fullmatch("[0-9a-f]{64}", row["vote"])
    return dict(attempts=len(items), **counts, plan=checksum(plan.PLAN),
                journal=checksum(COST), proposals=checksum(CHOICES),
                status=dict(Counter(statuses.values())), reasons=dict(Counter(q["reason"] for q in votes["rows"])),
                ceiling=p.money(bank.LIMIT), prior=p.money(bank.PRIOR), estimated_usd=p.money(counts["estimated"]),
                peak_usd=p.money(counts["peak"]), inclusive_usd=p.money(bank.PRIOR+counts["peak"]),
                left_usd=p.money(bank.LIMIT-bank.PRIOR-counts["peak"]), cost_scale=p.D)


def run(base=None):
    plan.replay()
    offers = {r["request"]:r for r in plan.read(plan.PLAN)["rows"]}
    offers[bank.signature(bank.SMOKE)] = dict(uid=0, hold=bank.price(bank.SMOKE))
    assert len(offers) == 1071
    if base:
        private(base, offers)
        use(SUMMARY, summary(offers))
    checked = summary(offers)
    assert checked == plan.read(SUMMARY)
    print(checked["attempts"], checked["status"], checked["reasons"], checked["inclusive_usd"], checked["left_usd"])


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or (args and (len(args) != 2 or args[0] != "--build")):
        raise ValueError("Use --build STAGING or no arguments")
    run(Path(args[1]) if args else None)
