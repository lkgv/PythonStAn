"""Report the rejected reference pair and the reason for reacquisition."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

from scripts.v31.native import write
from scripts.v31.native_report import PUB
from scripts.v31.s3_truth import load_capture, valid_tests

FILE = PUB / "scale3_interrupted_capture.json"


def record(base):
    prior = base / "earlier/f"
    initial = json.loads((prior / "scale3_census.json").read_bytes())
    row, = [v for v in initial if v["uid"] == 40]
    sets = []
    for c in row["captures"]:
        path = base / ("f-40-" + c["kind"])
        data, meta = load_capture(path / "observations.json", 40, c["kind"])
        assert all(c[k] == v for k, v in meta.items() if k in c)
        sets.append(valid_tests(data))
        log = path.with_suffix(".log").read_bytes()
        c.update(meta, timeouts=log.count(b"Failed: Timeout >100.0s"),
                 log_digest=hashlib.sha256(log).hexdigest())
    assert len(set.intersection(*sets)) == row["passing"]
    env = json.loads((prior / "scale3_observers.json").read_bytes())
    row["probe"] = next(p["observer"] for p in env if p["uid"] == 40)
    row["admitted"] = False
    return row


def check(row):
    assert row["uid"] == 40 and row["admitted"] is False
    a, b = row["captures"]
    assert a["kind"] == "monitor" and b["kind"] == "profile"
    assert a["collected"] == b["collected"] == 2642
    assert a["passing"] == b["passing"] == 2611
    assert a["names"] != b["names"] and row["passing"] == 2607
    assert (a["type_cases"], b["type_cases"]) == (2609, 1026)
    assert (a["edge_cases"], b["edge_cases"]) == (2576, 1008)
    assert (a["timeouts"], b["timeouts"]) == (5, 4)
    assert len(set(a["failed_tests"]) & set(b["failed_tests"])) == 6
    assert row["views"]["All"]["pairs"] == 4322
    print("Rejected partial profile, type-bearing cases", a["type_cases"], b["type_cases"])


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Optional STAGING to build the interrupted-capture receipt")
    if len(sys.argv) == 2:
        report = record(Path(sys.argv[1]))
        check(report)
        write(FILE, report)
    check(json.loads(FILE.read_bytes()))
