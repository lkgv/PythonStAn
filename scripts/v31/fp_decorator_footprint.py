"""Check slot identities at the compiler boundary without any call or type labels."""
from __future__ import annotations

import json
import sys
from collections import Counter

from scripts.v31.fp_body_inputs import OUTPUT as INPUTS
from scripts.v31.fp_dev_receipts import PUBLIC
from scripts.v31.fp_directory import WORK
from scripts.v31.fp_domain import digest
from scripts.v31.native import DEV, write

FILE = PUBLIC / "decorator_slots.json"
MODES = ("full", "library", "micro")
VERSIONS = ("separate", "unified")


def gather():
    data = {}
    for kind in MODES:
        data[kind] = {}
        for treatment in VERSIONS:
            path = WORK / "stage80" / treatment / f"{kind}.json"
            data[kind][treatment] = json.loads(path.read_text())
    return data


def evaluate(kind, data, micro):
    assert set(data) == set(VERSIONS)
    old, new = (data[key] for key in VERSIONS)
    names = set(micro) if kind == "micro" else set(map(str, DEV))
    assert set(old) == set(new) == names
    summary = Counter(programs=len(names))
    for uid in sorted(old):
        first, last = old[uid], new[uid]
        if kind == "micro":
            assert first["source"] == micro[uid]["source"]
        assert first.keys() == last.keys()
        for k in first.keys() - {"overlaps"}:
            assert first[k] == last[k]
            if type(first[k]) is int:
                summary[k] += first[k]
        rows = list(zip(first["overlaps"], last["overlaps"], strict=True))
        assert len({r[1] for r in first["overlaps"]}) == len(rows)
        assert len(rows) <= first["lifecycle"] <= first["raw"]
        for a, b in rows:
            assert a[:3] == b[:3]
            _, statement, producer, prior = a
            assert producer == b[3] == f"$dec_chain:{statement}:0"
            assert prior == f"@dec_raw:{statement}:0"
        summary["affected"] += int(bool(rows))
        summary["overlaps"] += len(rows)
    return summary


def check(build=False):
    micro = json.loads(INPUTS.read_text())
    assert len(micro) == 160
    data = gather() if build else json.loads(FILE.read_text())
    assert set(data) == set(MODES)
    for mode in MODES:
        result = evaluate(mode, data[mode], micro)
        print(mode, dict(result))
    assert [sum(len(x["overlaps"]) for x in data[k]["unified"].values()) for k in MODES] == [36, 5, 3]
    if build:
        write(FILE, data)
    assert json.loads(FILE.read_text()) == data
    print(digest(data))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use assertions and no arguments to verify the public compiler snapshots")
    check(bool(sys.argv[1:]))
