"""Join only signed production requests and API receipts. No runtime inputs."""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from pythonstan.untrusted_llm.fixpoint_prompts import compact, decode, digest
from pythonstan.untrusted_llm.response_display_v31 import exact_display
from scripts.v31 import fp_decisions, fp_prepare, s3_plan
from scripts.v31.fp_directory import valid_lookup
from scripts.v31.native import DEV
from scripts.v31.s3_directory import get
from scripts.v31.s3_sources import PANEL


def collected(plan):
    original = {}
    envs = {}
    for batch in plan["batches"]:
        items = fp_prepare.submitted(batch["name"])
        original.update({fp_prepare.rid(j): j for j in items})
        envs.update(fp_prepare.replies(batch["name"]))
    assert list(envs) == list(original) == [r["request"] for r in plan["rows"]]
    return original, envs


def lookup_requests(d, plan, raw):
    for row in plan["rows"]:
        if "site" not in row:
            continue
        key = row["request"]
        ask = decode(raw[key], ["lookup"])
        if not ask or not valid_lookup(ask["lookup"]):
            continue
        t = d.open[row["site"]]
        assert key == fp_prepare.rid(s3_plan.registered(d.seed_job(t)))
        job = s3_plan.registered(d.follow_up(t, ask["lookup"]))
        yield job, dict(parent=key, request=fp_prepare.rid(job), ticket=t.ident,
                        query_hash=digest(compact(ask["lookup"])), budget=fp_prepare.validate(job))


def pages(base, uid):
    plan = s3_plan.load(base, uid)
    d = get(base, uid)
    assert plan["source"] == d.index.digest
    _, raw = collected(plan)
    records = list(lookup_requests(d, plan, raw))
    batches = []
    for i in range(0, len(records), 185):
        jobs = [j for j, _ in records[i:i + 185]]
        name = f"fp_s3_page_{uid}_{i//185:03d}"
        fp_prepare.save(name, jobs)
        batches.append(dict(name=name, items=len(jobs)))
    rows = [r for _, r in records]
    assert len(set(r["request"] for r in rows)) == len(rows)
    fp_prepare.use(base / f"plans/pages-{uid}.json", dict(rows=rows, batches=batches))
    print(uid, len(rows), "lookups", len(batches), "batches", flush=True)


def menu(job):
    data = json.loads(job["messages"][1]["content"].split("\nCurrent task\n")[-1])
    return data["menu"]


def vote(d, row, jobs, raw, follow):
    key = row["request"]
    env = raw[key]
    details = dict(sha256=digest(env["content"]), status=env["status"], normalized=0)
    if "site" not in row:
        return dict(**fp_decisions.decide(d, row, env, {}, {}), **details)
    t = d.open[row["site"]]
    assert key == fp_prepare.rid(s3_plan.registered(d.seed_job(t)))
    job = jobs[key]
    if page := follow.get(key):
        request = decode(env, ["lookup"])["lookup"]
        assert page["ticket"] == t.ident and digest(compact(request)) == page["query_hash"]
        key = page["request"]
        env, job = raw[key], jobs[key]
        assert key == fp_prepare.rid(s3_plan.registered(d.follow_up(t, request)))
        details.update(follow=key, lookup=request[0], follow_sha256=digest(env["content"]),
                       follow_status=env["status"])
    assert env["request_sha256"] == key
    amended, details["normalized"] = exact_display(env, menu(job))
    choices, reason = d.decision(t, amended)
    if env["status"] != "ok":
        reason = "transport"
    return dict(targets=choices, reason=reason, **details)


def materialize(base, uid):
    d = get(base, uid)
    plan = s3_plan.load(base, uid)
    extra = json.loads((base / f"plans/pages-{uid}.json").read_bytes())
    jobs, raw = collected(plan)
    jobs2, raw2 = collected(extra)
    assert jobs.keys().isdisjoint(jobs2)
    follow = {r["parent"]: r for r in extra["rows"]}
    assert [r for _, r in lookup_requests(d, plan, raw)] == extra["rows"]
    jobs.update(jobs2)
    raw.update(raw2)
    decisions = {row["request"]: vote(d, row, jobs, raw, follow) for row in plan["rows"]}
    obj = dict(panel=digest(compact(plan)), pages=digest(compact(extra)), decisions=decisions)
    fp_prepare.use(base / f"plans/votes-{uid}.json", obj)
    print(uid, Counter(v["reason"] for v in decisions.values()),
          "normalized", sum(v["normalized"] for v in decisions.values()), flush=True)


def tasks(base, uid, need):
    plan = s3_plan.load(base, uid)
    rows, votes = plan["rows"], {}
    if need:
        obj = json.loads((base / f"plans/votes-{uid}.json").read_bytes())
        assert obj["panel"] == digest(compact(plan))
        votes = obj["decisions"]
        assert set(votes) == {r["request"] for r in rows}
    if uid in DEV:
        old = fp_prepare.index()["projects"][str(uid)]
        rows = old["rows"] + rows
        if need:
            locked = fp_decisions.load()
            votes.update({r["request"]: locked[r["request"]] for r in old["rows"]})
    if need:
        assert len(rows) == len(votes)
    return rows, votes


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) < 4:
        raise SystemExit("Use STAGING follow|decide UID ...")
    action = {"follow": pages, "decide": materialize}[sys.argv[2]]
    for uid in map(int, sys.argv[3:]):
        assert uid in PANEL + DEV
        action(Path(sys.argv[1]), uid)
