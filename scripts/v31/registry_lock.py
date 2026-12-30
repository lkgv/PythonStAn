"""Freeze one conditional-map request per structurally eligible masked production body."""

from __future__ import annotations

import json
import sys
from hashlib import sha256
from pathlib import Path

from scripts.v31.native import DEV, NAMES, write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.provider import LEDGER, MODEL, PRIVATE, canonical, cost, money
from scripts.v31.replay_receiver import DECISIONS

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.untrusted_llm.registry_proposals_v31 import panel, request

SCHEDULE = PUB / "registry_schedule.json"
ATTEMPTS = 1475
PREFIX = "7803b3fd38a564e71d52af9aa8f2681ac2f5f54adb00d4026200e721e182520c"


def prepare(folder):
    inventory = {}
    jobs = []
    for uid in DEV:
        lens = Lens(folder / str(uid))
        names = panel(lens)
        items = []
        for q in names:
            job = request(lens, uid, q)
            jobs.append(job)
            items.append(
                dict(
                    scope=q,
                    label=job["label"],
                    request=sha256((MODEL + canonical(job)).encode()).hexdigest(),
                    payload_bytes=len(canonical(job["messages"]).encode()),
                )
            )
        inventory[str(uid)] = dict(source=lens.digest, items=items)
    return dict(
        jobs=fingerprint(jobs), projects=inventory, model=MODEL, thinking=False, max_tokens=1024
    ), jobs


def check(data):
    prefix = b"".join(LEDGER.read_bytes().splitlines(keepends=True)[: ATTEMPTS + 2])
    assert sha256(prefix).hexdigest() == PREFIX
    assert data["model"] == MODEL and data["thinking"] is False and data["max_tokens"] == 1024
    assert len(bytes.fromhex(data["jobs"])) == 32
    assert set(data["projects"]) == set(map(str, DEV))
    source = json.loads(DECISIONS.read_text())
    expected = {}
    held = 0
    for k, group in data["projects"].items():
        assert group["source"] == source[k]["source"]
        names = [q["scope"] for q in group["items"]]
        assert names == sorted(set(names))
        for r in group["items"]:
            token = sha256(r["scope"].encode()).hexdigest()[:14]
            assert r["label"] == f"registry.{k}.{token}"
            h = r["request"]
            assert len(bytes.fromhex(h)) == 32 and h not in expected
            assert 0 < r["payload_bytes"] <= 48000
            held += cost(0, r["payload_bytes"] + 4096, 1024)
            expected[h] = r["label"]
    assert len(expected) == len(set(expected.values()))
    return expected, held


def run(root=None):
    if root is not None:
        data, jobs = prepare(root)
        expected, held = check(data)
        assert len(jobs) == len(expected)
        if SCHEDULE.exists():
            assert data == json.loads(SCHEDULE.read_text())
        else:
            write(SCHEDULE, data)
        destination = PRIVATE / "registry.json"
        if destination.exists():
            assert jobs == json.loads(destination.read_text())
        else:
            write(destination, jobs)
    data = json.loads(SCHEDULE.read_text())
    expected, held = check(data)
    for k, g in data["projects"].items():
        print(NAMES[int(k)], len(g["items"]), "eligible dictionaries")
    print(len(expected), "locked requests with maximum additional reservation", money(held), "USD")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use assertions and supply an optional masked root")
    run(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
