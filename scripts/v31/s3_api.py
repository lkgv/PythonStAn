"""Audit the new-provider cohort and signed decisions separately from older campaigns."""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path
from statistics import median
import sys

from scripts.v31.cost_audit import group, parse, retired
from scripts.v31.fp_body_tables import emit
from scripts.v31.fp_domain import digest
from scripts.v31.native import write
from scripts.v31.native_report import PUB
from scripts.v31.provider import D, NEW_LIMIT, START_ID
from scripts.v31.s3_commitments import LARGE, LOCK, PROJECTS, check, family

FILE = PUB / "scale3_decision_log.json"


def event(row, vote):
    counts = Counter(vote.get("votes", {}).values())
    return dict(request=row["request"], task=family(row), status=vote["status"], answer=vote["sha256"],
                reason=vote["reason"], normalized=vote["normalized"], decision=digest(vote),
                nominees=len(vote.get("targets", [])), votes=counts, roles=len(row.get("scopes", {})),
                members=len(vote.get("members", [])), follow=vote.get("follow"),
                lookup=vote.get("lookup"), second=vote.get("follow_sha256"),
                final_status=vote.get("follow_status", vote["status"]))


def capture(root, uid):
    def get(name):
        return json.loads((root / "plans" / f"{name}-{uid}.json").read_bytes())

    decisions, pages, plan = get("votes"), get("pages"), get("requests")
    answers = decisions["decisions"]
    assert set(answers) == {r["request"] for r in plan["rows"]}
    assert len(answers) == len(plan["rows"])
    operations = [event(r, answers[r["request"]]) for r in plan["rows"]]
    assert {r["parent"]: r["request"] for r in pages["rows"]} == {
        a["request"]: a["follow"] for a in operations if a["follow"]
    }
    return dict(uid=uid, signed=digest(decisions), panel=digest(plan), pages=digest(pages),
                lookup_count=len(pages["rows"]), operations=operations)


def references(project, lock):
    assert project["uid"] == lock["uid"] and project["panel"] == lock["digest"]
    assert len(project["operations"]) == len(lock["rows"])
    pages = set()
    for v, (key, task, cost, limit, _) in zip(project["operations"], lock["rows"], strict=True):
        assert v["request"] == key and v["task"] == task
        assert len(v["answer"]) == len(v["decision"]) == 64
        yield key, task, v["status"], cost
        if v["follow"]:
            assert task == "seeds" and v["follow"] not in pages
            assert len(v["second"]) == 64 and v["lookup"]
            pages.add(v["follow"])
            yield v["follow"], "lookup", v["final_status"], None
    assert len(pages) == project["lookup_count"]


def join(records, lock, ledger):
    indexed = {r["request_sha256"]: r for r in ledger}
    assert len(indexed) == len(ledger)
    assert tuple(p["uid"] for p in records) == PROJECTS
    for p, r in zip(records, lock["projects"], strict=True):
        for key, task, status, reserve in references(p, r):
            row = indexed.pop(key)
            assert row["status"] == status
            if reserve is not None:
                assert int(Decimal(row["reserved_usd"]) * D) == reserve
            yield p["uid"], task, row
    assert not indexed


def distribution(entries):
    by = defaultdict(list)
    for uid, task, row in entries:
        for scope in (str(uid), "Scale3" if uid in LARGE else "Dev6", "All"):
            for family_ in (task, "All"):
                by[scope, family_].append(row)
    for (scope, task), rows in sorted(by.items()):
        data = group(scope, rows)
        tokens = [int(r["input_tokens"]) for r in rows]
        latencies = [float(r["latency_ms"]) for r in rows]
        yield dict(**data, family=task, minimum=min(tokens), maximum=max(tokens),
                   median=median(tokens), below2500=sum(v < 2500 for v in tokens),
                   band=sum(2500 <= v <= 4500 for v in tokens), above4500=sum(v > 4500 for v in tokens),
                   invalid_json=sum(r["status"] == "invalid_json" for r in rows),
                   latency_sum_s=round(sum(latencies)/1000, 6), latency_max_ms=max(latencies))


def decisions(records):
    by = defaultdict(list)
    for p in records:
        uid = p["uid"]
        for v in p["operations"]:
            for scope in (str(uid), "Scale3" if uid in LARGE else "Dev6", "All"):
                by[scope, v["task"]].append(v)
    for (scope, task), rows in sorted(by.items()):
        yield reasons(scope, task, rows)


def reasons(scope, task, rows):
    counts = sum((Counter(r["votes"]) for r in rows), Counter())
    return dict(project=scope, task=task, items=len(rows),
               proposed=sum(r["reason"] == "request" for r in rows),
               abstain=sum(r["reason"] == "abstain" for r in rows),
               follow=sum(bool(r["follow"]) for r in rows),
               normalized=sum(r["normalized"] for r in rows),
               with_targets=sum(bool(r["nominees"]) for r in rows),
               targets=sum(r["nominees"] for r in rows),
               seats=sum(r["roles"] for r in rows), votes=sum(counts.values()),
               keep=counts["KEEP"], reasons=json.dumps(Counter(r["reason"] for r in rows), sort_keys=True))


def main():
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use optional private STAGING for building. No inference")
    build = len(sys.argv) == 2
    lock = json.loads(LOCK.read_bytes())
    check(lock)
    if build:
        write(FILE, [capture(Path(sys.argv[1]), uid) for uid in PROJECTS])
    records = json.loads(FILE.read_bytes())
    total = parse()
    excluded = retired(total)
    ledger = [r for r in total[START_ID:] if r["request_sha256"] not in excluded]
    entries = list(join(records, lock, ledger))
    assert len(entries) == 5967 + sum(p["lookup_count"] for p in records)
    assert sum(Decimal(r["peak_usd"]) * D for r in total[START_ID:]) <= NEW_LIMIT
    emit("scale_cost", distribution(entries), build)
    emit("scale_decisions", decisions(records), build)


if __name__ == "__main__":
    main()
