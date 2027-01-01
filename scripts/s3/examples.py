"""Read only the precommitted sample from the S2R journal. No new queries.

The raw prompts and replies stay in the private experiment directory.
The release contains digests, typed decisions, compact source locations and
site-specific solver differences. No extra examples can enter based on score.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys

from pythonstan.untrusted_llm.fixpoint_prompts import digest as response_hash
from scripts.v31.fp_prepare import rid, use
from scripts.v31.native import ROOT
from scripts.v31.native_report import PUB
from scripts.v31.s3_api import event, FILE
from scripts.v31.s3_commitments import LOCK, check, digest, family, bucket
from scripts.v31.s3_decisions import collected
from scripts.v31.s3_plan import load
from scripts.v31.s3_solve import filename
from scripts.v31.s3_sources import PANEL

ORDER = ("seed", "composite", "role", "other")
ARMS = ("P0", "L", "NoV", "-V", "-O", "-A", "Scan", "Uniform")
SAMPLE = PUB / "scale3_examples.json"


def read(path):
    return json.loads(path.read_bytes())


def ensure_ready(base, uid):
    assert uid in PANEL
    if base.resolve().is_relative_to(ROOT.resolve()):
        raise ValueError("Use a private staging directory outside the source tree")
    for mode in ("full", "library"):
        for label in ARMS:
            path = filename(base, "s2r_proof", mode, uid, label, 200)
            row = read(path)
            assert (row["uid"], row["mode"], row["label"], row["k"]) == (uid, mode, label, 200)


def planned(uid):
    assert uid in PANEL
    lock = read(LOCK)
    check(lock)
    [entry] = [p for p in lock["projects"] if p["uid"] == uid]
    [published] = [p for p in read(FILE) if p["uid"] == uid]
    assert entry["digest"] == published["panel"] and published["lookup_count"] == 0
    index = {op["request"]: op for op in published["operations"]}
    order = [key for item in ORDER for key in entry["samples"][item]]
    assert len(order) == len(set(order)) == 6
    return entry, [index[key] for key in order]


def envelope(row, job, reply, vote, expected, ordinal):
    """Check both journal bindings before extracting even a single sample."""
    key = expected["request"]
    assert row["request"] == key == rid(job) == reply["request_sha256"]
    assert reply["from_real_api"] == 1 and reply["status"] == vote["status"] == "ok"
    assert response_hash(reply["content"]) == vote["sha256"] == expected["answer"]
    assert event(row, vote) == expected and not vote.get("follow")
    system, task = job["messages"]
    prefix, sep, payload = task["content"].rpartition("\nCurrent task\n")
    assert sep and prefix and system["role"] == "system" and task["role"] == "user"
    assert isinstance(json.loads(payload), dict) and isinstance(json.loads(reply["content"]), dict)
    return dict(ordinal=ordinal, category=bucket(family(row)), key=key, metadata=row,
                prompt=json.loads(payload), raw=reply["content"], vote=vote, job=job,
                prefix_sha256=response_hash(prefix), body_sha256=response_hash(payload))


def registered_input(record, plan):
    # Plan fields hash canonical JSON strings. Response fields hash the actual text bytes.
    system, user = record["job"]["messages"]
    prefix, marker, _ = user["content"].rpartition("\nCurrent task\n")
    assert marker and digest(system["content"]) == plan["system"]
    assert digest(prefix + marker) == plan["prefix"]


def capture(base, uid):
    ensure_ready(base, uid)
    entry, operations = planned(uid)
    plan = load(base, uid)
    assert entry["digest"] == digest(plan) and entry["system"] == plan["system"]
    records = {row["request"]: row for row in plan["rows"]}
    votes = read(base / f"plans/votes-{uid}.json")["decisions"]
    submitted, journal = collected(plan)
    assert set(submitted) == set(records) == set(journal) == set(votes)
    private = []
    for i, op in enumerate(operations):
        k = op["request"]
        record = envelope(records[k], submitted[k], journal[k], votes[k], op, i)
        registered_input(record, plan)
        private.append(record)
    dest = base / "transcript"
    dest.mkdir(exist_ok=True, mode=0o700)
    dest.chmod(0o700)
    out = dest / f"panel-{uid}.json"
    use(out, private)
    out.chmod(0o600)
    print(uid, "checked private examples", len(private), digest(private))
    return private


def identify(r):
    row = r["metadata"]
    if r["category"] == "seed":
        return dict(ticket=row["site"])
    if r["category"] == "role":
        return dict(scopes=sorted(row["scopes"].values()))
    task = row["task"]
    return dict(scope=task["scope"], subject=task["subject"])


def disclose(private, op):
    # Keep proprietary prompt bodies, source slices and free-form responses local.
    assert private["key"] == op["request"] and event(private["metadata"], private["vote"]) == op
    eligible = {"members", "targets", "votes", "formal", "index", "excluded", "sentinel"}
    decoded = {k: v for k, v in private["vote"].items() if k in eligible}
    assert not op["normalized"] or private["category"] == "seed"
    result = dict(key=op["request"], ordinal=private["ordinal"], category=private["category"],
                  family=op["task"], answer=op["answer"], decision=op["decision"], reason=op["reason"],
                  body=private["body_sha256"], prefix=private["prefix_sha256"], item=digest(private),
                  where=identify(private), decoded=decoded, normalized=op["normalized"], modes={})
    validate(result, op, private["ordinal"])
    return result


def validate(r, op, i):
    assert r["ordinal"] == i and r["category"] == bucket(op["task"])
    assert (r["key"], r["family"]) == (op["request"], op["task"])
    for k in ("decision", "answer", "reason", "normalized"):
        assert r[k] == op[k]
    for k in ("body", "prefix", "item"):
        assert len(r[k]) == 64 and int(r[k], 16)
    assert len(r["decoded"].get("targets", [])) == op["nominees"]
    assert len(r["decoded"].get("members", [])) == op["members"]
    assert len(r["where"].get("scopes", [])) == op["roles"]
    assert not set(r["decoded"]) - {"members", "targets", "votes", "formal", "index", "excluded", "sentinel"}
    signed_vote = dict(r["decoded"], reason=op["reason"], normalized=op["normalized"],
                       sha256=op["answer"], status=op["status"])
    assert digest(signed_vote) == r["decision"]


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 3:
        raise SystemExit("Supply the private staging directory and a finished panel project number")
    capture(Path(sys.argv[1]), int(sys.argv[2]))
