"""Isolated, prepaid and append-only dispatch for approved development batches.

One invocation owns no solver state. The historical ledgers are read only.
Only a sealed job list whose digest is supplied on the command line is usable.
Account a lost request at its full reservation. Never retry a recorded attempt.
"""

from __future__ import annotations

import csv
import json
import os
import re
import sqlite3
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.s3 import live_budget as bank

p = bank.p
HOME = p.PRIVATE / "d_agile"
DB = HOME / "attempts.sqlite3"
PUB = bank.BASE.parent
C_BILL = "3541a87dc8b87897aac44e09f70119e1a2b6d48d7345ae265eadb4e211834a2c"
LAST = 5_027_785_224
INHERITED = bank.PRIOR + LAST
MAX_OUT = 32768
MAX_PAYLOAD = 32000
MAX_THREADS = 12
DENY = re.compile(
    r"(?i:ground_truth\.json|expected_return|target_dynamic_edges|tdyn\.json|is_closed_world)"
)


def read(path):
    return json.loads(path.read_bytes())


def historical():
    bank.baseline()
    path = PUB / "scale3_c_review_accounting.json"
    assert p.sha(path.read_bytes()) == C_BILL
    old = read(path)
    assert old["peak"] == LAST and old["inclusive_usd"] == p.money(INHERITED)
    known = []
    for which, key in (("live", "original_ledger"), ("review", "journal")):
        path = PUB / f"scale3_c_{which}_cost.csv"
        assert p.sha(path.read_bytes()) == old[key]
        with path.open(encoding="utf8") as stream:
            for r in csv.DictReader(stream):
                known.append((int(r["attempt"]), r["request"], r["status"], int(r["peak"])))
    with closing(sqlite3.connect(bank.DB.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        existing = list(
            db.execute("SELECT id,req,status,coalesce(peak,reserved) FROM attempts ORDER BY id")
        )
    assert existing == known and len(known) == 1900 and sum(t[-1] for t in existing) == LAST


def price(job):
    if set(job) != {"label", "messages", "thinking", "max_tokens"}:
        raise ValueError("Unexpected job schema")
    if not re.fullmatch(r"d_[a-z][a-z0-9]{1,15}\.[0-9a-f]{36}", job["label"]):
        raise ValueError("Unexpected request ID")
    if (
        job["thinking"] is not True
        or type(job["max_tokens"]) is not int
        or job["max_tokens"] != MAX_OUT
    ):
        raise ValueError("Unexpected model limits")
    messages = job["messages"]
    if not all(set(m) == {"role", "content"} and type(m["content"]) is str for m in messages):
        raise ValueError("Only text program questions are allowed")
    if [m["role"] for m in messages] != ["system", "user"]:
        raise ValueError("Unexpected message sequence")
    text = p.canonical(messages)
    if len(text.encode()) > MAX_PAYLOAD or DENY.search(text) or bank.SENSITIVE.search(text):
        raise ValueError("Unsafe or excessive request")
    return p.cost(0, len(text.encode()) + 4096, MAX_OUT)


def connect():
    db = sqlite3.connect(DB, timeout=60, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA synchronous=FULL")
    return db


def prepare():
    HOME.mkdir(mode=0o700, exist_ok=True, parents=True)
    if (HOME / "opened").exists() and not DB.is_file():
        raise ValueError("Prior journal is missing")
    with closing(connect()) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS attempts(
            id INTEGER PRIMARY KEY, req TEXT UNIQUE, label TEXT UNIQUE, started TEXT, status TEXT,
            reserved INTEGER, peak INTEGER, estimated INTEGER, input INTEGER, hit INTEGER,
            output INTEGER, model TEXT, latency_ms REAL, envelope TEXT, plan TEXT)""")
        db.execute("CREATE TABLE IF NOT EXISTS reviews (bracket INTEGER PRIMARY KEY, note TEXT)")
        db.execute("INSERT OR IGNORE INTO reviews VALUES (?,?)", (LAST // p.REVIEW, C_BILL))
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        if not (HOME / "opened").exists():
            (HOME / "opened").write_text(C_BILL)
        assert (HOME / "opened").read_text() == C_BILL


def reserve(db, job, plan):
    key = bank.signature(job)
    hold = price(job)
    db.execute("BEGIN IMMEDIATE")
    found = db.execute(
        "SELECT req FROM attempts WHERE label=? OR req=?", (job["label"], key)
    ).fetchone()
    if found is not None:
        assert found["req"] == key
        db.rollback()
        return None, hold
    incurred = db.execute(
        "SELECT coalesce(sum(coalesce(peak,reserved)),0) FROM attempts"
    ).fetchone()[0]
    bracket = db.execute("SELECT max(bracket) FROM reviews").fetchone()[0]
    bank.room(LAST + incurred, hold, bracket)
    record = db.execute(
        "INSERT INTO attempts(req,label,started,status,reserved,plan) VALUES(?,?,?,?,?,?)",
        (key, job["label"], p.now(), "pending", hold, plan),
    )
    db.commit()
    return record.lastrowid, hold


def ask(job, plan):
    with closing(connect()) as db:
        client = p.transport()
        client.timeout = 420
        ix, held = reserve(db, job, plan)
        if ix is None:
            return
        started = time.monotonic()
        try:
            result = client._call_urllib(
                model=p.MODEL,
                messages=job["messages"],
                temperature=0.0,
                max_output_tokens=MAX_OUT,
                json_mode=True,
                extra_body={"thinking": {"type": "enabled"}, "reasoning_effort": "high"},
            )
            p._accept(db, result, ix, bank.signature(job), (time.monotonic() - started) * 1000)
        except Exception as exc:
            code = getattr(exc, "code", None)
            status = f"http_{code}" if type(code) is int else type(exc).__name__
            db.execute(
                "UPDATE attempts SET status=?,latency_ms=? WHERE id=?",
                (status, 1000 * (time.monotonic() - started), ix),
            )
            raise RuntimeError("Request stopped. Reserved in full. " + status) from None
        if db.execute("SELECT peak FROM attempts WHERE id=?", (ix,)).fetchone()[0] > held:
            raise RuntimeError("Reservation exceeded")


def status():
    with closing(connect()) as db:
        n, totals, est, peak = db.execute(
            "SELECT count(*),sum(input+output),sum(estimated),"
            "sum(coalesce(peak,reserved)) FROM attempts"
        ).fetchone()
        kinds = dict(db.execute("SELECT status,count(*) FROM attempts GROUP BY status"))
        print(
            n,
            kinds,
            "tokens",
            totals or 0,
            "estimate",
            p.money(est or 0),
            "reserved or peak",
            p.money(peak or 0),
            "inclusive",
            p.money(INHERITED + (peak or 0)),
            "left",
            p.money(bank.LIMIT - INHERITED - (peak or 0)),
            flush=True,
        )


def load_series(name, checksum):
    if not re.fullmatch("[a-z][a-z0-9]{1,15}", name):
        raise ValueError("Unknown series")
    plan = PUB / f"scale3_agile_{name}.json"
    assert p.sha(plan.read_bytes()) == checksum == (HOME / (name + ".sha256")).read_text().strip()
    doc = read(plan)
    assert doc["previous"] == C_BILL and doc["ceiling"] == bank.LIMIT
    assert doc["model"] == p.MODEL and doc["transport"] == p.sha(Path(__file__).read_bytes())
    assert doc["kit"] == p.DIGEST and doc["limit"] == MAX_OUT
    assert doc["protocol"] == p.sha((PUB / doc["protocol_file"]).read_bytes())
    rows = doc["requests"]
    jobs = read(HOME / (name + ".json"))
    assert 0 < len(rows) == len(jobs) == len({r["request"] for r in rows})
    for job, r in zip(jobs, rows, strict=True):
        assert job["label"].startswith("d_" + name + ".")
        assert (
            r["uid"] in bank.UIDS
            and r["request"] == bank.signature(job)
            and r["hold"] == price(job)
        )
    return jobs


def panel(name, checksum, start, stop, workers):
    jobs = load_series(name, checksum)
    assert 0 <= start < stop <= len(jobs) and 1 <= workers <= MAX_THREADS
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = set()
        cursor = start
        next_log = start + workers
        while cursor < stop or pending:
            while cursor < stop and len(pending) < workers:
                pending.add(pool.submit(ask, jobs[cursor], checksum))
                cursor += 1
            completed, pending = wait(pending, return_when=FIRST_COMPLETED)
            for future in completed:
                future.result()
            if cursor - len(pending) >= next_log:
                status()
                next_log += workers


if __name__ == "__main__":
    if (
        not __debug__
        or not sys.flags.isolated
        or not sys.flags.no_site
        or not sys.dont_write_bytecode
    ):
        raise SystemExit("Use python -ISB")
    os.umask(0o077)
    args = sys.argv[1:]
    historical()
    if args == ["--check"]:
        print("History verified", p.money(INHERITED), "headroom", p.money(bank.LIMIT - INHERITED))
    elif args == ["--status"] and DB.is_file():
        status()
    elif len(args) == 6 and args[0] == "--run":
        if not os.getenv("DEEPSEEK_API_KEY") or os.getenv("PYXIS_MAX_API_BUDGET_USD") != "200":
            raise SystemExit("Live work requires secret injection and an inclusive cap of USD 200")
        prepare()
        panel(args[1], args[2], *map(int, args[3:]))
        status()
    else:
        raise SystemExit("Use --check, --status or --run SERIES SHA256 START STOP WORKERS")
