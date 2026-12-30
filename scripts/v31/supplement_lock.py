"""Check the stripped-tree extension against the original billing and request prefix."""

from __future__ import annotations

import csv
import io
import json
from hashlib import sha256

from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.provider import LEDGER, MODEL, D, cost

PARENT = "426fa0d83f8bdb3589dd8c6d12d87cc3dab6e8a45bcfd9786f6dd53d9b2bd5b4"
ATTEMPTS = 1410


def prior():
    lines = LEDGER.read_bytes().splitlines(keepends=True)
    prefix = b"".join(lines[: ATTEMPTS + 2])
    assert sha256(prefix).hexdigest() == PARENT
    reserve, *rows = csv.DictReader(io.StringIO(prefix.decode()))
    assert reserve["status"] == "reserve_only" and len(rows) == ATTEMPTS
    existing = {r["request_sha256"] for r in rows}
    assert len(existing) == ATTEMPTS
    return existing


def validate(uid, item, existing):
    key, rid = item["key"], item["request"]
    assert len(bytes.fromhex(rid)) == 32
    assert len(bytes.fromhex(key)) == 7
    assert type(item["protected"]) is bool and item["alternatives"] > 0
    fresh = rid not in existing
    assert item["fresh"] is fresh
    bound = item["reservation_nano"]
    if fresh:
        assert cost(0, 4096, 160) < bound <= cost(0, 48000 + 4096, 160)
    else:
        assert bound == 0
    return f"lens.{uid}.{key}.canonical.1"


def check(data, existing):
    assert data["model"] == MODEL and data["arm"] == "O2"
    assert data["thinking"] is False and data["max_tokens"] == 160
    assert set(data["projects"]) == set(map(str, DEV))
    assert len(bytes.fromhex(data["jobs"])) == 32
    by_request = {}
    fresh = {}
    bound = 0
    for uid in DEV:
        project = data["projects"][str(uid)]
        items = project["items"]
        assert 0 < len(items) <= 80 and len({r["key"] for r in items}) == len(items)
        assert len(bytes.fromhex(project["lock"])) == 32
        for row in items:
            label = validate(uid, row, existing)
            key = row["request"]
            assert key not in by_request
            by_request[key] = label
            if row["fresh"]:
                fresh[key] = label
                bound += row["reservation_nano"]
    assert bound == data["reserved_nano"] and 0 < bound < D
    return by_request, fresh


def run():
    plan = json.loads((PUB / "complete_schedule.json").read_text())
    entries, fresh = check(plan, prior())
    selectors = json.loads((PUB / "method_choices.json").read_text())
    for uid in DEV:
        piece = plan["projects"][str(uid)]
        assert piece["source"] == selectors[str(uid)]["source"]
        print(
            NAMES[uid],
            len(piece["items"]),
            "tickets,",
            sum(r["fresh"] for r in piece["items"]),
            "missing",
        )
    print("Locked", len(entries), "requests,", len(fresh), "additional,", fingerprint(plan))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    run()
