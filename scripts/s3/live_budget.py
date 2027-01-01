"""DeepSeek transport for the supplemental Study C live condition only.

Standalone CPython -ISB process. Neither the sealed historical cache nor the solver
imports this module. No prompt text, raw answer or key is copied to public logs.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.v31 import provider as p

HOME = p.PRIVATE / "c_live"
DB = HOME / "answers.sqlite3"
BASE = p.ROOT / "artifacts/v31/public/scale3_cumulative_ceiling.json"
LIMIT = 200 * p.D
PRIOR = 32327605866
BASEHASH = "842beb4da621684df3ff7d1c740286899ea28f0a46e320236364dc5e1185e890"
SMOKE = dict(label="c_live.transport.v1", thinking=True, max_tokens=1024, messages=[
    {"role": "system", "content": "Return one JSON object only."},
    {"role": "user", "content": 'For an isolated transport test, return {"status":"ok"}.'}])
UIDS = (6, 39, 40, 15, 17, 23, 28, 41, 46)
SENSITIVE = re.compile(
    r"sk-[\w-]{16,}|-----BEGIN [A-Z ]*PRIVATE KEY|Bearer\s+[a-zA-Z0-9_./+-]{12,}|"
    r"https?://[^/\s]+:[^/\s]+@|(?:api[_-]?key|password|secret)\s*[:=]\s*[\"'][A-Za-z0-9_/-]{14,}",
    re.I)


def signature(job):
    return p.sha((p.MODEL + p.canonical(job)).encode())


def price(job):
    if set(job) != {"label", "thinking", "max_tokens", "messages"}:
        raise ValueError("Unexpected job fields")
    if not re.fullmatch(r"c_live\.(transport\.v1|[0-9a-f]{36})", job["label"]):
        raise ValueError("Unexpected job identity")
    if job["thinking"] is not True or type(job["max_tokens"]) is not int or not 512 <= job["max_tokens"] <= 8192:
        raise ValueError("Invalid reasoning or output limit")
    messages = job["messages"]
    if [m["role"] for m in messages] != ["system", "user"]:
        raise ValueError("Unsupported message list")
    if not all(set(m) == {"role", "content"} and type(m["content"]) is str for m in messages):
        raise ValueError("No tools, files, addresses or audio")
    text = p.canonical(messages)
    if SENSITIVE.search(text) or len(text.encode()) > 48000:
        raise ValueError("Unsafe or excessive payload")
    return p.cost(0, len(text.encode()) + 4096, job["max_tokens"])


def baseline():
    snapshot = json.loads(BASE.read_bytes())
    assert snapshot["ledger_sha256"] == p.sha(p.LEDGER.read_bytes()) == BASEHASH
    assert snapshot["ceiling_usd"] == p.money(LIMIT)
    assert snapshot["cumulative_upper_usd"] == p.money(PRIOR)
    db = p.PRIVATE / "responses.sqlite3"
    conn = sqlite3.connect(db.resolve().as_uri()+"?mode=ro", uri=True)
    try:
        n, last, cost = conn.execute("select count(*),max(id),sum(coalesce(peak,reserved)) from attempts").fetchone()
        assert n == last == 9666 and cost+p.OLD_RESERVE == PRIOR
    finally:
        conn.close()


def connect():
    con = sqlite3.connect(DB, timeout=60, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA synchronous=FULL")
    return con


def prepare():
    HOME.mkdir(mode=0o700, exist_ok=True, parents=True)
    if not DB.exists() and (HOME / "opened").exists():
        raise ValueError("Missing supplemental journal")
    con = connect()
    try:
        con.execute("""CREATE TABLE IF NOT EXISTS attempts (
            id INTEGER PRIMARY KEY, req TEXT, label TEXT, started TEXT, status TEXT,
            reserved INTEGER, peak INTEGER, estimated INTEGER, input INTEGER, hit INTEGER,
            output INTEGER, model TEXT, latency_ms REAL, envelope TEXT)""")
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS single_trial ON attempts(req)")
        con.execute("CREATE TABLE IF NOT EXISTS reviews (threshold INTEGER PRIMARY KEY, note TEXT)")
        con.execute("INSERT OR IGNORE INTO reviews VALUES (0, 'initial budget')")
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        if not (HOME / "opened").exists():
            (HOME / "opened").write_text(BASEHASH)
    finally:
        con.close()


def room(spent, upper, bracket):
    if any(type(v) is not int or v < 0 for v in (spent, upper, bracket)):
        raise ValueError("Invalid reservation")
    if PRIOR + spent + upper > LIMIT:
        raise ValueError("Cumulative cap reached")
    if (spent + upper) // p.REVIEW > bracket:
        raise ValueError("Review due before next 3 USD of supplemental upper bound")
    return LIMIT - PRIOR - spent - upper


def reserve(con, job):
    request = signature(job)
    proposed = price(job)
    con.execute("BEGIN IMMEDIATE")
    cached = con.execute("SELECT status FROM attempts WHERE req=?", (request,)).fetchone()
    if cached:
        con.rollback()
        return None, cached[0]
    spent = con.execute("SELECT coalesce(sum(coalesce(peak,reserved)),0) FROM attempts").fetchone()[0]
    reviewed = con.execute("SELECT max(threshold) FROM reviews").fetchone()[0]
    room(spent, proposed, reviewed)
    key = con.execute("INSERT INTO attempts(req,label,started,status,reserved) VALUES(?,?,?,?,?)",
                      (request, job["label"], p.now(), "pending", proposed)).lastrowid
    con.commit()
    return key, proposed


def ask(job):
    con = connect()
    try:
        client = p.transport()
        ix, held = reserve(con, job)
        if ix is None:
            return ("stored", held)
        request = signature(job)
        start = time.monotonic()
        try:
            raw = client._call_urllib(
                model=p.MODEL, messages=job["messages"], temperature=0.0,
                max_output_tokens=job["max_tokens"], json_mode=True,
                extra_body={"thinking": {"type": "enabled"}, "reasoning_effort": "high"})
            ms = 1000 * (time.monotonic()-start)
            result = p._accept(con, raw, ix, request, ms)
            if con.execute("SELECT peak FROM attempts WHERE id=?", (ix,)).fetchone()[0] > held:
                raise ValueError("Reservation exceeded")
            return ("new", result["status"])
        except Exception as exc:
            code = getattr(exc, "code", None)
            category = "http_" + str(code) if type(code) is int else type(exc).__name__
            con.execute("UPDATE attempts SET status=?,latency_ms=? WHERE id=?",
                        (category, 1000 * (time.monotonic()-start), ix))
            raise RuntimeError("Transport stopped. Accounted status " + category) from None
    finally:
        if con.in_transaction:
            con.rollback()
        con.close()


def status():
    con = connect()
    try:
        cost = con.execute("SELECT count(*),sum(input),sum(hit),sum(output),"
                           "sum(estimated),sum(coalesce(peak,reserved)) FROM attempts").fetchone()
        n, tokens, hits, replies, estimate, peak = (v or 0 for v in cost)
        counts = dict(con.execute("SELECT status,count(*) FROM attempts GROUP BY status"))
        print(n, counts, "in/cached/out", tokens,hits,replies,"estimate", p.money(estimate),
              "peak", p.money(peak), "inclusive",p.money(peak+PRIOR),"left",p.money(LIMIT-peak-PRIOR), flush=True)
    finally:
        con.close()


def smoke():
    ask(SMOKE)
    con = connect()
    try:
        row = con.execute("SELECT envelope FROM attempts WHERE req=?", (signature(SMOKE),)).fetchone()
        record = json.loads(row[0])
        assert record["status"] == "ok" and json.loads(record["content"]) == {"status":"ok"}
        assert record["from_real_api"] and record["request_sha256"] == signature(SMOKE)
        print("DeepSeek smoke passed", record["model"], round(record["latency_ms"], 1), "ms")
    finally:
        con.close()


def panel(start, end, workers):
    assert 0 <= start < end <= 1070 and 1 <= workers <= 16
    path = p.ROOT / "artifacts/v31/public/scale3_c_live_plan.json"
    plan = json.loads(path.read_bytes())
    assert p.sha(path.read_bytes()) == (HOME/"lock").read_text().strip()
    assert plan["prior"] == BASEHASH and plan["cap"] == LIMIT
    items = json.loads((HOME/"jobs.json").read_bytes())
    assert len(items) == len(plan["rows"]) == 1070
    assert {r["uid"] for r in plan["rows"]} == set(UIDS)
    assert len({r["request"] for r in plan["rows"]}) == 1070
    for item, row in zip(items, plan["rows"], strict=True):
        assert row["request"] == signature(item) and row["hold"] == price(item)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for left in range(start, end, workers):
            outcomes = list(pool.map(ask, items[left:min(end,left+workers)]))
            print(left, len(outcomes), "completed", flush=True)
            status()


if __name__ == "__main__":
    if not __debug__ or not sys.flags.isolated or not sys.flags.no_site or not sys.dont_write_bytecode:
        raise SystemExit("Use python -ISB")
    os.umask(0o077)
    args = sys.argv[1:]
    baseline()
    if args == ["--status"]:
        if not DB.is_file():
            raise ValueError("No live journal yet")
        status()
    else:
        if not os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("PYXIS_MAX_API_BUDGET_USD") != "200":
            raise SystemExit("Live campaign requires injected credentials and an inclusive limit")
        prepare()
        if args == ["--smoke"]:
            smoke()
        elif len(args) == 4 and args[0] == "--panel":
            panel(*map(int, args[1:]))
        else:
            raise SystemExit("Use --smoke, --panel FIRST END WORKERS or --status")
        status()
