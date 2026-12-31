"""Explicit opt-in DeepSeek access with durable conservative accounting and verified local replay.
Run standalone with python -ISB, never from an analyzer worker. Costs are integer nanodollars.
"""

import csv
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PRIVATE = ROOT / "runs/v31/private"
ZIP = ROOT / "_llm_tuning_workspace/inputs/deepseek_transport.zip"
DIGEST = "1e330d304c74ab5edeaf417e14289a5b2cb4d7266d7b1a6d2f8109654aad387c"
MODEL = "deepseek-flash"
ENDPOINT = "https://api.deepseek.com"
D = 10**9
OLD_RESERVE = 30 * D
LEGACY_LIMIT = 50 * D
LEGACY_CAMPAIGN = 30 * D
START_ID = 2653
START_UPPER = 665835066
START_KEYS = "924e2279716f6b9d0d918a117564981dfaabfce245486455bf58748c733303d0"
NEW_LIMIT = 50 * D
LIMIT = OLD_RESERVE + START_UPPER + NEW_LIMIT
REVIEW = 3 * D
LEDGER = ROOT / "artifacts/api_cost_ledger.csv"


# https://api-docs.deepseek.com/quick_start/pricing checked 2026-12-30.
# Peak USD per million tokens: .006 hit / .30 miss / 1.20 completion. Off-peak is half.
def now():
    return datetime.now(UTC).isoformat()


def cost(hit, miss, out):
    return hit * 6 + miss * 300 + out * 1200


def money(n):
    return f"{n / D:.9f}"


def canonical(v):
    return json.dumps(v, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def sha(b):
    return hashlib.sha256(b).hexdigest()


def connect():
    PRIVATE.mkdir(exist_ok=True, mode=0o700, parents=True)
    db = PRIVATE / "responses.sqlite3"
    if LEDGER.is_file() and not db.is_file():
        raise RuntimeError("Absent journal. Restore it before any further spending.")
    con = sqlite3.connect(db, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA synchronous=FULL")
    con.execute(
        "CREATE TABLE IF NOT EXISTS attempts (id INTEGER PRIMARY KEY, req TEXT, label TEXT, started TEXT, status TEXT, reserved INTEGER, peak INTEGER, estimated INTEGER, input INTEGER, hit INTEGER, output INTEGER, model TEXT, latency_ms REAL, prompt TEXT, envelope TEXT)"
    )
    con.execute("CREATE TABLE IF NOT EXISTS reviews (bracket INTEGER PRIMARY KEY, reason TEXT)")
    return con


def sync(con):
    con.execute("BEGIN IMMEDIATE")
    rows = con.execute(
        "SELECT id,req,label,started,status,reserved,peak,estimated,input,hit,output,model,latency_ms FROM attempts ORDER BY id"
    ).fetchall()
    tmp = LEDGER.with_suffix(".tmp")
    with tmp.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "attempt",
                "request_sha256",
                "experiment",
                "started_utc",
                "status",
                "reserved_usd",
                "peak_usd",
                "estimated_usd",
                "input_tokens",
                "cache_hit_tokens",
                "completion_tokens",
                "returned_model",
                "latency_ms",
                "cumulative_upper_usd_incl_prior_reserve",
            ]
        )
        w.writerow(
            [
                0,
                "",
                "prior_unknown",
                "",
                "reserve_only",
                money(OLD_RESERVE),
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                money(OLD_RESERVE),
            ]
        )
        total = OLD_RESERVE
        for r in rows:
            total += r["reserved"] if r["peak"] is None else r["peak"]
            w.writerow(
                [*r[:5], *(money(v) if v is not None else "" for v in r[5:8]), *r[8:], money(total)]
            )
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(LEDGER)
    con.commit()


def _amount(name, limit):
    try:
        amount = Decimal(os.getenv(name, "0"))
        if amount.is_finite() and 0 < amount <= Decimal(limit) / D and amount * D == int(amount * D):
            return int(amount * D)
    except (ValueError, InvalidOperation):
        pass
    raise RuntimeError("Missing or invalid budget")


