"""Make a bounded supplement to the stripped-tree study before observing its answers.

This module has no API execution path. It regenerates the exact jobs from the
source-only trees and the frozen graph. The runner sees only the missing jobs.
"""

from __future__ import annotations

import json
import sys
from hashlib import sha256
from pathlib import Path

from scripts.v31.isolated_source import schedule, verify
from scripts.v31.native import DEV, write
from scripts.v31.native_report import fingerprint
from scripts.v31.provider import MODEL, canonical, cost
from scripts.v31.supplement_lock import check, prior

from pythonstan.untrusted_llm.investigate_v31 import Investigator


def request(uid, row, solver, tickets):
    t = tickets[row["key"]]
    job = dict(
        label=f"lens.{uid}.{row['key']}.canonical.1",
        messages=solver.prompt(t, "canonical", True),
        thinking=False,
        max_tokens=160,
    )
    assert sha256((MODEL + canonical(job)).encode()).hexdigest() == row["request"]
    assert solver.allowed(t) == tuple(row["allowed"])
    return job


def project(root, uid):
    folder = root / str(uid)
    lens, inventory = verify(folder / "source", uid)
    raw = json.loads((folder / "target.json").read_text())
    lock = json.loads((folder / "lock.json").read_text())
    assert raw["settled"] and not raw["exhausted"]
    assert lock["inventory"] == inventory and lock["uid"] == uid
    assert set(lock["graph"]) == {"raw", "types", "edges"}
    assert all(fingerprint(raw[k]) == v for k, v in lock["graph"].items())
    assert fingerprint(schedule(uid, lens, raw["edges"])) == fingerprint(
        {k: lock[k] for k in ("offers", "pool")}
    )
    solver = Investigator(lens, raw["edges"])
    lookup = {x.ident: x for x in solver.collect()}
    jobs = [request(uid, r, solver, lookup) for r in lock["offers"]]
    return lock, jobs


def freeze(root, uid, existing):
    lock, jobs = project(root, uid)
    entries = []
    missing = []
    for r, j in zip(lock["offers"], jobs, strict=True):
        fresh = r["request"] not in existing
        n = len(canonical(j["messages"]).encode())
        assert n <= 48000
        entries.append(
            dict(
                key=r["key"],
                request=r["request"],
                fresh=fresh,
                alternatives=len(r["candidates"]),
                protected=r["protected"],
                reservation_nano=cost(0, n + 4096, j["max_tokens"]) if fresh else 0,
            )
        )
        if fresh:
            missing.append(j)
    assert len(entries) == min(80, lock["pool"])
    print(uid, len(entries), "total,", len(missing), "new", flush=True)
    return dict(lock=fingerprint(lock), source=lock["inventory"]["source"], items=entries), missing


def plan(root, output):
    existing = prior()
    table = {}
    jobs = []
    for uid in DEV:
        table[str(uid)], added = freeze(root, uid, existing)
        jobs.extend(added)
    reserved = sum(v["reservation_nano"] for t in table.values() for v in t["items"])
    assert 0 < reserved < 10**9
    data = dict(
        arm="O2",
        model=MODEL,
        thinking=False,
        max_tokens=160,
        jobs=fingerprint(jobs),
        reserved_nano=reserved,
        projects=table,
    )
    _, fresh = check(data, existing)
    assert len(fresh) == len(jobs)
    target = output / "complete_schedule.json"
    private = output / "supplement.json"
    if target.exists() and json.loads(target.read_text()) != data:
        raise ValueError("The fixed request panel changed")
    if private.exists() and json.loads(private.read_text()) != jobs:
        raise ValueError("The requests changed")
    write(target, data)
    private.write_text(canonical(jobs) + "\n")
    print("Fresh calls planned", len(jobs), "reserved nanodollars", reserved, "jobs", data["jobs"])


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 3:
        raise SystemExit("Use assertions and supply isolated root and private output directory")
    plan(Path(sys.argv[1]), Path(sys.argv[2]))
