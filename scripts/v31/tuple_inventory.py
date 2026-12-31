"""Freeze the complete masked tuple-return population and the short proposal menu."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from scripts.v31.isolated_source import MANIFEST, hashroot, include
from scripts.v31.native import DEV, NAMES, write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.provider import LEDGER, MODEL, PRIVATE, canonical, cost, money
from scripts.v31.trial_tables import store

from pythonstan.tcb_core.gates.tuple_results_v31 import definitions
from pythonstan.untrusted_llm.tuple_proposals_v31 import (
    candidate,
    params,
    request,
    scheduled,
    select,
)

PREFIX = "7b5d0e3296d6c8a04339d19f7d6446c3a8df0e79dfac81b58281480c5989e5be"
ATTEMPTS = 1491
STEM = "tuple_schedule"


def inputs(directory, uid):
    metadata = json.loads(MANIFEST.read_text())[str(uid)]["files"]
    root = directory / str(uid)
    assert hashroot(root) == metadata
    for rel, check in sorted(metadata.items()):
        prod = include(rel)
        module = (
            ".".join(Path(rel).with_suffix("").parts).removesuffix(".__init__").removeprefix("src.")
        )
        raw = (root / rel).read_bytes()
        assert sha256(raw).hexdigest() == check
        text = raw.decode("utf8")
        for body, fn in definitions(module, text):
            if candidate(fn):
                yield body, fn, prod, text


def identifier(uid, body):
    return f"arity.{uid}." + fingerprint(asdict(body))[:16]


def schedule(directory):
    rows = []
    jobs = []
    for uid in DEV:
        for body, fn, prod, _ in inputs(directory, uid):
            label = identifier(uid, body)
            r = dict(
                uid=uid,
                body=asdict(body),
                production=prod,
                label=label,
                parameters=params(fn),
                static=select(fn),
                request=None,
                payload=0,
            )
            if prod and scheduled(fn):
                job = request(fn, label)
                jobs.append(job)
                r["request"] = sha256((MODEL + canonical(job)).encode()).hexdigest()
                r["payload"] = len(canonical(job["messages"]).encode())
            rows.append(r)
    return dict(
        model=MODEL,
        max_tokens=1024,
        thinking=False,
        inventory=rows,
        jobs=fingerprint(jobs),
        manifest=fingerprint(json.loads(MANIFEST.read_text())),
    ), jobs


def check(data):
    prefix = b"".join(LEDGER.read_bytes().splitlines(keepends=True)[: ATTEMPTS + 2])
    assert sha256(prefix).hexdigest() == PREFIX
    assert data["model"] == MODEL and data["max_tokens"] == 1024 and data["thinking"] is False
    manifest = json.loads(MANIFEST.read_text())
    assert data["manifest"] == fingerprint(manifest)
    rows = data["inventory"]
    assert len(set(r["label"] for r in rows)) == len(rows)
    requests = {}
    reserved = 0
    for r in rows:
        assert r["uid"] in DEV
        assert r["body"]["source"] in manifest[str(r["uid"])]["files"].values()
        assert r["label"] == f"arity.{r['uid']}." + fingerprint(r["body"])[:16]
        if r["request"] is None:
            assert r["payload"] == 0
            continue
        assert r["production"] and 0 < r["payload"] <= 32000
        assert len(bytes.fromhex(r["request"])) == 32 and r["request"] not in requests
        requests[r["request"]] = r["label"]
        reserved += cost(0, r["payload"] + 4096, data["max_tokens"])
    return requests, reserved


def run(folder=None):
    if folder:
        data, jobs = schedule(folder)
        check(data)
        store(STEM, data)
        path = PRIVATE / "arity.json"
        if path.exists():
            assert json.loads(path.read_text()) == jobs
        else:
            write(path, jobs)
    data = json.loads((PUB / (STEM + ".json")).read_text())
    expected, reserved = check(data)
    for uid in DEV:
        group = [r for r in data["inventory"] if r["uid"] == uid]
        print(
            NAMES[uid],
            sum(r["production"] for r in group),
            len(group),
            sum(bool(r["request"]) for r in group),
        )
    print("Scheduled", len(expected), "reservation", money(reserved))


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use assertions and optional masked source root")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