def _new_spend(con):
    history = con.execute(
        "SELECT id,req,coalesce(peak,reserved) FROM attempts WHERE id<=? ORDER BY id", (START_ID,)
    ).fetchall()
    if len(history) != START_ID or any(r[0] != i for i, r in enumerate(history, 1)):
        raise RuntimeError("Missing baseline journal")
    if sum(r[2] for r in history) != START_UPPER or sha("".join(r[1] for r in history).encode()) != START_KEYS:
        raise RuntimeError("Unexpected baseline journal")
    return con.execute(
        "SELECT coalesce(sum(coalesce(peak,reserved)),0) FROM attempts WHERE id>?", (START_ID,)
    ).fetchone()[0]


def _enforce(con, held):
    new = "PYXIS_SCALE3_NEW_USD" in os.environ
    cap = _amount("PYXIS_MAX_API_BUDGET_USD", LIMIT if new else LEGACY_LIMIT)
    if new:
        bound = _amount("PYXIS_SCALE3_NEW_USD", NEW_LIMIT)
        spend = _new_spend(con)
        prior = OLD_RESERVE + START_UPPER
        con.execute("CREATE TABLE IF NOT EXISTS scale_reviews (bracket INTEGER PRIMARY KEY, reason TEXT)")
        reviewed = con.execute("SELECT coalesce(max(bracket),0) FROM scale_reviews").fetchone()[0]
    else:
        prior, bound = OLD_RESERVE, LEGACY_CAMPAIGN
        spend = con.execute("SELECT coalesce(sum(coalesce(peak,reserved)),0) FROM attempts").fetchone()[0]
        reviewed = con.execute("SELECT coalesce(max(bracket),0) FROM reviews").fetchone()[0]
    if spend + held > bound or prior + spend + held > cap:
        raise RuntimeError("Hard budget stop")
    if spend // REVIEW > reviewed:
        raise RuntimeError("The next $3 ROI review is due")


def reserve(con, job, rid):
    con.execute("BEGIN IMMEDIATE")
    n = len(canonical(job["messages"]).encode())
    if n > 48000 or not 1 <= job["max_tokens"] <= 8192 or not 1 <= len(job["messages"]) <= 5:
        raise ValueError("Outside request envelope")
    # Upper bound by uncompressed UTF-8 bytes plus generous framing and hidden prompt allowance.
    held = cost(0, n + 4096, job["max_tokens"])
    _enforce(con, held)
    if con.execute(
        "SELECT 1 FROM attempts WHERE req=? AND status IN ('pending','ok','truncated','invalid_json')",
        (rid,),
    ).fetchone():
        raise RuntimeError("Duplicate or in-flight request")
    ix = con.execute(
        "INSERT INTO attempts(req,label,started,status,reserved,prompt) VALUES (?,?,?,?,?,?)",
        (rid, job["label"], now(), "pending", held, canonical(job)),
    ).lastrowid
    con.commit()
    return ix


def transport():
    key = os.getenv("DEEPSEEK_API_KEY")
    if not key:
        raise RuntimeError("No DeepSeek injection")
    with zipfile.ZipFile(ZIP) as z:
        if z.namelist() != ["deepseek_client.py"] or sha(z.read("deepseek_client.py")) != DIGEST:
            raise RuntimeError("Transport has changed")
    if str(ZIP) not in sys.path:
        sys.path.insert(0, str(ZIP))
    from deepseek_client import DeepSeekClient

    return DeepSeekClient(
        api_key=key,
        api_base=ENDPOINT,
        model=MODEL,
        max_retries=0,
        timeout=100,
        default_thinking=True,
        default_reasoning_effort="high",
        env_path=Path("/dev/null/nonexistent-dotenv"),
    )


