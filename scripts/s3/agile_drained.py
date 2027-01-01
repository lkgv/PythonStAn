"""Bind the 18 completed D receipts without treating a partial matrix as evidence."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from scripts.s3 import agile_pause as start
from scripts.v31.fp_prepare import use
from scripts.v31.s3_freeze import checksum
from scripts.v31.s3_tables import read

FILE = start.PUB / "scale3_d_drained.json"


def pending():
    plan = read(start.FILE)
    start.check(plan)
    return {(c["tag"], c["label"]): c for c in plan["cells"] if c["state"] != "held"}


def collect(base):
    records = []
    order = pending()
    assert start.extract(base) == read(start.FILE)
    for tag in sorted({t for t, _ in order}):
        root = base / (tag + "_execution")
        for path in sorted(root.glob("*.json")):
            info = read(path)
            uid, mode, label, k = info["label"].split(":")
            receipt = base / tag / mode / uid / (label + "_" + k + ".json")
            assert (tag, info["label"]) in order
            assert info["sha256"] == checksum(receipt)
            records.append(dict(study=tag, log=checksum(path), **info))
    return dict(pause=checksum(start.FILE), receipts=records)


def check(data):
    assert data["pause"] == checksum(start.FILE)
    expected = pending()
    seen = set()
    states = Counter()
    for row in data["receipts"]:
        key = row["study"], row["label"]
        assert key in expected and key not in seen
        assert row["status"] == 0 and row["finish"] > row["start"]
        assert abs(row["start"] - expected[key]["start"]) < 1
        assert row["wall_s"] > 0 and row["user"] > 0 and row["max_rss_kb"] > 0
        assert len(row["sha256"]) == len(row["log"]) == 64
        seen.add(key)
        states[expected[key]["state"]] += 1
    assert seen == set(expected) and states == {"complete": 13, "finishing": 5}
    return len(seen)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    if len(sys.argv) == 3 and sys.argv[1] == "--build":
        data = collect(Path(sys.argv[2]))
        check(data)
        use(FILE, data)
    else:
        assert len(sys.argv) == 1
    print("D queue settled", check(read(FILE)), "completed, 54 held")
