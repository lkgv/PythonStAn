"""Verify staged masked requests before allowing a batch to reach the guarded client."""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import sys
import zipfile

from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import rid, submitted, use, validate
from scripts.v31.native import DEV
from scripts.v31.provider import DIGEST, PRIVATE, ZIP, canonical
from scripts.v31.s3_decisions import menu
from scripts.v31.s3_plan import load, verify
from scripts.v31.s3_sources import PANEL


def client():
    with zipfile.ZipFile(ZIP) as z:
        assert z.namelist() == ["deepseek_client.py"]
        assert sha256(z.read("deepseek_client.py")).hexdigest() == DIGEST
    conn = sqlite3.connect((PRIVATE/"responses.sqlite3").as_uri() + "?mode=ro", uri=True)
    with conn:
        prior = conn.execute("select count(*),sum(coalesce(peak,reserved)),sum(estimated) from attempts").fetchone()
        assert conn.execute("pragma integrity_check").fetchone() == ("ok",)
        keys = {x[0] for x in conn.execute("select req from attempts")}
    conn.close()
    print("Journal", prior, flush=True)
    return keys


def ensure(job, row):
    # This repeats the provider's fail-closed byte scan before the first reservation.
    assert row["request"] == rid(job) and validate(job) == row["budget"]
    text = canonical(job)
    assert not re.search(
        r"(?:sk-[\w-]{16,}|-----BEGIN [A-Z ]*PRIVATE KEY|Bearer\s+[a-zA-Z0-9_./+-]{12,})", text)
    assert re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", job["label"])
    assert "request_sha256" not in text and "from_real_api" not in text
    prompt = job["messages"][1]["content"]
    common, payload = prompt.split("\nCurrent task\n")
    query = json.loads(payload)
    assert "task" in query
    if "site" in row:
        assert menu(job)
    return common, len(text.encode()), len(payload)


def stratify(plan):
    buckets = {"seed": [], "composite": [], "role": [], "other": []}
    for r in plan["rows"]:
        if "site" in r:
            category = "seed"
        elif "scopes" in r:
            category = "role"
        elif r["task"]["kind"] == "PropertyInvocation":
            category = "composite"
        else:
            category = "other"
        buckets[category].append(r["request"])
    return {k: sorted(v)[:2 if k in ("composite", "seed") else 1] for k, v in buckets.items()}


def unit(base, uid, prior):
    plan = load(base, uid)
    jobs = [j for b in plan["batches"] for j in submitted(b["name"])]
    values = [ensure(j, r) for j, r in zip(jobs, plan["rows"], strict=True)]
    prefixes = Counter(prefix for prefix, _, _ in values)
    assert len(prefixes) == 1
    prefix, = prefixes.keys()
    labels = stratify(plan) if uid in PANEL else {}
    result = dict(uid=uid, digest=digest(plan), batches=plan["batches"], counts=plan["counts"],
                  prefix=plan["prefix"], prefix_chars=len(prefix),
                  maximum=max(x[1] for x in values), maximum_payload=max(x[2] for x in values),
                  samples=labels, requests=len(jobs), reserve=plan["reserve"])
    reused = sum(r["request"] in prior for r in plan["rows"])
    assert not reused, "Staged jobs intersect the prior campaign"
    use(base / f"plans/screen-{uid}.json", result)
    print(uid, len(jobs), len(prefix), result["maximum"], "prior", reused, flush=True)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) < 3:
        raise SystemExit("Use STAGING UID ...")
    home = Path(sys.argv[1])
    projects = tuple(map(int, sys.argv[2:]))
    assert set(projects) <= set(PANEL + DEV)
    verify(home, projects)
    prior = client()
    for uid in projects:
        unit(home, uid, prior)
