"""Readable coordinates for every raw failure, with paired control states."""

from __future__ import annotations

import json

from scripts.v31.native import NAMES
from scripts.v31.native_report import PUB
from scripts.v31.order_report import verify_file


def trace_metrics(items):
    for block in items:
        uid = block["uid"]
        for row in block["captures"]:
            outcomes = row["outcomes"]
            yield dict(
                project=NAMES[uid],
                observer=row["kind"],
                python=row["revision"],
                pytest=row["pytest"],
                collected=row["collected"],
                passed=outcomes["call.passed"],
                failed=outcomes.get("call.failed", 0),
                skipped=outcomes.get("call.skipped", 0),
                setup_skip=outcomes.get("setup.skipped", 0),
                setup_failure=outcomes.get("setup.failed", 0),
                teardown_failure=outcomes.get("teardown.failed", 0),
                status=row["status"],
                events=row["events"]["passed"],
                call_lines=row["call_lines"]["passed"],
                digest=row["digest"],
            )


def failures(uid, errors):
    states = {}
    for row in errors:
        assert row["uid"] == uid
        scope = (row["phase"], row["source"], row["kind"], *row["site"])
        context = {k: row[k] for k in ("controls", "truth", "production")}
        record = states.setdefault(scope, dict(**context, arms={}))
        assert context == {k: record[k] for k in context}
        arm = row["family"] + "." + row["arm"]
        assert arm not in record["arms"] and arm in record["controls"]
        record["arms"][arm] = row.get("missed", row["truth"])
    for key, row in sorted(states.items()):
        yield details(uid, key, row)


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def details(uid, key, row):
    phase, source, kind, module, scope, var = key
    out = dict(
        project=NAMES[uid],
        phase=phase,
        source=source,
        kind=kind,
        production=int(row["production"]),
        module=module,
        scope=scope,
        binding=var,
        observed=encode(row["truth"]),
        flagged=len(row["arms"]),
    )
    for name, data in sorted(row["controls"].items()):
        missed = row["arms"].get(name, [])
        out[name] = encode(dict(state=data["status"], predicted=data["pred"], missed=missed))
    return out


def table(stem, items, expand, record):
    issues = [r for group in items for r in failures(group["uid"], expand(group["errors"]))]
    verify_file(PUB / (stem + "_sites.csv"), issues, record)
    if stem == "runtime_witness":
        verify_file(PUB / (stem + "_observers.csv"), list(trace_metrics(items)), record)
    head = [r for r in issues if r["phase"] == "passed" and r["source"] == "both"]
    print(stem, len(head), "distinct passed-test flags in the intersection across all arms")
