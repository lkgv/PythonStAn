"""Prepare only masked public-source requests. Group by prefix, with immutable batch hashes."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import sys

from pythonstan.untrusted_llm.fixpoint_prompts import PROTOCOL, compact
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import rid, save, submitted, use, validate
from scripts.v31.native import DEV
from scripts.v31.provider import MODEL
from scripts.v31.s3_claims import counts, stream
from scripts.v31.s3_directory import get
from scripts.v31.s3_sources import PANEL


def registered(job):
    """Prevent an S1 response from satisfying an amended PANEL request."""
    return dict(job, label=job["label"] + ".s2r")


def stage(base, uid, d):
    records, jobs = [], {}
    for row, job in stream(d, uid in PANEL):
        if uid in PANEL:
            job = registered(job)
        key = rid(job)
        assert key not in jobs and row.keys().isdisjoint({"request", "label"})
        jobs[key] = job
        records.append(dict(**row, request=key, budget=validate(job), label=job["label"],
                            limit=job["max_tokens"], chars=sum(len(t["content"]) for t in job["messages"])))
    assert len(set(j["label"] for j in jobs.values())) == len(jobs)
    label = f"fp_s3_{uid}_"
    groups = list(jobs.values())
    sizes = [1] + [185] * ((len(groups) + 183)//185)
    batches = []
    for i, n in enumerate(sizes):
        if not groups:
            break
        part = groups[:n]
        groups = groups[n:]
        name = label + str(i).zfill(3)
        save(name, part)
        batches.append(dict(name=name, items=len(part), order=digest([rid(j) for j in part])))
    assert not groups
    return dict(uid=uid, source=d.index.digest, roles=digest(sorted(d.policy)), model=MODEL,
                system=digest(PROTOCOL), prefix=digest(d.book.prefix), rows=records,
                batches=batches, reserve=sum(r["budget"] for r in records), counts=counts(records))


def save_panel(base, uid):
    assert uid in PANEL + DEV
    d = get(base, uid)
    row = stage(base, uid, d)
    use(base / "plans" / f"requests-{uid}.json", row)
    print(uid, len(row["rows"]), dict(row["counts"]), row["reserve"]/1e9,
          len(row["batches"]), digest(row), flush=True)


def load(base, uid):
    assert uid in PANEL + DEV
    data = json.loads((base / f"plans/requests-{uid}.json").read_bytes())
    assert data["model"] == MODEL and data["system"] == digest(PROTOCOL)
    assert counts(data["rows"]) == data["counts"]
    assert data["uid"] == uid and sum(r["budget"] for r in data["rows"]) == data["reserve"]
    return data


def verify(base, projects):
    all_ids = set()
    res = Counter()
    for uid in projects:
        plan = load(base, uid)
        ids = []
        for batch in plan["batches"]:
            body = submitted(batch["name"])
            keys = [rid(r) for r in body]
            assert digest(keys) == batch["order"] and len(keys) == batch["items"]
            assert not (set(keys) & all_ids) and len(set(keys)) == len(keys)
            ids.extend(keys)
            all_ids.update(keys)
        assert ids == [r["request"] for r in plan["rows"]]
        res.update(plan["counts"])
    print("Sealed", len(all_ids), res, flush=True)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) < 4:
        raise SystemExit("Use STAGING stage|check UID ...")
    base = Path(sys.argv[1])
    projects = tuple(map(int, sys.argv[3:]))
    assert sys.argv[2] in ("stage", "check")
    if sys.argv[2] == "stage":
        for uid in projects:
            save_panel(base, uid)
    verify(base, projects)
