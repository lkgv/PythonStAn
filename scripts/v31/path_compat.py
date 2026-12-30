"""Check compatibility with the pinned upstream test matrix independently of proof search."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.native import write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.path_validation import EVIDENCE

FILES = ("source", "masked")
RUNS = ("compat", "baseline", "monitor")
STATUS = ("errors", "failures", "skips")
RESULT = PUB / "path_backends.json"
TABLE = PUB / "path_compatibility.csv"


def read(folder, edition, run):
    stem = folder / run / edition
    info = json.loads((stem / "outcomes.json").read_text())
    data = json.loads((stem / "raw.json").read_text())
    summary = data["summary"]
    cases = info.pop("tests")
    assert cases == sorted(set(cases)) and len(cases) == summary["tests"]
    assert info["mode"] == ("observe" if run == "monitor" else "baseline")
    failed = []
    for flag in STATUS:
        assert set(info[flag]) <= set(cases)
        assert len(info[flag]) == summary[flag]
        failed.extend(info[flag])
    assert len(failed) == len(set(failed))
    keys = [q for q in cases if q.endswith(".test_asdict")]
    assert keys
    return dict(
        **info,
        tests=len(cases),
        suite=fingerprint(cases),
        relevant=keys,
        events=fingerprint(data["returns"]),
    )


def collect(folder, comparison):
    data = {}
    for edition in FILES:
        data[edition] = {run: read(folder, edition, run) for run in RUNS}
        if comparison:
            left, right = [
                json.loads((root / edition / "raw.json").read_text())
                for root in (folder, folder / "monitor")
            ]
            assert left == right
    return data


def output(edition, label, d):
    failures = set(k for key in STATUS for k in d[key])
    return dict(
        files=edition,
        runtime=d["python"],
        observer=label,
        tests=d["tests"],
        passed=d["tests"] - len(failures),
        errors=len(d["errors"]),
        failures=len(d["failures"]),
        skipped=len(d["skips"]),
        asdict_tests=len(d["relevant"]),
        asdict_passed=len(set(d["relevant"]) - failures),
    )


def audit(data):
    witness = json.loads(EVIDENCE.read_text())
    assert data.keys() == set(FILES)
    rows = []
    for edition in FILES:
        group = data[edition]
        assert set(group) == set(RUNS)
        for name in RUNS:
            d = group[name]
            assert d["suite"] == data["source"]["baseline"]["suite"]
            assert bool(d["events"] != fingerprint([])) == (name == "monitor")
            assert d["relevant"] == data["source"]["baseline"]["relevant"]
            for k in (*STATUS, "tests", "python"):
                assert d[k] == data["source"][name][k]
            rows.append(output(edition, name, d))
        base, active = group["baseline"], group["monitor"]
        for k in (*STATUS, "tests", "python"):
            assert base[k] == active[k]
        assert group["compat"]["python"] == "3.9.16" and active["python"] == witness["runtime"]
        summary = witness[edition]["summary"]
        assert summary["tests"] == active["tests"]
        assert all(len(active[key]) == summary[key] for key in STATUS)
    return rows


def replay(args):
    if not args:
        data = json.loads(RESULT.read_text())
    elif len(args) == 2 and args[0] in ("--events", "record"):
        data = collect(Path(args[1]), args[0] == "record")
    else:
        raise ValueError("Optional --events or record followed by a test output directory")
    rows = audit(data)
    record = bool(args) and args[0] == "record"
    if record:
        write(RESULT, data)
    assert json.loads(RESULT.read_text()) == data
    verify_file(TABLE, rows, record)
    for row in rows[:3]:
        print(
            row["runtime"],
            row["observer"],
            row["passed"],
            "/",
            row["tests"],
            "on each tree",
            row["asdict_passed"],
            "/",
            row["asdict_tests"],
            "dictionary tests",
        )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    replay(sys.argv[1:])