def ask(job, execute=False):
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", job["label"]):
        raise ValueError("Bad label")
    payload = canonical(job)
    if re.search(
        r"(?:sk-[\w-]{16,}|-----BEGIN [A-Z ]*PRIVATE KEY|Bearer\s+[a-zA-Z0-9_./+-]{12,})", payload
    ):
        raise ValueError("Credential-shaped input stopped")
    rid = sha((MODEL + payload).encode())
    con = connect()
    try:
        got = con.execute(
            "SELECT envelope FROM attempts WHERE req=? AND envelope IS NOT NULL", (rid,)
        ).fetchone()
        if got:
            return json.loads(got[0])
        if not execute:
            raise LookupError("Replay miss " + rid)
        c = transport()
        ix = reserve(con, job, rid)
        start = time.monotonic()
        try:
            thinking = job.get("thinking", True)
            extras = {"thinking": {"type": "enabled" if thinking else "disabled"}}
            if thinking:
                extras["reasoning_effort"] = "high"
            raw = c._call_urllib(
                model=MODEL,
                messages=job["messages"],
                temperature=0.0,
                max_output_tokens=job["max_tokens"],
                json_mode=True,
                extra_body=extras,
            )
            ms = round((time.monotonic() - start) * 1000, 3)
            return _accept(con, raw, ix, rid, ms)
        except Exception as exc:
            status = (
                ("http_" + str(exc.code))
                if type(getattr(exc, "code", None)) is int
                else type(exc).__name__
            )
            con.execute(
                "UPDATE attempts SET status=?,latency_ms=? WHERE id=?",
                (status, round((time.monotonic() - start) * 1000, 3), ix),
            )
            raise RuntimeError("DeepSeek error " + status + " (reservation retained)") from None
    finally:
        if con.in_transaction:
            con.rollback()
        con.close()


def _status(r):
    answer = r["message"].get("content") or ""
    status = "ok"
    try:
        if not isinstance(json.loads(answer), dict):
            status = "invalid_json"
    except (json.JSONDecodeError, TypeError):
        status = "invalid_json"
    if r.get("finish_reason") != "stop":
        status = "truncated"
    return answer, status


def _accept(con, raw, ix, rid, ms):
    r = raw["choices"][0]
    usage = raw["usage"]
    inp, out = usage["prompt_tokens"], usage["completion_tokens"]
    hit = usage.get("prompt_cache_hit_tokens", 0)
    if any(type(n) is not int or n < 0 for n in (inp, out, hit)) or hit > inp:
        raise ValueError("Bad provider counters")
    if raw["model"].lower() not in (MODEL, "deepseek-v4.1-flash-1214"):
        raise ValueError("Unexpected provider model")
    upper = cost(hit, inp - hit, out)
    stamp = datetime.fromtimestamp(raw["created"], UTC)
    peak = stamp.weekday() < 5 and (1 <= stamp.hour < 4 or 6 <= stamp.hour < 10)
    estimate = upper if peak else upper // 2
    answer, status = _status(r)
    envelope = dict(
        id=raw["id"],
        model=raw["model"],
        usage=usage,
        content=answer,
        finish_reason=r.get("finish_reason"),
        created=raw["created"],
        request_sha256=rid,
        latency_ms=ms,
        status=status,
        from_real_api=1,
    )
    con.execute(
        "UPDATE attempts SET status=?,peak=?,estimated=?,input=?,hit=?,output=?,model=?,latency_ms=?,envelope=? WHERE id=?",
        (status, upper, estimate, inp, hit, out, raw["model"], ms, canonical(envelope), ix),
    )
    return envelope


def batch(jobs, execute=False, workers=4):
    result = []
    con = connect()
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for i in range(0, len(jobs), workers):
                result.extend(pool.map(lambda j: ask(j, execute), jobs[i : i + workers]))
                sync(con)
                print(f"{len(result)}/{len(jobs)} records available", flush=True)
    finally:
        sync(con)
        con.close()
    return result


def main():
    os.umask(0o077)
    smoke = {
        "label": "smoke",
        "messages": [
            {
                "role": "user",
                "content": "Reply only with a JSON object with the field status set to ok.",
            }
        ],
        "max_tokens": 256,
        "thinking": True,
    }
    if sys.argv[1] == "smoke":
        ans = batch([smoke], "--execute" in sys.argv)[0]
        print(
            ans["status"],
            ans["model"],
            ans["usage"],
            ans["latency_ms"],
            "smoke_ok",
            json.loads(ans["content"]).get("status") == "ok",
        )
    elif sys.argv[1] == "file":
        f = Path(sys.argv[2]).resolve()
        if not f.is_relative_to(PRIVATE) or f.suffix != ".json":
            raise ValueError("Use the private job directory")
        jobs = json.loads(f.read_text())
        result = batch(
            jobs, "--execute" in sys.argv, workers=int(os.getenv("PYXIS_CONCURRENCY", "4"))
        )
        f.with_suffix(".responses.json").write_text(canonical(result) + "\n")
    else:
        raise SystemExit("Specify smoke or file")


if __name__ == "__main__":
    main()
