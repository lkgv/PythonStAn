"""Check source adapter equivalence and reconcile costs against real provider receipts."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.dispatch_measure import BINDINGS
from scripts.v31.dispatch_scores import summary
from scripts.v31.native import DEV, write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.selective_dispatch import POLICIES


def equivalence(table):
    assert set(table) == set(POLICIES)
    original, policy = table["original"], table["shield"]
    assert original["bindings"] == policy["bindings"]
    assert original["active"] == policy["active"]
    assert set(policy["messages"]) <= set(original["messages"])
    assert table["singleton"]["messages"] == table["abstain"]["messages"]
    assert set(table["singleton"]["messages"]) <= set(policy["messages"])
    for k, r in table.items():
        assert set(r["bindings"]) == set(BINDINGS)
        if k != "original":
            assert r["shielded"] == 0
        assert len({b["lookup"] for b in r["bindings"].values()}) == 1
        for binding, b in r["bindings"].items():
            assert b["binding"] == binding and b["limit"] == 200 and b["fallback"]
            assert 0 <= b["requests"] <= b["offers"] <= r["converted"] - r["shielded"]
            if binding == "plain":
                assert b["requests"] == 0
            assert len(bytes.fromhex(b["lookup"])) == len(bytes.fromhex(b["methods"])) == 32


def validate(rows):
    for r in rows:
        assert r["lines"] <= r["matches"] <= r["selected"]
        assert r["selected"] == r["matches"] + r["other"] == r["lines"] + r["without_line"]
        assert r["estimated_nano"] <= r["peak_nano"] <= r["cold_nano"]
        assert r["selected"] + r["shield"] <= r["scheduled"]
        if r["policy"] == "original":
            assert r["requests"] == r["scheduled"]
        if r["policy"] == "shield":
            assert r["requests"] == r["scheduled"] - r["shield"]
            assert r["changed"] == r["new_lines"] == r["lost_lines"] == 0
        if r["policy"] in ("abstain", "singleton"):
            assert r["requests"] == r["scheduled"] - r["shield"] - r["single_open"]


def run(directory=None):
    target = PUB / "dispatch_replay.json"
    data = (
        {str(uid): json.loads((directory / f"{uid}.json").read_text()) for uid in DEV}
        if directory
        else json.loads(target.read_text())
    )
    assert set(data) == set(map(str, DEV))
    for project in data.values():
        equivalence(project)
    rows = summary(data)
    validate(rows)
    if directory:
        if target.exists() and fingerprint(data) != fingerprint(json.loads(target.read_text())):
            raise ValueError("source replay mismatch")
        write(target, data)
    verify_file(PUB / "dispatch_scores.csv", rows, directory is not None)
    for r in rows[-len(POLICIES) :]:
        print(
            "Native selector",
            r["policy"],
            r["requests"],
            "requests",
            r["total_tokens"],
            "tokens",
            r["selected"],
            "choices",
            r["lines"],
            "line matches",
        )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Optional private source comparison folder")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
