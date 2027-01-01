"""A single precommitted feedback batch sharing the C-live cost journal.

Run isolated as python -ISB. Validate every old request and the new sequence of
role-tagged messages before the first dispatch. The challenge contains a
normalized assistant answer, never an unfiltered model response.
"""
from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
import time
import json
import os
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.s3 import live_budget as bank

p = bank.p
HOME = bank.HOME
PUB = bank.BASE.parent
PLAN = PUB/"scale3_c_review_plan.json"
ORIGINAL = PUB/"scale3_c_live_plan.json"
BILL = PUB/"scale3_c_live_accounting.json"
AUTH = PUB/"SCALE3_DIALOGUE.md"
JOBS = HOME/"review.json"
LOCK = HOME/"review.lock"
AMEND = PUB/"SCALE3_OUTPUT_LIMIT_AMENDMENT.md"
UPPER = 32768
SHORT = 512
TIMEOUT = 420
N = 627


def read(path):
    return json.loads(path.read_bytes())


def price(job):
    if set(job) != {"label", "thinking", "max_tokens", "messages"}:
        raise ValueError("Unexpected challenge")
    if not re.fullmatch(r"c_(review|long|compact)\.[0-9a-f]{36}", job["label"]):
        raise ValueError("Unexpected challenge identity")
    review = job["label"].startswith("c_review.")
    high = not job["label"].startswith("c_compact.")
    limit = UPPER if high else SHORT
    if job["thinking"] is not high or type(job["max_tokens"]) is not int or job["max_tokens"] != limit:
        raise ValueError("Unexpected token limits")
    messages = job["messages"]
    roles = ["system", "user", "assistant", "user"] if review else ["system", "user"]
    if [msg["role"] for msg in messages] != roles:
        raise ValueError("Unexpected dialogue turns")
    if not all(set(m) == {"role", "content"} and type(m["content"]) is str for m in messages):
        raise ValueError("Only text is permitted")
    if review:
        normalized(messages)
    text = p.canonical(messages)
    if bank.SENSITIVE.search(text) or len(text.encode()) > 48000:
        raise ValueError("Unsafe or excessive payload")
    return p.cost(0, len(text.encode()) + 4096, limit)


def normalized(messages):
    answer = json.loads(messages[2]["content"])
    if not (isinstance(answer, dict) and sorted(answer) == ["members", "via"]
            and all(type(v) is list and len(v) <= 4 and all(type(x) is str for x in v) for v in answer.values())
            and p.canonical(answer) == messages[2]["content"]):
        raise ValueError("Prior reply cannot be normalized")


def jobs():
    bank.baseline()
    plan = read(PLAN)
    assert plan["first"] == p.sha(ORIGINAL.read_bytes()) == (HOME/"lock").read_text().strip()
    assert p.sha(PLAN.read_bytes()) == LOCK.read_text().strip()
    assert plan["transport"] == p.sha(Path(__file__).read_bytes())
    assert plan["ledger"] == p.sha(BILL.read_bytes())
    assert plan["protocol"] == p.sha(AUTH.read_bytes())
    assert plan["cap"] == bank.LIMIT and plan["model"] == p.MODEL
    assert read(ORIGINAL)["transport"] == p.sha(Path(bank.__file__).read_bytes())
    first = [r for r in read(ORIGINAL)["rows"] if r["candidates"] > 1]
    tasks = read(JOBS)
    assert plan["amendment"] == p.sha(AMEND.read_bytes())
    assert len(plan["rows"]) == len(first) == N
    for row, original in zip(plan["rows"], first, strict=True):
        assert row["uid"] == original["uid"] and row["parent"] == original["request"]
    all_rows = plan["diagnostic"] + plan["rows"]
    assert len({r["request"] for r in all_rows}) == len(all_rows) == len(tasks)
    for job, row in zip(tasks, all_rows, strict=True):
        assert row["request"] == bank.signature(job) and row["hold"] == price(job)
        assert row["limit"] == job["max_tokens"]
    con = bank.connect()
    try:
        old = list(con.execute("SELECT req,coalesce(peak,reserved) FROM attempts WHERE id <= 1071"))
        assert len(old) == 1071 and sum(r[1] for r in old) == read(BILL)["peak"]
        assert set(t[0] for t in old) == {r["request"] for r in read(ORIGINAL)["rows"]} | {bank.signature(bank.SMOKE)}
        new = {r[0] for r in con.execute("SELECT req FROM attempts WHERE id > 1071")}
        assert new <= {r["request"] for r in all_rows}
    finally:
        con.close()
    return tasks


@contextmanager
def feedback_pricing():
    ordinary = bank.price
    try:
        bank.price = price
        yield
    finally:
        bank.price = ordinary


def ask(job):
    con = bank.connect()
    try:
        client = p.transport()
        client.timeout = TIMEOUT
        ix, held = bank.reserve(con, job)
        if ix is None:
            return ("stored", held)
        start = time.monotonic()
        extra = {"thinking": {"type": "disabled"}}
        if job["thinking"]:
            extra = {"thinking": {"type": "enabled"}, "reasoning_effort": "high"}
        try:
            raw = client._call_urllib(model=p.MODEL, messages=job["messages"], temperature=0.0,
                                      max_output_tokens=job["max_tokens"], json_mode=True, extra_body=extra)
            ms = 1000*(time.monotonic()-start)
            result = p._accept(con, raw, ix, bank.signature(job), ms)
            if con.execute("SELECT peak FROM attempts WHERE id=?", (ix,)).fetchone()[0] > held:
                raise ValueError("Reservation exceeded")
            return ("new", result["status"])
        except Exception as exc:
            code = getattr(exc, "code", None)
            category = "http_" + str(code) if type(code) is int else type(exc).__name__
            con.execute("UPDATE attempts SET status=?,latency_ms=? WHERE id=?",
                        (category, 1000*(time.monotonic()-start), ix))
            raise RuntimeError("Transport stopped. Accounted status " + category) from None
    finally:
        if con.in_transaction:
            con.rollback()
        con.close()


def panel(start, end, workers):
    tasks = jobs()
    assert 0 <= start < end <= len(tasks) and 1 <= workers <= 16
    with feedback_pricing(), ThreadPoolExecutor(max_workers=workers) as pool:
        pending = set()
        index, finished, shown = start, 0, 0
        while pending or index < end:
            while index < end and len(pending) < workers:
                pending.add(pool.submit(ask, tasks[index]))
                index += 1
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                future.result()
                finished += 1
            if finished - shown >= workers or finished == end-start:
                shown = finished
                print(finished, "of", end-start, "resolved", flush=True)
                bank.status()


if __name__ == "__main__":
    if not __debug__ or not sys.flags.isolated or not sys.flags.no_site or not sys.dont_write_bytecode:
        raise SystemExit("Use python -ISB")
    os.umask(0o077)
    args = sys.argv[1:]
    if args == ["--check"]:
        print(len(jobs()), "review jobs validated", flush=True)
    elif len(args) == 4 and args[0] == "--panel":
        if not os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("PYXIS_MAX_API_BUDGET_USD") != "200":
            raise SystemExit("Live campaign requires secure injection and an inclusive limit")
        panel(*map(int, args[1:]))
    else:
        raise SystemExit("Use --check or --panel FIRST END WORKERS")
